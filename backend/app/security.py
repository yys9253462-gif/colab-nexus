# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）安全认证、口令哈希、本地加密保险库与脱敏模块。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, Header, HTTPException, Query, status

from app.config import get_settings


PBKDF2_ITERATIONS = 260_000


def utc_now() -> datetime:
    """获取当前协调世界时时间对象。"""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """获取统一格式的协调世界时字符串。"""
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _restrict_file_permissions(path: Path) -> None:
    """尽力将敏感本地密钥与保险库文件限制为仅所有者可读写（0600 语义）。"""
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        # Windows 环境下 POSIX 权限位支持有限，保持容错不阻断运行
        pass


def hash_password(password: str, salt: Optional[str] = None) -> Tuple[str, str]:
    """使用 PBKDF2-HMAC-SHA256 生成高强度口令哈希与盐值。"""
    actual_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        actual_salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return digest.hex(), actual_salt


def verify_password(password: str, expected_hash: str, salt: str) -> bool:
    """以常量时间比对校验口令，防范时序攻击。"""
    actual_hash, _ = hash_password(password, salt=salt)
    return hmac.compare_digest(actual_hash, expected_hash)


def hash_token(raw_token: str) -> str:
    """对会话令牌或接口密钥计算不可逆 SHA-256 摘要，数据库中严禁存明文。"""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    """生成高熵管理员会话令牌。"""
    return f"nxs_{secrets.token_urlsafe(32)}"


def generate_gateway_api_key() -> Tuple[str, str, str]:
    """生成统一网关接口密钥，返回（明文密钥, 哈希值, 展示前缀掩码）。"""
    raw_key = f"sk-nexus-{secrets.token_urlsafe(24)}"
    key_hash = hash_token(raw_key)
    key_prefix = f"{raw_key[:14]}...{raw_key[-4:]}"
    return raw_key, key_hash, key_prefix


def generate_random_strong_password(length: int = 20) -> str:
    """生成高熵随机初始管理员口令。"""
    return f"Nexus-{secrets.token_urlsafe(length)[:length]}"


def _load_or_create_master_key() -> bytes:
    """获取或自动生成本地保险库主密钥并派生为 32 字节 Fernet 密钥。"""
    settings = get_settings()
    raw_secret = settings.vault_master_key_env
    if not raw_secret:
        settings.vault_dir.mkdir(parents=True, exist_ok=True)
        key_file = settings.vault_dir / "master.key"
        if key_file.exists():
            raw_secret = key_file.read_text(encoding="utf-8").strip()
        else:
            raw_secret = secrets.token_urlsafe(48)
            with open(key_file, "wb") as handle:
                handle.write((raw_secret + "\n").encode("utf-8"))
            _restrict_file_permissions(key_file)
    derived = hashlib.sha256(raw_secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(derived)


def get_fernet() -> Fernet:
    """返回当前环境对应的 Fernet 对称加密实例。"""
    return Fernet(_load_or_create_master_key())


def encrypt_secret(plaintext: str) -> str:
    """将敏感文本加密为带认证标签的密文字符串。"""
    if not plaintext:
        return ""
    return get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """解密由本地保险库加密的密文字符串。"""
    if not ciphertext:
        return ""
    try:
        return get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("凭据密文校验失败，可能主密钥已变更或文件损坏") from exc


def encrypt_json_payload(payload: Dict[str, Any]) -> str:
    """将敏感凭据字典序列化并加密存储。"""
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return encrypt_secret(serialized)


def decrypt_json_payload(ciphertext: str) -> Dict[str, Any]:
    """将加密凭据还原为字典对象。"""
    if not ciphertext:
        return {}
    plain = decrypt_secret(ciphertext)
    data = json.loads(plain)
    if not isinstance(data, dict):
        raise ValueError("保险库凭据格式异常")
    return data


def _safe_vault_filename(namespace: str, record_id: str) -> Path:
    """构造防路径穿越的加密保险库文件路径。"""
    clean_ns = "".join(ch for ch in namespace if ch.isalnum() or ch in {"-", "_"})
    clean_id = "".join(ch for ch in record_id if ch.isalnum() or ch in {"-", "_"})
    if not clean_ns or not clean_id:
        raise ValueError("保险库记录标识不合法")
    settings = get_settings()
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    return settings.vault_dir / f"{clean_ns}_{clean_id}.enc"


def save_vault_file(namespace: str, record_id: str, payload: Dict[str, Any]) -> Path:
    """将加密凭据持久化写入独立保险库文件（0600 隔离语义，免桌面钥匙串）。"""
    path = _safe_vault_filename(namespace, record_id)
    ciphertext = encrypt_json_payload(payload)
    with open(path, "wb") as handle:
        handle.write((ciphertext + "\n").encode("utf-8"))
    _restrict_file_permissions(path)
    return path


def load_vault_file(namespace: str, record_id: str) -> Optional[Dict[str, Any]]:
    """从独立加密保险库文件读取并解密凭据。"""
    path = _safe_vault_filename(namespace, record_id)
    if not path.exists():
        return None
    ciphertext = path.read_text(encoding="utf-8").strip()
    if not ciphertext:
        return None
    return decrypt_json_payload(ciphertext)


def delete_vault_file(namespace: str, record_id: str) -> bool:
    """安全删除指定记录的独立加密保险库文件。"""
    path = _safe_vault_filename(namespace, record_id)
    if path.exists():
        path.unlink()
        return True
    return False


def mask_secret(value: Optional[str], keep_prefix: int = 4, keep_suffix: int = 4) -> str:
    """对密钥或敏感字符串执行星号脱敏。"""
    if not value:
        return ""
    if len(value) <= keep_prefix + keep_suffix:
        return "***"
    return f"{value[:keep_prefix]}***{value[-keep_suffix:]}"


def mask_proxy_url(proxy_url: Optional[str]) -> Optional[str]:
    """对代理地址中的用户名与密码部分进行脱敏，仅保留协议与主机端口。"""
    if not proxy_url or not proxy_url.strip():
        return None
    raw = proxy_url.strip()
    parsed = urlsplit(raw)
    if not parsed.scheme or not parsed.hostname:
        return "***"
    port_part = f":{parsed.port}" if parsed.port else ""
    auth_part = "***@" if (parsed.username or parsed.password) else ""
    netloc = f"{auth_part}{parsed.hostname}{port_part}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))


def mask_email(email: Optional[str]) -> str:
    """对邮箱前缀打码脱敏。"""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    """从 Authorization 请求头中提取 Bearer 令牌。"""
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def create_admin_session() -> Tuple[str, str]:
    """签发新的管理员会话并落盘哈希记录，返回（明文令牌, 过期时间字符串）。"""
    from app.database import db_session

    settings = get_settings()
    raw_token = generate_session_token()
    token_hash = hash_token(raw_token)
    now = utc_now()
    expires = now + timedelta(hours=settings.token_ttl_hours)
    expires_iso = expires.strftime("%Y-%m-%dT%H:%M:%SZ")
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO admin_sessions (token_hash, created_at, expires_at, revoked)
            VALUES (?, ?, ?, 0)
            """,
            (token_hash, now.strftime("%Y-%m-%dT%H:%M:%SZ"), expires_iso),
        )
    return raw_token, expires_iso


def verify_admin_session_token(raw_token: Optional[str]) -> bool:
    """校验管理员会话令牌是否有效且未过期、未吊销。"""
    if not raw_token:
        return False
    from app.database import db_session

    token_hash = hash_token(raw_token)
    now_iso = utc_now_iso()
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT token_hash, expires_at, revoked
            FROM admin_sessions
            WHERE token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
    if not row or int(row["revoked"]) != 0:
        return False
    return str(row["expires_at"]) > now_iso


def revoke_admin_session_token(raw_token: Optional[str]) -> bool:
    """吊销指定管理员会话令牌。"""
    if not raw_token:
        return False
    from app.database import db_session

    token_hash = hash_token(raw_token)
    with db_session() as conn:
        cursor = conn.execute(
            "UPDATE admin_sessions SET revoked = 1 WHERE token_hash = ?",
            (token_hash,),
        )
        return cursor.rowcount > 0


def verify_gateway_api_key(
    raw_key: Optional[str], required_scope: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """校验统一网关接口密钥（sk-nexus-...），通过时更新最近使用时间并返回密钥信息。"""
    if not raw_key or not raw_key.startswith("sk-nexus-"):
        return None
    from app.database import db_session

    key_hash = hash_token(raw_key)
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT id, name, key_prefix, scopes_json, rate_limit_rpm, enabled
            FROM gateway_keys
            WHERE key_hash = ?
            """,
            (key_hash,),
        ).fetchone()
        if not row or int(row["enabled"]) != 1:
            return None
        scopes = json.loads(row["scopes_json"] or "[]")
        if required_scope and scopes and required_scope not in scopes:
            return None
        conn.execute(
            "UPDATE gateway_keys SET last_used_at = ? WHERE id = ?",
            (utc_now_iso(), row["id"]),
        )
        return {
            "id": row["id"],
            "name": row["name"],
            "key_prefix": row["key_prefix"],
            "scopes": scopes,
            "rate_limit_rpm": int(row["rate_limit_rpm"]),
        }


def require_auth(
    authorization: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """FastAPI 管理接口鉴权依赖：支持请求头 Bearer 令牌或查询参数 token（供事件流使用）。"""
    raw_token = extract_bearer_token(authorization) or (token.strip() if token else None)
    if not verify_admin_session_token(raw_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未授权或登录会话已失效，请先完成管理员登录",
        )
    return {"actor": "admin", "token": raw_token}


def require_gateway_auth(
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None, alias="x-api-key"),
) -> Dict[str, Any]:
    """多协议大模型网关与智能体协议统一鉴权依赖：兼容网关密钥与管理员会话令牌。"""
    candidate = extract_bearer_token(authorization) or (x_api_key.strip() if x_api_key else None)
    if not candidate:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少访问凭证，请提供有效的网关密钥（sk-nexus-...）或管理员会话令牌",
        )

    key_info = verify_gateway_api_key(candidate)
    if key_info:
        return {"auth_type": "gateway_key", "actor": f"key:{key_info['name']}", "key": key_info}

    if verify_admin_session_token(candidate):
        return {"auth_type": "admin_session", "actor": "admin", "key": None}

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="接口密钥无效、已吊销或会话令牌已过期",
    )


def verify_websocket_token(token: Optional[str]) -> bool:
    """供 WebSocket 终端握手阶段直接校验会话令牌。"""
    return verify_admin_session_token(token)
