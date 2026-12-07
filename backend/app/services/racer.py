# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）亚秒级多账号并发竞速抢卡器与 SSE 实时事件流服务。

核心能力：
1. 多账号并发竞速与单号排队：同时向全部健康有余额账号发起异步探测；
2. 先得即原子锁定并立即取消同轮其余在途请求；
3. 同轮极近时间多号同时成功时，按显卡优先级与显存大小择优保留一张，自动释放其余多余显卡（带二次复核）；
4. 显存防隐形降级拦截：实测显存低于 min_vram_gb 立即释放并记录降级拦截计数，继续重试；
5. 单号独立 429/412 限流冷却隔离：仅将触发限流的账号置入独立冷却，绝不阻塞或拖慢其他健康账号；
6. 冻结账号、纯存储账号与零余额账号前置硬拦截跳过；
7. 实时 SSE（服务器推送事件）广播通道，向网页控制面板实时推送每一步抢卡日志。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from collections import deque
from typing import Any, AsyncIterator, Deque, Dict, List, Optional, Set, Tuple

from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import RacerTaskCreate, RacerTaskOut
from app.security import utc_now, utc_now_iso
from app.services.colab_driver import (
    AllocationResult,
    ColabAuthError,
    ColabDriverError,
    ColabRateLimitError,
    allocate_runtime,
    verify_and_release_runtime,
)
from app.services.quota_ledger import (
    parse_iso_utc,
    recalculate_account_burn_rate,
    sync_account_cu_from_batches,
)
from app.services.vault import AccountFrozenError, set_account_cooldown


class RacerTaskNotFoundError(KeyError):
    """抢卡任务不存在异常。"""


class RacerEventBus:
    """并发抢卡 SSE 实时事件广播总线（支持多客户端订阅与最近日志缓存）。"""

    def __init__(self, max_history: int = 80) -> None:
        self._subscribers: Set[asyncio.Queue[Dict[str, Any]]] = set()
        self._history: Deque[Dict[str, Any]] = deque(maxlen=max_history)

    def publish(self, event: Dict[str, Any]) -> None:
        """广播一条抢卡事件至所有在线 SSE 订阅者。"""
        self._history.append(event)
        stale: List[asyncio.Queue[Dict[str, Any]]] = []
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # 队列已满时丢弃最旧一条再写入，避免慢消费端阻塞核心抢卡流程
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except Exception:  # noqa: BLE001
                    stale.append(queue)
        for q in stale:
            self._subscribers.discard(q)

    def recent_events(self, limit: int = 20) -> List[Dict[str, Any]]:
        """获取最近若干条事件快照。"""
        if limit <= 0:
            return []
        return list(self._history)[-limit:]

    async def subscribe(
        self,
        replay_recent: int = 0,
        once: bool = False,
    ) -> AsyncIterator[str]:
        """生成符合 SSE 规范的 UTF-8 实时事件流。"""
        queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        try:
            ready_event = {
                "type": "stream_connected",
                "task_id": None,
                "account_id": None,
                "node_id": None,
                "message": "并发抢卡实时事件流已连接",
                "timestamp": utc_now_iso(),
            }
            yield _format_sse("racer_log", ready_event)

            if replay_recent > 0:
                for item in self.recent_events(replay_recent):
                    yield _format_sse("racer_log", item)

            if once:
                return

            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield _format_sse("racer_log", event)
                except asyncio.TimeoutError:
                    # 定时发送 SSE 注释心跳，维持反代长连接
                    yield ": keepalive\n\n"
        finally:
            self._subscribers.discard(queue)


def _format_sse(event_name: str, payload: Dict[str, Any]) -> str:
    """将事件对象格式化为标准 SSE 文本帧。"""
    data_str = json.dumps(payload, ensure_ascii=False)
    return f"event: {event_name}\ndata: {data_str}\n\n"


# 全局抢卡事件总线与正在运行中的后台任务注册表
racer_event_bus = RacerEventBus()
_ACTIVE_RACER_TASKS: Dict[str, asyncio.Task[Any]] = {}
_CANCEL_FLAGS: Set[str] = set()


def _row_to_racer_task_out(row: sqlite3.Row) -> RacerTaskOut:
    """将数据库抢卡任务记录映射为对外模型。"""
    return RacerTaskOut(
        id=row["id"],
        name=row["name"],
        status=row["status"],
        account_ids=json.loads(row["account_ids_json"] or "[]"),
        gpu_priority=json.loads(row["gpu_priority_json"] or "[]"),
        min_vram_gb=float(row["min_vram_gb"]),
        max_attempts=int(row["max_attempts"]),
        interval_seconds=float(row["interval_seconds"]),
        winner_account_id=row["winner_account_id"],
        winner_node_id=row["winner_node_id"],
        winner_gpu_type=row["winner_gpu_type"],
        winner_vram_gb=float(row["winner_vram_gb"]) if row["winner_vram_gb"] is not None else None,
        cancelled_peers_count=int(row["cancelled_peers_count"] or 0),
        released_duplicates_count=int(row["released_duplicates_count"] or 0),
        downgrade_rejections=int(row["downgrade_rejections"] or 0),
        cooldown_skips=int(row["cooldown_skips"] or 0),
        logs=json.loads(row["logs_json"] or "[]"),
        mode=row["mode"],
        created_at=row["created_at"],
        finished_at=row["finished_at"],
    )


def list_racer_tasks(limit: int = 50) -> Dict[str, Any]:
    """查询并发抢卡历史与进行中任务列表。"""
    safe_limit = max(1, min(limit, 200))
    with db_session() as conn:
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM racer_tasks").fetchone()
        rows = conn.execute(
            "SELECT * FROM racer_tasks ORDER BY created_at DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return {
        "mode": get_runtime_mode(),
        "items": [_row_to_racer_task_out(row) for row in rows],
        "total": int(total_row["cnt"]) if total_row else 0,
    }


def get_racer_task(task_id: str) -> RacerTaskOut:
    """获取单个抢卡任务详情与完整日志。"""
    with db_session() as conn:
        row = conn.execute("SELECT * FROM racer_tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            raise RacerTaskNotFoundError(f"未找到抢卡任务：{task_id}")
        return _row_to_racer_task_out(row)


def _rank_allocation(result: AllocationResult, gpu_priority: List[str]) -> Tuple[int, float, float]:
    """为同一轮同时成功的多张显卡打分排序：优先级靠前、显存更大、单价更低者胜出。"""
    try:
        prio_idx = gpu_priority.index(result.gpu_type)
    except ValueError:
        prio_idx = len(gpu_priority) + 1
    return (prio_idx, -result.verified_vram_gb, result.cu_per_hour)


def _load_candidate_accounts(requested_ids: List[str]) -> List[Dict[str, Any]]:
    """加载本轮待评估账号列表（实时同步 90 天批次余额与冷却时间）。"""
    now = utc_now()
    with db_session() as conn:
        if requested_ids:
            placeholders = ",".join("?" for _ in requested_ids)
            rows = conn.execute(
                f"SELECT * FROM accounts WHERE id IN ({placeholders}) ORDER BY created_at ASC",
                requested_ids,
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM accounts WHERE role IN ('compute', 'hybrid') ORDER BY cu_balance DESC, created_at ASC"
            ).fetchall()

        accounts: List[Dict[str, Any]] = []
        for row in rows:
            bal, _, _ = sync_account_cu_from_batches(conn, row["id"], now=now)
            item = dict(row)
            item["cu_balance"] = bal
            # 若冷却已到期，自动恢复
            if item.get("cooldown_until"):
                cd_dt = parse_iso_utc(item["cooldown_until"])
                if cd_dt is not None and cd_dt <= now:
                    item["cooldown_until"] = None
                    if item["status"] == "cooldown":
                        item["status"] = "active"
                        conn.execute(
                            "UPDATE accounts SET status = 'active', cooldown_until = NULL, updated_at = ? WHERE id = ?",
                            (utc_now_iso(), item["id"]),
                        )
            accounts.append(item)
    return accounts


def _save_task_state(
    task_id: str,
    *,
    status: str,
    logs: List[Dict[str, Any]],
    winner_account_id: Optional[str] = None,
    winner_node_id: Optional[str] = None,
    winner_gpu_type: Optional[str] = None,
    winner_vram_gb: Optional[float] = None,
    cancelled_peers_count: int = 0,
    released_duplicates_count: int = 0,
    downgrade_rejections: int = 0,
    cooldown_skips: int = 0,
    finished_at: Optional[str] = None,
) -> None:
    """将抢卡任务实时状态与统计指标落盘。"""
    with db_session() as conn:
        conn.execute(
            """
            UPDATE racer_tasks
            SET status = ?,
                winner_account_id = ?,
                winner_node_id = ?,
                winner_gpu_type = ?,
                winner_vram_gb = ?,
                cancelled_peers_count = ?,
                released_duplicates_count = ?,
                downgrade_rejections = ?,
                cooldown_skips = ?,
                logs_json = ?,
                finished_at = ?
            WHERE id = ?
            """,
            (
                status,
                winner_account_id,
                winner_node_id,
                winner_gpu_type,
                winner_vram_gb,
                cancelled_peers_count,
                released_duplicates_count,
                downgrade_rejections,
                cooldown_skips,
                json.dumps(logs, ensure_ascii=False),
                finished_at,
                task_id,
            ),
        )


async def _execute_racer_task(
    task_id: str,
    payload: RacerTaskCreate,
    actor: str = "admin",
) -> RacerTaskOut:
    """并发抢卡核心状态机协程。"""
    mode = get_runtime_mode()
    logs: List[Dict[str, Any]] = []
    cancelled_peers_count = 0
    released_duplicates_count = 0
    downgrade_rejections = 0
    cooldown_skips = 0

    def emit(
        event_type: str,
        message: str,
        account_id: Optional[str] = None,
        node_id: Optional[str] = None,
    ) -> None:
        entry = {
            "type": event_type,
            "task_id": task_id,
            "account_id": account_id,
            "node_id": node_id,
            "message": message,
            "timestamp": utc_now_iso(),
        }
        logs.append(entry)
        racer_event_bus.publish(entry)

    emit(
        "task_started",
        (
            f"启动并发抢卡任务「{payload.name}」（模式：{mode}，"
            f"显卡优先级：{' > '.join(payload.gpu_priority)}，最低显存下限：{payload.min_vram_gb}GB）"
        ),
    )
    _save_task_state(task_id, status="running", logs=logs)

    winner_alloc: Optional[AllocationResult] = None
    winner_account: Optional[Dict[str, Any]] = None

    try:
        for attempt in range(1, payload.max_attempts + 1):
            if task_id in _CANCEL_FLAGS:
                raise asyncio.CancelledError("收到主动取消指令")

            candidates = _load_candidate_accounts(payload.account_ids)
            if not candidates:
                emit("task_failed", "未找到任何参与抢卡的算力账号，任务终止")
                break

            eligible: List[Dict[str, Any]] = []
            cooling_in_round = 0
            now = utc_now()

            for acc in candidates:
                acc_id = acc["id"]
                alias = acc["alias"]
                if acc["status"] == "frozen":
                    emit("account_skipped", f"账号「{alias}」处于冻结状态，已拦截跳过", account_id=acc_id)
                    continue
                if acc["role"] == "storage":
                    emit("account_skipped", f"账号「{alias}」为纯云盘存储号，跳过算力抢卡", account_id=acc_id)
                    continue
                if float(acc["cu_balance"]) <= 0.0:
                    emit("account_skipped", f"账号「{alias}」计算单元余额为 0，自动跳过", account_id=acc_id)
                    continue
                cd_dt = parse_iso_utc(acc.get("cooldown_until"))
                if cd_dt is not None and cd_dt > now:
                    cooldown_skips += 1
                    cooling_in_round += 1
                    remain_sec = max(1, int((cd_dt - now).total_seconds()))
                    emit(
                        "account_cooldown_skip",
                        f"账号「{alias}」仍在限流冷却期（剩余约 {remain_sec} 秒），已隔离跳过",
                        account_id=acc_id,
                    )
                    continue
                eligible.append(acc)

            if not eligible:
                if cooling_in_round > 0 and attempt < payload.max_attempts:
                    emit(
                        "round_waiting",
                        f"第 {attempt}/{payload.max_attempts} 轮暂无可探测健康账号（{cooling_in_round} 个冷却中），等待 {payload.interval_seconds} 秒后重试",
                    )
                    _save_task_state(
                        task_id,
                        status="running",
                        logs=logs,
                        cancelled_peers_count=cancelled_peers_count,
                        released_duplicates_count=released_duplicates_count,
                        downgrade_rejections=downgrade_rejections,
                        cooldown_skips=cooldown_skips,
                    )
                    await asyncio.sleep(payload.interval_seconds)
                    continue
                emit("task_failed", "所有候选账号均不可用（冻结、零余额或全部冷却耗尽重试次数），抢卡结束")
                break

            acc_map = {acc["id"]: acc for acc in eligible}
            emit(
                "probe_dispatched",
                f"第 {attempt}/{payload.max_attempts} 轮向 {len(eligible)} 个健康账号同时发起异步抢卡探测",
            )

            async def _probe_single(account_item: Dict[str, Any]) -> Tuple[str, AllocationResult]:
                res = await allocate_runtime(
                    account_id=account_item["id"],
                    gpu_priority=payload.gpu_priority,
                    min_vram_gb=payload.min_vram_gb,
                    attempt_index=attempt,
                )
                return account_item["id"], res

            # 为本轮所有健康账号并发派发异步任务
            pending: Dict[asyncio.Task[Tuple[str, AllocationResult]], str] = {
                asyncio.create_task(_probe_single(acc)): acc["id"] for acc in eligible
            }
            qualified_winners: List[Tuple[Dict[str, Any], AllocationResult]] = []

            try:
                while pending:
                    done, _ = await asyncio.wait(
                        pending.keys(),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for finished_task in done:
                        acc_id = pending.pop(finished_task)
                        acc_info = acc_map[acc_id]
                        try:
                            _, alloc_res = finished_task.result()
                        except asyncio.CancelledError:
                            continue
                        except ColabRateLimitError as exc:
                            until_iso = set_account_cooldown(
                                acc_id,
                                cooldown_seconds=exc.cooldown_seconds,
                                reason=str(exc),
                            )
                            cooldown_skips += 1
                            emit(
                                "rate_limited",
                                (
                                    f"账号「{acc_info['alias']}」触发限流（HTTP {exc.status_code}），"
                                    f"已独立隔离冷却至 {until_iso}，其余健康账号不受影响继续竞速"
                                ),
                                account_id=acc_id,
                            )
                            continue
                        except (AccountFrozenError, ColabAuthError, ColabDriverError) as exc:
                            emit(
                                "probe_error",
                                f"账号「{acc_info['alias']}」探测失败：{exc}",
                                account_id=acc_id,
                            )
                            continue
                        except Exception as exc:  # noqa: BLE001
                            emit(
                                "probe_error",
                                f"账号「{acc_info['alias']}」探测出现未预期异常：{exc}",
                                account_id=acc_id,
                            )
                            continue

                        # 显存防隐形降级拦截：严格核验实际显存是否达到下限
                        if alloc_res.verified_vram_gb < payload.min_vram_gb:
                            downgrade_rejections += 1
                            emit(
                                "downgrade_rejected",
                                (
                                    f"账号「{acc_info['alias']}」分配到 {alloc_res.gpu_type}（实测显存 {alloc_res.verified_vram_gb}GB），"
                                    f"低于设定的最低显存下限 {payload.min_vram_gb}GB，已触发防降级拦截并立即释放"
                                ),
                                account_id=acc_id,
                                node_id=alloc_res.runtime_id,
                            )
                            await verify_and_release_runtime(
                                node_id=alloc_res.runtime_id,
                                account_id=acc_id,
                                endpoint_url=alloc_res.endpoint_url,
                                enforce_double_check=True,
                            )
                            continue

                        qualified_winners.append((acc_info, alloc_res))

                    # 只要本批出现至少一个达标显卡，立刻原子锁定并取消全部其余在途兄弟协程
                    if qualified_winners:
                        if pending:
                            peers_to_cancel = list(pending.keys())
                            for peer_task in peers_to_cancel:
                                peer_task.cancel()
                            peer_results = await asyncio.gather(*peers_to_cancel, return_exceptions=True)
                            for peer_task, peer_outcome in zip(peers_to_cancel, peer_results):
                                peer_acc_id = pending.pop(peer_task)
                                if isinstance(peer_outcome, tuple) and len(peer_outcome) == 2:
                                    # 极端竞态兜底：取消前刚好完成的额外显卡同样自动释放防漏费
                                    _, late_alloc = peer_outcome
                                    await verify_and_release_runtime(
                                        node_id=late_alloc.runtime_id,
                                        account_id=peer_acc_id,
                                        endpoint_url=late_alloc.endpoint_url,
                                        enforce_double_check=True,
                                    )
                                    released_duplicates_count += 1
                                    emit(
                                        "duplicate_released",
                                        f"取消边界捕获到账号「{acc_map[peer_acc_id]['alias']}」额外显卡 {late_alloc.gpu_type}，已自动释放防计费",
                                        account_id=peer_acc_id,
                                        node_id=late_alloc.runtime_id,
                                    )
                                else:
                                    cancelled_peers_count += 1
                            if cancelled_peers_count > 0:
                                emit(
                                    "peer_cancelled",
                                    f"已有达标显卡胜出，已立刻取消 {len(peers_to_cancel)} 个同轮在途并发请求",
                                )
                        break
            finally:
                # 兜底清理任何未取消任务（例如整体任务被外部主动取消）
                if pending:
                    for leftover in list(pending.keys()):
                        leftover.cancel()
                    await asyncio.gather(*pending.keys(), return_exceptions=True)
                    pending.clear()

            if qualified_winners:
                # 若同轮多个账号同时成功，按优先级与显存择优保留唯一一张，其余全部安全释放
                qualified_winners.sort(key=lambda pair: _rank_allocation(pair[1], payload.gpu_priority))
                winner_account, winner_alloc = qualified_winners[0]

                for dup_acc, dup_alloc in qualified_winners[1:]:
                    await verify_and_release_runtime(
                        node_id=dup_alloc.runtime_id,
                        account_id=dup_acc["id"],
                        endpoint_url=dup_alloc.endpoint_url,
                        enforce_double_check=True,
                    )
                    released_duplicates_count += 1
                    emit(
                        "duplicate_released",
                        (
                            f"同轮并发多号同时成功：保留最优显卡 {winner_alloc.gpu_type}（{winner_alloc.verified_vram_gb}GB），"
                            f"自动释放账号「{dup_acc['alias']}」的多余显卡 {dup_alloc.gpu_type}（已二次复核停费）"
                        ),
                        account_id=dup_acc["id"],
                        node_id=dup_alloc.runtime_id,
                    )
                break

            # 本轮未获得达标卡，进入下一轮等待
            _save_task_state(
                task_id,
                status="running",
                logs=logs,
                cancelled_peers_count=cancelled_peers_count,
                released_duplicates_count=released_duplicates_count,
                downgrade_rejections=downgrade_rejections,
                cooldown_skips=cooldown_skips,
            )
            if attempt < payload.max_attempts:
                await asyncio.sleep(payload.interval_seconds)

        # 处理最终胜出结果：入池、原子加锁、重算燃烧速率
        if winner_alloc is not None and winner_account is not None:
            now_iso = utc_now_iso()
            node_id = f"node-race-{uuid.uuid4().hex[:10]}"
            node_name = f"竞速胜出 {winner_alloc.gpu_type}（{winner_account['alias']}）"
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
                        ?, ?, 'colab', ?, ?,
                        ?, 0.8, ?, 18.0,
                        8.0, ?, 'running', ?, ?,
                        0, 0, ?,
                        NULL, 22, NULL, NULL, '',
                        ?, 0, ?, ?, ?
                    )
                    """,
                    (
                        node_id,
                        node_name,
                        winner_account["id"],
                        winner_alloc.gpu_type,
                        winner_alloc.verified_vram_gb,
                        winner_alloc.disk_total_gb,
                        winner_alloc.cu_per_hour,
                        payload.auto_lock_holder.strip() or "racer",
                        now_iso,
                        winner_alloc.endpoint_url,
                        winner_alloc.mode,
                        now_iso,
                        now_iso,
                        now_iso,
                    ),
                )
                recalculate_account_burn_rate(conn, winner_account["id"])

            emit(
                "winner_locked",
                (
                    f"抢卡成功！账号「{winner_account['alias']}」赢得 {winner_alloc.gpu_type}"
                    f"（实测显存 {winner_alloc.verified_vram_gb}GB），已原子锁定归属「{payload.auto_lock_holder}」"
                ),
                account_id=winner_account["id"],
                node_id=node_id,
            )
            emit("task_succeeded", f"抢卡任务「{payload.name}」圆满完成", account_id=winner_account["id"], node_id=node_id)
            _save_task_state(
                task_id,
                status="succeeded",
                logs=logs,
                winner_account_id=winner_account["id"],
                winner_node_id=node_id,
                winner_gpu_type=winner_alloc.gpu_type,
                winner_vram_gb=winner_alloc.verified_vram_gb,
                cancelled_peers_count=cancelled_peers_count,
                released_duplicates_count=released_duplicates_count,
                downgrade_rejections=downgrade_rejections,
                cooldown_skips=cooldown_skips,
                finished_at=utc_now_iso(),
            )
            write_audit_log(
                action="racer.succeeded",
                resource=task_id,
                detail=(
                    f"并发抢卡成功：账号「{winner_account['alias']}」获取 {winner_alloc.gpu_type} "
                    f"（取消在途 {cancelled_peers_count} 个，释放多余 {released_duplicates_count} 张，防降级拦截 {downgrade_rejections} 次）"
                ),
                actor=actor,
                metadata={
                    "winner_node_id": node_id,
                    "winner_gpu_type": winner_alloc.gpu_type,
                    "winner_vram_gb": winner_alloc.verified_vram_gb,
                },
            )
        else:
            emit(
                "task_failed",
                f"抢卡任务「{payload.name}」已完成全部 {payload.max_attempts} 轮尝试，暂未抢到满足 {payload.min_vram_gb}GB 显存要求的显卡",
            )
            _save_task_state(
                task_id,
                status="failed",
                logs=logs,
                cancelled_peers_count=cancelled_peers_count,
                released_duplicates_count=released_duplicates_count,
                downgrade_rejections=downgrade_rejections,
                cooldown_skips=cooldown_skips,
                finished_at=utc_now_iso(),
            )
            write_audit_log(
                action="racer.failed",
                resource=task_id,
                detail=f"抢卡任务「{payload.name}」未抢到符合显存下限（{payload.min_vram_gb}GB）的显卡",
                actor=actor,
                status="warning",
            )
    except asyncio.CancelledError:
        emit("task_cancelled", f"抢卡任务「{payload.name}」已被主动取消")
        _save_task_state(
            task_id,
            status="cancelled",
            logs=logs,
            cancelled_peers_count=cancelled_peers_count,
            released_duplicates_count=released_duplicates_count,
            downgrade_rejections=downgrade_rejections,
            cooldown_skips=cooldown_skips,
            finished_at=utc_now_iso(),
        )
        write_audit_log(
            action="racer.cancelled",
            resource=task_id,
            detail=f"抢卡任务「{payload.name}」已被手动取消",
            actor=actor,
        )
    finally:
        _ACTIVE_RACER_TASKS.pop(task_id, None)
        _CANCEL_FLAGS.discard(task_id)

    return get_racer_task(task_id)


async def create_racer_task(payload: RacerTaskCreate, actor: str = "admin") -> RacerTaskOut:
    """创建并启动多账号并发竞速抢卡任务（支持异步后台执行或同步等待完成）。"""
    task_id = f"race-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    mode = get_runtime_mode()
    priorities = payload.gpu_priority or ["A100-40GB", "L4", "T4"]

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO racer_tasks (
                id, name, status, account_ids_json, gpu_priority_json,
                min_vram_gb, max_attempts, interval_seconds,
                logs_json, mode, created_at
            ) VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, '[]', ?, ?)
            """,
            (
                task_id,
                payload.name.strip(),
                json.dumps(payload.account_ids, ensure_ascii=False),
                json.dumps(priorities, ensure_ascii=False),
                float(payload.min_vram_gb),
                int(payload.max_attempts),
                float(payload.interval_seconds),
                mode,
                now_iso,
            ),
        )

    if payload.execute_sync:
        return await _execute_racer_task(task_id, payload, actor=actor)

    bg_task = asyncio.create_task(_execute_racer_task(task_id, payload, actor=actor))
    _ACTIVE_RACER_TASKS[task_id] = bg_task
    # 让出一次事件循环调度，使状态立即跃迁至 running 便于前端即刻观察
    await asyncio.sleep(0)
    return get_racer_task(task_id)


async def cancel_racer_task(task_id: str, actor: str = "admin") -> RacerTaskOut:
    """取消正在运行或排队中的并发抢卡任务。"""
    current = get_racer_task(task_id)
    if current.status in {"succeeded", "failed", "cancelled"}:
        return current

    _CANCEL_FLAGS.add(task_id)
    running_task = _ACTIVE_RACER_TASKS.get(task_id)
    if running_task and not running_task.done():
        running_task.cancel()
        try:
            await running_task
        except asyncio.CancelledError:
            pass
    else:
        logs = list(current.logs)
        entry = {
            "type": "task_cancelled",
            "task_id": task_id,
            "account_id": None,
            "node_id": None,
            "message": f"抢卡任务「{current.name}」已标记取消",
            "timestamp": utc_now_iso(),
        }
        logs.append(entry)
        racer_event_bus.publish(entry)
        _save_task_state(
            task_id,
            status="cancelled",
            logs=logs,
            cancelled_peers_count=current.cancelled_peers_count,
            released_duplicates_count=current.released_duplicates_count,
            downgrade_rejections=current.downgrade_rejections,
            cooldown_skips=current.cooldown_skips,
            finished_at=utc_now_iso(),
        )
        write_audit_log(
            action="racer.cancelled",
            resource=task_id,
            detail=f"抢卡任务「{current.name}」已取消",
            actor=actor,
        )
    return get_racer_task(task_id)
