# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）统一多协议大模型网关路由模块。

涵盖标准兼容推理接口（/v1/models、/v1/chat/completions、/v1/messages）
与管理员网关治理接口（/api/gateway/keys、/api/gateway/config）。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse

from app.models import (
    AnthropicMessageRequest,
    ChatCompletionRequest,
    GatewayConfigUpdate,
    GatewayKeyCreate,
    GatewayKeyOut,
    GatewayKeyUpdate,
)
from app.security import require_auth, require_gateway_auth
from app.services import gateway as gateway_service

router = APIRouter(tags=["统一多协议网关"])


# ======================== 标准大模型推理兼容接口 ========================
@router.get("/v1/models")
def list_models(auth_ctx: Dict[str, Any] = Depends(require_gateway_auth)) -> Dict[str, Any]:
    """OpenAI 兼容模型发现列表。"""
    gateway_service.enforce_key_policy(auth_ctx, "chat")
    return gateway_service.list_available_models()


@router.post("/v1/chat/completions")
async def chat_completions(
    req: ChatCompletionRequest,
    auth_ctx: Dict[str, Any] = Depends(require_gateway_auth),
):
    """OpenAI 兼容对话补全接口，完整支持 stream=true 事件流与非流式输出。"""
    gateway_service.enforce_key_policy(auth_ctx, "chat")
    if req.stream:
        stream_iter = await gateway_service.stream_chat_completion(req)
        return StreamingResponse(
            stream_iter,
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
    response_body, _meta = await gateway_service.execute_chat_completion(req)
    return response_body


@router.post("/v1/messages")
async def anthropic_messages(
    req: AnthropicMessageRequest,
    auth_ctx: Dict[str, Any] = Depends(require_gateway_auth),
):
    """Anthropic 消息协议兼容接口，支持流式 SSE 与标准非流式输出。"""
    gateway_service.enforce_key_policy(auth_ctx, "messages")
    if req.stream:
        stream_iter = await gateway_service.stream_anthropic_message(req)
        return StreamingResponse(
            stream_iter,
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
    return await gateway_service.execute_anthropic_message(req)


# ======================== 网关密钥与路由配置管理接口 ========================
@router.get("/api/gateway/keys")
def get_gateway_keys(_auth_ctx: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    """查询全部统一网关接口密钥脱敏列表。"""
    return gateway_service.list_gateway_keys()


@router.post("/api/gateway/keys", status_code=status.HTTP_201_CREATED)
def issue_gateway_key(
    req: GatewayKeyCreate,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """签发新的统一网关接口密钥（明文仅本次返回）。"""
    return gateway_service.create_gateway_key(req, actor=auth_ctx.get("actor", "admin"))


@router.patch("/api/gateway/keys/{key_id}", response_model=GatewayKeyOut)
def patch_gateway_key(
    key_id: str,
    req: GatewayKeyUpdate,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> GatewayKeyOut:
    """更新网关接口密钥名称、启停状态或每分钟限速。"""
    return gateway_service.update_gateway_key(key_id, req, actor=auth_ctx.get("actor", "admin"))


@router.delete("/api/gateway/keys/{key_id}")
def revoke_gateway_key(
    key_id: str,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """吊销并删除指定网关接口密钥。"""
    return gateway_service.delete_gateway_key(key_id, actor=auth_ctx.get("actor", "admin"))


@router.get("/api/gateway/config")
def get_gateway_config_overview(_auth_ctx: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    """获取网关路由策略配置、节点熔断器健康表与近期请求计量日志。"""
    return gateway_service.get_gateway_overview()


@router.put("/api/gateway/config")
def update_gateway_config_endpoint(
    req: GatewayConfigUpdate,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """更新网关路由策略与熔断参数，并返回最新总览视图。"""
    gateway_service.update_gateway_config(req, actor=auth_ctx.get("actor", "admin"))
    return gateway_service.get_gateway_overview()


@router.post("/api/gateway/circuit-breakers/reset")
def reset_circuit_breakers_endpoint(
    node_id: Optional[str] = None,
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """手动复位指定节点或全部节点的熔断器状态。"""
    return gateway_service.reset_circuit_breakers(node_id=node_id)
