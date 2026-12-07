# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）算力账单核算与表格导出路由（/api/ledger/*）。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.security import require_auth
from app.services.quota_ledger import (
    export_ledger_csv_bytes,
    get_ledger_summary,
    list_ledger_records,
)

router = APIRouter(prefix="/api/ledger", tags=["账单核算"])


@router.get("/summary")
def api_ledger_summary(
    days: int = Query(default=30, ge=1, le=365, description="统计窗口天数"),
    _auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """获取多账号聚合余额、燃烧速率、预计续航、按账号/显卡分组统计与每日消耗趋势。"""
    return get_ledger_summary(days=days)


@router.get("/records")
def api_ledger_records(
    account_id: Optional[str] = Query(default=None),
    gpu_type: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """分页查询算力消耗账单流水明细。"""
    return list_ledger_records(
        account_id=account_id,
        gpu_type=gpu_type,
        limit=limit,
        offset=offset,
    )


@router.get("/export.csv")
def api_ledger_export_csv(
    account_id: Optional[str] = Query(default=None),
    gpu_type: Optional[str] = Query(default=None),
    _auth: Dict[str, Any] = Depends(require_auth),
) -> Response:
    """导出 UTF-8 带字节序标记（BOM）的简体中文算力消耗账单 CSV 文件。"""
    csv_bytes = export_ledger_csv_bytes(account_id=account_id, gpu_type=gpu_type)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="colab-nexus-ledger.csv"',
            "Cache-Control": "no-store",
        },
    )
