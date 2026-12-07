# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）混合算力池与自有安全外壳显卡节点路由（/api/pool/*）。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from app.models import (
    NodeLockRequest,
    NodeOut,
    NodeReleaseRequest,
    NodeUnlockRequest,
    SSHNodeCreate,
)
from app.security import require_auth
from app.services.colab_driver import ColabDriverError
from app.services.ssh_node import (
    NodeLockedError,
    NodeNotFoundError,
    create_ssh_node,
    delete_node,
    list_nodes,
    lock_node,
    probe_node,
    release_node,
    scan_orphan_nodes,
    start_node,
    unlock_node,
)
from app.services.vault import AccountFrozenError

router = APIRouter(prefix="/api/pool", tags=["混合算力池"])


@router.get("/nodes")
def api_list_pool_nodes(
    source_type: Optional[str] = Query(default=None),
    node_status: Optional[str] = Query(default=None, alias="status"),
    gpu_type: Optional[str] = Query(default=None),
    _auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """获取混合算力池节点清单及实时显存统计。"""
    return list_nodes(source_type=source_type, status=node_status, gpu_type=gpu_type)


@router.post("/ssh-nodes", response_model=NodeOut, status_code=status.HTTP_201_CREATED)
def api_create_ssh_node(
    payload: SSHNodeCreate,
    auth: Dict[str, Any] = Depends(require_auth),
) -> NodeOut:
    """纳管自有安全外壳显卡服务器，凭据自动加密隔离存储。"""
    return create_ssh_node(payload, actor=auth.get("actor", "admin"))


@router.post("/scan-orphans")
async def api_scan_orphans(
    auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """跨所有健康账号巡检并捕获云端游离实例，防止遗忘关机持续计费。"""
    return await scan_orphan_nodes(actor=auth.get("actor", "admin"))


@router.post("/nodes/{node_id}/probe")
async def api_probe_node(
    node_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Any:
    """对指定算力节点发起探活并刷新显存、磁盘与算力负载遥测。"""
    try:
        return await probe_node(node_id, actor=auth.get("actor", "admin"))
    except NodeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AccountFrozenError as exc:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": str(exc), "code": "ACCOUNT_FROZEN"},
        )
    except ColabDriverError as exc:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": str(exc), "code": "DRIVER_ERROR"},
        )


@router.post("/nodes/{node_id}/lock")
def api_lock_node(
    node_id: str,
    payload: NodeLockRequest,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Any:
    """申请节点原子独占锁防止多任务并发撞卡。"""
    try:
        node = lock_node(
            node_id=node_id,
            holder=payload.holder,
            reason=payload.reason,
            actor=auth.get("actor", "admin"),
        )
        return {"ok": True, "node": node}
    except NodeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except NodeLockedError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "code": "NODE_LOCKED"},
        )


@router.post("/nodes/{node_id}/unlock")
def api_unlock_node(
    node_id: str,
    payload: Optional[NodeUnlockRequest] = None,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Any:
    """解除节点独占锁。"""
    req = payload or NodeUnlockRequest()
    try:
        node = unlock_node(
            node_id=node_id,
            holder=req.holder,
            force=req.force,
            actor=auth.get("actor", "admin"),
        )
        return {"ok": True, "node": node}
    except NodeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except NodeLockedError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "code": "NODE_LOCKED"},
        )


@router.post("/nodes/{node_id}/start")
async def api_start_node(
    node_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Any:
    """启动已停机节点或将热池待命节点无缝激活为活跃运行状态。"""
    try:
        return await start_node(node_id, actor=auth.get("actor", "admin"))
    except NodeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AccountFrozenError as exc:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": str(exc), "code": "ACCOUNT_FROZEN"},
        )


@router.post("/nodes/{node_id}/release")
async def api_release_node(
    node_id: str,
    payload: Optional[NodeReleaseRequest] = None,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Any:
    """安全释放停机并执行强制二次停费核验，自动结算计算单元账单。"""
    req = payload or NodeReleaseRequest()
    try:
        return await release_node(
            node_id=node_id,
            force=req.force,
            reason=req.reason,
            actor=auth.get("actor", "admin"),
        )
    except NodeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except NodeLockedError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "code": "NODE_LOCKED"},
        )
    except ColabDriverError as exc:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": str(exc), "code": "DRIVER_ERROR"},
        )


@router.delete("/nodes/{node_id}")
def api_delete_node(
    node_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """从混合算力池中永久移除指定节点并清理加密凭据。"""
    try:
        return delete_node(node_id, actor=auth.get("actor", "admin"))
    except NodeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
