# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）远程节点工作台路由模块。

包含代码执行、远程文件管理（严格路径穿越防护）、交互式网页终端 WebSocket 与 SSH 配置导出。
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Optional
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)

from app.database import get_runtime_mode, write_audit_log
from app.models import (
    FileWriteRequest,
    MkdirRequest,
    WorkbenchExecOut,
    WorkbenchExecRequest,
)
from app.security import extract_bearer_token, require_auth, utc_now_iso, verify_websocket_token
from app.services import workbench as wb_service

router = APIRouter(tags=["远程节点工作台"])


# ======================== 代码与运维命令执行 ========================
@router.post("/api/workbench/{node_id}/exec", response_model=WorkbenchExecOut)
async def exec_node_code(
    node_id: str,
    req: WorkbenchExecRequest,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> WorkbenchExecOut:
    """在指定节点执行 Python 或 Bash 代码并记录执行历史。"""
    return await wb_service.execute_code(node_id, req, actor=auth_ctx.get("actor", "admin"))


@router.get("/api/workbench/{node_id}/exec/history")
def list_exec_history(
    node_id: str,
    limit: int = Query(default=30, ge=1, le=200),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """查询指定节点的历史代码执行记录。"""
    return wb_service.get_exec_history(node_id, limit=limit)


# ======================== 远程文件管理器 ========================
@router.get("/api/workbench/{node_id}/files")
def list_remote_files(
    node_id: str,
    path: str = Query(default=""),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """列出节点隔离工作区内的文件与子目录。"""
    return wb_service.list_files(node_id, path=path)


@router.get("/api/workbench/{node_id}/files/content")
def get_remote_file_content(
    node_id: str,
    path: str = Query(..., min_length=1),
    download: bool = Query(default=False),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
):
    """查看远端文本文件内容，或以附件流形式下载文件。"""
    target, rel, raw_bytes = wb_service.read_file_content(node_id, path=path)
    if download:
        encoded_name = quote(target.name)
        return Response(
            content=raw_bytes,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            },
        )
    return {
        "node_id": node_id,
        "path": rel,
        "content": raw_bytes.decode("utf-8", errors="replace"),
        "size": len(raw_bytes),
    }


@router.put("/api/workbench/{node_id}/files/content")
def put_remote_file_content(
    node_id: str,
    req: FileWriteRequest,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """在线编辑并保存远端文本文件。"""
    return wb_service.write_file_content(
        node_id,
        path=req.path,
        content=req.content,
        actor=auth_ctx.get("actor", "admin"),
    )


@router.post("/api/workbench/{node_id}/files/upload")
async def upload_remote_file(
    node_id: str,
    file: UploadFile = File(...),
    dir_path: str = Form(default=""),
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """上传本地文件至远端节点工作区。"""
    content = await file.read()
    return wb_service.upload_file_bytes(
        node_id=node_id,
        filename=file.filename or "",
        data=content,
        dir_path=dir_path,
        actor=auth_ctx.get("actor", "admin"),
    )


@router.post("/api/workbench/{node_id}/files/mkdir")
def mkdir_remote(
    node_id: str,
    req: MkdirRequest,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """在远端节点工作区创建新目录。"""
    return wb_service.create_directory(
        node_id,
        path=req.path,
        actor=auth_ctx.get("actor", "admin"),
    )


@router.delete("/api/workbench/{node_id}/files")
def delete_remote_file(
    node_id: str,
    path: str = Query(..., min_length=1),
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """删除远端节点工作区中的指定文件或目录。"""
    return wb_service.delete_file_or_dir(
        node_id,
        path=path,
        actor=auth_ctx.get("actor", "admin"),
    )


# ======================== 交互式网页终端 WebSocket ========================
@router.websocket("/api/workbench/{node_id}/terminal")
async def terminal_websocket(
    websocket: WebSocket,
    node_id: str,
    token: Optional[str] = Query(default=None),
) -> None:
    """交互式网页终端双向通道：校验会话令牌、支持命令回显与清屏，断连自动清理。"""
    header_token = extract_bearer_token(websocket.headers.get("authorization"))
    raw_token = (token.strip() if token else None) or header_token
    if not verify_websocket_token(raw_token):
        await websocket.close(code=4401, reason="未授权访问或会话令牌已失效")
        return

    try:
        node = wb_service._get_node_or_404(node_id)
        root = wb_service._ensure_node_sandbox(node)
    except Exception:  # noqa: BLE001
        await websocket.close(code=4404, reason="指定算力节点不存在")
        return

    await websocket.accept()
    session_id = f"term-{uuid.uuid4().hex[:10]}"
    mode = get_runtime_mode()
    prompt = f"nexus@{node['id']}:/workspace$ "
    wb_service.ACTIVE_TERMINAL_SESSIONS[session_id] = {
        "node_id": node["id"],
        "mode": mode,
        "connected_at": utc_now_iso(),
    }
    write_audit_log(
        action="workbench.terminal_connect",
        resource=f"node:{node['id']}",
        detail=f"打开节点「{node['name']}」交互式网页终端（会话 {session_id}）",
    )

    try:
        banner = (
            f"欢迎连接星穹算力台远程终端 —— 节点：{node['name']}（{node['gpu_type']}，模式：{mode}）\n"
            "输入 `help` 查看常用运维命令，输入 `clear` 清屏，输入 `exit` 退出终端。\n"
            f"{prompt}"
        )
        await websocket.send_text(banner)

        while True:
            raw_msg = await websocket.receive_text()
            cmd_text = raw_msg
            # 兼容前端 JSON 帧格式与纯文本命令
            if raw_msg.startswith("{"):
                try:
                    parsed = json.loads(raw_msg)
                    if isinstance(parsed, dict):
                        msg_type = parsed.get("type")
                        if msg_type == "ping":
                            await websocket.send_text(json.dumps({"type": "pong", "ts": utc_now_iso()}))
                            continue
                        if msg_type == "resize":
                            continue
                        if msg_type == "input":
                            cmd_text = str(parsed.get("data") or "")
                except json.JSONDecodeError:
                    pass

            cleaned = cmd_text.strip()
            if not cleaned:
                await websocket.send_text(prompt)
                continue
            if cleaned == "clear":
                await websocket.send_text(f"\x1b[2J\x1b[H{prompt}")
                continue
            if cleaned in {"exit", "quit", "logout"}:
                await websocket.send_text("终端会话已安全关闭。\n")
                await websocket.close(code=1000)
                break

            _code, stdout_text, stderr_text = wb_service.exec_bash_sandbox(node, root, cleaned)
            reply = f"{stdout_text}{stderr_text}{prompt}"
            await websocket.send_text(reply)
    except WebSocketDisconnect:
        pass
    finally:
        wb_service.ACTIVE_TERMINAL_SESSIONS.pop(session_id, None)


# ======================== 安全外壳配置导出 ========================
@router.get("/api/workbench/{node_id}/ssh-config")
def export_ssh_config(
    node_id: str,
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """一键导出节点标准 ~/.ssh/config 与远程连接命令。"""
    return wb_service.generate_ssh_config(node_id)
