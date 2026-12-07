# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）原生模型上下文协议（MCP）路由模块。"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from app.security import require_auth, require_gateway_auth
from app.services import gateway as gateway_service
from app.services import mcp_server

router = APIRouter(tags=["智能体协议（MCP）"])


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(
    request: Request,
    auth_ctx: Dict[str, Any] = Depends(require_gateway_auth),
):
    """Streamable HTTP JSON-RPC 2.0 接口（支持 initialize / tools/list / tools/call / ping）。"""
    gateway_service.enforce_key_policy(auth_ctx, "mcp")
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "JSON 报文解析失败，请检查请求体格式"},
            },
        )

    result = await mcp_server.handle_jsonrpc_request(
        payload,
        actor=auth_ctx.get("actor", "admin"),
    )
    if result is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)
    return JSONResponse(status_code=status.HTTP_200_OK, content=result)


@router.get("/api/mcp/snippet")
def get_mcp_snippet(
    request: Request,
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """获取一键复制的智能体 MCP 接入配置片段与工具清单。"""
    base_url = str(request.base_url).rstrip("/")
    return mcp_server.build_mcp_snippet(base_url=base_url)
