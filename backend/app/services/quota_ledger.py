# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）计算单元 90 天先进先出账本与消耗核算服务。

核心职责：
1. 维护每个账号的 90 天滚动过期计算单元（CU）批次，自动识别并剔除已过期余额；
2. 扣减计算单元时严格按到期日从近到远执行先进先出（FIFO）冲销，同步回写账号可用余额；
3. 汇总按账号、按显卡档位、按日的消耗统计、实时燃烧速率与预计续航小时数；
4. 导出带 UTF-8 字节序标记（BOM）的简体中文 CSV 账单文件，确保主流电子表格软件打开零乱码。
"""

from __future__ import annotations

import csv
import io
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.database import db_session, get_runtime_mode
from app.models import CUBatchOut, LedgerRecordOut
from app.security import utc_now, utc_now_iso

# 即将过期预警窗口天数（14 天内到期的计算单元计入预警）
EXPIRING_SOON_DAYS = 14


def parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    """将统一格式的协调世界时字符串解析为带时区的 datetime 对象。"""
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _compute_days_left(expires_at_iso: str, now: datetime) -> int:
    """计算批次距离过期的剩余自然天数（已过期返回 0 或负数）。"""
    exp_dt = parse_iso_utc(expires_at_iso)
    if exp_dt is None:
        return 0
    delta_seconds = (exp_dt - now).total_seconds()
    if delta_seconds <= 0:
        return int(delta_seconds // 86400)
    # 向上或整日计算，确保剩余不足 1 天但未过期时仍显示 1 天
    return max(1, int((delta_seconds + 86399) // 86400))


def sync_account_cu_from_batches(
    conn: sqlite3.Connection,
    account_id: str,
    now: Optional[datetime] = None,
) -> Tuple[float, float, List[CUBatchOut]]:
    """清理过期批次并重算账号有效计算单元余额与即将到期额度。

    若账号存在批次记录，则以未过期批次剩余之和作为账号权威可用余额；
    已过期的批次剩余自动归零并记录在库，避免过期额度被错误计入可用余额。
    """
    current = now or utc_now()
    now_iso = current.strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = conn.execute(
        """
        SELECT id, granted_cu, remaining_cu, granted_at, expires_at, note
        FROM cu_batches
        WHERE account_id = ?
        ORDER BY expires_at ASC, granted_at ASC
        """,
        (account_id,),
    ).fetchall()

    if not rows:
        acc_row = conn.execute(
            "SELECT cu_balance FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        balance = round(float(acc_row["cu_balance"]), 4) if acc_row else 0.0
        return balance, 0.0, []

    active_total = 0.0
    expiring_soon = 0.0
    expired_ids: List[str] = []
    batch_items: List[CUBatchOut] = []

    for row in rows:
        remaining = max(0.0, float(row["remaining_cu"]))
        exp_dt = parse_iso_utc(row["expires_at"])
        is_expired = exp_dt is not None and exp_dt <= current
        days_left = _compute_days_left(row["expires_at"], current)

        if is_expired and remaining > 0.0:
            expired_ids.append(row["id"])
            remaining = 0.0

        if not is_expired and remaining > 0.0:
            active_total += remaining
            if days_left <= EXPIRING_SOON_DAYS:
                expiring_soon += remaining

        batch_items.append(
            CUBatchOut(
                id=row["id"],
                granted_cu=round(float(row["granted_cu"]), 4),
                remaining_cu=round(remaining, 4),
                granted_at=row["granted_at"],
                expires_at=row["expires_at"],
                days_left=max(0, days_left) if not is_expired else 0,
                note=row["note"] or "",
            )
        )

    if expired_ids:
        placeholders = ",".join("?" for _ in expired_ids)
        conn.execute(
            f"UPDATE cu_batches SET remaining_cu = 0.0 WHERE id IN ({placeholders})",
            expired_ids,
        )

    active_total = round(active_total, 4)
    expiring_soon = round(expiring_soon, 4)

    # 若批次与账号表余额存在偏差，同步更新 accounts.cu_balance 保持一致性
    conn.execute(
        """
        UPDATE accounts
        SET cu_balance = ?, updated_at = ?
        WHERE id = ? AND ABS(cu_balance - ?) > 0.0001
        """,
        (active_total, now_iso, account_id, active_total),
    )

    return active_total, expiring_soon, batch_items


def add_cu_batch(
    account_id: str,
    granted_cu: float,
    valid_days: int = 90,
    note: str = "新增算力充值包",
    granted_at: Optional[datetime] = None,
) -> CUBatchOut:
    """为指定账号追加一笔带有效期的计算单元批次并更新账号总额。"""
    if granted_cu <= 0:
        raise ValueError("新增计算单元数量必须大于 0")
    if valid_days < 1 or valid_days > 365:
        raise ValueError("计算单元有效天数必须在 1 至 365 天之间")

    now = granted_at or utc_now()
    granted_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_dt = now + timedelta(days=valid_days)
    expires_iso = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    batch_id = f"batch-{uuid.uuid4().hex[:10]}"

    with db_session() as conn:
        acc = conn.execute(
            "SELECT id, cu_balance, cu_total_granted FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        if not acc:
            raise KeyError(f"未找到账号：{account_id}")

        # 若账号此前有裸余额但尚无批次记录，先补齐一笔继承批次避免重算丢失原余额
        existing_cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM cu_batches WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if existing_cnt and int(existing_cnt["cnt"]) == 0 and float(acc["cu_balance"]) > 0.0:
            legacy_id = f"batch-{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO cu_batches (id, account_id, granted_cu, remaining_cu, granted_at, expires_at, note)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    legacy_id,
                    account_id,
                    round(float(acc["cu_balance"]), 4),
                    round(float(acc["cu_balance"]), 4),
                    granted_iso,
                    (now + timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "初始余额结转批次",
                ),
            )

        conn.execute(
            """
            INSERT INTO cu_batches (id, account_id, granted_cu, remaining_cu, granted_at, expires_at, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                account_id,
                round(granted_cu, 4),
                round(granted_cu, 4),
                granted_iso,
                expires_iso,
                note.strip() or "新增算力充值包",
            ),
        )
        new_total_granted = round(float(acc["cu_total_granted"]) + granted_cu, 4)
        conn.execute(
            "UPDATE accounts SET cu_total_granted = ?, updated_at = ? WHERE id = ?",
            (new_total_granted, utc_now_iso(), account_id),
        )
        sync_account_cu_from_batches(conn, account_id)

    return CUBatchOut(
        id=batch_id,
        granted_cu=round(granted_cu, 4),
        remaining_cu=round(granted_cu, 4),
        granted_at=granted_iso,
        expires_at=expires_iso,
        days_left=valid_days,
        note=note.strip() or "新增算力充值包",
    )


def deduct_cu_fifo(
    conn: sqlite3.Connection,
    account_id: str,
    amount: float,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """按 90 天先进先出（最先到期优先扣减）策略冲销账号计算单元。

    返回实际扣减额度、剩余余额以及本次逐批扣减明细，确保过期批次不会被误扣。
    """
    if amount <= 0:
        balance, _, _ = sync_account_cu_from_batches(conn, account_id, now=now)
        return {"requested_cu": 0.0, "deducted_cu": 0.0, "remaining_balance": balance, "batch_deductions": []}

    current = now or utc_now()
    now_iso = current.strftime("%Y-%m-%dT%H:%M:%SZ")

    # 先清理过期批次
    sync_account_cu_from_batches(conn, account_id, now=current)

    rows = conn.execute(
        """
        SELECT id, remaining_cu, expires_at
        FROM cu_batches
        WHERE account_id = ? AND remaining_cu > 0
        ORDER BY expires_at ASC, granted_at ASC
        """,
        (account_id,),
    ).fetchall()

    to_deduct = round(float(amount), 4)
    deducted_total = 0.0
    batch_deductions: List[Dict[str, Any]] = []

    if rows:
        for row in rows:
            if to_deduct <= 0.00001:
                break
            exp_dt = parse_iso_utc(row["expires_at"])
            if exp_dt is not None and exp_dt <= current:
                continue
            avail = float(row["remaining_cu"])
            take = min(avail, to_deduct)
            new_rem = round(max(0.0, avail - take), 4)
            conn.execute(
                "UPDATE cu_batches SET remaining_cu = ? WHERE id = ?",
                (new_rem, row["id"]),
            )
            deducted_total += take
            to_deduct = round(max(0.0, to_deduct - take), 4)
            batch_deductions.append(
                {
                    "batch_id": row["id"],
                    "deducted_cu": round(take, 4),
                    "remaining_cu": new_rem,
                    "expires_at": row["expires_at"],
                }
            )
        new_balance, _, _ = sync_account_cu_from_batches(conn, account_id, now=current)
    else:
        # 兼容未建批次的直接余额账号
        acc = conn.execute(
            "SELECT cu_balance FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        cur_bal = float(acc["cu_balance"]) if acc else 0.0
        deducted_total = min(cur_bal, to_deduct)
        new_balance = round(max(0.0, cur_bal - deducted_total), 4)
        conn.execute(
            "UPDATE accounts SET cu_balance = ?, updated_at = ? WHERE id = ?",
            (new_balance, now_iso, account_id),
        )

    return {
        "requested_cu": round(float(amount), 4),
        "deducted_cu": round(deducted_total, 4),
        "remaining_balance": round(new_balance, 4),
        "batch_deductions": batch_deductions,
    }


def record_cu_consumption(
    account_id: Optional[str],
    account_alias: str,
    node_id: Optional[str],
    gpu_type: str,
    duration_minutes: float,
    cu_consumed: float,
    mode: Optional[str] = None,
    note: str = "",
    deduct_balance: bool = True,
) -> LedgerRecordOut:
    """持久化一条算力消耗账单流水，并可选按 FIFO 扣减对应账号计算单元余额。"""
    effective_mode = mode or get_runtime_mode()
    record_id = f"led-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    actual_cu = round(max(0.0, float(cu_consumed)), 4)
    actual_minutes = round(max(0.0, float(duration_minutes)), 2)

    with db_session() as conn:
        alias = account_alias
        if account_id:
            if not alias:
                acc_row = conn.execute(
                    "SELECT alias FROM accounts WHERE id = ?",
                    (account_id,),
                ).fetchone()
                alias = acc_row["alias"] if acc_row else account_id
            if deduct_balance and actual_cu > 0:
                deduct_cu_fifo(conn, account_id, actual_cu)

        conn.execute(
            """
            INSERT INTO ledger_records (
                id, account_id, account_alias, node_id, gpu_type,
                duration_minutes, cu_consumed, mode, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                account_id,
                alias or "自有显卡节点",
                node_id,
                gpu_type,
                actual_minutes,
                actual_cu,
                effective_mode,
                note,
                now_iso,
            ),
        )

    return LedgerRecordOut(
        id=record_id,
        account_id=account_id,
        account_alias=alias or "自有显卡节点",
        node_id=node_id,
        gpu_type=gpu_type,
        duration_minutes=actual_minutes,
        cu_consumed=actual_cu,
        mode=effective_mode,  # type: ignore[arg-type]
        note=note,
        created_at=now_iso,
    )


def recalculate_account_burn_rate(conn: sqlite3.Connection, account_id: str) -> float:
    """根据当前账号名下处于运行或热池状态的协作笔记本节点重算实时每小时燃烧速率。"""
    row = conn.execute(
        """
        SELECT COALESCE(SUM(cu_per_hour), 0.0) AS total_rate
        FROM pool_nodes
        WHERE account_id = ? AND source_type = 'colab' AND status IN ('running', 'warm', 'orphan')
        """,
        (account_id,),
    ).fetchone()
    rate = round(float(row["total_rate"]) if row else 0.0, 2)
    conn.execute(
        "UPDATE accounts SET burn_rate_per_hour = ?, updated_at = ? WHERE id = ?",
        (rate, utc_now_iso(), account_id),
    )
    return rate


def list_ledger_records(
    account_id: Optional[str] = None,
    gpu_type: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> Dict[str, Any]:
    """分页查询算力账单消耗明细。"""
    clauses: List[str] = []
    params: List[Any] = []
    if account_id:
        clauses.append("account_id = ?")
        params.append(account_id)
    if gpu_type:
        clauses.append("gpu_type = ?")
        params.append(gpu_type)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(limit, 500))
    safe_offset = max(0, offset)

    with db_session() as conn:
        total_row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM ledger_records {where_sql}",
            params,
        ).fetchone()
        rows = conn.execute(
            f"""
            SELECT id, account_id, account_alias, node_id, gpu_type,
                   duration_minutes, cu_consumed, mode, note, created_at
            FROM ledger_records
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, safe_limit, safe_offset],
        ).fetchall()

    items = [
        LedgerRecordOut(
            id=row["id"],
            account_id=row["account_id"],
            account_alias=row["account_alias"],
            node_id=row["node_id"],
            gpu_type=row["gpu_type"],
            duration_minutes=round(float(row["duration_minutes"]), 2),
            cu_consumed=round(float(row["cu_consumed"]), 4),
            mode=row["mode"],
            note=row["note"] or "",
            created_at=row["created_at"],
        )
        for row in rows
    ]
    return {
        "mode": get_runtime_mode(),
        "items": items,
        "total": int(total_row["cnt"]) if total_row else 0,
    }


def get_ledger_summary(days: int = 30) -> Dict[str, Any]:
    """构建账单总览、燃烧速率、续航预测、按账号/按显卡聚合及近 N 日消费趋势。"""
    window_days = max(1, min(days, 365))
    now = utc_now()
    cutoff_iso = (now - timedelta(days=window_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    today_prefix = now.strftime("%Y-%m-%d")
    mode = get_runtime_mode()

    with db_session() as conn:
        # 先对全部账号同步一次 90 天批次，保证汇总余额与即将到期额度完全准确
        acc_rows = conn.execute(
            "SELECT id, alias, burn_rate_per_hour, status, role FROM accounts ORDER BY created_at ASC"
        ).fetchall()
        total_balance = 0.0
        total_expiring_soon = 0.0
        total_burn_rate = 0.0
        for acc in acc_rows:
            bal, exp_soon, _ = sync_account_cu_from_batches(conn, acc["id"], now=now)
            total_balance += bal
            total_expiring_soon += exp_soon
            if acc["status"] != "frozen":
                total_burn_rate += float(acc["burn_rate_per_hour"] or 0.0)

        # 统计时间窗口内总消耗
        spent_row = conn.execute(
            """
            SELECT COALESCE(SUM(cu_consumed), 0.0) AS total_spent
            FROM ledger_records
            WHERE created_at >= ?
            """,
            (cutoff_iso,),
        ).fetchone()
        total_cu_spent = round(float(spent_row["total_spent"]) if spent_row else 0.0, 4)

        # 统计今日累计消耗
        today_row = conn.execute(
            """
            SELECT COALESCE(SUM(cu_consumed), 0.0) AS today_spent
            FROM ledger_records
            WHERE substr(created_at, 1, 10) = ?
            """,
            (today_prefix,),
        ).fetchone()
        today_cu_spent = round(float(today_row["today_spent"]) if today_row else 0.0, 4)

        # 按账号分组消耗统计
        by_acc_rows = conn.execute(
            """
            SELECT COALESCE(account_id, 'ssh-local') AS account_id,
                   COALESCE(NULLIF(account_alias, ''), '自有显卡节点') AS account_alias,
                   COUNT(*) AS sessions,
                   COALESCE(SUM(duration_minutes), 0.0) AS total_minutes,
                   COALESCE(SUM(cu_consumed), 0.0) AS total_cu
            FROM ledger_records
            WHERE created_at >= ?
            GROUP BY COALESCE(account_id, 'ssh-local'), COALESCE(NULLIF(account_alias, ''), '自有显卡节点')
            ORDER BY total_cu DESC
            """,
            (cutoff_iso,),
        ).fetchall()

        # 按显卡档位分组消耗统计
        by_gpu_rows = conn.execute(
            """
            SELECT gpu_type,
                   COUNT(*) AS sessions,
                   COALESCE(SUM(duration_minutes), 0.0) AS total_minutes,
                   COALESCE(SUM(cu_consumed), 0.0) AS total_cu
            FROM ledger_records
            WHERE created_at >= ?
            GROUP BY gpu_type
            ORDER BY total_cu DESC
            """,
            (cutoff_iso,),
        ).fetchall()

        # 按日趋势统计
        daily_rows = conn.execute(
            """
            SELECT substr(created_at, 1, 10) AS day,
                   COUNT(*) AS sessions,
                   COALESCE(SUM(duration_minutes), 0.0) AS total_minutes,
                   COALESCE(SUM(cu_consumed), 0.0) AS total_cu
            FROM ledger_records
            WHERE created_at >= ?
            GROUP BY substr(created_at, 1, 10)
            ORDER BY day ASC
            """,
            (cutoff_iso,),
        ).fetchall()

        # 最近 20 条账单记录
        recent_rows = conn.execute(
            """
            SELECT id, account_id, account_alias, node_id, gpu_type,
                   duration_minutes, cu_consumed, mode, note, created_at
            FROM ledger_records
            ORDER BY created_at DESC
            LIMIT 20
            """
        ).fetchall()

    total_balance = round(total_balance, 2)
    total_expiring_soon = round(total_expiring_soon, 2)
    total_burn_rate = round(total_burn_rate, 2)
    estimated_hours = (
        round(total_balance / total_burn_rate, 1) if total_burn_rate > 0.001 else None
    )

    by_account = [
        {
            "account_id": row["account_id"],
            "account_alias": row["account_alias"],
            "sessions": int(row["sessions"]),
            "duration_minutes": round(float(row["total_minutes"]), 2),
            "cu_consumed": round(float(row["total_cu"]), 4),
        }
        for row in by_acc_rows
    ]

    by_gpu = [
        {
            "gpu_type": row["gpu_type"],
            "sessions": int(row["sessions"]),
            "duration_minutes": round(float(row["total_minutes"]), 2),
            "cu_consumed": round(float(row["total_cu"]), 4),
        }
        for row in by_gpu_rows
    ]

    # 补全最近 7 天（或查询范围最多 30 天）连续日期轴，方便前端直接绘制趋势曲线
    daily_map = {
        row["day"]: {
            "date": row["day"],
            "sessions": int(row["sessions"]),
            "duration_minutes": round(float(row["total_minutes"]), 2),
            "cu_consumed": round(float(row["total_cu"]), 4),
        }
        for row in daily_rows
    }
    chart_days = min(window_days, 30)
    daily_trend: List[Dict[str, Any]] = []
    for offset_day in range(chart_days - 1, -1, -1):
        day_str = (now - timedelta(days=offset_day)).strftime("%Y-%m-%d")
        daily_trend.append(
            daily_map.get(
                day_str,
                {"date": day_str, "sessions": 0, "duration_minutes": 0.0, "cu_consumed": 0.0},
            )
        )

    recent_records = [
        LedgerRecordOut(
            id=row["id"],
            account_id=row["account_id"],
            account_alias=row["account_alias"],
            node_id=row["node_id"],
            gpu_type=row["gpu_type"],
            duration_minutes=round(float(row["duration_minutes"]), 2),
            cu_consumed=round(float(row["cu_consumed"]), 4),
            mode=row["mode"],
            note=row["note"] or "",
            created_at=row["created_at"],
        )
        for row in recent_rows
    ]

    return {
        "mode": mode,
        "total_cu_balance": total_balance,
        "total_cu_spent": round(total_cu_spent, 2),
        "today_cu_spent": round(today_cu_spent, 2),
        "burn_rate_per_hour": total_burn_rate,
        "estimated_hours_remaining": estimated_hours,
        "expiring_soon_cu": total_expiring_soon,
        "by_account": by_account,
        "by_gpu": by_gpu,
        "daily_trend": daily_trend,
        "recent_records": recent_records,
    }


def export_ledger_csv_bytes(
    account_id: Optional[str] = None,
    gpu_type: Optional[str] = None,
) -> bytes:
    """导出带 UTF-8 字节序标记（BOM）的简体中文账单表格字节流。"""
    clauses: List[str] = []
    params: List[Any] = []
    if account_id:
        clauses.append("account_id = ?")
        params.append(account_id)
    if gpu_type:
        clauses.append("gpu_type = ?")
        params.append(gpu_type)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT id, created_at, account_alias, node_id, gpu_type,
                   duration_minutes, cu_consumed, mode, note
            FROM ledger_records
            {where_sql}
            ORDER BY created_at DESC
            """,
            params,
        ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "记录编号",
            "时间",
            "账号别名",
            "节点编号",
            "显卡档位",
            "时长分钟",
            "消耗计算单元",
            "运行模式",
            "备注",
        ]
    )
    for row in rows:
        mode_label = "仿真演练" if row["mode"] == "simulation" else "真实云端"
        writer.writerow(
            [
                row["id"],
                row["created_at"],
                row["account_alias"] or "",
                row["node_id"] or "",
                row["gpu_type"],
                f"{float(row['duration_minutes']):.2f}",
                f"{float(row['cu_consumed']):.4f}",
                mode_label,
                row["note"] or "",
            ]
        )

    # 添加 UTF-8 BOM（\ufeff），确保 Excel/WPS 等常见电子表格软件双击打开中文表头零乱码
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
