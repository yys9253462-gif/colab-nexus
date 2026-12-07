# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）配方广场、显存防爆矩阵与试验场路由模块。"""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, Query, status

from app.models import (
    PlaygroundChatRequest,
    PlaygroundTaskCreate,
    PlaygroundTaskOut,
    RecipeDeployRequest,
    RecipeDeploymentOut,
    RecipeImportRequest,
    RecipeOut,
    VRAMMatrixRequest,
)
from app.security import require_auth
from app.services import recipes as recipes_service

router = APIRouter(tags=["配方广场与试验场"])


# ======================== 配方广场与显存评估矩阵 ========================
@router.get("/api/recipes")
def get_recipes(
    category: Optional[str] = Query(default=None),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """获取预置与自定义导入的全部配方列表。"""
    return recipes_service.list_recipes(category=category)


@router.post("/api/recipes/import", response_model=RecipeOut, status_code=status.HTTP_201_CREATED)
def import_recipe(
    req: RecipeImportRequest,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> RecipeOut:
    """粘贴导入自定义工作流 JSON 并自动抽取可调表单参数。"""
    return recipes_service.import_custom_recipe(req, actor=auth_ctx.get("actor", "admin"))


@router.get("/api/recipes/vram-matrix")
def get_vram_matrix(
    model_params_b: float = Query(default=14.0, gt=0.1, le=1000.0),
    quantization: Literal["fp16", "bf16", "int8", "int4", "gguf_q4"] = Query(default="int8"),
    context_length: int = Query(default=8192, ge=512, le=262144),
    batch_size: int = Query(default=1, ge=1, le=64),
    extra_overhead_gb: float = Query(default=2.0, ge=0.0, le=64.0),
    estimated_disk_gb: float = Query(default=35.0, ge=1.0, le=500.0),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """通过查询参数核算五档显卡显存与 195GB 磁盘防爆安全矩阵。"""
    req = VRAMMatrixRequest(
        model_params_b=model_params_b,
        quantization=quantization,
        context_length=context_length,
        batch_size=batch_size,
        extra_overhead_gb=extra_overhead_gb,
        estimated_disk_gb=estimated_disk_gb,
    )
    return recipes_service.evaluate_vram_matrix(req)


@router.post("/api/recipes/vram-matrix")
def post_vram_matrix(
    req: VRAMMatrixRequest,
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """通过请求体核算五档显卡显存与 195GB 磁盘防爆安全矩阵。"""
    return recipes_service.evaluate_vram_matrix(req)


@router.post(
    "/api/recipes/deploy",
    response_model=RecipeDeploymentOut,
    status_code=status.HTTP_201_CREATED,
)
def deploy_recipe_endpoint(
    req: RecipeDeployRequest,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> RecipeDeploymentOut:
    """一键部署指定配方至目标算力节点（显存或磁盘超限时硬拦截）。"""
    return recipes_service.deploy_recipe(req, actor=auth_ctx.get("actor", "admin"))


@router.get("/api/recipes/deployments")
def get_recipe_deployments(
    limit: int = Query(default=30, ge=1, le=200),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """查询历史配方一键部署记录。"""
    return recipes_service.list_deployments(limit=limit)


# ======================== 试验场对话与任务归档 ========================
@router.post("/api/playground/chat")
async def playground_chat(
    req: PlaygroundChatRequest,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """试验场快速对话测试，直连统一网关并归档结果。"""
    return await recipes_service.run_playground_chat(req, actor=auth_ctx.get("actor", "admin"))


@router.get("/api/playground/tasks")
def get_playground_tasks(
    task_type: Optional[str] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
    _auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """按时间倒序获取试验场多模态历史任务与归档产物列表。"""
    return recipes_service.list_playground_tasks(task_type=task_type, limit=limit)


@router.post(
    "/api/playground/tasks",
    response_model=PlaygroundTaskOut,
    status_code=status.HTTP_201_CREATED,
)
def create_playground_task(
    req: PlaygroundTaskCreate,
    auth_ctx: Dict[str, Any] = Depends(require_auth),
) -> PlaygroundTaskOut:
    """提交生图/视频/音频/推理试验场任务并归档产物。"""
    return recipes_service.submit_playground_task(req, actor=auth_ctx.get("actor", "admin"))
