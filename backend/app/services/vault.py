# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）多账号无头安全保险库服务。

核心特性：
1. 免桌面钥匙串的独立加密文件凭据库（vault/account_<id>.enc，0600 隔离权限语义）+ 数据库密文双保险；
2. 网页三步 PKCE（带证明密钥的代码交换）开放授权流程：生成授权链接、防重放 state 校验、支持直接粘贴完整回调链接自动抽取 code；
3. 本地已有授权 JSON 导入、账号别名/订阅档位/存算分离角色配置、冻结与解冻（冻结态彻底阻断所有云端 API 与抢卡探测）；
4. 每账号独立出口代理通道（HTTP/HTTPS/SOCKS5 校验、密码脱敏展示与连通性自检）；
5. 单号限流冷却时间隔离管理与实时 OAuth2 访问令牌解密/刷新。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import (
    AccountCreate,
    AccountImportRequest,
    AccountOut,
    AccountUpdate,
    PKCECallbackRequest,
    PKCEStartRequest,
    PKCEStartResponse,
)
from app.security import (
    decrypt_json_payload,
    decrypt_secret,
    delete_vault_file,
    encrypt_json_payload,
    encrypt_secret,
    load_vault_file,
    mask_proxy_url,
    save_vault_file,
    utc_now,
    utc_now_iso,
)
from app.services.quota_ledger import (
    add_cu_batch,
    parse_iso_utc,
    sync_account_cu_from_batches,
)

# 允许的代理协议清单
ALLOWED_PROXY_SCHEMES = {"http", "https", "socks5", "socks5h"}

# Google 开放授权默认公开端点（live 模式下可通过环境变量覆写客户端标识与回调地址）
DEFAULT_GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
DEFAULT_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
DEFAULT_GOOGLE_REDIRECT_URI = "http://127.0.0.1:8765/api/accounts/oauth/callback"
DEFAULT_GOOGLE_SCOPES = (
    "openid email profile "
    "https://www.googleapis.com/auth/colaboratory "
    "https://www.googleapis.com/auth/drive.file"
)


class AccountNotFoundError(KeyError):
    """指定账号不存在异常。"""


class AccountFrozenError(PermissionError):
    """账号已被冻结，阻断全部云端接口与抢卡操作。"""


def validate_proxy_url(proxy_url: Optional[str]) -> Optional[str]:
    """校验并规范化单账号独立出口代理地址（支持 HTTP/HTTPS/SOCKS5）。"""
    if proxy_url is None:
        return None
    cleaned = proxy_url.strip()
    if not cleaned:
        return None
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_PROXY_SCHEMES:
        raise ValueError("代理协议仅支持 http、https、socks5 或 socks5h")
    if not parsed.hostname:
        raise ValueError("代理地址缺少有效主机名")
    if parsed.port is not None and not (1 <= parsed.port <= 65535):
        raise ValueError("代理端口必须在 1 至 65535 之间")
    return cleaned


def _validate_storage_binding(
    conn: sqlite3.Connection,
    storage_account_id: Optional[str],
    self_account_id: Optional[str] = None,
) -> Optional[str]:
    """校确存算分离绑定的存储账号存在且不构成自环。"""
    if not storage_account_id or not storage_account_id.strip():
        return None
    target_id = storage_account_id.strip()
    if self_account_id and target_id == self_account_id:
        raise ValueError("存算分离模式下，计算号不能绑定自身作为独立存储号")
    row = conn.execute(
        "SELECT id, role FROM accounts WHERE id = ?",
        (target_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"绑定的存储账号不存在：{target_id}")
    return target_id


def _row_to_account_out(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    now: Optional[datetime] = None,
) -> AccountOut:
    """将数据库记录组装为对外安全视图（自动清理过期批次并更新冷却状态）。"""
    current = now or utc_now()
    balance, expiring_soon, batches = sync_account_cu_from_batches(conn, row["id"], now=current)

    status_val = str(row["status"])
    cooldown_until = row["cooldown_until"]
    # 若账号处于冷却状态且冷却截止时间已过，自动恢复为活跃状态
    if status_val == "cooldown" and cooldown_until:
        cd_dt = parse_iso_utc(cooldown_until)
        if cd_dt is not None and cd_dt <= current:
            status_val = "active"
            cooldown_until = None
            conn.execute(
                "UPDATE accounts SET status = 'active', cooldown_until = NULL, updated_at = ? WHERE id = ?",
                (current.strftime("%Y-%m-%dT%H:%M:%SZ"), row["id"]),
            )
    elif status_val != "frozen" and cooldown_until:
        cd_dt = parse_iso_utc(cooldown_until)
        if cd_dt is not None and cd_dt <= current:
            cooldown_until = None
            conn.execute(
                "UPDATE accounts SET cooldown_until = NULL, updated_at = ? WHERE id = ?",
                (current.strftime("%Y-%m-%dT%H:%M:%SZ"), row["id"]),
            )

    burn_rate = round(float(row["burn_rate_per_hour"] or 0.0), 2)
    est_hours = round(balance / burn_rate, 1) if burn_rate > 0.001 else None

    # 判断是否已落盘加密凭据（数据库密文或独立保险库文件存在任一即视为有凭据）
    has_creds = bool(row["credentials_encrypted"]) or (
        load_vault_file("account", row["id"]) is not None
    )

    return AccountOut(
        id=row["id"],
        alias=row["alias"],
        email=row["email"],
        tier=row["tier"],
        role=row["role"],
        storage_account_id=row["storage_account_id"],
        status=status_val,  # type: ignore[arg-type]
        proxy_url_masked=row["proxy_url_masked"],
        has_proxy=bool(row["proxy_encrypted"]),
        has_credentials=has_creds,
        cu_balance=round(balance, 2),
        cu_total_granted=round(float(row["cu_total_granted"] or 0.0), 2),
        burn_rate_per_hour=burn_rate,
        estimated_hours_remaining=est_hours,
        expiring_soon_cu=round(expiring_soon, 2),
        cooldown_until=cooldown_until,
        last_error=row["last_error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        cu_batches=batches,
    )


def list_accounts(
    status: Optional[str] = None,
    tier: Optional[str] = None,
    role: Optional[str] = None,
) -> Dict[str, Any]:
    """查询多账号保险库列表及全池额度、燃烧率与续航汇总。"""
    clauses: List[str] = []
    params: List[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if tier:
        clauses.append("tier = ?")
        params.append(tier)
    if role:
        clauses.append("role = ?")
        params.append(role)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    now = utc_now()
    with db_session() as conn:
        rows = conn.execute(
            f"SELECT * FROM accounts {where_sql} ORDER BY created_at ASC",
            params,
        ).fetchall()
        items = [_row_to_account_out(conn, row, now=now) for row in rows]

    total_cu_balance = round(sum(item.cu_balance for item in items), 2)
    active_count = sum(1 for item in items if item.status == "active")
    frozen_count = sum(1 for item in items if item.status == "frozen")
    expiring_soon_cu = round(sum(item.expiring_soon_cu for item in items), 2)
    total_burn_rate = round(
        sum(item.burn_rate_per_hour for item in items if item.status != "frozen"),
        2,
    )
    estimated_hours = (
        round(total_cu_balance / total_burn_rate, 1) if total_burn_rate > 0.001 else None
    )

    return {
        "mode": get_runtime_mode(),
        "items": items,
        "total": len(items),
        "summary": {
            "total_cu_balance": total_cu_balance,
            "active_count": active_count,
            "frozen_count": frozen_count,
            "expiring_soon_cu": expiring_soon_cu,
            "total_burn_rate_per_hour": total_burn_rate,
            "estimated_hours_remaining": estimated_hours,
        },
    }


def get_account(account_id: str) -> AccountOut:
    """获取单个账号的安全脱敏视图。"""
    with db_session() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise AccountNotFoundError(f"未找到账号：{account_id}")
        return _row_to_account_out(conn, row)


def assert_account_operational(account_id: str) -> Dict[str, Any]:
    """强制检查账号是否允许发起外部云端 API 或抢卡探测。

    冻结账号将被硬拦截并抛出 AccountFrozenError，彻底阻断任何云端调用。
    """
    with db_session() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise AccountNotFoundError(f"未找到账号：{account_id}")
        if row["status"] == "frozen":
            raise AccountFrozenError(
                f"账号「{row['alias']}」当前处于冻结状态，已阻断全部接口调用与抢卡探测"
            )
        return dict(row)


def _persist_account_credentials(
    conn: sqlite3.Connection,
    account_id: str,
    credentials: Optional[Dict[str, Any]],
) -> str:
    """将账号凭据同时写入独立加密保险库文件（0600 语义）并返回数据库密文串。"""
    if not credentials:
        return ""
    encrypted = encrypt_json_payload(credentials)
    save_vault_file("account", account_id, credentials)
    conn.execute(
        "UPDATE accounts SET credentials_encrypted = ?, updated_at = ? WHERE id = ?",
        (encrypted, utc_now_iso(), account_id),
    )
    return encrypted


def create_account(payload: AccountCreate, actor: str = "admin") -> AccountOut:
    """新建账号并初始化独立加密保险库与初始 90 天计算单元批次。"""
    clean_proxy = validate_proxy_url(payload.proxy_url)
    proxy_enc = encrypt_secret(clean_proxy) if clean_proxy else ""
    proxy_masked = mask_proxy_url(clean_proxy) if clean_proxy else None
    account_id = f"acc-{uuid.uuid4().hex[:10]}"
    now = utc_now()
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    creds_enc = encrypt_json_payload(payload.credentials_json) if payload.credentials_json else ""

    with db_session() as conn:
        storage_id = _validate_storage_binding(conn, payload.storage_account_id, account_id)
        conn.execute(
            """
            INSERT INTO accounts (
                id, alias, email, tier, role, storage_account_id, status,
                proxy_encrypted, proxy_url_masked, credentials_encrypted,
                cu_balance, cu_total_granted, burn_rate_per_hour,
                cooldown_until, last_error, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, 0.0, NULL, NULL, ?, ?)
            """,
            (
                account_id,
                payload.alias.strip(),
                payload.email.strip(),
                payload.tier,
                payload.role,
                storage_id,
                proxy_enc,
                proxy_masked,
                creds_enc,
                round(float(payload.cu_balance), 4),
                round(float(payload.cu_balance), 4),
                now_iso,
                now_iso,
            ),
        )
        if payload.credentials_json:
            save_vault_file("account", account_id, payload.credentials_json)

        if payload.cu_balance > 0:
            batch_id = f"batch-{uuid.uuid4().hex[:10]}"
            expires_iso = (now + timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                """
                INSERT INTO cu_batches (id, account_id, granted_cu, remaining_cu, granted_at, expires_at, note)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    account_id,
                    round(float(payload.cu_balance), 4),
                    round(float(payload.cu_balance), 4),
                    now_iso,
                    expires_iso,
                    "开户初始 90 天算力包",
                ),
            )

        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        result = _row_to_account_out(conn, row, now=now)

    write_audit_log(
        action="account.create",
        resource=account_id,
        detail=f"新增账号「{result.alias}」（档位：{result.tier}，角色：{result.role}）",
        actor=actor,
        metadata={"tier": result.tier, "role": result.role, "has_proxy": result.has_proxy},
    )
    return result


def update_account(account_id: str, payload: AccountUpdate, actor: str = "admin") -> AccountOut:
    """局部更新账号别名、订阅档位、存算分离绑定、代理通道或计算单元余额。"""
    now = utc_now()
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    provided = payload.model_fields_set

    with db_session() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise AccountNotFoundError(f"未找到账号：{account_id}")

        updates: Dict[str, Any] = {"updated_at": now_iso}
        if "alias" in provided and payload.alias is not None:
            updates["alias"] = payload.alias.strip()
        if "tier" in provided and payload.tier is not None:
            updates["tier"] = payload.tier
        if "role" in provided and payload.role is not None:
            updates["role"] = payload.role
        if "storage_account_id" in provided:
            updates["storage_account_id"] = _validate_storage_binding(
                conn, payload.storage_account_id, account_id
            )
        if "proxy_url" in provided:
            clean_proxy = validate_proxy_url(payload.proxy_url)
            updates["proxy_encrypted"] = encrypt_secret(clean_proxy) if clean_proxy else ""
            updates["proxy_url_masked"] = mask_proxy_url(clean_proxy) if clean_proxy else None
        if "burn_rate_per_hour" in provided and payload.burn_rate_per_hour is not None:
            updates["burn_rate_per_hour"] = round(float(payload.burn_rate_per_hour), 2)

        if "cu_balance" in provided and payload.cu_balance is not None:
            target_cu = round(float(payload.cu_balance), 4)
            cur_bal, _, _ = sync_account_cu_from_batches(conn, account_id, now=now)
            diff = round(target_cu - cur_bal, 4)
            if diff > 0.0001:
                batch_id = f"batch-{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO cu_batches (id, account_id, granted_cu, remaining_cu, granted_at, expires_at, note)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        account_id,
                        diff,
                        diff,
                        now_iso,
                        (now + timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "手工校准补增额度",
                    ),
                )
                updates["cu_total_granted"] = round(float(row["cu_total_granted"] or 0.0) + diff, 4)
            elif diff < -0.0001:
                from app.services.quota_ledger import deduct_cu_fifo

                deduct_cu_fifo(conn, account_id, abs(diff), now=now)
            updates["cu_balance"] = target_cu

        set_clause = ", ".join(f"{col} = ?" for col in updates)
        conn.execute(
            f"UPDATE accounts SET {set_clause} WHERE id = ?",
            [*updates.values(), account_id],
        )

        refreshed = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        result = _row_to_account_out(conn, refreshed, now=now)

    write_audit_log(
        action="account.update",
        resource=account_id,
        detail=f"更新账号「{result.alias}」配置（变更字段：{', '.join(sorted(provided))}）",
        actor=actor,
    )
    return result


def set_account_frozen(account_id: str, frozen: bool, actor: str = "admin") -> AccountOut:
    """冻结或解冻指定账号；冻结后立即清除冷却并阻断所有云端 API 与抢卡探测。"""
    now_iso = utc_now_iso()
    new_status = "frozen" if frozen else "active"

    with db_session() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise AccountNotFoundError(f"未找到账号：{account_id}")
        conn.execute(
            """
            UPDATE accounts
            SET status = ?, cooldown_until = CASE WHEN ? = 'frozen' THEN NULL ELSE cooldown_until END,
                updated_at = ?
            WHERE id = ?
            """,
            (new_status, new_status, now_iso, account_id),
        )
        refreshed = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        result = _row_to_account_out(conn, refreshed)

    action = "account.freeze" if frozen else "account.unfreeze"
    verb = "冻结（已阻断全部接口与抢卡）" if frozen else "解冻恢复可用"
    write_audit_log(
        action=action,
        resource=account_id,
        detail=f"账号「{result.alias}」已{verb}",
        actor=actor,
    )
    return result


def delete_account(account_id: str, actor: str = "admin") -> Dict[str, Any]:
    """安全删除账号、关联 90 天计算单元批次与磁盘独立加密凭据文件。"""
    with db_session() as conn:
        row = conn.execute("SELECT id, alias FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise AccountNotFoundError(f"未找到账号：{account_id}")
        alias = row["alias"]
        # 解除其他账号指向本账号的存算分离引用，避免残留悬空 ID
        conn.execute(
            "UPDATE accounts SET storage_account_id = NULL WHERE storage_account_id = ?",
            (account_id,),
        )
        # 解除节点表的弱关联，防止历史节点查询异常
        conn.execute(
            "UPDATE pool_nodes SET account_id = NULL WHERE account_id = ?",
            (account_id,),
        )
        conn.execute("DELETE FROM cu_batches WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    # 清除独立加密保险库文件
    vault_removed = delete_vault_file("account", account_id)

    write_audit_log(
        action="account.delete",
        resource=account_id,
        detail=f"安全删除账号「{alias}」并清理加密保险库文件（文件清理：{vault_removed}）",
        actor=actor,
    )
    return {
        "ok": True,
        "deleted_id": account_id,
        "message": "账号及加密凭据已安全清除",
    }


def add_account_batch(
    account_id: str,
    granted_cu: float,
    valid_days: int = 90,
    note: str = "增购计算单元包",
    actor: str = "admin",
) -> AccountOut:
    """为账号追加一笔 90 天滚动有效期计算单元批次并返回最新账号视图。"""
    try:
        batch = add_cu_batch(account_id, granted_cu=granted_cu, valid_days=valid_days, note=note)
    except KeyError as exc:
        raise AccountNotFoundError(str(exc)) from exc
    account = get_account(account_id)
    write_audit_log(
        action="account.batch_add",
        resource=account_id,
        detail=f"为账号「{account.alias}」追加 {batch.granted_cu} 计算单元（有效期 {valid_days} 天）",
        actor=actor,
        metadata={"batch_id": batch.id, "granted_cu": batch.granted_cu, "valid_days": valid_days},
    )
    return account


def _generate_pkce_pair() -> tuple[str, str]:
    """生成符合 RFC 7636 的 PKCE code_verifier 与 S256 code_challenge。"""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def start_pkce_flow(payload: PKCEStartRequest, actor: str = "admin") -> PKCEStartResponse:
    """启动网页三步 PKCE 开放授权第一步：生成高熵 state 与授权访问链接。"""
    clean_proxy = validate_proxy_url(payload.proxy_url)
    mode = get_runtime_mode()
    session_id = f"pkce-{uuid.uuid4().hex[:12]}"
    state = secrets.token_urlsafe(24)
    verifier, challenge = _generate_pkce_pair()

    now = utc_now()
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_iso = (now + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 加密暂存敏感代理串，避免会话表中明文留痕
    session_meta = {
        "alias": payload.alias.strip(),
        "email": payload.email.strip(),
        "tier": payload.tier,
        "role": payload.role,
        "storage_account_id": payload.storage_account_id,
        "proxy_encrypted": encrypt_secret(clean_proxy) if clean_proxy else "",
        "proxy_url_masked": mask_proxy_url(clean_proxy) if clean_proxy else None,
    }

    with db_session() as conn:
        _validate_storage_binding(conn, payload.storage_account_id)
        conn.execute(
            """
            INSERT INTO oauth_pkce_sessions (
                session_id, state, code_verifier, code_challenge,
                payload_json, expires_at, consumed, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                session_id,
                state,
                encrypt_secret(verifier),
                challenge,
                json.dumps(session_meta, ensure_ascii=False),
                expires_iso,
                now_iso,
            ),
        )

    client_id = (
        os.getenv("COLAB_NEXUS_GOOGLE_CLIENT_ID", "").strip()
        or "DEMO-GOOGLE-OAUTH-CLIENT-ID.apps.googleusercontent.invalid"
    )
    redirect_uri = (
        os.getenv("COLAB_NEXUS_OAUTH_REDIRECT_URI", "").strip()
        or DEFAULT_GOOGLE_REDIRECT_URI
    )
    query_params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": DEFAULT_GOOGLE_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "login_hint": payload.email.strip(),
    }
    if mode == "simulation":
        query_params["nexus_mode"] = "simulation"
        auth_url = f"https://oauth-sim.colab-nexus.invalid/authorize?{urlencode(query_params)}"
        instructions = (
            "【仿真演练模式】第 1 步已生成 PKCE 授权会话；"
            "第 2 步可直接使用任意模拟授权码（例如 DEMO-AUTH-CODE-2026）或完整回调链接；"
            "第 3 步提交至回调接口即可完成加密换证入库。"
        )
    else:
        auth_url = f"{DEFAULT_GOOGLE_AUTH_URL}?{urlencode(query_params)}"
        instructions = (
            "【真实云端模式】第 1 步请复制上方链接在浏览器打开并登录目标谷歌账号；"
            "第 2 步授权完成后复制浏览器跳转后的完整回调地址（或其中 code 参数）；"
            "第 3 步粘贴至下方输入框提交即可完成令牌交换与 0600 保险库加密存储。"
        )

    write_audit_log(
        action="account.pkce_start",
        resource=session_id,
        detail=f"启动账号「{payload.alias}」三步 PKCE 开放授权（模式：{mode}）",
        actor=actor,
    )
    return PKCEStartResponse(
        session_id=session_id,
        state=state,
        code_challenge=challenge,
        auth_url=auth_url,
        mode=mode,  # type: ignore[arg-type]
        expires_at=expires_iso,
        instructions=instructions,
    )


def _extract_code_and_state(raw_code: str) -> tuple[str, Optional[str]]:
    """支持用户直接粘贴完整回调链接或纯授权码，自动抽取 code 与可选 state。"""
    text = raw_code.strip()
    if text.startswith("http://") or text.startswith("https://") or "code=" in text:
        parsed = urlsplit(text if "://" in text else f"http://callback.local/?{text.lstrip('?')}")
        qs = parse_qs(parsed.query)
        extracted_code = (qs.get("code") or [""])[0].strip()
        extracted_state = (qs.get("state") or [None])[0]
        if not extracted_code:
            raise ValueError("未能从粘贴的回调链接中解析到有效授权码（code 参数）")
        return extracted_code, extracted_state
    return text, None


async def complete_pkce_callback(
    payload: PKCECallbackRequest,
    actor: str = "admin",
) -> Dict[str, Any]:
    """完成网页三步 PKCE 开放授权第三步：校验 state、防重放并加密写入独立保险库。"""
    code, url_state = _extract_code_and_state(payload.code)
    if url_state and url_state != payload.state:
        raise ValueError("回调链接中的状态校验码（state）与当前会话不一致，已拒绝防跨站伪造")

    now = utc_now()
    mode = get_runtime_mode()

    with db_session() as conn:
        sess = conn.execute(
            "SELECT * FROM oauth_pkce_sessions WHERE session_id = ?",
            (payload.session_id,),
        ).fetchone()
        if not sess:
            raise ValueError("未找到对应的开放授权会话，请重新生成授权链接")
        if int(sess["consumed"]) != 0:
            raise ValueError("该开放授权会话已被使用，禁止重复提交")
        if sess["state"] != payload.state:
            raise ValueError("授权状态校验码（state）不匹配，已拦截")
        exp_dt = parse_iso_utc(sess["expires_at"])
        if exp_dt is not None and exp_dt <= now:
            raise ValueError("开放授权会话已超过 15 分钟有效期，请重新发起")

        verifier = decrypt_secret(sess["code_verifier"])
        meta = json.loads(sess["payload_json"])
        proxy_plain = decrypt_secret(meta.get("proxy_encrypted", "")) if meta.get("proxy_encrypted") else None

    if mode == "simulation":
        credentials = {
            "type": "simulation_oauth_pkce",
            "mode": "simulation",
            "access_token": f"DEMO-ACCESS-{secrets.token_hex(12)}",
            "refresh_token": f"DEMO-REFRESH-{secrets.token_hex(12)}",
            "token_uri": DEFAULT_GOOGLE_TOKEN_URL,
            "auth_code_digest": hashlib.sha256(code.encode("utf-8")).hexdigest()[:16],
            "pkce_verified": True,
            "obtained_at": utc_now_iso(),
            "expires_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    else:
        client_id = os.getenv("COLAB_NEXUS_GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.getenv("COLAB_NEXUS_GOOGLE_CLIENT_SECRET", "").strip()
        redirect_uri = (
            os.getenv("COLAB_NEXUS_OAUTH_REDIRECT_URI", "").strip()
            or DEFAULT_GOOGLE_REDIRECT_URI
        )
        if not client_id:
            raise ValueError(
                "真实云端模式下未配置环境变量 COLAB_NEXUS_GOOGLE_CLIENT_ID，无法向谷歌换取访问令牌"
            )
        token_form = {
            "client_id": client_id,
            "code": code,
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if client_secret:
            token_form["client_secret"] = client_secret

        try:
            async with httpx.AsyncClient(proxy=proxy_plain, timeout=20.0) as client:
                resp = await client.post(DEFAULT_GOOGLE_TOKEN_URL, data=token_form)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"连接谷歌令牌换取端点失败：{exc}") from exc

        if resp.status_code >= 400:
            raise ValueError(
                f"谷歌令牌换取被拒绝（状态码 {resp.status_code}）：{resp.text[:240]}"
            )
        token_data = resp.json()
        expires_in = int(token_data.get("expires_in", 3600))
        credentials = {
            "type": "google_oauth_pkce",
            "mode": "live",
            "client_id": client_id,
            "access_token": token_data.get("access_token", ""),
            "refresh_token": token_data.get("refresh_token", ""),
            "token_type": token_data.get("token_type", "Bearer"),
            "scope": token_data.get("scope", DEFAULT_GOOGLE_SCOPES),
            "token_uri": DEFAULT_GOOGLE_TOKEN_URL,
            "obtained_at": utc_now_iso(),
            "expires_at": (now + timedelta(seconds=expires_in)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    # 默认新授权账号按订阅档位给予仿真参考初始额度，真实云端由后续探活刷新
    default_cu_by_tier = {"free": 0.0, "pro": 100.0, "pro_plus": 500.0, "enterprise": 1000.0}
    initial_cu = default_cu_by_tier.get(meta.get("tier", "pro"), 100.0) if mode == "simulation" else 0.0

    # 标记会话已消费，避免重放
    with db_session() as conn:
        cursor = conn.execute(
            "UPDATE oauth_pkce_sessions SET consumed = 1 WHERE session_id = ? AND consumed = 0",
            (payload.session_id,),
        )
        if cursor.rowcount == 0:
            raise ValueError("该开放授权会话已被并发消费，禁止重复换证")

    account = create_account(
        AccountCreate(
            alias=meta["alias"],
            email=meta["email"],
            tier=meta["tier"],
            role=meta["role"],
            storage_account_id=meta.get("storage_account_id"),
            proxy_url=proxy_plain,
            cu_balance=initial_cu,
            credentials_json=credentials,
        ),
        actor=actor,
    )

    write_audit_log(
        action="account.pkce_callback",
        resource=account.id,
        detail=f"账号「{account.alias}」完成三步 PKCE 换证并加密落盘（模式：{mode}）",
        actor=actor,
    )
    return {
        "ok": True,
        "mode": mode,
        "account": account,
        "message": "开放授权换证成功，凭据已加密入库",
    }


def import_local_credentials(
    payload: AccountImportRequest,
    actor: str = "admin",
) -> Dict[str, Any]:
    """导入本地已有开放授权 JSON 凭据并加密写入独立保险库。"""
    if not isinstance(payload.credentials_json, dict) or not payload.credentials_json:
        raise ValueError("导入的本地凭据内容必须为非空 JSON 对象")

    normalized_creds = dict(payload.credentials_json)
    normalized_creds.setdefault("imported_at", utc_now_iso())
    normalized_creds.setdefault("source", "local_json_import")

    account = create_account(
        AccountCreate(
            alias=payload.alias,
            email=payload.email,
            tier=payload.tier,
            role=payload.role,
            storage_account_id=payload.storage_account_id,
            proxy_url=payload.proxy_url,
            cu_balance=payload.cu_balance,
            credentials_json=normalized_creds,
        ),
        actor=actor,
    )
    write_audit_log(
        action="account.import",
        resource=account.id,
        detail=f"通过本地凭据文件导入账号「{account.alias}」并完成 0600 保险库加密存储",
        actor=actor,
    )
    return {
        "ok": True,
        "account": account,
        "message": "本地凭据导入并加密存储成功",
    }


def get_decrypted_account_proxy(account_id: str) -> Optional[str]:
    """内部使用：解密读取账号独立代理地址（严禁直接暴露至对外响应）。"""
    with db_session() as conn:
        row = conn.execute(
            "SELECT proxy_encrypted FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
    if not row or not row["proxy_encrypted"]:
        return None
    return decrypt_secret(row["proxy_encrypted"])


def get_decrypted_account_credentials(account_id: str) -> Dict[str, Any]:
    """内部使用：优先从独立 0600 加密保险库文件解密凭据，缺失时回退数据库密文。"""
    vault_data = load_vault_file("account", account_id)
    if vault_data is not None:
        return vault_data
    with db_session() as conn:
        row = conn.execute(
            "SELECT credentials_encrypted FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
    if not row or not row["credentials_encrypted"]:
        return {}
    return decrypt_json_payload(row["credentials_encrypted"])


def save_account_credentials(account_id: str, credentials: Dict[str, Any]) -> None:
    """内部使用：刷新令牌后同步加密更新独立保险库文件与数据库密文。"""
    with db_session() as conn:
        _persist_account_credentials(conn, account_id, credentials)


def set_account_cooldown(
    account_id: str,
    cooldown_seconds: int,
    reason: str,
) -> str:
    """对触发 429/412 限流的单账号设置独立冷却隔离，不拖慢其他健康账号。"""
    until_dt = utc_now() + timedelta(seconds=max(5, int(cooldown_seconds)))
    until_iso = until_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    with db_session() as conn:
        conn.execute(
            """
            UPDATE accounts
            SET status = CASE WHEN status = 'frozen' THEN 'frozen' ELSE 'cooldown' END,
                cooldown_until = ?,
                last_error = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (until_iso, reason[:300], utc_now_iso(), account_id),
        )
    return until_iso


def clear_account_error(account_id: str) -> None:
    """请求恢复正常后清除账号最近报错与到期冷却态。"""
    with db_session() as conn:
        conn.execute(
            """
            UPDATE accounts
            SET status = CASE WHEN status = 'cooldown' THEN 'active' ELSE status END,
                cooldown_until = NULL,
                last_error = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (utc_now_iso(), account_id),
        )


async def test_account_proxy(account_id: str, actor: str = "admin") -> Dict[str, Any]:
    """对指定账号的独立代理通道执行连通性自检（严禁泄露代理口令）。"""
    row = assert_account_operational(account_id)
    mode = get_runtime_mode()
    proxy_masked = row["proxy_url_masked"]
    proxy_plain = decrypt_secret(row["proxy_encrypted"]) if row["proxy_encrypted"] else None

    if not proxy_plain:
        return {
            "ok": True,
            "mode": mode,
            "account_id": account_id,
            "proxy_masked": "直连（未配置独立代理）",
            "latency_ms": 12,
            "message": "当前账号未配置独立代理，将使用本机默认直连出口",
        }

    start_ts = time.perf_counter()
    if mode == "simulation":
        # 仿真演练模式：执行格式校验与可控低耗时模拟探测，不发外网流量
        parsed = urlsplit(proxy_plain)
        await asyncio.sleep(0.02)
        latency_ms = max(18, int((time.perf_counter() - start_ts) * 1000) + 22)
        message = f"代理通道连通正常（仿真演练模式，协议：{parsed.scheme.upper()}）"
        ok = True
    else:
        parsed = urlsplit(proxy_plain)
        ok = False
        message = ""
        try:
            if parsed.scheme in {"socks5", "socks5h"}:
                # 先校验代理端口 TCP 握手可达性（无需额外 socksio 依赖也能准确探活）
                port = parsed.port or 1080
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(parsed.hostname, port),
                    timeout=8.0,
                )
                writer.close()
                await writer.wait_closed()
                ok = True
                message = "SOCKS5 代理端点握手连通正常"
            else:
                async with httpx.AsyncClient(proxy=proxy_plain, timeout=10.0) as client:
                    resp = await client.get("https://clients3.google.com/generate_204")
                ok = resp.status_code in {200, 204}
                message = (
                    f"HTTP/HTTPS 代理出口连通正常（状态码 {resp.status_code}）"
                    if ok
                    else f"代理连通异常（目标返回状态码 {resp.status_code}）"
                )
        except Exception as exc:  # noqa: BLE001
            ok = False
            message = f"代理通道连通检测失败：{exc}"
        latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))

    write_audit_log(
        action="account.proxy_test",
        resource=account_id,
        detail=f"代理连通性自检（{proxy_masked}）：{message}",
        actor=actor,
        status="ok" if ok else "failed",
        metadata={"latency_ms": latency_ms, "mode": mode},
    )
    return {
        "ok": ok,
        "mode": mode,
        "account_id": account_id,
        "proxy_masked": proxy_masked,
        "latency_ms": latency_ms,
        "message": message,
    }
