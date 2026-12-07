# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）多级成本守卫与后台异步巡检服务。

核心防线：
1. 可配置热池保活交接（默认 20 分钟）：热池节点倒计时归零且无人接管时自动停机；
2. 闲置超时自动停机（默认 15 分钟）：防止忘记关机导致计算单元持续空烧；
3. 单会话计算单元上限与每日总计算单元上限双熔断保护；
4. 低余额红线告警与 90 天临期计算单元批次预警；
5. 跨账号防忘关机巡检与游离实例告警；
6. 导出异步协程 cost_guard_background_loop()，由 main.py 应用生命周期自动托管与优雅停机。
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from typing import Any, Dict, List, Optional

from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import GuardPolicyOut, GuardPolicyUpdate
from app.security import utc_now, utc_now_iso
from app.services.quota_ledger import parse_iso_utc, sync_account_cu_from_batches
from app.services.ssh_node import release_node

logger = logging.getLogger("colab_nexus.cost_guard")


def _load_policy_row() -> Dict[str, Any]:
    """读取成本守卫规则单例记录（id=1）。"""
    with db_session() as conn:
        row = conn.execute("SELECT * FROM guard_policies WHERE id = 1").fetchone()
    if not row:
        now_iso = utc_now_iso()
        return {
            "warm_pool_ttl_minutes": 20,
            "idle_shutdown_minutes": 15,
            "session_cu_limit": 25.0,
            "daily_cu_limit": 100.0,
            "low_balance_threshold": 15.0,
            "orphan_scan_interval_seconds": 300,
            "auto_shutdown_enabled": 1,
            "enforce_double_check_stop": 1,
            "last_check_at": now_iso,
            "updated_at": now_iso,
        }
    return dict(row)


def _compute_live_session_cu(node: Dict[str, Any]) -> float:
    """估算活跃或热池协作笔记本节点当前会话累计消耗计算单元。"""
    if node.get("source_type") != "colab" or node.get("status") == "stopped":
        return 0.0
    cu_per_hour = float(node.get("cu_per_hour") or 0.0)
    if cu_per_hour <= 0:
        return 0.0
    now = utc_now()
    anchor = (
        parse_iso_utc(node.get("locked_at"))
        or parse_iso_utc(node.get("created_at"))
        or now
    )
    elapsed_sec = max(
        0.0,
        (now - anchor).total_seconds(),
        float(node.get("idle_seconds") or 0),
    )
    return round((elapsed_sec / 3600.0) * cu_per_hour, 4)


def _collect_current_alerts(policy: Dict[str, Any]) -> List[Dict[str, Any]]:
    """只读评估当前全系统成本风险与告警清单（不执行自动停机）。"""
    alerts: List[Dict[str, Any]] = []
    now = utc_now()
    today_prefix = now.strftime("%Y-%m-%d")

    warm_ttl_sec_limit = int(policy["warm_pool_ttl_minutes"]) * 60
    idle_sec_limit = int(policy["idle_shutdown_minutes"]) * 60
    session_limit = float(policy["session_cu_limit"])
    daily_limit = float(policy["daily_cu_limit"])
    low_bal_threshold = float(policy["low_balance_threshold"])

    with db_session() as conn:
        nodes = conn.execute(
            """
            SELECT n.*, a.alias AS account_alias
            FROM pool_nodes n
            LEFT JOIN accounts a ON a.id = n.account_id
            WHERE n.status IN ('running', 'warm', 'orphan')
            """
        ).fetchall()

        accounts = conn.execute(
            "SELECT * FROM accounts WHERE status != 'frozen' AND role IN ('compute', 'hybrid')"
        ).fetchall()

        today_row = conn.execute(
            """
            SELECT COALESCE(SUM(cu_consumed), 0.0) AS today_cu
            FROM ledger_records
            WHERE substr(created_at, 1, 10) = ?
            """,
            (today_prefix,),
        ).fetchone()
        today_cu_spent = round(float(today_row["today_cu"]) if today_row else 0.0, 4)

        for acc in accounts:
            bal, exp_soon, _ = sync_account_cu_from_batches(conn, acc["id"], now=now)
            if bal <= low_bal_threshold:
                alerts.append(
                    {
                        "type": "low_balance",
                        "severity": "critical" if bal <= 0 else "warning",
                        "account_id": acc["id"],
                        "node_id": None,
                        "message": f"账号「{acc['alias']}」剩余计算单元仅 {round(bal, 2)} CU，已触达低余额红线（{low_bal_threshold} CU）",
                    }
                )
            if exp_soon > 0:
                alerts.append(
                    {
                        "type": "cu_expiring_soon",
                        "severity": "info",
                        "account_id": acc["id"],
                        "node_id": None,
                        "message": f"账号「{acc['alias']}」有 {round(exp_soon, 2)} CU 将在 14 天内滚动过期，建议优先消耗",
                    }
                )

    for row in nodes:
        node = dict(row)
        node_id = node["id"]
        node_name = node["name"]
        status_val = node["status"]
        idle_sec = int(node.get("idle_seconds") or 0)
        warm_ttl = int(node.get("warm_ttl_seconds") or 0)

        if status_val == "orphan":
            alerts.append(
                {
                    "type": "orphan_detected",
                    "severity": "critical",
                    "account_id": node.get("account_id"),
                    "node_id": node_id,
                    "message": f"发现跨账号游离实例「{node_name}」（{node['gpu_type']}），存在持续计费风险，建议立即一键释放",
                }
            )
            continue

        if node.get("source_type") != "colab":
            continue

        if status_val == "warm" and not node.get("lock_holder"):
            if warm_ttl <= 0 or idle_sec >= warm_ttl_sec_limit:
                alerts.append(
                    {
                        "type": "warm_pool_expired",
                        "severity": "warning",
                        "account_id": node.get("account_id"),
                        "node_id": node_id,
                        "message": f"热池节点「{node_name}」保活期已届满且无人接管，待自动停机释放",
                    }
                )

        if idle_sec >= idle_sec_limit:
            alerts.append(
                {
                    "type": "idle_timeout",
                    "severity": "warning",
                    "account_id": node.get("account_id"),
                    "node_id": node_id,
                    "message": (
                        f"节点「{node_name}」已连续闲置 {round(idle_sec / 60.0, 1)} 分钟，"
                        f"超过设定阈值 {policy['idle_shutdown_minutes']} 分钟（防忘关机触发）"
                    ),
                }
            )

        est_session_cu = _compute_live_session_cu(node)
        if est_session_cu >= session_limit:
            alerts.append(
                {
                    "type": "session_cu_limit_exceeded",
                    "severity": "critical",
                    "account_id": node.get("account_id"),
                    "node_id": node_id,
                    "message": (
                        f"节点「{node_name}」单会话预估消耗已达 {round(est_session_cu, 2)} CU，"
                        f"触及单会话熔断上限 {session_limit} CU"
                    ),
                }
            )

    if today_cu_spent >= daily_limit:
        alerts.append(
            {
                "type": "daily_cu_limit_exceeded",
                "severity": "critical",
                "account_id": None,
                "node_id": None,
                "message": f"今日全平台累计消耗已达 {round(today_cu_spent, 2)} CU，已触及每日预算上限 {daily_limit} CU",
            }
        )

    return alerts


def get_guard_policy() -> GuardPolicyOut:
    """获取当前成本守卫策略与实时风险告警摘要。"""
    policy = _load_policy_row()
    alerts = _collect_current_alerts(policy)
    return GuardPolicyOut(
        warm_pool_ttl_minutes=int(policy["warm_pool_ttl_minutes"]),
        idle_shutdown_minutes=int(policy["idle_shutdown_minutes"]),
        session_cu_limit=float(policy["session_cu_limit"]),
        daily_cu_limit=float(policy["daily_cu_limit"]),
        low_balance_threshold=float(policy["low_balance_threshold"]),
        orphan_scan_interval_seconds=int(policy["orphan_scan_interval_seconds"]),
        auto_shutdown_enabled=bool(int(policy["auto_shutdown_enabled"]) == 1),
        enforce_double_check_stop=bool(int(policy["enforce_double_check_stop"]) == 1),
        last_check_at=policy.get("last_check_at"),
        active_alerts=alerts,
    )


def update_guard_policy(payload: GuardPolicyUpdate, actor: str = "admin") -> GuardPolicyOut:
    """更新多级成本守卫规则并持久化落盘。"""
    provided = payload.model_fields_set
    updates: Dict[str, Any] = {"updated_at": utc_now_iso()}

    mapping = {
        "warm_pool_ttl_minutes": lambda v: int(v),
        "idle_shutdown_minutes": lambda v: int(v),
        "session_cu_limit": lambda v: round(float(v), 2),
        "daily_cu_limit": lambda v: round(float(v), 2),
        "low_balance_threshold": lambda v: round(float(v), 2),
        "orphan_scan_interval_seconds": lambda v: int(v),
        "auto_shutdown_enabled": lambda v: 1 if v else 0,
        "enforce_double_check_stop": lambda v: 1 if v else 0,
    }
    for field_name, caster in mapping.items():
        if field_name in provided:
            val = getattr(payload, field_name)
            if val is not None:
                updates[field_name] = caster(val)

    set_clause = ", ".join(f"{col} = ?" for col in updates)
    with db_session() as conn:
        conn.execute(
            f"UPDATE guard_policies SET {set_clause} WHERE id = 1",
            list(updates.values()),
        )

    write_audit_log(
        action="guard.policy_update",
        resource="guard_policy",
        detail=f"更新成本守卫规则（修改项：{', '.join(sorted(provided))}）",
        actor=actor,
    )
    return get_guard_policy()


async def _try_dispatch_webhook(event_type: str, title: str, message: str) -> None:
    """松耦合尝试调用通知钩子服务（若网关模块已就绪则推送，未就绪则静默忽略）。"""
    try:
        webhook_mod = importlib.import_module("app.services.webhook")
    except ModuleNotFoundError:
        return
    notify_fn = getattr(webhook_mod, "dispatch_event_alert", None) or getattr(
        webhook_mod, "send_alert_notification", None
    )
    if not callable(notify_fn):
        return
    try:
        result = notify_fn(event_type=event_type, title=title, message=message)
        if asyncio.iscoroutine(result):
            await result
    except Exception as exc:  # noqa: BLE001
        logger.debug("通知钩子外发已降级忽略：%s", exc)


async def evaluate_cost_guard(
    trigger: str = "manual",
    elapsed_tick_seconds: int = 0,
    actor: str = "admin",
) -> Dict[str, Any]:
    """执行一次完整的成本守卫巡检，按策略自动停机并执行二次停费核验。"""
    mode = get_runtime_mode()
    policy = _load_policy_row()
    auto_shutdown = bool(int(policy["auto_shutdown_enabled"]) == 1)
    warm_ttl_sec_limit = int(policy["warm_pool_ttl_minutes"]) * 60
    idle_sec_limit = int(policy["idle_shutdown_minutes"]) * 60
    session_limit = float(policy["session_cu_limit"])
    daily_limit = float(policy["daily_cu_limit"])
    now = utc_now()
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    today_prefix = now.strftime("%Y-%m-%d")

    # 后台周期巡检时，先推进未锁定热池节点的倒计时与空转秒数
    if elapsed_tick_seconds > 0:
        with db_session() as conn:
            conn.execute(
                """
                UPDATE pool_nodes
                SET warm_ttl_seconds = CASE
                        WHEN status = 'warm' THEN MAX(0, warm_ttl_seconds - ?)
                        ELSE warm_ttl_seconds
                    END,
                    idle_seconds = CASE
                        WHEN status IN ('warm', 'orphan') OR (status = 'running' AND lock_holder IS NULL)
                        THEN idle_seconds + ?
                        ELSE idle_seconds
                    END,
                    updated_at = ?
                WHERE source_type = 'colab' AND status IN ('running', 'warm', 'orphan')
                """,
                (elapsed_tick_seconds, elapsed_tick_seconds, now_iso),
            )

    with db_session() as conn:
        active_rows = conn.execute(
            """
            SELECT n.*, a.alias AS account_alias
            FROM pool_nodes n
            LEFT JOIN accounts a ON a.id = n.account_id
            WHERE n.status IN ('running', 'warm', 'orphan')
            """
        ).fetchall()
        today_row = conn.execute(
            """
            SELECT COALESCE(SUM(cu_consumed), 0.0) AS today_cu
            FROM ledger_records
            WHERE substr(created_at, 1, 10) = ?
            """,
            (today_prefix,),
        ).fetchone()
        today_cu_spent = round(float(today_row["today_cu"]) if today_row else 0.0, 4)

    alerts = _collect_current_alerts(policy)
    shutdown_nodes: List[Dict[str, Any]] = []
    daily_breached = today_cu_spent >= daily_limit

    if auto_shutdown:
        for row in active_rows:
            node = dict(row)
            if node["source_type"] != "colab":
                continue

            shutdown_reason: Optional[str] = None
            idle_sec = int(node.get("idle_seconds") or 0)
            warm_ttl = int(node.get("warm_ttl_seconds") or 0)
            est_session_cu = _compute_live_session_cu(node)

            if daily_breached:
                shutdown_reason = f"触发每日总计算单元上限熔断（今日已耗 {round(today_cu_spent, 2)} / 上限 {daily_limit} CU）"
            elif node["status"] == "warm" and not node.get("lock_holder") and (
                warm_ttl <= 0 or idle_sec >= warm_ttl_sec_limit
            ):
                shutdown_reason = f"热池保活超过 {policy['warm_pool_ttl_minutes']} 分钟且无人接管，自动停机防空烧"
            elif idle_sec >= idle_sec_limit:
                shutdown_reason = (
                    f"闲置时长达到 {round(idle_sec / 60.0, 1)} 分钟，超过成本守卫上限 {policy['idle_shutdown_minutes']} 分钟自动停机"
                )
            elif est_session_cu >= session_limit:
                shutdown_reason = (
                    f"单会话预估消耗 {round(est_session_cu, 2)} CU 触发上限 {session_limit} CU 熔断停机"
                )

            if shutdown_reason:
                try:
                    rel = await release_node(
                        node_id=node["id"],
                        force=True,
                        reason=shutdown_reason,
                        actor=f"cost_guard:{trigger}",
                    )
                    shutdown_nodes.append(
                        {
                            "node_id": node["id"],
                            "node_name": node["name"],
                            "gpu_type": node["gpu_type"],
                            "reason": shutdown_reason,
                            "billing_verified_stopped": rel["billing_verified_stopped"],
                            "verification_checks": rel["verification_checks"],
                            "settled_cu": rel["settled_cu"],
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("成本守卫自动停机节点 %s 失败：%s", node["id"], exc)

    with db_session() as conn:
        conn.execute(
            "UPDATE guard_policies SET last_check_at = ? WHERE id = 1",
            (now_iso,),
        )

    if shutdown_nodes:
        summary_msg = f"成本守卫巡检自动停机 {len(shutdown_nodes)} 个节点并完成二次停费复核"
        write_audit_log(
            action="guard.auto_shutdown",
            resource="pool",
            detail=summary_msg,
            actor=actor if trigger == "manual" else "cost_guard",
            status="warning",
            metadata={"shutdown_nodes": shutdown_nodes},
        )
        await _try_dispatch_webhook("auto_shutdown", "星穹算力台成本守卫自动停机通知", summary_msg)
    elif trigger == "manual":
        write_audit_log(
            action="guard.evaluate",
            resource="pool",
            detail=f"手动触发成本守卫巡检：检查节点 {len(active_rows)} 个，告警 {len(alerts)} 条，自动停机 0 个",
            actor=actor,
        )

    return {
        "ok": True,
        "mode": mode,
        "checked_nodes": len(active_rows),
        "shutdown_nodes": shutdown_nodes,
        "alerts": alerts,
        "evaluated_at": now_iso,
    }


async def cost_guard_background_loop() -> None:
    """由应用生命周期托管的成本守卫后台异步巡检协程。"""
    logger.info("成本守卫后台异步巡检循环已就绪")
    while True:
        try:
            policy = _load_policy_row()
            interval = max(15, min(int(policy.get("orphan_scan_interval_seconds") or 60), 60))
            await asyncio.sleep(interval)
            await evaluate_cost_guard(
                trigger="background",
                elapsed_tick_seconds=interval,
                actor="cost_guard",
            )
        except asyncio.CancelledError:
            logger.info("成本守卫后台异步巡检循环收到取消信号，正在安全退出")
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("成本守卫后台巡检异常（将在下个周期重试）：%s", exc)
            await asyncio.sleep(30)
