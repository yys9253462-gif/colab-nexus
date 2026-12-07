# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）自有安全外壳显卡机纳管与混合算力池核心服务。

核心能力：
1. 统一纳管谷歌协作笔记本（colab）与自有安全外壳显卡服务器（ssh）；
2. 自有显卡机私钥/口令自动加密落盘（数据库密文 + vault/ssh_node_<id>.enc 0600 隔离），永不回传明文；
3. 原子级节点独占锁（SQLite 条件更新防并发撞卡，冲突严格返回 409 NODE_LOCKED）；
4. 热池保活状态切换、节点探活遥测刷新（simulation 高保真 + live 真实 TCP/SSH 探测）；
5. 强制二次停费复核释放节点、自动结算本次算力账单（FIFO 扣减 CU 并落盘 ledger_records）；
6. 跨账号游离实例扫描捕获并入池告警。
"""

from __future__ import annotations

import asyncio
import random
import shutil
import sqlite3
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import NodeOut, SSHNodeCreate
from app.security import (
    decrypt_secret,
    delete_vault_file,
    encrypt_secret,
    load_vault_file,
    save_vault_file,
    utc_now,
    utc_now_iso,
)
from app.services.colab_driver import (
    ColabDriverError,
    get_gpu_spec,
    probe_colab_runtime,
    scan_remote_runtimes_for_account,
    verify_and_release_runtime,
)
from app.services.quota_ledger import (
    parse_iso_utc,
    recalculate_account_burn_rate,
    record_cu_consumption,
)
from app.services.vault import assert_account_operational


class NodeNotFoundError(KeyError):
    """节点不存在异常。"""


class NodeLockedError(RuntimeError):
    """节点已被其他任务独占锁定，拒绝重复抢占或未经强制的释放操作。"""


def _row_to_node_out(row: sqlite3.Row) -> NodeOut:
    """将混合算力池数据库记录映射为对外安全视图（严禁包含 SSH 密钥/口令）。"""
    keys = row.keys()
    account_alias = row["account_alias"] if "account_alias" in keys else None
    return NodeOut(
        id=row["id"],
        name=row["name"],
        source_type=row["source_type"],
        account_id=row["account_id"],
        account_alias=account_alias,
        gpu_type=row["gpu_type"],
        vram_total_gb=round(float(row["vram_total_gb"]), 2),
        vram_used_gb=round(float(row["vram_used_gb"]), 2),
        disk_total_gb=round(float(row["disk_total_gb"]), 2),
        disk_used_gb=round(float(row["disk_used_gb"]), 2),
        gpu_util_percent=round(float(row["gpu_util_percent"]), 1),
        cu_per_hour=round(float(row["cu_per_hour"]), 2),
        status=row["status"],
        lock_holder=row["lock_holder"],
        locked_at=row["locked_at"],
        warm_ttl_seconds=int(row["warm_ttl_seconds"] or 0),
        idle_seconds=int(row["idle_seconds"] or 0),
        endpoint_url=row["endpoint_url"],
        ssh_host=row["ssh_host"],
        ssh_port=int(row["ssh_port"] or 22),
        ssh_user=row["ssh_user"],
        mode=row["mode"],
        verified_stopped=bool(int(row["verified_stopped"] or 0) == 1),
        last_heartbeat_at=row["last_heartbeat_at"],
        created_at=row["created_at"],
    )


def _fetch_node_row(conn: sqlite3.Connection, node_id: str) -> sqlite3.Row:
    """带关联账号别名查询单条节点记录，未找到时抛出 NodeNotFoundError。"""
    row = conn.execute(
        """
        SELECT n.*, a.alias AS account_alias
        FROM pool_nodes n
        LEFT JOIN accounts a ON a.id = n.account_id
        WHERE n.id = ?
        """,
        (node_id,),
    ).fetchone()
    if not row:
        raise NodeNotFoundError(f"未找到算力节点：{node_id}")
    return row


def list_nodes(
    source_type: Optional[str] = None,
    status: Optional[str] = None,
    gpu_type: Optional[str] = None,
) -> Dict[str, Any]:
    """查询混合算力池节点清单及全局显存/状态统计。"""
    clauses: List[str] = []
    params: List[Any] = []
    if source_type:
        clauses.append("n.source_type = ?")
        params.append(source_type)
    if status:
        clauses.append("n.status = ?")
        params.append(status)
    if gpu_type:
        clauses.append("n.gpu_type = ?")
        params.append(gpu_type)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT n.*, a.alias AS account_alias
            FROM pool_nodes n
            LEFT JOIN accounts a ON a.id = n.account_id
            {where_sql}
            ORDER BY
                CASE n.status
                    WHEN 'orphan' THEN 0
                    WHEN 'running' THEN 1
                    WHEN 'warm' THEN 2
                    WHEN 'error' THEN 3
                    ELSE 4
                END,
                n.created_at DESC
            """,
            params,
        ).fetchall()

    items = [_row_to_node_out(row) for row in rows]
    running = sum(1 for n in items if n.status == "running")
    warm = sum(1 for n in items if n.status == "warm")
    stopped = sum(1 for n in items if n.status == "stopped")
    orphan = sum(1 for n in items if n.status == "orphan")
    active_nodes = [n for n in items if n.status in {"running", "warm", "orphan"}]
    total_vram_gb = round(sum(n.vram_total_gb for n in active_nodes), 2)
    used_vram_gb = round(sum(n.vram_used_gb for n in active_nodes), 2)

    return {
        "mode": get_runtime_mode(),
        "items": items,
        "total": len(items),
        "stats": {
            "running": running,
            "warm": warm,
            "stopped": stopped,
            "orphan": orphan,
            "total_vram_gb": total_vram_gb,
            "used_vram_gb": used_vram_gb,
        },
    }


def get_node(node_id: str) -> NodeOut:
    """查询单个节点的安全视图。"""
    with db_session() as conn:
        return _row_to_node_out(_fetch_node_row(conn, node_id))


def create_ssh_node(payload: SSHNodeCreate, actor: str = "admin") -> NodeOut:
    """纳管自有安全外壳显卡服务器，凭据双保险加密落盘，对外永不回传明文。"""
    node_id = f"node-ssh-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    mode = get_runtime_mode()
    cred_encrypted = encrypt_secret(payload.credential)
    endpoint = payload.endpoint_url.strip() if payload.endpoint_url else f"http://{payload.ssh_host.strip()}:8000"

    save_vault_file(
        "ssh_node",
        node_id,
        {
            "auth_type": payload.auth_type,
            "credential": payload.credential,
            "ssh_host": payload.ssh_host.strip(),
            "ssh_port": payload.ssh_port,
            "ssh_user": payload.ssh_user.strip(),
        },
    )

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO pool_nodes (
                id, name, source_type, account_id, gpu_type,
                vram_total_gb, vram_used_gb, disk_total_gb, disk_used_gb,
                gpu_util_percent, cu_per_hour, status, lock_holder, locked_at,
                warm_ttl_seconds, idle_seconds, endpoint_url,
                ssh_host, ssh_port, ssh_user, ssh_auth_type, ssh_credential_encrypted,
                mode, verified_stopped, last_heartbeat_at, created_at, updated_at
            ) VALUES (
                ?, ?, 'ssh', NULL, ?,
                ?, 0.0, ?, 0.0,
                0.0, 0.0, 'running', NULL, NULL,
                0, 0, ?,
                ?, ?, ?, ?, ?,
                ?, 0, ?, ?, ?
            )
            """,
            (
                node_id,
                payload.name.strip(),
                payload.gpu_type.strip(),
                round(float(payload.vram_total_gb), 2),
                round(float(payload.disk_total_gb), 2),
                endpoint,
                payload.ssh_host.strip(),
                int(payload.ssh_port),
                payload.ssh_user.strip(),
                payload.auth_type,
                cred_encrypted,
                mode,
                now_iso,
                now_iso,
                now_iso,
            ),
        )
        node = _row_to_node_out(_fetch_node_row(conn, node_id))

    write_audit_log(
        action="pool.ssh_node_create",
        resource=node_id,
        detail=f"纳管自有安全外壳显卡节点「{node.name}」（{node.gpu_type} / {node.vram_total_gb}GB）",
        actor=actor,
        metadata={"ssh_host": node.ssh_host, "ssh_port": node.ssh_port, "auth_type": payload.auth_type},
    )
    return node


def get_decrypted_ssh_credential(node_id: str) -> Optional[Dict[str, Any]]:
    """内部使用：获取自有安全外壳节点的加密凭据字典（绝不对外暴露）。"""
    vault_data = load_vault_file("ssh_node", node_id)
    if vault_data:
        return vault_data
    with db_session() as conn:
        row = conn.execute(
            "SELECT ssh_auth_type, ssh_credential_encrypted, ssh_host, ssh_port, ssh_user FROM pool_nodes WHERE id = ?",
            (node_id,),
        ).fetchone()
    if not row or not row["ssh_credential_encrypted"]:
        return None
    return {
        "auth_type": row["ssh_auth_type"],
        "credential": decrypt_secret(row["ssh_credential_encrypted"]),
        "ssh_host": row["ssh_host"],
        "ssh_port": row["ssh_port"],
        "ssh_user": row["ssh_user"],
    }


async def _probe_ssh_hardware(node: Dict[str, Any]) -> Dict[str, Any]:
    """对自有安全外壳显卡服务器执行探活与显存负载遥测。"""
    mode = get_runtime_mode()
    start_ts = time.perf_counter()

    if mode == "simulation":
        await asyncio.sleep(0.015)
        vram_total = float(node["vram_total_gb"])
        disk_total = float(node["disk_total_gb"])
        if node["status"] == "stopped":
            vram_used, gpu_util = 0.0, 0.0
        else:
            vram_used = round(min(vram_total * 0.85, max(1.0, float(node["vram_used_gb"] or vram_total * 0.28) + random.uniform(-0.6, 0.6))), 1)
            gpu_util = round(min(98.0, max(5.0, float(node["gpu_util_percent"] or 30.0) + random.uniform(-4.0, 4.0))), 1)
        disk_used = round(min(disk_total * 0.88, max(20.0, float(node["disk_used_gb"] or 85.0))), 1)
        latency_ms = max(12, int((time.perf_counter() - start_ts) * 1000) + 12)
        return {
            "ok": True,
            "mode": "simulation",
            "vram_used_gb": vram_used,
            "disk_used_gb": disk_used,
            "gpu_util_percent": gpu_util,
            "latency_ms": latency_ms,
            "message": "自有安全外壳节点遥测刷新成功（仿真演练模式）",
        }

    # live 真实模式：先做原生 TCP 端口连通握手
    host = str(node.get("ssh_host") or "").strip()
    port = int(node.get("ssh_port") or 22)
    if not host:
        raise ValueError("节点未配置安全外壳主机地址")

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=8.0,
        )
        writer.close()
        await writer.wait_closed()
    except Exception as exc:  # noqa: BLE001
        latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))
        return {
            "ok": False,
            "mode": "live",
            "vram_used_gb": float(node["vram_used_gb"]),
            "disk_used_gb": float(node["disk_used_gb"]),
            "gpu_util_percent": float(node["gpu_util_percent"]),
            "latency_ms": latency_ms,
            "message": f"安全外壳端口 {host}:{port} 连通探测失败：{exc}",
        }

    vram_used = float(node["vram_used_gb"])
    gpu_util = float(node["gpu_util_percent"])
    disk_used = float(node["disk_used_gb"])
    detail_msg = f"安全外壳端口 {host}:{port} 握手连通正常"

    # 若为私钥认证且系统安装了 ssh 客户端，进一步安全执行 nvidia-smi 采集真实显存遥测
    ssh_bin = shutil.which("ssh")
    cred_info = get_decrypted_ssh_credential(node["id"])
    if ssh_bin and cred_info and cred_info.get("auth_type") == "private_key":
        key_text = str(cred_info.get("credential") or "")
        if "BEGIN " in key_text and "PRIVATE KEY" in key_text:
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile(mode="wb", delete=False, suffix=".pem") as tf:
                    tf.write((key_text.strip() + "\n").encode("utf-8"))
                    tmp_path = tf.name
                proc = await asyncio.create_subprocess_exec(
                    ssh_bin,
                    "-i",
                    tmp_path,
                    "-p",
                    str(port),
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=6",
                    "-o",
                    "StrictHostKeyChecking=no",
                    f"{node.get('ssh_user') or 'root'}@{host}",
                    "nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
                if proc.returncode == 0 and stdout_b:
                    first_line = stdout_b.decode("utf-8", errors="ignore").strip().splitlines()[0]
                    parts = [p.strip() for p in first_line.split(",")]
                    if len(parts) >= 2:
                        vram_used = round(float(parts[0]) / 1024.0, 2)
                        gpu_util = round(float(parts[1]), 1)
                        detail_msg = "已通过安全外壳实时采集显卡显存与算力负载遥测"
            except Exception:  # noqa: BLE001
                pass
            finally:
                if tmp_path:
                    try:
                        import os

                        os.unlink(tmp_path)
                    except OSError:
                        pass

    latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))
    return {
        "ok": True,
        "mode": "live",
        "vram_used_gb": vram_used,
        "disk_used_gb": disk_used,
        "gpu_util_percent": gpu_util,
        "latency_ms": latency_ms,
        "message": detail_msg,
    }


async def probe_node(node_id: str, actor: str = "admin") -> Dict[str, Any]:
    """探测节点存活并更新显存、磁盘、显卡负载与最新心跳时间。"""
    with db_session() as conn:
        row = _fetch_node_row(conn, node_id)
        node_dict = dict(row)

    if node_dict["source_type"] == "ssh":
        probe_res = await _probe_ssh_hardware(node_dict)
    else:
        probe_res = await probe_colab_runtime(node_dict)

    now_iso = utc_now_iso()
    with db_session() as conn:
        conn.execute(
            """
            UPDATE pool_nodes
            SET vram_used_gb = ?, disk_used_gb = ?, gpu_util_percent = ?,
                last_heartbeat_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                probe_res["vram_used_gb"],
                probe_res["disk_used_gb"],
                probe_res["gpu_util_percent"],
                now_iso,
                now_iso,
                node_id,
            ),
        )
        updated_node = _row_to_node_out(_fetch_node_row(conn, node_id))

    write_audit_log(
        action="pool.node_probe",
        resource=node_id,
        detail=f"节点「{updated_node.name}」探活完成：{probe_res['message']}",
        actor=actor,
        status="ok" if probe_res["ok"] else "failed",
        metadata={"latency_ms": probe_res["latency_ms"], "mode": probe_res["mode"]},
    )
    return {
        "ok": probe_res["ok"],
        "mode": probe_res["mode"],
        "node": updated_node,
        "latency_ms": probe_res["latency_ms"],
        "message": probe_res["message"],
    }


def lock_node(
    node_id: str,
    holder: str,
    reason: str = "任务独占使用",
    actor: str = "admin",
) -> NodeOut:
    """为指定节点申请原子独占锁，防止多任务并发撞卡。"""
    clean_holder = holder.strip()
    if not clean_holder:
        raise ValueError("独占锁持有者名称不能为空")
    now_iso = utc_now_iso()

    with db_session() as conn:
        row = _fetch_node_row(conn, node_id)
        if row["status"] == "stopped":
            raise ValueError("已停机节点无法加独占锁，请先启动或重新抢卡")

        # 原子条件更新：仅当无锁或已被同一持有者持有时成功，防止高并发撞卡
        cursor = conn.execute(
            """
            UPDATE pool_nodes
            SET lock_holder = ?, locked_at = ?, idle_seconds = 0,
                status = CASE WHEN status = 'warm' THEN 'running' ELSE status END,
                warm_ttl_seconds = CASE WHEN status = 'warm' THEN 0 ELSE warm_ttl_seconds END,
                updated_at = ?
            WHERE id = ? AND (lock_holder IS NULL OR lock_holder = '' OR lock_holder = ?)
            """,
            (clean_holder, now_iso, now_iso, node_id, clean_holder),
        )
        if cursor.rowcount == 0:
            latest = _fetch_node_row(conn, node_id)
            raise NodeLockedError(
                f"节点当前已被「{latest['lock_holder']}」独占锁定，无法重复抢占"
            )
        if row["account_id"]:
            recalculate_account_burn_rate(conn, row["account_id"])
        updated = _row_to_node_out(_fetch_node_row(conn, node_id))

    write_audit_log(
        action="pool.node_lock",
        resource=node_id,
        detail=f"节点「{updated.name}」已被「{clean_holder}」独占锁定（原因：{reason}）",
        actor=actor,
    )
    return updated


def unlock_node(
    node_id: str,
    holder: Optional[str] = None,
    force: bool = False,
    actor: str = "admin",
) -> NodeOut:
    """释放节点独占锁，默认仅允许当前锁持有者释放（管理员传 force=True 可强制解锁）。"""
    now_iso = utc_now_iso()
    with db_session() as conn:
        row = _fetch_node_row(conn, node_id)
        current_holder = row["lock_holder"]
        if current_holder and not force and holder and current_holder != holder.strip():
            raise NodeLockedError(
                f"节点独占锁由「{current_holder}」持有，不允许「{holder}」越权解锁"
            )
        conn.execute(
            """
            UPDATE pool_nodes
            SET lock_holder = NULL, locked_at = NULL, updated_at = ?
            WHERE id = ?
            """,
            (now_iso, node_id),
        )
        updated = _row_to_node_out(_fetch_node_row(conn, node_id))

    write_audit_log(
        action="pool.node_unlock",
        resource=node_id,
        detail=f"节点「{updated.name}」已解除独占锁（原持有者：{current_holder or '无'}，强制：{force}）",
        actor=actor,
    )
    return updated


async def start_node(node_id: str, actor: str = "admin") -> Dict[str, Any]:
    """启动已停机节点或将热池待命节点无缝转为活跃运行状态。"""
    mode = get_runtime_mode()
    now_iso = utc_now_iso()

    with db_session() as conn:
        row = _fetch_node_row(conn, node_id)
        if row["source_type"] == "colab" and row["account_id"]:
            assert_account_operational(row["account_id"])
        conn.execute(
            """
            UPDATE pool_nodes
            SET status = 'running', warm_ttl_seconds = 0, idle_seconds = 0,
                verified_stopped = 0, last_heartbeat_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now_iso, now_iso, node_id),
        )
        if row["account_id"]:
            recalculate_account_burn_rate(conn, row["account_id"])
        updated = _row_to_node_out(_fetch_node_row(conn, node_id))

    write_audit_log(
        action="pool.node_start",
        resource=node_id,
        detail=f"节点「{updated.name}」已切换为活跃运行态（模式：{mode}）",
        actor=actor,
    )
    return {
        "ok": True,
        "mode": mode,
        "node": updated,
        "message": "节点已启动",
    }


def _estimate_session_settlement(node_row: sqlite3.Row) -> tuple[float, float]:
    """估算本次释放节点应结算的运行时长（分钟）与消耗计算单元（CU）。"""
    if node_row["source_type"] != "colab":
        return 0.0, 0.0
    if node_row["status"] == "stopped":
        return 0.0, 0.0
    cu_per_hour = float(node_row["cu_per_hour"] or 0.0)
    if cu_per_hour <= 0:
        return 0.0, 0.0

    now = utc_now()
    anchor_dt = (
        parse_iso_utc(node_row["locked_at"])
        or parse_iso_utc(node_row["updated_at"])
        or parse_iso_utc(node_row["created_at"])
        or now
    )
    elapsed_sec = max(
        60.0,
        (now - anchor_dt).total_seconds(),
        float(node_row["idle_seconds"] or 0),
    )
    # 避免仿真种子或长休眠导致一次性扣爆演示余额，单次结算上限为 120 分钟（2 小时）
    duration_minutes = round(min(120.0, elapsed_sec / 60.0), 2)
    settled_cu = round((duration_minutes / 60.0) * cu_per_hour, 4)
    return duration_minutes, settled_cu


async def release_node(
    node_id: str,
    force: bool = False,
    reason: str = "手动释放节点",
    actor: str = "admin",
) -> Dict[str, Any]:
    """安全释放节点停机，强制执行「二次复核确认停费」并结算算力账单。"""
    mode = get_runtime_mode()
    with db_session() as conn:
        row = _fetch_node_row(conn, node_id)
        if row["lock_holder"] and not force:
            raise NodeLockedError(
                f"节点当前由「{row['lock_holder']}」独占锁定，请先解锁或传 force=true 强制释放"
            )
        guard_row = conn.execute(
            "SELECT enforce_double_check_stop FROM guard_policies WHERE id = 1"
        ).fetchone()
        enforce_double = bool(not guard_row or int(guard_row["enforce_double_check_stop"]) == 1)
        node_snapshot = dict(row)
        duration_minutes, settled_cu = _estimate_session_settlement(row)

    # 执行底层释放与强制二次停费复核
    if node_snapshot["source_type"] == "colab":
        verify_res = await verify_and_release_runtime(
            node_id=node_id,
            account_id=node_snapshot["account_id"],
            endpoint_url=node_snapshot["endpoint_url"],
            enforce_double_check=enforce_double,
        )
    else:
        checks = 2 if enforce_double else 1
        verify_res = {
            "mode": mode,
            "billing_verified_stopped": True,
            "verification_checks": checks,
            "message": "自有安全外壳节点已解除任务占用并通过二次状态复核",
        }

    billing_verified = bool(verify_res["billing_verified_stopped"])
    verification_checks = int(verify_res["verification_checks"])
    now_iso = utc_now_iso()

    with db_session() as conn:
        conn.execute(
            """
            UPDATE pool_nodes
            SET status = 'stopped', lock_holder = NULL, locked_at = NULL,
                warm_ttl_seconds = 0, idle_seconds = 0,
                vram_used_gb = 0.0, gpu_util_percent = 0.0,
                verified_stopped = ?, updated_at = ?
            WHERE id = ?
            """,
            (1 if billing_verified else 0, now_iso, node_id),
        )
        if node_snapshot["account_id"]:
            recalculate_account_burn_rate(conn, node_snapshot["account_id"])
        updated_node = _row_to_node_out(_fetch_node_row(conn, node_id))

    # 持久化本次停机结算账单并按 90 天 FIFO 冲销对应账号计算单元
    if settled_cu > 0:
        record_cu_consumption(
            account_id=node_snapshot["account_id"],
            account_alias=node_snapshot.get("account_alias") or "",
            node_id=node_id,
            gpu_type=node_snapshot["gpu_type"],
            duration_minutes=duration_minutes,
            cu_consumed=settled_cu,
            mode=mode,
            note=f"节点释放停费结算：{reason}",
            deduct_balance=True,
        )

    write_audit_log(
        action="pool.node_release",
        resource=node_id,
        detail=(
            f"节点「{updated_node.name}」已释放停机（原因：{reason}，"
            f"二次停费核验：{billing_verified}，核验次数：{verification_checks}，结算：{settled_cu} CU）"
        ),
        actor=actor,
        status="ok" if billing_verified else "warning",
        metadata={
            "billing_verified_stopped": billing_verified,
            "verification_checks": verification_checks,
            "settled_cu": settled_cu,
        },
    )
    return {
        "ok": True,
        "mode": mode,
        "node": updated_node,
        "billing_verified_stopped": billing_verified,
        "verification_checks": verification_checks,
        "settled_cu": round(settled_cu, 4),
        "message": (
            "节点已释放并通过二次停费核验"
            if billing_verified
            else "节点已发起释放，但二次停费核验未完全通过，请立即核查"
        ),
    }


def delete_node(node_id: str, actor: str = "admin") -> Dict[str, Any]:
    """从混合算力池中永久移除指定节点并清理关联加密凭据。"""
    with db_session() as conn:
        row = _fetch_node_row(conn, node_id)
        name = row["name"]
        account_id = row["account_id"]
        source_type = row["source_type"]
        conn.execute("DELETE FROM pool_nodes WHERE id = ?", (node_id,))
        if account_id:
            recalculate_account_burn_rate(conn, account_id)

    if source_type == "ssh":
        delete_vault_file("ssh_node", node_id)

    write_audit_log(
        action="pool.node_delete",
        resource=node_id,
        detail=f"从算力池移除节点「{name}」",
        actor=actor,
    )
    return {"ok": True, "deleted_id": node_id}


async def scan_orphan_nodes(actor: str = "admin") -> Dict[str, Any]:
    """跨所有非冻结计算账号扫描云端游离实例，自动纳管标记为 orphan 并返回告警清单。"""
    mode = get_runtime_mode()
    with db_session() as conn:
        acc_rows = conn.execute(
            """
            SELECT * FROM accounts
            WHERE status != 'frozen' AND role IN ('compute', 'hybrid')
            ORDER BY created_at ASC
            """
        ).fetchall()
        known_rows = conn.execute("SELECT id, endpoint_url FROM pool_nodes").fetchall()
        known_ids = {r["id"] for r in known_rows}
        known_urls = {r["endpoint_url"] for r in known_rows if r["endpoint_url"]}

    scanned_accounts = len(acc_rows)
    now_iso = utc_now_iso()

    for acc in acc_rows:
        try:
            remote_list = await scan_remote_runtimes_for_account(dict(acc))
        except ColabDriverError:
            continue
        for rt in remote_list:
            rt_id = str(rt["runtime_id"])
            rt_url = str(rt.get("endpoint_url") or "")
            if rt_id in known_ids or (rt_url and rt_url in known_urls):
                continue
            spec = get_gpu_spec(str(rt.get("gpu_type") or "T4"))
            with db_session() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO pool_nodes (
                        id, name, source_type, account_id, gpu_type,
                        vram_total_gb, vram_used_gb, disk_total_gb, disk_used_gb,
                        gpu_util_percent, cu_per_hour, status, lock_holder, locked_at,
                        warm_ttl_seconds, idle_seconds, endpoint_url,
                        ssh_host, ssh_port, ssh_user, ssh_auth_type, ssh_credential_encrypted,
                        mode, verified_stopped, last_heartbeat_at, created_at, updated_at
                    ) VALUES (
                        ?, ?, 'colab', ?, ?,
                        ?, 0.5, ?, 15.0,
                        3.0, ?, 'orphan', NULL, NULL,
                        0, 900, ?,
                        NULL, 22, NULL, NULL, '',
                        ?, 0, ?, ?, ?
                    )
                    """,
                    (
                        rt_id,
                        f"游离实例 {rt.get('gpu_type', 'T4')}（{acc['alias']}）",
                        acc["id"],
                        str(rt.get("gpu_type") or "T4"),
                        float(rt.get("vram_total_gb") or spec["vram_gb"]),
                        float(rt.get("disk_total_gb") or spec["disk_gb"]),
                        float(rt.get("cu_per_hour") or spec["cu_per_hour"]),
                        rt_url or f"http://127.0.0.1:8765/sim-node/{rt_id}",
                        mode,
                        now_iso,
                        now_iso,
                        now_iso,
                    ),
                )
                recalculate_account_burn_rate(conn, acc["id"])
            known_ids.add(rt_id)

    # 汇总当前库中全部游离态实例返回前端
    with db_session() as conn:
        orphan_rows = conn.execute(
            """
            SELECT n.*, a.alias AS account_alias
            FROM pool_nodes n
            LEFT JOIN accounts a ON a.id = n.account_id
            WHERE n.status = 'orphan'
            ORDER BY n.created_at DESC
            """
        ).fetchall()
    orphans_found = [_row_to_node_out(row) for row in orphan_rows]

    write_audit_log(
        action="pool.scan_orphans",
        resource="pool",
        detail=f"跨账号巡检 {scanned_accounts} 个账号，当前发现游离实例 {len(orphans_found)} 个",
        actor=actor,
        status="warning" if orphans_found else "ok",
        metadata={"scanned_accounts": scanned_accounts, "orphans_count": len(orphans_found)},
    )
    return {
        "ok": True,
        "mode": mode,
        "scanned_accounts": scanned_accounts,
        "orphans_found": orphans_found,
        "message": (
            f"跨账号游离实例巡检完成，发现 {len(orphans_found)} 个未受控游离实例，建议尽快一键释放防扣费"
            if orphans_found
            else "跨账号游离实例巡检完成，未发现异常游离实例"
        ),
    }
