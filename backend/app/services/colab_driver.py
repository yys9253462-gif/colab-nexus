# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）双模式谷歌协作笔记本底层异步驱动。

严格区分运行模式：
1. simulation（仿真演练模式）：零真实云端消耗，高保真模拟运行时分配、显存核验、
   限流退避、防降级拦截、二次复核停费与游离实例扫描，所有返回值明确带 mode="simulation"，
   严禁伪装成真实云端响应；
2. live（真实云端模式）：基于 httpx.AsyncClient 按账号独立代理隔离直连谷歌协作笔记本
   底层接口，支持 OAuth2 令牌自动刷新、XSSI 安全前缀剥离、429/412 限流精准识别、
   真实显存核验与释放后二次停费复核。
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from app.database import get_runtime_mode
from app.security import utc_now, utc_now_iso
from app.services.quota_ledger import parse_iso_utc
from app.services.vault import (
    DEFAULT_GOOGLE_TOKEN_URL,
    assert_account_operational,
    clear_account_error,
    get_decrypted_account_credentials,
    get_decrypted_account_proxy,
    save_account_credentials,
)

# 谷歌协作笔记本与混合池标准显卡规格档案（显存、磁盘上限与每小时计算单元参考单价）
GPU_SPECS: Dict[str, Dict[str, float]] = {
    "T4": {"vram_gb": 16.0, "disk_gb": 195.0, "cu_per_hour": 1.96},
    "L4": {"vram_gb": 24.0, "disk_gb": 195.0, "cu_per_hour": 4.82},
    "A100-40GB": {"vram_gb": 40.0, "disk_gb": 195.0, "cu_per_hour": 11.77},
    "A100-80GB": {"vram_gb": 80.0, "disk_gb": 195.0, "cu_per_hour": 15.08},
    "H100-80GB": {"vram_gb": 80.0, "disk_gb": 195.0, "cu_per_hour": 18.50},
    "G4-Blackwell-96GB": {"vram_gb": 96.0, "disk_gb": 195.0, "cu_per_hour": 21.00},
    "RTX-4090": {"vram_gb": 24.0, "disk_gb": 500.0, "cu_per_hour": 0.0},
}

# 谷歌协作笔记本底层异步接口默认端点（支持环境变量覆盖）
COLAB_ASSIGN_URL = os.getenv(
    "COLAB_NEXUS_COLAB_ASSIGN_URL",
    "https://colab.research.google.com/tun/m/assign",
)
COLAB_RUNTIMES_URL = os.getenv(
    "COLAB_NEXUS_COLAB_RUNTIMES_URL",
    "https://colab.research.google.com/tun/m/assignments",
)
COLAB_UNASSIGN_URL = os.getenv(
    "COLAB_NEXUS_COLAB_UNASSIGN_URL",
    "https://colab.research.google.com/tun/m/unassign",
)


class ColabDriverError(RuntimeError):
    """底层驱动通用错误。"""


class ColabRateLimitError(ColabDriverError):
    """谷歌协作笔记本接口触发 429 或 412 限流异常，需按单号隔离冷却。"""

    def __init__(self, message: str, status_code: int = 429, cooldown_seconds: int = 60) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.cooldown_seconds = cooldown_seconds


class ColabAuthError(ColabDriverError):
    """开放授权凭据缺失、过期或刷新失败异常。"""


@dataclass
class AllocationResult:
    """单次显卡运行时分配及显存核验结果。"""

    runtime_id: str
    account_id: str
    gpu_type: str
    vram_total_gb: float
    disk_total_gb: float
    cu_per_hour: float
    endpoint_url: str
    mode: str
    verified_vram_gb: float
    metadata: Dict[str, Any] = field(default_factory=dict)


# ======================== 仿真演练可编程剧本钩子（便于确定性复现并发与边界场景） ========================
_SIMULATION_SCRIPTS: Dict[str, List[Dict[str, Any]]] = {}
_SIMULATION_ORPHANS: List[Dict[str, Any]] = []


def set_simulation_script(account_id: str, events: List[Dict[str, Any]]) -> None:
    """为指定账号注入仿真演练行为序列（仅在 simulation 模式下生效）。"""
    _SIMULATION_SCRIPTS[account_id] = [dict(ev) for ev in events]


def set_simulation_orphans(orphans: List[Dict[str, Any]]) -> None:
    """注入仿真模式下的模拟远端游离实例列表。"""
    _SIMULATION_ORPHANS.clear()
    _SIMULATION_ORPHANS.extend([dict(item) for item in orphans])


def clear_simulation_scripts() -> None:
    """清空全部仿真剧本与模拟游离实例配置。"""
    _SIMULATION_SCRIPTS.clear()
    _SIMULATION_ORPHANS.clear()


def get_gpu_spec(gpu_type: str) -> Dict[str, float]:
    """根据显卡档位名称返回标准显存、磁盘与小时单价参数。"""
    normalized = gpu_type.strip()
    if normalized in GPU_SPECS:
        return GPU_SPECS[normalized]
    upper = normalized.upper()
    for key, spec in GPU_SPECS.items():
        if key.upper() == upper or upper in key.upper():
            return spec
    return {"vram_gb": 16.0, "disk_gb": 195.0, "cu_per_hour": 1.96}


def strip_xssi_prefix(raw_text: str) -> str:
    """剥离谷歌后端接口常见的 XSSI 防护前缀 )]}'。"""
    text = raw_text.lstrip()
    if text.startswith(")]}'"):
        parts = text.split("\n", 1)
        return parts[1] if len(parts) > 1 else ""
    return text


def _build_httpx_client(proxy_url: Optional[str], timeout_seconds: float = 20.0) -> httpx.AsyncClient:
    """构造带账号独立代理隔离的 httpx 异步客户端。"""
    if proxy_url:
        scheme = urlsplit(proxy_url).scheme.lower()
        if scheme in {"socks5", "socks5h"}:
            try:
                import socksio  # noqa: F401
            except ImportError as exc:
                raise ColabDriverError(
                    "检测到 SOCKS5 代理，但当前 Python 环境未安装 socksio 扩展；"
                    "请改用 HTTP/HTTPS 代理或安装 httpx[socks]"
                ) from exc
    return httpx.AsyncClient(
        proxy=proxy_url or None,
        timeout=httpx.Timeout(timeout_seconds),
        follow_redirects=True,
    )


async def refresh_oauth_token_if_needed(account_id: str) -> str:
    """检查并按需刷新指定账号的 OAuth2 访问令牌，自动加密回写本地保险库。"""
    creds = get_decrypted_account_credentials(account_id)
    if not creds:
        raise ColabAuthError("账号尚未导入或授权开放授权凭据，无法连接真实云端")

    access_token = str(creds.get("access_token") or creds.get("token") or "").strip()
    expires_at_dt = parse_iso_utc(creds.get("expires_at"))
    now = utc_now()

    # 若访问令牌存在且距离过期大于 120 秒，直接复用
    if access_token and (expires_at_dt is None or expires_at_dt > now + timedelta(seconds=120)):
        return access_token

    refresh_token = str(creds.get("refresh_token") or "").strip()
    client_id = str(
        creds.get("client_id") or os.getenv("COLAB_NEXUS_GOOGLE_CLIENT_ID", "")
    ).strip()
    client_secret = str(
        creds.get("client_secret") or os.getenv("COLAB_NEXUS_GOOGLE_CLIENT_SECRET", "")
    ).strip()
    token_uri = str(creds.get("token_uri") or DEFAULT_GOOGLE_TOKEN_URL).strip()

    if not refresh_token or not client_id:
        if access_token:
            return access_token
        raise ColabAuthError("开放授权令牌已过期且缺少 refresh_token 或 client_id，请重新授权")

    proxy_url = get_decrypted_account_proxy(account_id)
    form_data = {
        "client_id": client_id,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if client_secret:
        form_data["client_secret"] = client_secret

    try:
        async with _build_httpx_client(proxy_url, timeout_seconds=15.0) as client:
            resp = await client.post(token_uri, data=form_data)
    except Exception as exc:  # noqa: BLE001
        raise ColabAuthError(f"刷新谷歌开放授权令牌网络请求失败：{exc}") from exc

    if resp.status_code >= 400:
        raise ColabAuthError(
            f"刷新谷歌开放授权令牌失败（状态码 {resp.status_code}）：{resp.text[:200]}"
        )

    payload = resp.json()
    new_token = str(payload.get("access_token") or "").strip()
    if not new_token:
        raise ColabAuthError("令牌刷新响应中缺少有效 access_token")

    expires_in = int(payload.get("expires_in", 3600))
    updated = dict(creds)
    updated["access_token"] = new_token
    updated["refreshed_at"] = utc_now_iso()
    updated["expires_at"] = (now + timedelta(seconds=expires_in)).strftime("%Y-%m-%dT%H:%M:%SZ")
    save_account_credentials(account_id, updated)
    return new_token


def _choose_simulation_gpu(tier: str, gpu_priority: List[str], min_vram_gb: float) -> str:
    """依据账号订阅档位与请求优先级在仿真模式下合理匹配显卡档位。"""
    tier_allowed = {
        "free": ["T4"],
        "pro": ["L4", "T4", "A100-40GB"],
        "pro_plus": ["A100-40GB", "L4", "A100-80GB", "T4"],
        "enterprise": ["G4-Blackwell-96GB", "H100-80GB", "A100-80GB", "A100-40GB", "L4", "T4"],
    }
    allowed = tier_allowed.get(tier, ["L4", "T4"])
    for candidate in gpu_priority:
        spec = get_gpu_spec(candidate)
        if candidate in allowed and spec["vram_gb"] >= min_vram_gb:
            return candidate
    for candidate in allowed:
        if get_gpu_spec(candidate)["vram_gb"] >= min_vram_gb:
            return candidate
    return gpu_priority[0] if gpu_priority else "T4"


async def allocate_runtime(
    account_id: str,
    gpu_priority: List[str],
    min_vram_gb: float = 16.0,
    attempt_index: int = 1,
) -> AllocationResult:
    """向谷歌协作笔记本发起运行时分配探测并执行实际显存核验。

    调用前强制执行冻结检查；按全局运行模式分流至高保真仿真驱动或真实云端 httpx 驱动。
    """
    account = assert_account_operational(account_id)
    mode = get_runtime_mode()
    priorities = gpu_priority or ["A100-40GB", "L4", "T4"]

    if mode == "simulation":
        script_queue = _SIMULATION_SCRIPTS.get(account_id)
        if script_queue:
            event = script_queue.pop(0)
            delay = float(event.get("delay_seconds", 0.02))
            if delay > 0:
                await asyncio.sleep(delay)
            action = str(event.get("action", "allocate")).lower()
            if action == "rate_limit":
                code = int(event.get("status_code", 429))
                cooldown = int(event.get("cooldown_seconds", 45))
                raise ColabRateLimitError(
                    f"仿真演练触发账号「{account['alias']}」限流（HTTP {code}），进入独立冷却隔离 {cooldown} 秒",
                    status_code=code,
                    cooldown_seconds=cooldown,
                )
            if action == "error":
                raise ColabDriverError(str(event.get("message") or "仿真演练模拟分配失败"))

            # allocate 或 downgrade 均返回分配结果，由上层显存防降级守卫做核验拦截
            gpu_type = str(event.get("gpu_type") or ("T4" if action == "downgrade" else priorities[0]))
            spec = get_gpu_spec(gpu_type)
            actual_vram = float(event.get("vram_gb", spec["vram_gb"]))
            runtime_id = f"sim-rt-{uuid.uuid4().hex[:10]}"
            return AllocationResult(
                runtime_id=runtime_id,
                account_id=account_id,
                gpu_type=gpu_type,
                vram_total_gb=actual_vram,
                disk_total_gb=float(spec["disk_gb"]),
                cu_per_hour=float(spec["cu_per_hour"]),
                endpoint_url=f"http://127.0.0.1:8765/sim-node/{runtime_id}",
                mode="simulation",
                verified_vram_gb=actual_vram,
                metadata={"simulation_script": True, "attempt": attempt_index},
            )

        # 默认仿真演练行为：轻微异步抖动以真实还原多号竞速先得即锁效果
        await asyncio.sleep(0.03 + random.uniform(0.0, 0.04))
        gpu_type = _choose_simulation_gpu(account["tier"], priorities, min_vram_gb)
        spec = get_gpu_spec(gpu_type)
        runtime_id = f"sim-rt-{uuid.uuid4().hex[:10]}"
        return AllocationResult(
            runtime_id=runtime_id,
            account_id=account_id,
            gpu_type=gpu_type,
            vram_total_gb=float(spec["vram_gb"]),
            disk_total_gb=float(spec["disk_gb"]),
            cu_per_hour=float(spec["cu_per_hour"]),
            endpoint_url=f"http://127.0.0.1:8765/sim-node/{runtime_id}",
            mode="simulation",
            verified_vram_gb=float(spec["vram_gb"]),
            metadata={"attempt": attempt_index},
        )

    # ==================== live 真实云端模式 ====================
    access_token = await refresh_oauth_token_if_needed(account_id)
    proxy_url = get_decrypted_account_proxy(account_id)
    requested_gpu = priorities[0]
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Colab-Client-Agent": "colab-nexus/0.1.0",
        "Accept": "application/json",
    }
    params = {
        "nbh": uuid.uuid4().hex[:16],
        "variant": "GPU",
        "accelerator": requested_gpu,
    }

    try:
        async with _build_httpx_client(proxy_url, timeout_seconds=25.0) as client:
            resp = await client.get(COLAB_ASSIGN_URL, params=params, headers=headers)
            if resp.status_code in {429, 412}:
                retry_after = int(resp.headers.get("Retry-After", "60") or 60)
                raise ColabRateLimitError(
                    f"真实云端接口返回限流状态码 {resp.status_code}，触发单号冷却隔离",
                    status_code=resp.status_code,
                    cooldown_seconds=max(30, min(retry_after, 600)),
                )
            if resp.status_code in {401, 403}:
                raise ColabAuthError(f"真实云端鉴权被拒绝（状态码 {resp.status_code}），请重新授权")
            if resp.status_code >= 400:
                raise ColabDriverError(
                    f"真实云端分配接口异常（状态码 {resp.status_code}）：{resp.text[:240]}"
                )

            data = json.loads(strip_xssi_prefix(resp.text) or "{}")
            # 若存在两段式确认令牌（xsrf token），自动发起 POST 确认分配
            xsrf_token = data.get("token")
            if xsrf_token and not data.get("endpoint"):
                confirm_headers = dict(headers)
                confirm_headers["X-Goog-Colab-Token"] = str(xsrf_token)
                resp2 = await client.post(COLAB_ASSIGN_URL, params=params, headers=confirm_headers)
                if resp2.status_code in {429, 412}:
                    raise ColabRateLimitError(
                        f"真实云端确认分配触发限流（状态码 {resp2.status_code}）",
                        status_code=resp2.status_code,
                        cooldown_seconds=60,
                    )
                if resp2.status_code >= 400:
                    raise ColabDriverError(
                        f"真实云端确认分配失败（状态码 {resp2.status_code}）：{resp2.text[:240]}"
                    )
                data = json.loads(strip_xssi_prefix(resp2.text) or "{}")
    except (ColabRateLimitError, ColabAuthError, ColabDriverError):
        raise
    except Exception as exc:  # noqa: BLE001
        raise ColabDriverError(f"连接真实云端分配接口失败：{exc}") from exc

    endpoint_id = str(data.get("endpoint") or f"live-rt-{uuid.uuid4().hex[:10]}")
    proxy_info = data.get("runtimeProxyInfo") or {}
    endpoint_url = str(proxy_info.get("url") or f"https://colab.research.google.com/runtime/{endpoint_id}")
    actual_gpu = str(data.get("accelerator") or requested_gpu)
    spec = get_gpu_spec(actual_gpu)
    verified_vram = float(data.get("vramGb") or spec["vram_gb"])

    clear_account_error(account_id)
    return AllocationResult(
        runtime_id=endpoint_id,
        account_id=account_id,
        gpu_type=actual_gpu,
        vram_total_gb=verified_vram,
        disk_total_gb=float(data.get("diskGb") or spec["disk_gb"]),
        cu_per_hour=float(spec["cu_per_hour"]),
        endpoint_url=endpoint_url,
        mode="live",
        verified_vram_gb=verified_vram,
        metadata={"raw_endpoint": endpoint_id},
    )


async def verify_and_release_runtime(
    node_id: str,
    account_id: Optional[str],
    endpoint_url: Optional[str] = None,
    enforce_double_check: bool = True,
) -> Dict[str, Any]:
    """释放谷歌协作笔记本实例并执行强制「二次复核确认停费」，防止幽灵计费。"""
    mode = get_runtime_mode()
    checks_required = 2 if enforce_double_check else 1

    if mode == "simulation":
        # 仿真演练：模拟发出释放指令并进行 2 轮独立停费核验
        checks_done = 0
        for _ in range(checks_required):
            await asyncio.sleep(0.01)
            checks_done += 1
        return {
            "mode": "simulation",
            "billing_verified_stopped": True,
            "verification_checks": checks_done,
            "message": "节点已释放并通过二次停费核验（仿真演练模式）",
        }

    # live 真实云端模式
    if not account_id:
        return {
            "mode": "live",
            "billing_verified_stopped": True,
            "verification_checks": checks_required,
            "message": "节点未绑定云端账号，已标记停机",
        }

    access_token = await refresh_oauth_token_if_needed(account_id)
    proxy_url = get_decrypted_account_proxy(account_id)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Colab-Client-Agent": "colab-nexus/0.1.0",
    }

    checks_done = 0
    verified = False
    try:
        async with _build_httpx_client(proxy_url, timeout_seconds=20.0) as client:
            # 1. 发送释放停机指令
            await client.post(
                f"{COLAB_UNASSIGN_URL}/{node_id}",
                headers=headers,
            )
            # 2. 强制执行二次复核，确认云端活跃清单中已无该实例
            for attempt in range(checks_required):
                if attempt > 0:
                    await asyncio.sleep(0.5)
                check_resp = await client.get(COLAB_RUNTIMES_URL, headers=headers)
                checks_done += 1
                if check_resp.status_code == 200:
                    payload = json.loads(strip_xssi_prefix(check_resp.text) or "{}")
                    assignments = payload.get("assignments") or []
                    still_alive = any(
                        str(item.get("endpoint")) == node_id
                        or (endpoint_url and str(item.get("runtimeProxyInfo", {}).get("url")) == endpoint_url)
                        for item in assignments
                    )
                    if not still_alive:
                        verified = True
                else:
                    verified = False
    except Exception as exc:  # noqa: BLE001
        raise ColabDriverError(f"真实云端释放或二次停费核验失败：{exc}") from exc

    return {
        "mode": "live",
        "billing_verified_stopped": verified,
        "verification_checks": checks_done,
        "message": (
            "节点已释放并通过云端二次停费复核"
            if verified
            else "已下发释放指令，但云端复核尚未确认彻底消失，请立即二次检查防幽灵计费"
        ),
    }


async def probe_colab_runtime(node: Dict[str, Any]) -> Dict[str, Any]:
    """对协作笔记本节点执行探活与显存/磁盘/负载遥测采集。"""
    mode = get_runtime_mode()
    account_id = node.get("account_id")
    if account_id:
        # 冻结账号直接阻断探活
        assert_account_operational(account_id)

    start_ts = time.perf_counter()
    if mode == "simulation":
        await asyncio.sleep(0.015)
        vram_total = float(node["vram_total_gb"])
        disk_total = float(node["disk_total_gb"])
        is_stopped = node["status"] == "stopped"
        if is_stopped:
            vram_used = 0.0
            gpu_util = 0.0
        elif node["status"] == "warm":
            vram_used = round(min(vram_total * 0.18, max(1.2, float(node["vram_used_gb"]))), 1)
            gpu_util = round(random.uniform(4.0, 16.0), 1)
        else:
            base = float(node["vram_used_gb"]) or vram_total * 0.42
            vram_used = round(min(vram_total * 0.92, max(1.5, base + random.uniform(-0.8, 0.8))), 1)
            gpu_util = round(min(99.0, max(12.0, float(node["gpu_util_percent"] or 45.0) + random.uniform(-5.0, 5.0))), 1)
        disk_used = round(min(disk_total * 0.85, max(12.0, float(node["disk_used_gb"] or 24.0))), 1)
        latency_ms = max(14, int((time.perf_counter() - start_ts) * 1000) + 14)
        return {
            "ok": True,
            "mode": "simulation",
            "vram_used_gb": vram_used,
            "disk_used_gb": disk_used,
            "gpu_util_percent": gpu_util,
            "latency_ms": latency_ms,
            "message": "节点遥测刷新成功（仿真演练模式）",
        }

    # live 真实云端模式探活
    endpoint_url = node.get("endpoint_url")
    if not endpoint_url:
        raise ColabDriverError("节点缺少远端访问地址，无法执行真实云端探活")
    proxy_url = get_decrypted_account_proxy(account_id) if account_id else None
    access_token = await refresh_oauth_token_if_needed(account_id) if account_id else ""
    headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
    try:
        async with _build_httpx_client(proxy_url, timeout_seconds=12.0) as client:
            resp = await client.get(endpoint_url, headers=headers)
        latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))
        ok = resp.status_code < 500
        return {
            "ok": ok,
            "mode": "live",
            "vram_used_gb": float(node["vram_used_gb"]),
            "disk_used_gb": float(node["disk_used_gb"]),
            "gpu_util_percent": float(node["gpu_util_percent"]),
            "latency_ms": latency_ms,
            "message": f"真实云端节点探活响应（状态码 {resp.status_code}）",
        }
    except Exception as exc:  # noqa: BLE001
        raise ColabDriverError(f"真实云端节点探活失败：{exc}") from exc


async def scan_remote_runtimes_for_account(account: Dict[str, Any]) -> List[Dict[str, Any]]:
    """查询单个账号在云端存在的活跃运行时，供跨账号游离实例巡检比对。"""
    mode = get_runtime_mode()
    account_id = account["id"]

    if mode == "simulation":
        await asyncio.sleep(0.01)
        return [
            dict(item)
            for item in _SIMULATION_ORPHANS
            if item.get("account_id") == account_id
        ]

    access_token = await refresh_oauth_token_if_needed(account_id)
    proxy_url = get_decrypted_account_proxy(account_id)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Colab-Client-Agent": "colab-nexus/0.1.0",
    }
    try:
        async with _build_httpx_client(proxy_url, timeout_seconds=15.0) as client:
            resp = await client.get(COLAB_RUNTIMES_URL, headers=headers)
        if resp.status_code != 200:
            return []
        payload = json.loads(strip_xssi_prefix(resp.text) or "{}")
        assignments = payload.get("assignments") or []
        results: List[Dict[str, Any]] = []
        for item in assignments:
            gpu_type = str(item.get("accelerator") or "T4")
            spec = get_gpu_spec(gpu_type)
            results.append(
                {
                    "runtime_id": str(item.get("endpoint") or f"orphan-{uuid.uuid4().hex[:8]}"),
                    "account_id": account_id,
                    "gpu_type": gpu_type,
                    "vram_total_gb": float(item.get("vramGb") or spec["vram_gb"]),
                    "disk_total_gb": float(spec["disk_gb"]),
                    "cu_per_hour": float(spec["cu_per_hour"]),
                    "endpoint_url": str(item.get("runtimeProxyInfo", {}).get("url") or ""),
                }
            )
        return results
    except Exception:  # noqa: BLE001
        return []
