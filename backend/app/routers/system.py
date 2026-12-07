# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）系统设置、审计日志、告警钩子与脱敏配置备份路由模块。"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app import __version__
from app.database import (
    db_session,
    get_runtime_mode,
    get_setting,
    set_runtime_mode,
    set_setting,
    write_audit_log,
)
from app.models import AuditLogOut, SystemSettingsUpdate, WebhookTestRequest
from app.security import encrypt_secret, mask_email, mask_proxy_url, require_auth, utc_now_iso
from app.services import webhook as webhook_service

router = APIRouter(tags=["系统设置与审计"])

VALID_ROUTING_STRATEGIES = frozenset(
    {"round_robin", "lowest_latency", "lowest_cost", "highest_balance", "failover"}
)


def _build_settings_response() -> Dict[str, Any]:
    """组装对外安全的系统全局设置响应体（严禁回传代理明文口令与钩子密钥）。"""
    mode = get_runtime_mode()
    privacy_default = bool(get_setting("privacy_mask_default", False))
    site_title = str(get_setting("site_title", "星穹算力台") or "星穹算力台")
    proxy_masked = get_setting("default_proxy_masked", None)
    if proxy_masked is None:
        raw_proxy = str(get_setting("default_proxy", "") or "")
        proxy_masked = mask_proxy_url(raw_proxy) if raw_proxy else ""
    stored_webhooks = get_setting("webhooks", [])
    return {
        "mode": mode,
        "privacy_mask_default": privacy_default,
        "site_title": site_title,
        "default_proxy_masked": proxy_masked or "",
        "has_default_proxy": bool(proxy_masked),
        "webhooks": webhook_service.sanitize_webhooks_for_output(stored_webhooks),
    }


# ======================== 审计日志分页检索 ========================
@router.get("/api/audit/logs")
def get_audit_logs(
    action: Optional[str] = Query(default=None),
    actor: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """按动作类型、操作人分页倒序检索全系统安全与操作审计日志。"""
    clauses: List[str] = []
    params: List[Any] = []
    if action and action.strip():
        clauses.append("action LIKE ?")
        params.append(f"%{action.strip()}%")
    if actor and actor.strip():
        clauses.append("actor = ?")
        params.append(actor.strip())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session() as conn:
        total_row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM audit_logs {where_sql}",
            params,
        ).fetchone()
        rows = conn.execute(
            f"""
            SELECT id, actor, action, resource, status, detail, metadata_json, created_at
            FROM audit_logs
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

    items = [
        AuditLogOut(
            id=r["id"],
            actor=r["actor"],
            action=r["action"],
            resource=r["resource"],
            status=r["status"],
            detail=r["detail"],
            metadata=json.loads(r["metadata_json"] or "{}"),
            created_at=r["created_at"],
        )
        for r in rows
    ]
    return {"items": items, "total": int(total_row["cnt"]) if total_row else len(items)}


# ======================== 系统全局设置与告警测试 ========================
@router.get("/api/system/settings")
def read_system_settings(_auth_ctx: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    """读取运行模式、隐私打码默认开关、全局代理掩码与通知钩子配置。"""
    return _build_settings_response()


@router.put("/api/system/settings")
def update_system_settings(
    req: SystemSettingsUpdate,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """更新系统全局设置（支持运行模式切换、隐私打码与多渠道通知钩子配置）。"""
    changed: List[str] = []

    if req.mode is not None:
        set_runtime_mode(req.mode)
        changed.append(f"运行模式={req.mode}")

    if req.privacy_mask_default is not None:
        set_setting("privacy_mask_default", bool(req.privacy_mask_default))
        changed.append(f"默认隐私打码={bool(req.privacy_mask_default)}")

    if req.site_title is not None:
        set_setting("site_title", req.site_title.strip())
        changed.append(f"站点标题={req.site_title.strip()}")

    if req.default_proxy is not None:
        raw_proxy = req.default_proxy.strip()
        if raw_proxy:
            set_setting("default_proxy_encrypted", encrypt_secret(raw_proxy))
            set_setting("default_proxy_masked", mask_proxy_url(raw_proxy) or "")
            set_setting("default_proxy", "")
            changed.append("默认代理已更新（已加密存储）")
        else:
            set_setting("default_proxy_encrypted", "")
            set_setting("default_proxy_masked", "")
            set_setting("default_proxy", "")
            changed.append("已清空默认代理")

    if req.webhooks is not None:
        existing = get_setting("webhooks", [])
        prepared = webhook_service.prepare_webhooks_for_storage(req.webhooks, existing)
        set_setting("webhooks", prepared)
        changed.append(f"通知钩子数量={len(prepared)}")

    write_audit_log(
        action="system.settings_update",
        resource="system_settings",
        detail=f"更新系统全局设置：{'; '.join(changed) if changed else '无字段变更'}",
        actor=auth_ctx.get("actor", "admin"),
    )
    return _build_settings_response()


@router.post("/api/system/webhooks/test")
async def test_webhook_endpoint(
    req: WebhookTestRequest,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """一键发送通知钩子测试告警（仿真模式走本地可控 HMAC-SHA256 验签）。"""
    return await webhook_service.send_test_webhook(req, actor=auth_ctx.get("actor", "admin"))


# ======================== 脱敏配置备份导出与恢复校验 ========================
@router.get("/api/system/backup/export")
def export_redacted_backup(auth_ctx: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    """导出严格脱敏的系统配置快照（严禁包含任何凭据、密码、私钥、令牌或密文）。"""
    settings_view = _build_settings_response()
    # 备份内进一步剥离通知钩子的已脱敏掩码外所有凭据关联
    safe_webhooks = [
        {
            "id": wh["id"],
            "name": wh["name"],
            "channel": wh["channel"],
            "url": wh["url"],
            "enabled": wh["enabled"],
            "events": wh["events"],
            "has_secret": wh["has_secret"],
        }
        for wh in settings_view["webhooks"]
    ]
    safe_settings = {
        "mode": settings_view["mode"],
        "privacy_mask_default": settings_view["privacy_mask_default"],
        "site_title": settings_view["site_title"],
        "default_proxy_masked": settings_view["default_proxy_masked"],
        "webhooks": safe_webhooks,
    }

    with db_session() as conn:
        guard_row = conn.execute(
            """
            SELECT warm_pool_ttl_minutes, idle_shutdown_minutes, session_cu_limit,
                   daily_cu_limit, low_balance_threshold, orphan_scan_interval_seconds,
                   auto_shutdown_enabled, enforce_double_check_stop
            FROM guard_policies WHERE id = 1
            """
        ).fetchone()
        gw_row = conn.execute(
            """
            SELECT routing_strategy, circuit_breaker_threshold,
                   circuit_breaker_cooldown_seconds, max_retries, timeout_seconds
            FROM gateway_config WHERE id = 1
            """
        ).fetchone()
        recipe_rows = conn.execute(
            """
            SELECT id, name, category, description, default_gpu,
                   estimated_vram_gb, estimated_disk_gb, workflow_json, extracted_params_json
            FROM recipes WHERE builtin = 0
            ORDER BY created_at DESC
            """
        ).fetchall()
        acc_rows = conn.execute(
            """
            SELECT id, alias, email, tier, role, status, proxy_url_masked,
                   CASE WHEN credentials_encrypted != '' THEN 1 ELSE 0 END AS has_credentials
            FROM accounts ORDER BY created_at ASC
            """
        ).fetchall()

    guard_policy = (
        {
            "warm_pool_ttl_minutes": int(guard_row["warm_pool_ttl_minutes"]),
            "idle_shutdown_minutes": int(guard_row["idle_shutdown_minutes"]),
            "session_cu_limit": float(guard_row["session_cu_limit"]),
            "daily_cu_limit": float(guard_row["daily_cu_limit"]),
            "low_balance_threshold": float(guard_row["low_balance_threshold"]),
            "orphan_scan_interval_seconds": int(guard_row["orphan_scan_interval_seconds"]),
            "auto_shutdown_enabled": bool(int(guard_row["auto_shutdown_enabled"]) == 1),
            "enforce_double_check_stop": bool(int(guard_row["enforce_double_check_stop"]) == 1),
        }
        if guard_row
        else {}
    )
    gateway_config = dict(gw_row) if gw_row else {}
    custom_recipes = [
        {
            "id": r["id"],
            "name": r["name"],
            "category": r["category"],
            "description": r["description"],
            "default_gpu": r["default_gpu"],
            "estimated_vram_gb": float(r["estimated_vram_gb"]),
            "estimated_disk_gb": float(r["estimated_disk_gb"]),
            "workflow_json": json.loads(r["workflow_json"] or "{}"),
            "extracted_params": json.loads(r["extracted_params_json"] or "[]"),
        }
        for r in recipe_rows
    ]
    accounts_summary = [
        {
            "id": a["id"],
            "alias": a["alias"],
            "email_masked": mask_email(a["email"]),
            "tier": a["tier"],
            "role": a["role"],
            "status": a["status"],
            "proxy_url_masked": a["proxy_url_masked"],
            "has_credentials": bool(int(a["has_credentials"]) == 1),
        }
        for a in acc_rows
    ]

    write_audit_log(
        action="system.backup_export",
        resource="system_backup",
        detail=f"导出脱敏系统配置快照（自定义配方 {len(custom_recipes)} 个，账号摘要 {len(accounts_summary)} 条）",
        actor=auth_ctx.get("actor", "admin"),
    )
    return {
        "exported_at": utc_now_iso(),
        "version": __version__,
        "redacted": True,
        "settings": safe_settings,
        "guard_policy": guard_policy,
        "gateway_config": gateway_config,
        "custom_recipes": custom_recipes,
        "accounts_summary": accounts_summary,
    }


@router.post("/api/system/backup/import")
def import_redacted_backup(
    snapshot: Dict[str, Any],
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """校验并恢复脱敏配置快照中的全局设置、成本守卫、网关路由与自定义配方。"""
    if not isinstance(snapshot, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="备份快照必须为 JSON 对象")

    if snapshot.get("redacted") is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="为防范明文凭据意外导入，仅接受 redacted=true 的脱敏配置快照",
        )

    restored_sections: List[str] = []
    now_iso = utc_now_iso()

    # 1. 恢复系统全局基础设置
    settings_part = snapshot.get("settings")
    if isinstance(settings_part, dict):
        if "mode" in settings_part:
            mode_val = str(settings_part["mode"]).strip().lower()
            if mode_val not in {"simulation", "live"}:
                raise HTTPException(status_code=400, detail=f"快照中的运行模式不合法：{mode_val}")
            set_runtime_mode(mode_val)
        if "privacy_mask_default" in settings_part:
            set_setting("privacy_mask_default", bool(settings_part["privacy_mask_default"]))
        if "site_title" in settings_part and str(settings_part["site_title"]).strip():
            set_setting("site_title", str(settings_part["site_title"]).strip()[:60])
        restored_sections.append("settings")

    # 2. 恢复成本守卫策略
    guard_part = snapshot.get("guard_policy")
    if isinstance(guard_part, dict) and guard_part:
        warm_ttl = int(guard_part.get("warm_pool_ttl_minutes", 20))
        idle_min = int(guard_part.get("idle_shutdown_minutes", 15))
        sess_lim = float(guard_part.get("session_cu_limit", 25.0))
        daily_lim = float(guard_part.get("daily_cu_limit", 100.0))
        low_bal = float(guard_part.get("low_balance_threshold", 15.0))
        orphan_int = int(guard_part.get("orphan_scan_interval_seconds", 300))
        if warm_ttl < 1 or idle_min < 1 or sess_lim <= 0 or daily_lim <= 0 or low_bal < 0 or orphan_int < 15:
            raise HTTPException(status_code=400, detail="快照中的成本守卫数值参数超出合法范围")
        with db_session() as conn:
            conn.execute(
                """
                UPDATE guard_policies
                SET warm_pool_ttl_minutes = ?, idle_shutdown_minutes = ?, session_cu_limit = ?,
                    daily_cu_limit = ?, low_balance_threshold = ?, orphan_scan_interval_seconds = ?,
                    auto_shutdown_enabled = ?, enforce_double_check_stop = ?, updated_at = ?
                WHERE id = 1
                """,
                (
                    warm_ttl,
                    idle_min,
                    sess_lim,
                    daily_lim,
                    low_bal,
                    orphan_int,
                    1 if guard_part.get("auto_shutdown_enabled", True) else 0,
                    1 if guard_part.get("enforce_double_check_stop", True) else 0,
                    now_iso,
                ),
            )
        restored_sections.append("guard_policy")

    # 3. 恢复统一网关路由与熔断参数
    gw_part = snapshot.get("gateway_config")
    if isinstance(gw_part, dict) and gw_part:
        strategy = str(gw_part.get("routing_strategy", "lowest_latency"))
        if strategy not in VALID_ROUTING_STRATEGIES:
            raise HTTPException(status_code=400, detail=f"快照中的网关路由策略不受支持：{strategy}")
        cb_th = int(gw_part.get("circuit_breaker_threshold", 3))
        cb_cd = int(gw_part.get("circuit_breaker_cooldown_seconds", 60))
        retries = int(gw_part.get("max_retries", 2))
        timeout = int(gw_part.get("timeout_seconds", 60))
        if cb_th < 1 or cb_cd < 5 or retries < 0 or timeout < 5:
            raise HTTPException(status_code=400, detail="快照中的网关熔断或重试参数超出合法范围")
        with db_session() as conn:
            conn.execute(
                """
                UPDATE gateway_config
                SET routing_strategy = ?, circuit_breaker_threshold = ?,
                    circuit_breaker_cooldown_seconds = ?, max_retries = ?,
                    timeout_seconds = ?, updated_at = ?
                WHERE id = 1
                """,
                (strategy, cb_th, cb_cd, retries, timeout, now_iso),
            )
        restored_sections.append("gateway_config")

    # 4. 恢复自定义配方
    recipes_part = snapshot.get("custom_recipes")
    if isinstance(recipes_part, list):
        with db_session() as conn:
            for item in recipes_part:
                if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
                    raise HTTPException(status_code=400, detail="快照中的自定义配方缺少必填编号或名称")
                conn.execute(
                    """
                    INSERT INTO recipes (
                        id, name, category, description, builtin, default_gpu,
                        estimated_vram_gb, estimated_disk_gb, workflow_json,
                        extracted_params_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        category = excluded.category,
                        description = excluded.description,
                        default_gpu = excluded.default_gpu,
                        estimated_vram_gb = excluded.estimated_vram_gb,
                        estimated_disk_gb = excluded.estimated_disk_gb,
                        workflow_json = excluded.workflow_json,
                        extracted_params_json = excluded.extracted_params_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        str(item["id"]),
                        str(item["name"]),
                        str(item.get("category") or "custom"),
                        str(item.get("description") or "从备份快照恢复的自定义配方"),
                        str(item.get("default_gpu") or "L4"),
                        float(item.get("estimated_vram_gb") or 14.0),
                        float(item.get("estimated_disk_gb") or 28.0),
                        json.dumps(item.get("workflow_json") or {}, ensure_ascii=False),
                        json.dumps(item.get("extracted_params") or [], ensure_ascii=False),
                        now_iso,
                        now_iso,
                    ),
                )
        restored_sections.append("custom_recipes")

    if not restored_sections:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="备份快照中未发现任何可恢复的配置节（settings / guard_policy / gateway_config / custom_recipes）",
        )

    write_audit_log(
        action="system.backup_import",
        resource="system_backup",
        detail=f"完成脱敏配置快照校验与恢复，已恢复分节：{', '.join(restored_sections)}",
        actor=auth_ctx.get("actor", "admin"),
    )
    return {
        "ok": True,
        "restored_sections": restored_sections,
        "message": "脱敏配置已校验并恢复",
    }
