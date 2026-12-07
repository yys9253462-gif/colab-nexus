# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）原生模型上下文协议（MCP）核心服务。

实现标准 Streamable HTTP JSON-RPC 2.0 协议，内置 8 个实用工具，
可供各类编程智能体与大模型客户端以一行配置安全调度星穹算力池、远程工作台与配方中心。
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import RecipeDeployRequest, WorkbenchExecRequest
from app.security import utc_now_iso
from app.services import quota_ledger
from app.services import recipes as recipes_service
from app.services import ssh_node as pool_service
from app.services import workbench as workbench_service


MCP_PROTOCOL_VERSION = "2025-03-26"

# 8 个内置 MCP 工具的标准描述与参数 Schema
MCP_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "name": "pool_overview",
        "description": "查询星穹算力池全局总览，包括多账号计算单元余额、活跃节点数、显存占用与当前运行模式。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_nodes",
        "description": "列出混合算力池中的全部节点及其显卡型号、显存余量、运行状态与独占锁信息。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "可选状态过滤：running/warm/stopped/orphan"},
                "source_type": {"type": "string", "description": "可选来源过滤：colab/ssh"},
                "gpu_type": {"type": "string", "description": "可选显卡型号过滤，如 A100-40GB、L4、T4"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "claim_or_race_gpu",
        "description": "按最低显存下限与显卡优先级认领空闲节点或自动发起抢卡，成功后自动加独占锁防撞卡。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "min_vram_gb": {"type": "number", "default": 16.0, "description": "最低显存防降级下限（GB）"},
                "gpu_priority": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["A100-40GB", "L4", "T4"],
                    "description": "显卡型号优先顺序列表",
                },
                "holder": {"type": "string", "default": "mcp-agent", "description": "独占锁持有者标识"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "release_node",
        "description": "安全释放指定算力节点并执行强制二次停费复核，同步结算账单流水。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "待释放节点编号"},
                "force": {"type": "boolean", "default": False, "description": "是否强制无视他人独占锁释放"},
                "reason": {"type": "string", "default": "智能体任务结束释放", "description": "释放原因"},
            },
            "required": ["node_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "exec_code",
        "description": "在指定算力节点执行 Python 或 Bash 代码片段并返回标准输出、标准错误与耗时。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "目标节点编号"},
                "language": {"type": "string", "enum": ["python", "bash"], "default": "python"},
                "code": {"type": "string", "description": "待执行代码或运维命令"},
                "timeout_seconds": {"type": "integer", "default": 30, "minimum": 1, "maximum": 300},
            },
            "required": ["node_id", "code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_remote_files",
        "description": "列出指定节点隔离工作区内的目录与文件列表（内置严格路径穿越防护）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "目标节点编号"},
                "path": {"type": "string", "default": "", "description": "工作区相对路径，留空代表根目录"},
            },
            "required": ["node_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_recipes",
        "description": "查询配方广场中所有可用应用配方（大模型/绘图/视频/语音/笔记本）及五档显卡显存矩阵参考。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "可选分类：llm/image/video/audio/notebook/custom"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "deploy_recipe",
        "description": "在指定或自动匹配的算力节点上一键拉起配方服务（内置显存与 195GB 磁盘防爆硬拦截）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipe_id": {"type": "string", "description": "配方编号，如 recipe-llm-gateway"},
                "node_id": {"type": "string", "description": "可选指定节点编号"},
                "params": {"type": "object", "default": {}, "description": "配方覆盖参数"},
                "force_override": {"type": "boolean", "default": False, "description": "是否强制覆盖防爆校验"},
            },
            "required": ["recipe_id"],
            "additionalProperties": False,
        },
    },
]

# 显卡型号标准显存与小时消耗对照（供 MCP 仿真抢卡使用）
_GPU_SPECS: Dict[str, Dict[str, float]] = {
    "T4": {"vram": 16.0, "cu": 1.96},
    "L4": {"vram": 24.0, "cu": 4.82},
    "A100-40GB": {"vram": 40.0, "cu": 11.77},
    "A100/H100-80GB": {"vram": 80.0, "cu": 19.60},
    "G4-Blackwell-96GB": {"vram": 96.0, "cu": 24.50},
}


def _tool_pool_overview() -> Dict[str, Any]:
    """工具 1：汇总算力池多账号余额与节点显存总览。"""
    mode = get_runtime_mode()
    with db_session() as conn:
        acc_rows = conn.execute(
            "SELECT status, cu_balance, burn_rate_per_hour FROM accounts"
        ).fetchall()
        node_rows = conn.execute(
            "SELECT status, vram_total_gb, vram_used_gb, lock_holder FROM pool_nodes"
        ).fetchall()

    total_cu = round(sum(float(a["cu_balance"]) for a in acc_rows), 2)
    active_accounts = sum(1 for a in acc_rows if a["status"] == "active")
    frozen_accounts = sum(1 for a in acc_rows if a["status"] == "frozen")
    burn_rate = round(sum(float(a["burn_rate_per_hour"]) for a in acc_rows if a["status"] == "active"), 2)

    running = sum(1 for n in node_rows if n["status"] == "running")
    warm = sum(1 for n in node_rows if n["status"] == "warm")
    stopped = sum(1 for n in node_rows if n["status"] == "stopped")
    locked = sum(1 for n in node_rows if n["lock_holder"])
    total_vram = round(sum(float(n["vram_total_gb"]) for n in node_rows if n["status"] in ("running", "warm")), 1)
    used_vram = round(sum(float(n["vram_used_gb"]) for n in node_rows if n["status"] in ("running", "warm")), 1)

    return {
        "mode": mode,
        "accounts": {
            "total": len(acc_rows),
            "active": active_accounts,
            "frozen": frozen_accounts,
            "total_cu_balance": total_cu,
            "burn_rate_per_hour": burn_rate,
            "estimated_hours_remaining": round(total_cu / burn_rate, 1) if burn_rate > 0 else None,
        },
        "nodes": {
            "total": len(node_rows),
            "running": running,
            "warm": warm,
            "stopped": stopped,
            "locked": locked,
            "active_vram_total_gb": total_vram,
            "active_vram_used_gb": used_vram,
        },
    }


def _tool_list_nodes(args: Dict[str, Any]) -> Dict[str, Any]:
    """工具 2：列出混合节点与显存/锁状态（脱敏输出）。"""
    status_filter = str(args.get("status") or "").strip()
    source_filter = str(args.get("source_type") or "").strip()
    gpu_filter = str(args.get("gpu_type") or "").strip()

    clauses: List[str] = []
    params: List[Any] = []
    if status_filter:
        clauses.append("status = ?")
        params.append(status_filter)
    if source_filter:
        clauses.append("source_type = ?")
        params.append(source_filter)
    if gpu_filter:
        clauses.append("gpu_type = ?")
        params.append(gpu_filter)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT id, name, source_type, account_id, gpu_type, vram_total_gb, vram_used_gb,
                   disk_total_gb, disk_used_gb, gpu_util_percent, cu_per_hour, status,
                   lock_holder, locked_at, mode, verified_stopped, last_heartbeat_at
            FROM pool_nodes
            {where_sql}
            ORDER BY created_at ASC
            """,
            params,
        ).fetchall()
    items = [dict(r) for r in rows]
    return {"mode": get_runtime_mode(), "total": len(items), "items": items}


def _tool_claim_or_race_gpu(args: Dict[str, Any], actor: str) -> Dict[str, Any]:
    """工具 3：按显存防降级规格认领现有空闲节点或自动排队抢占新卡并加独占锁。"""
    mode = get_runtime_mode()
    min_vram = float(args.get("min_vram_gb", 16.0))
    gpu_priority = args.get("gpu_priority") or ["A100-40GB", "L4", "T4"]
    holder = str(args.get("holder") or "mcp-agent").strip() or "mcp-agent"
    now_iso = utc_now_iso()

    with db_session() as conn:
        # 1. 优先尝试认领池中满足最低显存且未被锁定的运行中/热池节点
        candidates = conn.execute(
            """
            SELECT id, name, gpu_type, vram_total_gb, status, lock_holder, account_id
            FROM pool_nodes
            WHERE status IN ('running', 'warm')
              AND (lock_holder IS NULL OR lock_holder = '')
              AND vram_total_gb >= ?
            ORDER BY vram_total_gb DESC, created_at ASC
            """,
            (min_vram,),
        ).fetchall()

        chosen = None
        if candidates:
            # 按显卡优先级顺序筛选匹配项
            for desired_gpu in gpu_priority:
                for cand in candidates:
                    if cand["gpu_type"] == desired_gpu:
                        chosen = cand
                        break
                if chosen:
                    break
            if chosen is None:
                chosen = candidates[0]

            cursor = conn.execute(
                """
                UPDATE pool_nodes
                SET status = 'running', lock_holder = ?, locked_at = ?, updated_at = ?
                WHERE id = ? AND (lock_holder IS NULL OR lock_holder = '')
                """,
                (holder, now_iso, now_iso, chosen["id"]),
            )
            if cursor.rowcount > 0:
                if chosen["account_id"]:
                    quota_ledger.recalculate_account_burn_rate(conn, chosen["account_id"])
                write_audit_log(
                    action="mcp.claim_gpu",
                    resource=f"node:{chosen['id']}",
                    detail=f"智能体通过 MCP 认领空闲节点「{chosen['name']}」（{chosen['gpu_type']}）并加锁 {holder}",
                    actor=actor,
                )
                return {
                    "ok": True,
                    "mode": mode,
                    "action": "claimed_existing_node",
                    "node_id": chosen["id"],
                    "node_name": chosen["name"],
                    "gpu_type": chosen["gpu_type"],
                    "vram_total_gb": float(chosen["vram_total_gb"]),
                    "lock_holder": holder,
                    "message": f"已认领现有可用节点「{chosen['name']}」并完成独占加锁",
                }

        # 2. 池中无符合规格空闲节点：在仿真模式拉起匹配显卡规格的新节点并落库抢卡记录
        if mode != "simulation":
            raise HTTPException(
                status_code=409,
                detail="真实云端模式下当前池中无满足显存规格的空闲节点，请通过并发抢卡台发起云端竞速任务",
            )

        selected_gpu = None
        for g in gpu_priority:
            spec = _GPU_SPECS.get(g)
            if spec and spec["vram"] >= min_vram:
                selected_gpu = g
                break
        if selected_gpu is None:
            for g, spec in _GPU_SPECS.items():
                if spec["vram"] >= min_vram:
                    selected_gpu = g
                    break
        if selected_gpu is None:
            raise HTTPException(
                status_code=400,
                detail=f"最低显存需求 {min_vram} GB 超出五档显卡最高规格（96 GB），无法抢卡",
            )

        acc_row = conn.execute(
            """
            SELECT id, alias FROM accounts
            WHERE status = 'active' AND role IN ('compute', 'hybrid')
            ORDER BY cu_balance DESC
            LIMIT 1
            """
        ).fetchone()
        winner_acc_id = acc_row["id"] if acc_row else None
        spec = _GPU_SPECS[selected_gpu]
        new_node_id = f"node-mcp-{uuid.uuid4().hex[:8]}"
        new_node_name = f"智能体抢占节点 {selected_gpu}"
        task_id = f"race-mcp-{uuid.uuid4().hex[:8]}"

        conn.execute(
            """
            INSERT INTO pool_nodes (
                id, name, source_type, account_id, gpu_type, vram_total_gb, vram_used_gb,
                disk_total_gb, disk_used_gb, gpu_util_percent, cu_per_hour, status,
                lock_holder, locked_at, warm_ttl_seconds, idle_seconds, endpoint_url,
                ssh_host, ssh_port, ssh_user, ssh_auth_type, ssh_credential_encrypted,
                mode, verified_stopped, last_heartbeat_at, created_at, updated_at
            ) VALUES (?, ?, 'colab', ?, ?, ?, 1.2, 195.0, 12.0, 8.0, ?, 'running', ?, ?, 0, 0, ?, NULL, 22, NULL, NULL, '', 'simulation', 0, ?, ?, ?)
            """,
            (
                new_node_id,
                new_node_name,
                winner_acc_id,
                selected_gpu,
                spec["vram"],
                spec["cu"],
                holder,
                now_iso,
                f"http://127.0.0.1:8765/sim-node/{new_node_id}",
                now_iso,
                now_iso,
                now_iso,
            ),
        )
        conn.execute(
            """
            INSERT INTO racer_tasks (
                id, name, status, account_ids_json, gpu_priority_json, min_vram_gb,
                max_attempts, interval_seconds, winner_account_id, winner_node_id,
                winner_gpu_type, winner_vram_gb, cancelled_peers_count,
                released_duplicates_count, downgrade_rejections, cooldown_skips,
                logs_json, mode, created_at, finished_at
            ) VALUES (?, ?, 'succeeded', ?, ?, ?, 3, 0.5, ?, ?, ?, ?, 0, 0, 0, 0, ?, 'simulation', ?, ?)
            """,
            (
                task_id,
                f"MCP 智能体抢卡（{selected_gpu}）",
                json.dumps([winner_acc_id] if winner_acc_id else [], ensure_ascii=False),
                json.dumps(gpu_priority, ensure_ascii=False),
                min_vram,
                winner_acc_id,
                new_node_id,
                selected_gpu,
                spec["vram"],
                json.dumps(
                    [{"timestamp": now_iso, "message": f"仿真抢卡命中 {selected_gpu}（{spec['vram']} GB）并加锁 {holder}"}],
                    ensure_ascii=False,
                ),
                now_iso,
                now_iso,
            ),
        )

        if winner_acc_id:
            quota_ledger.recalculate_account_burn_rate(conn, winner_acc_id)

    write_audit_log(
        action="mcp.race_gpu",
        resource=f"node:{new_node_id}",
        detail=f"智能体通过 MCP 抢占并锁定新节点「{new_node_name}」（显存 {spec['vram']} GB）",
        actor=actor,
    )
    return {
        "ok": True,
        "mode": mode,
        "action": "raced_new_node",
        "task_id": task_id,
        "node_id": new_node_id,
        "node_name": new_node_name,
        "gpu_type": selected_gpu,
        "vram_total_gb": spec["vram"],
        "lock_holder": holder,
        "message": f"已通过仿真竞速成功抢占 {selected_gpu} 节点并上独占锁",
    }


async def _tool_release_node(args: Dict[str, Any], actor: str) -> Dict[str, Any]:
    """工具 4：安全释放算力节点并复用算力池完成强制二次停费复核、FIFO 批次冲销与燃烧率重算。"""
    node_id = str(args.get("node_id") or "").strip()
    if not node_id:
        raise HTTPException(status_code=400, detail="缺少必填参数 node_id")
    force = bool(args.get("force", False))
    reason = str(args.get("reason") or "智能体任务结束释放").strip()

    with db_session() as conn:
        node = conn.execute("SELECT id, lock_holder FROM pool_nodes WHERE id = ?", (node_id,)).fetchone()
    if not node:
        raise HTTPException(status_code=404, detail=f"未找到指定算力节点：{node_id}")

    # 当节点独占锁由智能体自身（mcp-agent 或当前操作者）持有时，允许免 force 直接安全释放
    effective_force = force or (bool(node["lock_holder"]) and node["lock_holder"] in {"mcp-agent", actor})
    try:
        release_res = await pool_service.release_node(
            node_id=node_id,
            force=effective_force,
            reason=f"MCP 释放：{reason}",
            actor=actor,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except pool_service.NodeLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    node_out = release_res["node"]
    return {
        "ok": bool(release_res["ok"]),
        "mode": release_res["mode"],
        "node_id": node_id,
        "status": node_out.status if hasattr(node_out, "status") else "stopped",
        "billing_verified_stopped": bool(release_res["billing_verified_stopped"]),
        "verification_checks": int(release_res["verification_checks"]),
        "settled_cu": float(release_res["settled_cu"]),
        "message": str(release_res["message"]),
    }


async def _dispatch_tool(tool_name: str, arguments: Dict[str, Any], actor: str) -> Dict[str, Any]:
    """分发执行 8 个内置 MCP 工具。"""
    if tool_name == "pool_overview":
        return _tool_pool_overview()
    if tool_name == "list_nodes":
        return _tool_list_nodes(arguments)
    if tool_name == "claim_or_race_gpu":
        return _tool_claim_or_race_gpu(arguments, actor)
    if tool_name == "release_node":
        return await _tool_release_node(arguments, actor)
    if tool_name == "exec_code":
        node_id = str(arguments.get("node_id") or "").strip()
        code = str(arguments.get("code") or "")
        if not node_id or not code:
            raise HTTPException(status_code=400, detail="exec_code 工具必须提供 node_id 与 code 参数")
        req = WorkbenchExecRequest(
            language=str(arguments.get("language") or "python"),  # type: ignore[arg-type]
            code=code,
            timeout_seconds=int(arguments.get("timeout_seconds") or 30),
        )
        res = await workbench_service.execute_code(node_id, req, actor=actor)
        return res.model_dump()
    if tool_name == "list_remote_files":
        node_id = str(arguments.get("node_id") or "").strip()
        if not node_id:
            raise HTTPException(status_code=400, detail="list_remote_files 工具必须提供 node_id 参数")
        return workbench_service.list_files(node_id, path=str(arguments.get("path") or ""))
    if tool_name == "list_recipes":
        cat = arguments.get("category")
        res = recipes_service.list_recipes(category=str(cat) if cat else None)
        return {
            "total": res["total"],
            "items": [item.model_dump() for item in res["items"]],
            "vram_tiers": recipes_service.GPU_TIERS,
            "disk_limit_gb": recipes_service.DISK_LIMIT_GB,
        }
    if tool_name == "deploy_recipe":
        recipe_id = str(arguments.get("recipe_id") or "").strip()
        if not recipe_id:
            raise HTTPException(status_code=400, detail="deploy_recipe 工具必须提供 recipe_id 参数")
        req = RecipeDeployRequest(
            recipe_id=recipe_id,
            node_id=arguments.get("node_id"),
            params=arguments.get("params") or {},
            force_override=bool(arguments.get("force_override", False)),
        )
        dep = recipes_service.deploy_recipe(req, actor=actor)
        return dep.model_dump()

    raise HTTPException(status_code=404, detail=f"未注册的智能体工具：{tool_name}")


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


async def handle_jsonrpc_request(
    payload: Any,
    actor: str = "admin",
) -> Optional[Dict[str, Any]]:
    """处理标准 Streamable HTTP JSON-RPC 2.0 报文，通知类无 id 消息返回 None。"""
    if not isinstance(payload, dict):
        return _jsonrpc_error(None, -32600, "无效的 JSON-RPC 请求体：必须为 JSON 对象")

    req_id = payload.get("id")
    if payload.get("jsonrpc") != "2.0":
        return _jsonrpc_error(req_id, -32600, "协议版本不受支持，jsonrpc 字段必须为 2.0")

    method = payload.get("method")
    if not isinstance(method, str) or not method.strip():
        return _jsonrpc_error(req_id, -32600, "缺少合法的 method 方法名称")

    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, -32602, "params 必须为 JSON 对象")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "colab-nexus", "version": "0.1.0"},
                "instructions": (
                    "欢迎接入星穹算力台（colab-nexus）原生模型上下文协议服务端。"
                    "您可通过内置 8 个工具查询算力池余额、抢卡加锁、执行远端代码、浏览文件及一键部署配方。"
                ),
            },
        }

    if method == "notifications/initialized":
        if req_id is None:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "result": {"ok": True}}

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"status": "pong", "mode": get_runtime_mode()}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": MCP_TOOLS_SCHEMA},
        }

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not tool_name.strip():
            return _jsonrpc_error(req_id, -32602, "tools/call 缺少有效的工具名称 name")
        if not isinstance(arguments, dict):
            return _jsonrpc_error(req_id, -32602, "tools/call 的 arguments 必须为对象")

        known_names = {t["name"] for t in MCP_TOOLS_SCHEMA}
        if tool_name not in known_names:
            return _jsonrpc_error(req_id, -32602, f"未知的工具名称：{tool_name}")

        try:
            data = await _dispatch_tool(tool_name, arguments, actor=actor)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(data, ensure_ascii=False, indent=2),
                        }
                    ],
                    "structuredContent": data,
                    "isError": False,
                },
            }
        except HTTPException as exc:
            err_payload = {"ok": False, "status_code": exc.status_code, "detail": exc.detail}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(err_payload, ensure_ascii=False),
                        }
                    ],
                    "structuredContent": err_payload,
                    "isError": True,
                },
            }
        except Exception as exc:  # noqa: BLE001
            return _jsonrpc_error(req_id, -32603, f"执行智能体工具失败：{exc}")

    return _jsonrpc_error(req_id, -32601, f"不支持的 MCP 方法：{method}")


def build_mcp_snippet(base_url: str = "http://127.0.0.1:8765") -> Dict[str, Any]:
    """生成可供主流编程智能体一行复制接入的 MCP 配置 JSON 片段（仅含密钥占位符）。"""
    clean_base = base_url.rstrip("/")
    endpoint_url = f"{clean_base}/mcp"
    config_json = {
        "mcpServers": {
            "colab-nexus": {
                "transport": "streamable-http",
                "url": endpoint_url,
                "headers": {
                    "Authorization": "Bearer sk-nexus-YOUR-API-KEY-PLACEHOLDER",
                },
            }
        }
    }
    return {
        "endpoint": "/mcp",
        "full_url": endpoint_url,
        "protocol": "Streamable HTTP JSON-RPC 2.0",
        "protocol_version": MCP_PROTOCOL_VERSION,
        "tools_count": len(MCP_TOOLS_SCHEMA),
        "tools": [
            {"name": item["name"], "description": item["description"]}
            for item in MCP_TOOLS_SCHEMA
        ],
        "config_json": config_json,
        "instructions": (
            "1. 先在「统一接口网关」页面签发一枚包含 mcp 权限的 sk-nexus-... 密钥；\n"
            "2. 将上方 config_json 中的占位符替换为您的密钥并粘贴到编程智能体配置文件；\n"
            "3. 重载客户端即可直接调用星穹算力池查询、抢卡、代码执行、文件浏览与配方部署工具。"
        ),
    }
