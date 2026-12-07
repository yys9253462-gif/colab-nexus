# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）并发竞速抢卡器（/api/racer/*）与成本守卫（/api/guard/*）路由。"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from app.models import GuardPolicyOut, GuardPolicyUpdate, RacerTaskCreate, RacerTaskOut
from app.security import require_auth
from app.services.cost_guard import (
    evaluate_cost_guard,
    get_guard_policy,
    update_guard_policy,
)
from app.services.racer import (
    RacerTaskNotFoundError,
    cancel_racer_task,
    create_racer_task,
    get_racer_task,
    list_racer_tasks,
    racer_event_bus,
)

router = APIRouter(tags=["并发抢卡与成本守卫"])


# ======================== 并发竞速抢卡器（/api/racer/*） ========================
@router.get("/api/racer/tasks")
def api_list_racer_tasks(
    limit: int = Query(default=50, ge=1, le=200),
    _auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """查询并发竞速抢卡任务历史与执行状态列表。"""
    return list_racer_tasks(limit=limit)


@router.post("/api/racer/tasks", response_model=RacerTaskOut, status_code=status.HTTP_201_CREATED)
async def api_create_racer_task(
    payload: RacerTaskCreate,
    auth: Dict[str, Any] = Depends(require_auth),
) -> RacerTaskOut:
    """发起多账号并发竞速抢卡任务（支持防降级显存下限与单号限流冷却隔离）。"""
    return await create_racer_task(payload, actor=auth.get("actor", "admin"))


@router.get("/api/racer/stream")
async def api_racer_stream(
    replay: int = Query(default=10, ge=0, le=80, description="建立连接时回放最近日志条数"),
    once: bool = Query(default=False, description="仅推送当前就绪与回放帧后立即结束（便于冒烟自检）"),
    _auth: Dict[str, Any] = Depends(require_auth),
) -> StreamingResponse:
    """SSE 实时事件流接口，持续向网页终端推送并发抢卡过程日志（支持 ?token= 鉴权）。"""
    return StreamingResponse(
        racer_event_bus.subscribe(replay_recent=replay, once=once),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/racer/tasks/{task_id}", response_model=RacerTaskOut)
def api_get_racer_task(
    task_id: str,
    _auth: Dict[str, Any] = Depends(require_auth),
) -> RacerTaskOut:
    """获取指定并发抢卡任务的详细过程日志与胜出节点信息。"""
    try:
        return get_racer_task(task_id)
    except RacerTaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/api/racer/tasks/{task_id}/cancel", response_model=RacerTaskOut)
async def api_cancel_racer_task(
    task_id: str,
    auth: Dict[str, Any] = Depends(require_auth),
) -> RacerTaskOut:
    """主动取消正在进行或排队中的抢卡任务。"""
    try:
        return await cancel_racer_task(task_id, actor=auth.get("actor", "admin"))
    except RacerTaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


# ======================== 多级成本守卫（/api/guard/*） ========================
@router.get("/api/guard/policy", response_model=GuardPolicyOut)
def api_get_guard_policy(
    _auth: Dict[str, Any] = Depends(require_auth),
) -> GuardPolicyOut:
    """查询当前多级成本守卫规则配置与实时风险告警清单。"""
    return get_guard_policy()


@router.put("/api/guard/policy", response_model=GuardPolicyOut)
def api_update_guard_policy(
    payload: GuardPolicyUpdate,
    auth: Dict[str, Any] = Depends(require_auth),
) -> GuardPolicyOut:
    """修改热池保活时长、闲置停机、单会话/每日预算上限与低余额红线规则。"""
    return update_guard_policy(payload, actor=auth.get("actor", "admin"))


@router.post("/api/guard/evaluate")
async def api_evaluate_guard(
    auth: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    """立即手动触发一次成本守卫全面评估与自动保护停机。"""
    return await evaluate_cost_guard(trigger="manual", actor=auth.get("actor", "admin"))
