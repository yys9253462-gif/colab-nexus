# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）统一多协议大模型网关核心服务。

核心能力：
1. 统一兼容 OpenAI（/v1/models、/v1/chat/completions 含流式 SSE）与 Anthropic（/v1/messages 含流式 SSE）协议；
2. 5 种智能路由策略：round_robin（轮询）、lowest_latency（最低延迟）、lowest_cost（最低算力成本）、
   highest_balance（余额优先）、failover（主备切换）；
3. 节点异常熔断器与自动切节点重试机制，故障达阈值自动冷却隔离，冷却结束后支持半开探活；
4. 独立接口密钥管理（仅落库 SHA-256 哈希与掩码前缀）、作用域校验与每分钟滑动窗口限速；
5. simulation（仿真演练）模式返回真实可验证的流式/非流式响应并落盘计量日志；
   live（真实云端）模式走 httpx 异步转发至目标节点推理端点。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Deque, Dict, List, Optional, Tuple

import httpx
from fastapi import HTTPException, status

from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import (
    AnthropicMessageRequest,
    ChatCompletionRequest,
    GatewayConfigOut,
    GatewayConfigUpdate,
    GatewayKeyCreate,
    GatewayKeyOut,
    GatewayKeyUpdate,
)
from app.security import generate_gateway_api_key, utc_now, utc_now_iso


# 内置默认可调度模型目录（会与当前算力池节点与已部署配方动态融合）
DEFAULT_MODELS: List[Dict[str, Any]] = [
    {
        "id": "nexus-qwen2.5-14b",
        "owned_by": "colab-nexus",
        "recommended_gpu": "A100-40GB",
        "context_window": 32768,
        "description": "通用中文与代码推理主力模型（默认网关路由）",
    },
    {
        "id": "nexus-deepseek-r1-14b",
        "owned_by": "colab-nexus",
        "recommended_gpu": "A100-40GB",
        "context_window": 32768,
        "description": "深度推理与复杂分析模型",
    },
    {
        "id": "nexus-llama3.1-8b",
        "owned_by": "colab-nexus",
        "recommended_gpu": "L4",
        "context_window": 16384,
        "description": "轻量高吞吐对话模型",
    },
    {
        "id": "nexus-coder-7b",
        "owned_by": "colab-nexus",
        "recommended_gpu": "T4",
        "context_window": 16384,
        "description": "低成本代码补全与终端辅助模型",
    },
]

# 全局并发保护锁与运行时状态（轮询指针、熔断器表、限速滑动窗口、测试可控故障注入集合）
_STATE_LOCK = threading.RLock()
_ROUND_ROBIN_INDEX: int = 0
_CIRCUIT_BREAKERS: Dict[str, Dict[str, Any]] = {}
_RATE_LIMIT_WINDOWS: Dict[str, Deque[float]] = {}
_SIMULATED_FAILED_NODES: set[str] = set()


def reset_runtime_state() -> None:
    """重置内存中的轮询指针、熔断器状态、限速窗口与仿真故障注入（供测试隔离使用）。"""
    global _ROUND_ROBIN_INDEX
    with _STATE_LOCK:
        _ROUND_ROBIN_INDEX = 0
        _CIRCUIT_BREAKERS.clear()
        _RATE_LIMIT_WINDOWS.clear()
        _SIMULATED_FAILED_NODES.clear()


def set_simulated_node_failure(node_id: str, failed: bool = True) -> None:
    """在仿真模式下显式标记某节点发生上游故障，便于验证熔断器与切节点重试。"""
    with _STATE_LOCK:
        if failed:
            _SIMULATED_FAILED_NODES.add(node_id)
        else:
            _SIMULATED_FAILED_NODES.discard(node_id)


def _now_ts() -> float:
    return time.monotonic()


def _parse_iso(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str:
        return None
    try:
        return datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _estimate_tokens(text: str) -> int:
    """估算中英文混合文本的令牌数量（至少为 1）。"""
    if not text:
        return 1
    # 经验近似：中文字符约 1.2~1.5 token，英文约 4 字符 1 token
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_chars = len(text) - ascii_chars
    estimated = int(ascii_chars / 3.5 + non_ascii_chars * 1.1)
    return max(1, estimated)


def _extract_message_text(content: Any) -> str:
    """从 OpenAI/Anthropic 多种消息内容结构中提取纯文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text_val = item.get("text")
                if isinstance(text_val, str):
                    parts.append(text_val)
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


# ======================== 密钥权限与限速管控 ========================
def enforce_key_policy(auth_ctx: Dict[str, Any], required_scope: str) -> None:
    """校验网关密钥作用域与每分钟滑动窗口限速（管理员会话直通放行）。"""
    if auth_ctx.get("auth_type") != "gateway_key":
        return
    key_info = auth_ctx.get("key") or {}
    scopes = key_info.get("scopes") or []
    if scopes and required_scope not in scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前接口密钥缺少所需权限范围：{required_scope}",
        )
    key_id = str(key_info.get("id", "unknown"))
    limit_rpm = max(1, int(key_info.get("rate_limit_rpm", 60)))
    now = _now_ts()
    with _STATE_LOCK:
        window = _RATE_LIMIT_WINDOWS.setdefault(key_id, deque())
        while window and now - window[0] >= 60.0:
            window.popleft()
        if len(window) >= limit_rpm:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"接口密钥已触发每分钟请求限速上限（{limit_rpm} 次/分），请稍后重试",
            )
        window.append(now)


# ======================== 密钥管理 CRUD ========================
def _row_to_key_out(row: Any) -> GatewayKeyOut:
    return GatewayKeyOut(
        id=row["id"],
        name=row["name"],
        key_prefix=row["key_prefix"],
        scopes=json.loads(row["scopes_json"] or "[]"),
        rate_limit_rpm=int(row["rate_limit_rpm"]),
        enabled=bool(int(row["enabled"]) == 1),
        last_used_at=row["last_used_at"],
        created_at=row["created_at"],
    )


def list_gateway_keys() -> Dict[str, Any]:
    """列出全部网关接口密钥（仅返回掩码前缀与元数据，绝不回传哈希或明文）。"""
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT id, name, key_prefix, scopes_json, rate_limit_rpm, enabled, last_used_at, created_at
            FROM gateway_keys
            ORDER BY created_at DESC
            """
        ).fetchall()
    items = [_row_to_key_out(row) for row in rows]
    return {"items": items, "total": len(items)}


def create_gateway_key(req: GatewayKeyCreate, actor: str = "admin") -> Dict[str, Any]:
    """签发新网关接口密钥，数据库中仅存 SHA-256 哈希与掩码前缀，明文仅本次返回。"""
    raw_key, key_hash, key_prefix = generate_gateway_api_key()
    key_id = f"gwk-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    cleaned_scopes = [s.strip() for s in req.scopes if s and s.strip()] or ["chat", "messages", "mcp"]
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO gateway_keys (
                id, name, key_hash, key_prefix, scopes_json, rate_limit_rpm, enabled, last_used_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, NULL, ?)
            """,
            (
                key_id,
                req.name.strip(),
                key_hash,
                key_prefix,
                json.dumps(cleaned_scopes, ensure_ascii=False),
                int(req.rate_limit_rpm),
                now_iso,
            ),
        )
        row = conn.execute(
            """
            SELECT id, name, key_prefix, scopes_json, rate_limit_rpm, enabled, last_used_at, created_at
            FROM gateway_keys WHERE id = ?
            """,
            (key_id,),
        ).fetchone()
    write_audit_log(
        action="gateway.key_create",
        resource=f"gateway_key:{key_id}",
        detail=f"签发统一网关接口密钥「{req.name.strip()}」（前缀 {key_prefix}）",
        actor=actor,
        metadata={"scopes": cleaned_scopes, "rate_limit_rpm": req.rate_limit_rpm},
    )
    return {
        "key": _row_to_key_out(row),
        "api_key": raw_key,
        "notice": "密钥明文仅本次展示，请妥善保管；系统仅持久化存储不可逆摘要。",
    }


def update_gateway_key(key_id: str, req: GatewayKeyUpdate, actor: str = "admin") -> GatewayKeyOut:
    """更新网关接口密钥名称、启停状态或每分钟限速。"""
    with db_session() as conn:
        existing = conn.execute(
            "SELECT id, name, enabled, rate_limit_rpm FROM gateway_keys WHERE id = ?",
            (key_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的网关接口密钥不存在")
        new_name = req.name.strip() if req.name is not None else existing["name"]
        new_enabled = int(req.enabled) if req.enabled is not None else int(existing["enabled"])
        new_rpm = int(req.rate_limit_rpm) if req.rate_limit_rpm is not None else int(existing["rate_limit_rpm"])
        conn.execute(
            """
            UPDATE gateway_keys
            SET name = ?, enabled = ?, rate_limit_rpm = ?
            WHERE id = ?
            """,
            (new_name, new_enabled, new_rpm, key_id),
        )
        row = conn.execute(
            """
            SELECT id, name, key_prefix, scopes_json, rate_limit_rpm, enabled, last_used_at, created_at
            FROM gateway_keys WHERE id = ?
            """,
            (key_id,),
        ).fetchone()
    write_audit_log(
        action="gateway.key_update",
        resource=f"gateway_key:{key_id}",
        detail=f"更新网关接口密钥「{new_name}」（启用状态：{bool(new_enabled)}，限速：{new_rpm}/分）",
        actor=actor,
    )
    return _row_to_key_out(row)


def delete_gateway_key(key_id: str, actor: str = "admin") -> Dict[str, Any]:
    """永久吊销并删除指定网关接口密钥。"""
    with db_session() as conn:
        existing = conn.execute("SELECT id, name FROM gateway_keys WHERE id = ?", (key_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的网关接口密钥不存在")
        conn.execute("DELETE FROM gateway_keys WHERE id = ?", (key_id,))
    with _STATE_LOCK:
        _RATE_LIMIT_WINDOWS.pop(key_id, None)
    write_audit_log(
        action="gateway.key_revoke",
        resource=f"gateway_key:{key_id}",
        detail=f"已永久吊销网关接口密钥「{existing['name']}」",
        actor=actor,
    )
    return {"ok": True, "deleted_id": key_id, "message": "网关接口密钥已吊销"}


# ======================== 网关路由配置与熔断器 ========================
def get_gateway_config() -> GatewayConfigOut:
    """读取当前网关路由策略与熔断参数单例。"""
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT routing_strategy, circuit_breaker_threshold, circuit_breaker_cooldown_seconds,
                   max_retries, timeout_seconds, updated_at
            FROM gateway_config WHERE id = 1
            """
        ).fetchone()
    if not row:
        now_iso = utc_now_iso()
        return GatewayConfigOut(
            routing_strategy="lowest_latency",
            circuit_breaker_threshold=3,
            circuit_breaker_cooldown_seconds=60,
            max_retries=2,
            timeout_seconds=60,
            updated_at=now_iso,
        )
    return GatewayConfigOut(
        routing_strategy=row["routing_strategy"],
        circuit_breaker_threshold=int(row["circuit_breaker_threshold"]),
        circuit_breaker_cooldown_seconds=int(row["circuit_breaker_cooldown_seconds"]),
        max_retries=int(row["max_retries"]),
        timeout_seconds=int(row["timeout_seconds"]),
        updated_at=row["updated_at"],
    )


def update_gateway_config(req: GatewayConfigUpdate, actor: str = "admin") -> GatewayConfigOut:
    """更新网关路由策略、熔断阈值、冷却时间、重试与超时参数。"""
    current = get_gateway_config()
    now_iso = utc_now_iso()
    new_strategy = req.routing_strategy or current.routing_strategy
    new_threshold = (
        req.circuit_breaker_threshold
        if req.circuit_breaker_threshold is not None
        else current.circuit_breaker_threshold
    )
    new_cooldown = (
        req.circuit_breaker_cooldown_seconds
        if req.circuit_breaker_cooldown_seconds is not None
        else current.circuit_breaker_cooldown_seconds
    )
    new_retries = req.max_retries if req.max_retries is not None else current.max_retries
    new_timeout = req.timeout_seconds if req.timeout_seconds is not None else current.timeout_seconds

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO gateway_config (
                id, routing_strategy, circuit_breaker_threshold,
                circuit_breaker_cooldown_seconds, max_retries, timeout_seconds, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                routing_strategy = excluded.routing_strategy,
                circuit_breaker_threshold = excluded.circuit_breaker_threshold,
                circuit_breaker_cooldown_seconds = excluded.circuit_breaker_cooldown_seconds,
                max_retries = excluded.max_retries,
                timeout_seconds = excluded.timeout_seconds,
                updated_at = excluded.updated_at
            """,
            (new_strategy, new_threshold, new_cooldown, new_retries, new_timeout, now_iso),
        )
    write_audit_log(
        action="gateway.config_update",
        resource="gateway_config",
        detail=f"更新统一网关路由策略为「{new_strategy}」，熔断阈值={new_threshold}，最大重试={new_retries}",
        actor=actor,
    )
    return get_gateway_config()


def _get_or_init_cb(node_id: str) -> Dict[str, Any]:
    return _CIRCUIT_BREAKERS.setdefault(
        node_id,
        {
            "state": "closed",
            "failure_count": 0,
            "success_count": 0,
            "avg_latency_ms": None,
            "opened_at": None,
            "cooldown_until": None,
            "last_error": None,
        },
    )


def is_circuit_open(node_id: str) -> bool:
    """判断节点是否处于熔断开启且尚未过冷却期的状态。"""
    now = utc_now()
    with _STATE_LOCK:
        cb = _CIRCUIT_BREAKERS.get(node_id)
        if not cb or cb["state"] != "open":
            return False
        cooldown_dt = _parse_iso(cb.get("cooldown_until"))
        if cooldown_dt and now >= cooldown_dt:
            cb["state"] = "half_open"
            return False
        return True


def record_node_success(node_id: str, latency_ms: int) -> None:
    """记录节点请求成功并复位熔断器，更新指数平滑平均延迟。"""
    with _STATE_LOCK:
        cb = _get_or_init_cb(node_id)
        cb["state"] = "closed"
        cb["failure_count"] = 0
        cb["success_count"] = int(cb["success_count"]) + 1
        cb["opened_at"] = None
        cb["cooldown_until"] = None
        cb["last_error"] = None
        prev = cb.get("avg_latency_ms")
        if prev is None:
            cb["avg_latency_ms"] = float(latency_ms)
        else:
            cb["avg_latency_ms"] = round(prev * 0.65 + float(latency_ms) * 0.35, 1)


def record_node_failure(node_id: str, error_msg: str, config: Optional[GatewayConfigOut] = None) -> Dict[str, Any]:
    """记录节点请求失败；当连续失败次数达到阈值时触发熔断开启。"""
    cfg = config or get_gateway_config()
    now = utc_now()
    with _STATE_LOCK:
        cb = _get_or_init_cb(node_id)
        cb["failure_count"] = int(cb["failure_count"]) + 1
        cb["last_error"] = error_msg
        if cb["failure_count"] >= cfg.circuit_breaker_threshold:
            cb["state"] = "open"
            cb["opened_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            cb["cooldown_until"] = (
                now + timedelta(seconds=cfg.circuit_breaker_cooldown_seconds)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
        return dict(cb)


def reset_circuit_breakers(node_id: Optional[str] = None) -> Dict[str, Any]:
    """手动复位指定节点或全部节点的熔断器状态。"""
    with _STATE_LOCK:
        if node_id:
            _CIRCUIT_BREAKERS.pop(node_id, None)
            _SIMULATED_FAILED_NODES.discard(node_id)
        else:
            _CIRCUIT_BREAKERS.clear()
            _SIMULATED_FAILED_NODES.clear()
    return {"ok": True, "message": "熔断器状态已复位"}


def _load_candidate_nodes(preferred_node_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """从数据库读取全部健康（running / warm）节点及关联账号余额。"""
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT
                n.id, n.name, n.source_type, n.account_id, n.gpu_type,
                n.vram_total_gb, n.vram_used_gb, n.gpu_util_percent,
                n.cu_per_hour, n.status, n.endpoint_url, n.mode, n.created_at,
                COALESCE(a.cu_balance, 0.0) AS account_cu_balance,
                COALESCE(a.alias, '') AS account_alias,
                COALESCE(a.status, 'active') AS account_status
            FROM pool_nodes n
            LEFT JOIN accounts a ON n.account_id = a.id
            WHERE n.status IN ('running', 'warm')
            ORDER BY n.created_at ASC, n.id ASC
            """
        ).fetchall()
    nodes: List[Dict[str, Any]] = []
    for row in rows:
        # 已冻结的关联账号不参与自动路由调度
        if row["account_id"] and row["account_status"] == "frozen":
            continue
        nodes.append(dict(row))
    if preferred_node_id:
        filtered = [n for n in nodes if n["id"] == preferred_node_id]
        if filtered:
            return filtered
    return nodes


def _estimate_node_latency_unlocked(node: Dict[str, Any], cb: Optional[Dict[str, Any]]) -> float:
    """无锁版本：结合历史实测延迟与硬件负载估算节点当前响应延迟（毫秒）。"""
    if cb and cb.get("avg_latency_ms") is not None:
        return float(cb["avg_latency_ms"])
    base = 22.0 if node.get("source_type") == "ssh" else (42.0 if node.get("status") == "running" else 88.0)
    util = float(node.get("gpu_util_percent") or 0.0)
    return round(base + util * 0.35, 1)


def _estimate_node_latency(node: Dict[str, Any]) -> float:
    """结合历史实测延迟与硬件负载估算节点当前响应延迟（毫秒）。"""
    with _STATE_LOCK:
        cb = _CIRCUIT_BREAKERS.get(node["id"])
        return _estimate_node_latency_unlocked(node, cb)


def select_routed_candidates(
    strategy: Optional[str] = None,
    preferred_node_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """依据指定路由策略和熔断状态返回有序候选节点列表（首项为本次主选节点）。"""
    global _ROUND_ROBIN_INDEX
    cfg = get_gateway_config()
    active_strategy = strategy or cfg.routing_strategy
    all_nodes = _load_candidate_nodes(preferred_node_id=preferred_node_id)
    if not all_nodes:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="算力池中暂无可用的运行中或热池节点，请先启动节点或发起抢卡",
        )

    # 过滤当前处于熔断打开期的节点
    healthy_nodes = [n for n in all_nodes if not is_circuit_open(n["id"])]
    if not healthy_nodes:
        # 全部节点熔断时给出明确 503 保护，拒绝继续压垮故障上游
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="所有可用推理节点均已触发异常熔断保护，请等待冷却恢复或手动复位熔断器",
        )

    if active_strategy == "round_robin":
        ordered = sorted(healthy_nodes, key=lambda item: item["id"])
        with _STATE_LOCK:
            offset = _ROUND_ROBIN_INDEX % len(ordered)
            _ROUND_ROBIN_INDEX += 1
        return ordered[offset:] + ordered[:offset]

    if active_strategy == "lowest_latency":
        return sorted(
            healthy_nodes,
            key=lambda item: (_estimate_node_latency(item), item["id"]),
        )

    if active_strategy == "lowest_cost":
        return sorted(
            healthy_nodes,
            key=lambda item: (
                float(item.get("cu_per_hour") or 0.0),
                -(float(item.get("vram_total_gb") or 0.0) - float(item.get("vram_used_gb") or 0.0)),
                item["id"],
            ),
        )

    if active_strategy == "highest_balance":
        return sorted(
            healthy_nodes,
            key=lambda item: (
                -float(item.get("account_cu_balance") or 0.0),
                float(item.get("cu_per_hour") or 0.0),
                item["id"],
            ),
        )

    # 默认 failover（主备切换）：running 优于 warm，高显存为主，其余按序作为热备
    return sorted(
        healthy_nodes,
        key=lambda item: (
            0 if item.get("status") == "running" else 1,
            -float(item.get("vram_total_gb") or 0.0),
            str(item.get("created_at") or ""),
            item["id"],
        ),
    )


def get_gateway_overview() -> Dict[str, Any]:
    """返回统一网关配置、各节点实时熔断器状态与最近请求计量日志。"""
    mode = get_runtime_mode()
    cfg = get_gateway_config()
    with db_session() as conn:
        node_rows = conn.execute(
            """
            SELECT id, name, source_type, gpu_type, status, cu_per_hour, gpu_util_percent
            FROM pool_nodes
            ORDER BY created_at ASC
            """
        ).fetchall()
        req_rows = conn.execute(
            """
            SELECT id, protocol, model, node_id, routing_strategy, status_code,
                   prompt_tokens, completion_tokens, latency_ms, mode, error_message, created_at
            FROM gateway_requests
            ORDER BY created_at DESC
            LIMIT 30
            """
        ).fetchall()

    circuit_breakers: List[Dict[str, Any]] = []
    now = utc_now()
    with _STATE_LOCK:
        for nrow in node_rows:
            nid = nrow["id"]
            cb = _CIRCUIT_BREAKERS.get(nid)
            state = "closed"
            failure_count = 0
            success_count = 0
            avg_latency_ms = _estimate_node_latency_unlocked(dict(nrow), cb)
            cooldown_until = None
            last_error = None
            if cb:
                state = cb["state"]
                cooldown_until = cb.get("cooldown_until")
                cooldown_dt = _parse_iso(cooldown_until)
                if state == "open" and cooldown_dt and now >= cooldown_dt:
                    state = "half_open"
                    cb["state"] = "half_open"
                failure_count = int(cb.get("failure_count", 0))
                success_count = int(cb.get("success_count", 0))
                if cb.get("avg_latency_ms") is not None:
                    avg_latency_ms = float(cb["avg_latency_ms"])
                last_error = cb.get("last_error")
            circuit_breakers.append(
                {
                    "node_id": nid,
                    "node_name": nrow["name"],
                    "gpu_type": nrow["gpu_type"],
                    "node_status": nrow["status"],
                    "state": state,
                    "failure_count": failure_count,
                    "success_count": success_count,
                    "avg_latency_ms": avg_latency_ms,
                    "cooldown_until": cooldown_until,
                    "last_error": last_error,
                }
            )

    recent_requests = [dict(r) for r in req_rows]
    return {
        "mode": mode,
        "config": cfg,
        "circuit_breakers": circuit_breakers,
        "recent_requests": recent_requests,
    }


def list_available_models() -> Dict[str, Any]:
    """列出可供 OpenAI / Anthropic 客户端发现的模型列表。"""
    mode = get_runtime_mode()
    nodes = _load_candidate_nodes()
    primary_gpu = nodes[0]["gpu_type"] if nodes else "A100-40GB"
    base_ts = 1765000000

    seen_ids: set[str] = set()
    data: List[Dict[str, Any]] = []
    for item in DEFAULT_MODELS:
        seen_ids.add(item["id"])
        data.append(
            {
                "id": item["id"],
                "object": "model",
                "created": base_ts,
                "owned_by": item["owned_by"],
                "backend_gpu": primary_gpu if nodes else item["recommended_gpu"],
                "context_window": item["context_window"],
                "description": item["description"],
            }
        )

    # 融合已部署的自定义大语言模型配方
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT d.params_json, r.name, r.default_gpu
            FROM recipe_deployments d
            JOIN recipes r ON d.recipe_id = r.id
            WHERE r.category = 'llm' AND d.status = 'running'
            ORDER BY d.created_at DESC
            LIMIT 10
            """
        ).fetchall()
    for row in rows:
        params = json.loads(row["params_json"] or "{}")
        model_id = str(params.get("model_id") or "").strip()
        if model_id and model_id not in seen_ids:
            seen_ids.add(model_id)
            data.append(
                {
                    "id": model_id,
                    "object": "model",
                    "created": base_ts,
                    "owned_by": "colab-nexus-recipe",
                    "backend_gpu": row["default_gpu"],
                    "context_window": int(params.get("max_model_len") or 8192),
                    "description": f"由配方「{row['name']}」一键部署的推理模型",
                }
            )

    return {"object": "list", "mode": mode, "data": data}


def _log_gateway_request(
    protocol: str,
    model: str,
    node_id: Optional[str],
    routing_strategy: str,
    status_code: int,
    prompt_tokens: int,
    completion_tokens: int,
    latency_ms: int,
    mode: str,
    error_message: Optional[str] = None,
) -> str:
    """持久化一条统一网关请求计量日志。"""
    req_id = f"gwr-{uuid.uuid4().hex[:12]}"
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO gateway_requests (
                id, protocol, model, node_id, routing_strategy, status_code,
                prompt_tokens, completion_tokens, latency_ms, mode, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                req_id,
                protocol,
                model,
                node_id,
                routing_strategy,
                status_code,
                prompt_tokens,
                completion_tokens,
                latency_ms,
                mode,
                error_message,
                utc_now_iso(),
            ),
        )
    return req_id


def _build_simulation_reply(
    model: str,
    node: Dict[str, Any],
    strategy: str,
    user_prompt: str,
    system_prompt: Optional[str] = None,
) -> str:
    """生成清晰标明仿真演练模式且包含真实调度元信息的中文回复。"""
    snippet = user_prompt.strip().replace("\n", " ")
    if len(snippet) > 90:
        snippet = snippet[:90] + "..."
    sys_note = f"（已载入系统指令：{system_prompt[:40]}）" if system_prompt else ""
    return (
        f"【星穹算力台·仿真演练响应】模型 `{model}` 已通过策略 `{strategy}` "
        f"调度至节点「{node['name']}」（显卡 {node['gpu_type']}，状态 {node['status']}）完成推理。{sys_note}\n"
        f"已收到您的输入：「{snippet or '（空输入）'}」。\n"
        f"当前运行于 simulation（仿真演练）模式，本次对话不产生真实云端算力扣费；"
        f"切换至 live（真实云端）模式后将通过异步代理自动转发至目标节点推理端点。"
    )


def _check_simulated_fault(node: Dict[str, Any]) -> None:
    """在仿真模式下检查该节点是否被注入故障以测试熔断与切节点。"""
    with _STATE_LOCK:
        is_failed = node["id"] in _SIMULATED_FAILED_NODES
    if is_failed:
        raise RuntimeError(f"仿真上游节点 {node['id']} 模拟超时或推理服务不可达")


async def _invoke_live_openai(
    node: Dict[str, Any],
    payload: Dict[str, Any],
    timeout_seconds: int,
) -> Dict[str, Any]:
    """live 模式下通过 httpx 异步转发标准 OpenAI 对话补全请求。"""
    endpoint = (node.get("endpoint_url") or "").rstrip("/")
    if not endpoint:
        raise RuntimeError(f"节点 {node['id']} 未配置上游推理端点地址")
    url = f"{endpoint}/v1/chat/completions"
    async with httpx.AsyncClient(timeout=float(timeout_seconds)) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"上游节点返回异常状态码 {resp.status_code}：{resp.text[:160]}")
        return resp.json()


async def _invoke_live_anthropic(
    node: Dict[str, Any],
    payload: Dict[str, Any],
    timeout_seconds: int,
) -> Dict[str, Any]:
    """live 模式下通过 httpx 异步转发 Anthropic 消息接口请求。"""
    endpoint = (node.get("endpoint_url") or "").rstrip("/")
    if not endpoint:
        raise RuntimeError(f"节点 {node['id']} 未配置上游推理端点地址")
    url = f"{endpoint}/v1/messages"
    async with httpx.AsyncClient(timeout=float(timeout_seconds)) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"上游节点返回异常状态码 {resp.status_code}：{resp.text[:160]}")
        return resp.json()


async def execute_chat_completion(
    req: ChatCompletionRequest,
    preferred_node_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """执行非流式 OpenAI 对话补全，内置智能路由、熔断器与自动切节点重试。"""
    mode = get_runtime_mode()
    cfg = get_gateway_config()
    candidates = select_routed_candidates(
        strategy=cfg.routing_strategy,
        preferred_node_id=preferred_node_id,
    )
    max_attempts = min(len(candidates), cfg.max_retries + 1)

    user_texts = [_extract_message_text(m.content) for m in req.messages if m.role == "user"]
    system_texts = [_extract_message_text(m.content) for m in req.messages if m.role == "system"]
    full_prompt = "\n".join(_extract_message_text(m.content) for m in req.messages)
    prompt_tokens = _estimate_tokens(full_prompt)

    last_error = "未知上游错误"
    last_node_id: Optional[str] = None

    for attempt_idx in range(max_attempts):
        node = candidates[attempt_idx]
        last_node_id = node["id"]
        start = _now_ts()
        try:
            if mode == "simulation":
                _check_simulated_fault(node)
                reply_text = _build_simulation_reply(
                    model=req.model,
                    node=node,
                    strategy=cfg.routing_strategy,
                    user_prompt=user_texts[-1] if user_texts else full_prompt,
                    system_prompt=system_texts[0] if system_texts else None,
                )
                latency_ms = max(8, int(_estimate_node_latency(node)))
                completion_tokens = _estimate_tokens(reply_text)
                record_node_success(node["id"], latency_ms)
                _log_gateway_request(
                    protocol="openai",
                    model=req.model,
                    node_id=node["id"],
                    routing_strategy=cfg.routing_strategy,
                    status_code=200,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    latency_ms=latency_ms,
                    mode=mode,
                )
                meta = {
                    "mode": mode,
                    "node_id": node["id"],
                    "node_name": node["name"],
                    "gpu_type": node["gpu_type"],
                    "routing_strategy": cfg.routing_strategy,
                    "latency_ms": latency_ms,
                    "retries": attempt_idx,
                }
                response_body = {
                    "id": f"chatcmpl-{uuid.uuid4().hex[:16]}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": req.model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": reply_text},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": prompt_tokens + completion_tokens,
                    },
                    "x_nexus_meta": meta,
                }
                return response_body, meta

            # live 真实转发模式
            live_payload = {
                "model": req.model,
                "messages": [{"role": m.role, "content": m.content} for m in req.messages],
                "stream": False,
                "temperature": req.temperature,
                "max_tokens": req.max_tokens,
            }
            upstream = await _invoke_live_openai(node, live_payload, cfg.timeout_seconds)
            latency_ms = max(1, int((_now_ts() - start) * 1000))
            usage = upstream.get("usage") or {}
            p_tok = int(usage.get("prompt_tokens") or prompt_tokens)
            c_tok = int(usage.get("completion_tokens") or 16)
            record_node_success(node["id"], latency_ms)
            _log_gateway_request(
                protocol="openai",
                model=req.model,
                node_id=node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=200,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                latency_ms=latency_ms,
                mode=mode,
            )
            meta = {
                "mode": mode,
                "node_id": node["id"],
                "node_name": node["name"],
                "gpu_type": node["gpu_type"],
                "routing_strategy": cfg.routing_strategy,
                "latency_ms": latency_ms,
                "retries": attempt_idx,
            }
            upstream["x_nexus_meta"] = meta
            return upstream, meta

        except Exception as exc:  # noqa: BLE001
            latency_ms = max(1, int((_now_ts() - start) * 1000))
            last_error = str(exc)
            record_node_failure(node["id"], last_error, cfg)
            _log_gateway_request(
                protocol="openai",
                model=req.model,
                node_id=node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=502,
                prompt_tokens=prompt_tokens,
                completion_tokens=0,
                latency_ms=latency_ms,
                mode=mode,
                error_message=last_error,
            )

    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"统一网关重试 {max_attempts} 个节点后均失败（最后节点 {last_node_id}）：{last_error}",
    )


async def stream_chat_completion(
    req: ChatCompletionRequest,
    preferred_node_id: Optional[str] = None,
) -> AsyncIterator[str]:
    """生成标准 OpenAI SSE 流式事件（data: {...}\\n\\n，末尾 data: [DONE]\\n\\n）。"""
    mode = get_runtime_mode()
    cfg = get_gateway_config()
    candidates = select_routed_candidates(
        strategy=cfg.routing_strategy,
        preferred_node_id=preferred_node_id,
    )
    max_attempts = min(len(candidates), cfg.max_retries + 1)

    user_texts = [_extract_message_text(m.content) for m in req.messages if m.role == "user"]
    system_texts = [_extract_message_text(m.content) for m in req.messages if m.role == "system"]
    full_prompt = "\n".join(_extract_message_text(m.content) for m in req.messages)
    prompt_tokens = _estimate_tokens(full_prompt)

    selected_node: Optional[Dict[str, Any]] = None
    retries_used = 0
    last_error = "上游节点无可用响应"

    # 在进入流输出前完成候选节点健康筛选与仿真故障切换
    for idx in range(max_attempts):
        node = candidates[idx]
        try:
            if mode == "simulation":
                _check_simulated_fault(node)
                selected_node = node
                retries_used = idx
                break
            endpoint = (node.get("endpoint_url") or "").rstrip("/")
            if not endpoint:
                raise RuntimeError(f"节点 {node['id']} 未配置上游推理端点地址")
            selected_node = node
            retries_used = idx
            break
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            record_node_failure(node["id"], last_error, cfg)
            _log_gateway_request(
                protocol="openai_stream",
                model=req.model,
                node_id=node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=502,
                prompt_tokens=prompt_tokens,
                completion_tokens=0,
                latency_ms=10,
                mode=mode,
                error_message=last_error,
            )

    if selected_node is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"流式推理调度失败：{last_error}",
        )

    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"
    created_ts = int(time.time())

    if mode == "simulation":
        reply_text = _build_simulation_reply(
            model=req.model,
            node=selected_node,
            strategy=cfg.routing_strategy,
            user_prompt=user_texts[-1] if user_texts else full_prompt,
            system_prompt=system_texts[0] if system_texts else None,
        )
        latency_ms = max(8, int(_estimate_node_latency(selected_node)))
        meta = {
            "mode": mode,
            "node_id": selected_node["id"],
            "node_name": selected_node["name"],
            "gpu_type": selected_node["gpu_type"],
            "routing_strategy": cfg.routing_strategy,
            "latency_ms": latency_ms,
            "retries": retries_used,
        }

        async def _sim_gen() -> AsyncIterator[str]:
            # 首包声明角色与星穹调度元信息
            first_chunk = {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": req.model,
                "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
                "x_nexus_meta": meta,
            }
            yield f"data: {json.dumps(first_chunk, ensure_ascii=False)}\n\n"

            # 按固定字符步长真实分块推送，保障浏览器与 SSE 客户端实时逐字渲染
            step = 18
            for pos in range(0, len(reply_text), step):
                piece = reply_text[pos : pos + step]
                delta_chunk = {
                    "id": chunk_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": req.model,
                    "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
                }
                yield f"data: {json.dumps(delta_chunk, ensure_ascii=False)}\n\n"
                await asyncio.sleep(0.01)

            end_chunk = {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": req.model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(end_chunk, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

            completion_tokens = _estimate_tokens(reply_text)
            record_node_success(selected_node["id"], latency_ms)
            _log_gateway_request(
                protocol="openai_stream",
                model=req.model,
                node_id=selected_node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=200,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=latency_ms,
                mode=mode,
            )

        return _sim_gen()

    # live 模式流式透传
    live_payload = {
        "model": req.model,
        "messages": [{"role": m.role, "content": m.content} for m in req.messages],
        "stream": True,
        "temperature": req.temperature,
        "max_tokens": req.max_tokens,
    }
    endpoint = str(selected_node["endpoint_url"]).rstrip("/")

    async def _live_gen() -> AsyncIterator[str]:
        start = _now_ts()
        total_bytes = 0
        try:
            async with httpx.AsyncClient(timeout=float(cfg.timeout_seconds)) as client:
                async with client.stream("POST", f"{endpoint}/v1/chat/completions", json=live_payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        raise RuntimeError(f"上游流式响应错误 {resp.status_code}：{body.decode('utf-8', 'ignore')[:120]}")
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        total_bytes += len(line)
                        if line.startswith("data:"):
                            yield f"{line}\n\n"
                        else:
                            yield f"data: {line}\n\n"
            latency_ms = max(1, int((_now_ts() - start) * 1000))
            record_node_success(selected_node["id"], latency_ms)
            _log_gateway_request(
                protocol="openai_stream",
                model=req.model,
                node_id=selected_node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=200,
                prompt_tokens=prompt_tokens,
                completion_tokens=max(1, total_bytes // 6),
                latency_ms=latency_ms,
                mode=mode,
            )
        except Exception as exc:  # noqa: BLE001
            latency_ms = max(1, int((_now_ts() - start) * 1000))
            record_node_failure(selected_node["id"], str(exc), cfg)
            _log_gateway_request(
                protocol="openai_stream",
                model=req.model,
                node_id=selected_node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=502,
                prompt_tokens=prompt_tokens,
                completion_tokens=0,
                latency_ms=latency_ms,
                mode=mode,
                error_message=str(exc),
            )
            err_chunk = {
                "error": {"message": f"实时云端流式转发中断：{exc}", "type": "upstream_error"}
            }
            yield f"data: {json.dumps(err_chunk, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

    return _live_gen()


async def execute_anthropic_message(
    req: AnthropicMessageRequest,
) -> Dict[str, Any]:
    """执行非流式 Anthropic /v1/messages 协议兼容响应。"""
    mode = get_runtime_mode()
    cfg = get_gateway_config()
    candidates = select_routed_candidates(strategy=cfg.routing_strategy)
    max_attempts = min(len(candidates), cfg.max_retries + 1)

    user_texts = [_extract_message_text(m.content) for m in req.messages if m.role == "user"]
    full_prompt = (req.system or "") + "\n" + "\n".join(_extract_message_text(m.content) for m in req.messages)
    input_tokens = _estimate_tokens(full_prompt)

    last_error = "未知上游错误"
    for attempt_idx in range(max_attempts):
        node = candidates[attempt_idx]
        start = _now_ts()
        try:
            if mode == "simulation":
                _check_simulated_fault(node)
                reply_text = _build_simulation_reply(
                    model=req.model,
                    node=node,
                    strategy=cfg.routing_strategy,
                    user_prompt=user_texts[-1] if user_texts else full_prompt,
                    system_prompt=req.system,
                )
                latency_ms = max(8, int(_estimate_node_latency(node)))
                output_tokens = _estimate_tokens(reply_text)
                record_node_success(node["id"], latency_ms)
                _log_gateway_request(
                    protocol="anthropic",
                    model=req.model,
                    node_id=node["id"],
                    routing_strategy=cfg.routing_strategy,
                    status_code=200,
                    prompt_tokens=input_tokens,
                    completion_tokens=output_tokens,
                    latency_ms=latency_ms,
                    mode=mode,
                )
                return {
                    "id": f"msg_{uuid.uuid4().hex[:18]}",
                    "type": "message",
                    "role": "assistant",
                    "model": req.model,
                    "content": [{"type": "text", "text": reply_text}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                    },
                    "x_nexus_meta": {
                        "mode": mode,
                        "node_id": node["id"],
                        "node_name": node["name"],
                        "gpu_type": node["gpu_type"],
                        "routing_strategy": cfg.routing_strategy,
                        "latency_ms": latency_ms,
                        "retries": attempt_idx,
                    },
                }

            live_payload: Dict[str, Any] = {
                "model": req.model,
                "messages": [{"role": m.role, "content": m.content} for m in req.messages],
                "max_tokens": req.max_tokens,
                "temperature": req.temperature,
                "stream": False,
            }
            if req.system:
                live_payload["system"] = req.system
            upstream = await _invoke_live_anthropic(node, live_payload, cfg.timeout_seconds)
            latency_ms = max(1, int((_now_ts() - start) * 1000))
            usage = upstream.get("usage") or {}
            record_node_success(node["id"], latency_ms)
            _log_gateway_request(
                protocol="anthropic",
                model=req.model,
                node_id=node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=200,
                prompt_tokens=int(usage.get("input_tokens") or input_tokens),
                completion_tokens=int(usage.get("output_tokens") or 16),
                latency_ms=latency_ms,
                mode=mode,
            )
            return upstream

        except Exception as exc:  # noqa: BLE001
            latency_ms = max(1, int((_now_ts() - start) * 1000))
            last_error = str(exc)
            record_node_failure(node["id"], last_error, cfg)
            _log_gateway_request(
                protocol="anthropic",
                model=req.model,
                node_id=node["id"],
                routing_strategy=cfg.routing_strategy,
                status_code=502,
                prompt_tokens=input_tokens,
                completion_tokens=0,
                latency_ms=latency_ms,
                mode=mode,
                error_message=last_error,
            )

    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Anthropic 协议转发重试 {max_attempts} 次均失败：{last_error}",
    )


async def stream_anthropic_message(req: AnthropicMessageRequest) -> AsyncIterator[str]:
    """生成标准 Anthropic SSE 事件流（message_start -> content_block_delta -> message_stop）。"""
    result = await execute_anthropic_message(req)
    msg_id = result["id"]
    text = result["content"][0]["text"] if result.get("content") else ""
    usage = result.get("usage") or {"input_tokens": 1, "output_tokens": 1}

    async def _gen() -> AsyncIterator[str]:
        start_evt = {
            "type": "message_start",
            "message": {
                "id": msg_id,
                "type": "message",
                "role": "assistant",
                "model": req.model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": usage.get("input_tokens", 1), "output_tokens": 0},
            },
        }
        yield f"event: message_start\ndata: {json.dumps(start_evt, ensure_ascii=False)}\n\n"

        block_start = {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        }
        yield f"event: content_block_start\ndata: {json.dumps(block_start, ensure_ascii=False)}\n\n"

        step = 20
        for pos in range(0, len(text), step):
            piece = text[pos : pos + step]
            delta_evt = {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": piece},
            }
            yield f"event: content_block_delta\ndata: {json.dumps(delta_evt, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.01)

        yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': 0})}\n\n"
        msg_delta = {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": usage.get("output_tokens", 1)},
        }
        yield f"event: message_delta\ndata: {json.dumps(msg_delta, ensure_ascii=False)}\n\n"
        yield f"event: message_stop\ndata: {json.dumps({'type': 'message_stop'})}\n\n"

    return _gen()
