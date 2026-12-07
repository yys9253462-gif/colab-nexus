# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）多账号安全保险库路由（/api/accounts/*）。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from app.models import (
    AccountCreate,
    AccountImportRequest,
    AccountOut,
    AccountUpdate,
    CUBatchCreate,
    PKCECallbackRequest,
    PKCEStartRequest,
    PKCEStartResponse,
)
from app.security import require_auth
from app.services.vault import (
    AccountFrozenError,
    AccountNotFoundError,
    add_account_batch,
    complete_pkce_callback,
    create_account,
    delete_account,
    import_local_credentials,
    list_accounts,
    set_account_frozen,
    start_pkce_flow,
    test_account_proxy,
    update_account,
)

router = APIRouter(prefix="/api/accounts", tags=["多账号安全保险库"])


@router.get("")
def api_list_accounts(
    account_status: Optional[str] = Query(default=None, alias="status"),
    tier: Optional[str] = Query(default=None),
    role: Optional[str] = Query(default=None),
    _auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """查询多账号保险库脱敏列表与汇总指标。"""
    return list_accounts(status=account_status, tier=tier, role=role)


@router.post("", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
def api_create_account(
    payload: AccountCreate,
    auth: Dict[str, Any] = Depends(require_auth),
) -> AccountOut:
    """新建多账号保险库记录并加密落盘凭据。"""
    return create_account(payload, actor=auth.get("actor", "admin"))


@router.post("/oauth/pkce/start", response_model=PKCEStartResponse)
def api_pkce_start(
    payload: PKCEStartRequest,
    auth: Dict[str, Any] = Depends(require_auth),
) -> PKCEStartResponse:
    """发起网页三步 PKCE 开放授权第一步，返回授权访问链接与校验参数。"""
    return start_pkce_flow(payload, actor=auth.get("actor", "admin"))


@router.post("/oauth/pkce/callback")
async def api_pkce_callback(
    payload: PKCECallbackRequest,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """完成网页三步 PKCE 开放授权第三步回调换证并加密入库。"""
    return await complete_pkce_callback(payload, actor=auth.get("actor", "admin"))


@router.post("/import")
def api_import_account(
    payload: AccountImportRequest,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """导入本地已有开放授权 JSON 凭据并加密写入独立保险库。"""
    return import_local_credentials(payload, actor=auth.get("actor", "admin"))


@router.patch("/{account_id}", response_model=AccountOut)
def api_update_account(
    account_id: str,
    payload: AccountUpdate,
    auth: Dict[str, Any] = Depends(require_auth),
) -> AccountOut:
    """局部更新账号别名、订阅档位、角色、存算分离绑定、独立代理或余额。"""
    try:
        return update_account(account_id, payload, actor=auth.get("actor", "admin"))
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.delete("/{account_id}")
def api_delete_account(
    account_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """安全清除账号记录、90 天批次与独立加密凭据文件。"""
    try:
        return delete_account(account_id, actor=auth.get("actor", "admin"))
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post("/{account_id}/freeze", response_model=AccountOut)
def api_freeze_account(
    account_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> AccountOut:
    """冻结指定账号，彻底阻断全部云端接口调用与抢卡探测。"""
    try:
        return set_account_frozen(account_id, frozen=True, actor=auth.get("actor", "admin"))
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post("/{account_id}/unfreeze", response_model=AccountOut)
def api_unfreeze_account(
    account_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> AccountOut:
    """解冻指定账号恢复参与算力池与抢卡调度。"""
    try:
        return set_account_frozen(account_id, frozen=False, actor=auth.get("actor", "admin"))
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post("/{account_id}/proxy/test")
async def api_test_account_proxy(
    account_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> Any:
    """对账号配置的独立出口代理通道执行连通性自检。"""
    try:
        return await test_account_proxy(account_id, actor=auth.get("actor", "admin"))
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except AccountFrozenError as exc:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": str(exc), "code": "ACCOUNT_FROZEN"},
        )


@router.post("/{account_id}/batches", response_model=AccountOut)
def api_add_account_batch(
    account_id: str,
    payload: CUBatchCreate,
    auth: Dict[str, Any] = Depends(require_auth),
) -> AccountOut:
    """为指定账号追加一笔 90 天滚动有效期计算单元批次。"""
    try:
        return add_account_batch(
            account_id=account_id,
            granted_cu=payload.granted_cu,
            valid_days=payload.valid_days,
            note=payload.note,
            actor=auth.get("actor", "admin"),
        )
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
