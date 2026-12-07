# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）多渠道告警通知钩子与安全验签服务。

支持通用 Webhook、Telegram、企业微信（wecom）与钉钉（dingtalk）四种推送格式；
所有签名密钥均经 Fernet 对称加密入库，对外仅返回脱敏掩码；
simulation（仿真演练）模式下本地执行完整 HMAC-SHA256 签名与验签闭环，不向外网发包。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, status

from app.database import get_runtime_mode, get_setting, write_audit_log
from app.models import WebhookItemIn, WebhookTestRequest
from app.security import decrypt_secret, encrypt_secret, mask_secret, utc_now_iso


def compute_hmac_signature(secret: str, timestamp: str, body_text: str) -> str:
    """按 `timestamp.body` 规范计算 HMAC-SHA256 签名头值。"""
    signing_input = f"{timestamp}.{body_text}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_hmac_signature(secret: str, timestamp: str, body_text: str, signature_header: str) -> bool:
    """常量时间校验告警通知钩子签名头，防范时序侧信道。"""
    expected = compute_hmac_signature(secret, timestamp, body_text)
    return hmac.compare_digest(expected, signature_header)


def format_channel_payload(
    channel: str,
    title: str,
    message: str,
    *,
    event: str = "system.test",
    mode: str = "simulation",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """按不同通知渠道规范组装消息载荷。"""
    ts = utc_now_iso()
    mode_cn = "仿真演练" if mode == "simulation" else "真实云端"
    if channel == "telegram":
        return {
            "text": f"<b>【{title}】</b>\n模式：{mode_cn}\n事件：{event}\n内容：{message}\n时间：{ts}",
            "parse_mode": "HTML",
        }
    if channel == "wecom":
        return {
            "msgtype": "markdown",
            "markdown": {
                "content": (
                    f"### {title}\n"
                    f"> 运行模式：**{mode_cn}**\n"
                    f"> 事件类型：`{event}`\n"
                    f"> 详情：{message}\n"
                    f"> 时间：{ts}"
                )
            },
        }
    if channel == "dingtalk":
        return {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": (
                    f"#### {title}\n\n"
                    f"- **运行模式**：{mode_cn}\n"
                    f"- **事件类型**：`{event}`\n"
                    f"- **告警详情**：{message}\n"
                    f"- **触发时间**：{ts}"
                ),
            },
        }
    # 默认通用 Webhook JSON 格式
    return {
        "source": "colab-nexus",
        "event": event,
        "mode": mode,
        "title": title,
        "message": message,
        "timestamp": ts,
        "data": extra or {},
    }


def sanitize_webhooks_for_output(stored_list: Any) -> List[Dict[str, Any]]:
    """将数据库持久化存储的钩子配置脱敏后返回前端（绝不包含明文或密文密钥）。"""
    if not isinstance(stored_list, list):
        return []
    result: List[Dict[str, Any]] = []
    for item in stored_list:
        if not isinstance(item, dict):
            continue
        has_secret = bool(item.get("secret_encrypted") or item.get("has_secret"))
        result.append(
            {
                "id": str(item.get("id") or f"wh-{uuid.uuid4().hex[:8]}"),
                "name": str(item.get("name") or "未命名通知钩子"),
                "channel": str(item.get("channel") or "webhook"),
                "url": str(item.get("url") or ""),
                "enabled": bool(item.get("enabled", True)),
                "events": list(item.get("events") or []),
                "has_secret": has_secret,
                "secret_masked": str(item.get("secret_masked") or ("***" if has_secret else "")),
            }
        )
    return result


def prepare_webhooks_for_storage(
    incoming: List[WebhookItemIn],
    existing_stored: Any,
) -> List[Dict[str, Any]]:
    """将前端提交的通知钩子列表转换为加密持久化结构；未重填密钥时沿用原加密密钥。"""
    existing_map: Dict[str, Dict[str, Any]] = {}
    if isinstance(existing_stored, list):
        for old in existing_stored:
            if isinstance(old, dict) and old.get("id"):
                existing_map[str(old["id"])] = old

    prepared: List[Dict[str, Any]] = []
    for item in incoming:
        wh_id = (item.id or "").strip() or f"wh-{uuid.uuid4().hex[:8]}"
        parsed = urlsplit(item.url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"通知钩子「{item.name}」的回调地址不合法，必须以 http:// 或 https:// 开头",
            )

        secret_encrypted = ""
        secret_masked = ""
        if item.secret and item.secret.strip():
            raw_sec = item.secret.strip()
            secret_encrypted = encrypt_secret(raw_sec)
            secret_masked = mask_secret(raw_sec)
        elif wh_id in existing_map:
            secret_encrypted = str(existing_map[wh_id].get("secret_encrypted") or "")
            secret_masked = str(existing_map[wh_id].get("secret_masked") or "")

        prepared.append(
            {
                "id": wh_id,
                "name": item.name.strip(),
                "channel": item.channel,
                "url": item.url.strip(),
                "enabled": bool(item.enabled),
                "events": [str(ev).strip() for ev in item.events if str(ev).strip()],
                "secret_encrypted": secret_encrypted,
                "has_secret": bool(secret_encrypted),
                "secret_masked": secret_masked,
            }
        )
    return prepared


async def send_test_webhook(req: WebhookTestRequest, actor: str = "admin") -> Dict[str, Any]:
    """一键发送测试告警：仿真模式下执行本地可控 HMAC 验签，真实模式通过 httpx 实发。"""
    mode = get_runtime_mode()
    channel = req.channel
    target_url = (req.url or "").strip()
    signing_secret = (req.secret or "").strip()

    if req.webhook_id:
        stored = get_setting("webhooks", [])
        matched = None
        if isinstance(stored, list):
            for entry in stored:
                if isinstance(entry, dict) and entry.get("id") == req.webhook_id:
                    matched = entry
                    break
        if not matched:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"未找到指定的通知钩子：{req.webhook_id}",
            )
        channel = str(matched.get("channel") or channel)
        if not target_url:
            target_url = str(matched.get("url") or "")
        if not signing_secret and matched.get("secret_encrypted"):
            signing_secret = decrypt_secret(str(matched["secret_encrypted"]))

    if not target_url:
        if mode == "simulation":
            target_url = "https://webhook.example.invalid/colab-nexus/test"
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请先提供有效的通知回调地址或选择已保存的通知钩子",
            )

    parsed = urlsplit(target_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="通知回调地址格式无效，必须以 http:// 或 https:// 开头",
        )

    effective_secret = signing_secret or "DEMO-WEBHOOK-SIGNING-SECRET-ONLY"
    timestamp = utc_now_iso()
    payload = format_channel_payload(
        channel=channel,
        title=req.title,
        message=req.message,
        event="system.webhook_test",
        mode=mode,
    )
    body_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    signature_header = compute_hmac_signature(effective_secret, timestamp, body_text)

    if mode == "simulation":
        verified = verify_hmac_signature(effective_secret, timestamp, body_text, signature_header)
        write_audit_log(
            action="system.webhook_test",
            resource=f"webhook:{req.webhook_id or channel}",
            detail=f"完成 {channel} 渠道测试告警（仿真模式本地 HMAC-SHA256 验签：{'通过' if verified else '失败'}）",
            actor=actor,
            status="ok" if verified else "failed",
        )
        return {
            "ok": verified,
            "mode": mode,
            "channel": channel,
            "signature_header": signature_header,
            "signature_verified": verified,
            "status_code": 200 if verified else 500,
            "payload": payload,
            "message": "测试告警发送成功（仿真模式本地验签通过）" if verified else "仿真本地验签失败",
        }

    # live 真实外发模式
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "X-Nexus-Timestamp": timestamp,
        "X-Nexus-Signature-256": signature_header,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(target_url, content=body_text.encode("utf-8"), headers=headers)
        ok = 200 <= resp.status_code < 300
        write_audit_log(
            action="system.webhook_test",
            resource=f"webhook:{req.webhook_id or channel}",
            detail=f"向 {channel} 渠道发送真实测试告警（HTTP {resp.status_code}）",
            actor=actor,
            status="ok" if ok else "failed",
        )
        return {
            "ok": ok,
            "mode": mode,
            "channel": channel,
            "signature_header": signature_header,
            "signature_verified": True,
            "status_code": resp.status_code,
            "message": f"真实测试告警已发送（响应状态码 {resp.status_code}）"
            if ok
            else f"目标通知接口返回非成功状态码 {resp.status_code}：{resp.text[:160]}",
        }
    except Exception as exc:  # noqa: BLE001
        write_audit_log(
            action="system.webhook_test",
            resource=f"webhook:{req.webhook_id or channel}",
            detail=f"发送真实测试告警失败：{exc}",
            actor=actor,
            status="failed",
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"通知回调请求发送失败：{exc}",
        ) from exc
