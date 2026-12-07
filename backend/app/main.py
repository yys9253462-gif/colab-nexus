# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）FastAPI 后端应用主入口。

职责：
1. 生命周期管理（数据库初始化、可选成本守卫后台巡检协程安全启停）；
2. 公开健康检查（/api/health）与管理员会话鉴权路由（/api/auth/*）；
3. 按模块安全动态挂载全部业务路由（多账号保险库、混合算力池、抢卡守卫、账单、网关、智能体协议、工作台、配方、系统设置）；
4. 同源静态托管已构建的前端页面（frontend/dist）并支持单页应用刷新回退。
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app import __version__
from app.config import DEFAULT_ADMIN_PASSWORD, get_settings
from app.database import (
    db_session,
    get_runtime_mode,
    get_setting,
    init_db,
    write_audit_log,
)
from app.models import (
    AuthStatusResponse,
    ChangePasswordRequest,
    HealthResponse,
    LoginRequest,
    LoginResponse,
    SimpleOkResponse,
)
from app.security import (
    create_admin_session,
    extract_bearer_token,
    hash_password,
    require_auth,
    revoke_admin_session_token,
    utc_now_iso,
    verify_admin_session_token,
    verify_password,
)

logger = logging.getLogger("colab_nexus.main")

# 全系统计划挂载的九大业务子路由模块清单
FEATURE_ROUTER_MODULES: List[str] = [
    "app.routers.accounts",
    "app.routers.pool",
    "app.routers.racer",
    "app.routers.ledger",
    "app.routers.gateway",
    "app.routers.mcp",
    "app.routers.workbench",
    "app.routers.recipes",
    "app.routers.system",
]


def _mount_feature_routers(application: FastAPI) -> List[str]:
    """按模块安全导入并挂载全部已就绪的业务子路由，避免并行开发阶段未落盘文件阻塞启动。"""
    mounted: List[str] = []
    for module_name in FEATURE_ROUTER_MODULES:
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            # 仅当目标子路由本身尚未创建时跳过；内部依赖缺失必须显式暴露
            if exc.name == module_name:
                logger.info("子路由模块尚未落盘，暂缓挂载：%s", module_name)
                continue
            raise
        router = getattr(module, "router", None)
        if router is not None:
            application.include_router(router)
            mounted.append(module_name.rsplit(".", 1)[-1])
    application.state.mounted_routers = mounted
    return mounted


@asynccontextmanager
async def lifespan(application: FastAPI):
    """应用启动与关闭生命周期钩子。"""
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    init_db()

    # 若成本守卫模块已就绪且暴露后台巡检入口，则托管其异步任务生命周期
    guard_task: Optional[asyncio.Task[Any]] = None
    try:
        guard_mod = importlib.import_module("app.services.cost_guard")
        loop_fn = getattr(guard_mod, "cost_guard_background_loop", None)
        if callable(loop_fn):
            guard_task = asyncio.create_task(loop_fn())
            logger.info("成本守卫后台异步巡检协程已启动")
    except ModuleNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("启动成本守卫后台巡检失败（已降级为手动巡检）：%s", exc)

    try:
        yield
    finally:
        if guard_task is not None:
            guard_task.cancel()
            try:
                await guard_task
            except asyncio.CancelledError:
                pass
            logger.info("成本守卫后台巡检协程已安全停止")


def create_app() -> FastAPI:
    """工厂函数：构建完整配置好的星穹算力台应用实例。"""
    settings = get_settings()
    application = FastAPI(
        title="星穹算力台（colab-nexus）",
        description="谷歌协作笔记本多账号混合算力与全能网页工作台后端接口",
        version=__version__,
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(ValueError)
    async def value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
        """将业务参数校验异常统一转换为可读中文 400 响应。"""
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": str(exc), "code": "INVALID_PARAMETER"},
        )

    # ======================== 健康检查与管理员鉴权 ========================
    @application.get("/api/health", response_model=HealthResponse, tags=["系统健康"])
    def health_check() -> HealthResponse:
        """返回服务健康状态、运行模式、数据库连通性与前端产物就绪标记。"""
        db_ok = True
        try:
            with db_session() as conn:
                conn.execute("SELECT 1").fetchone()
        except Exception:  # noqa: BLE001
            db_ok = False
        current_settings = get_settings()
        frontend_ready = (current_settings.frontend_dist_dir / "index.html").is_file()
        return HealthResponse(
            status="ok" if db_ok else "degraded",
            service="colab-nexus",
            version=__version__,
            mode=get_runtime_mode(),
            timestamp=utc_now_iso(),
            db_ok=db_ok,
            frontend_ready=frontend_ready,
            mounted_routers=list(getattr(application.state, "mounted_routers", [])),
        )

    @application.get("/api/auth/status", response_model=AuthStatusResponse, tags=["安全认证"])
    def auth_status(authorization: Optional[str] = Header(default=None)) -> AuthStatusResponse:
        """查询当前登录态、默认口令提醒与系统默认隐私打码设置。"""
        raw_token = extract_bearer_token(authorization)
        authenticated = verify_admin_session_token(raw_token)
        with db_session() as conn:
            row = conn.execute(
                "SELECT using_default_password FROM admin_auth WHERE id = 1"
            ).fetchone()
        using_default = bool(row and int(row["using_default_password"]) == 1)
        privacy_default = bool(get_setting("privacy_mask_default", False))
        hint = (
            f"当前启用默认初始演示口令（{DEFAULT_ADMIN_PASSWORD}），请登录后尽快在系统设置中修改。"
            if using_default
            else "请输入管理员口令以进入控制台。"
        )
        return AuthStatusResponse(
            authenticated=authenticated,
            initialized=bool(row),
            using_default_password=using_default,
            mode=get_runtime_mode(),
            privacy_mask_default=privacy_default,
            username="admin",
            hint=hint,
        )

    @application.post("/api/auth/login", response_model=LoginResponse, tags=["安全认证"])
    def auth_login(payload: LoginRequest) -> LoginResponse:
        """校验管理员口令并签发高熵会话令牌。"""
        with db_session() as conn:
            row = conn.execute(
                "SELECT password_hash, password_salt, using_default_password FROM admin_auth WHERE id = 1"
            ).fetchone()
        if not row or not verify_password(payload.password, row["password_hash"], row["password_salt"]):
            write_audit_log(
                action="auth.login",
                resource="admin",
                detail="管理员登录失败：口令校验未通过",
                actor="anonymous",
                status="failed",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="管理员口令错误，请重试",
            )
        token, expires_at = create_admin_session()
        write_audit_log(
            action="auth.login",
            resource="admin",
            detail="管理员登录成功并签发新会话令牌",
            actor="admin",
            status="ok",
        )
        return LoginResponse(
            token=token,
            token_type="bearer",
            expires_at=expires_at,
            using_default_password=bool(int(row["using_default_password"]) == 1),
            mode=get_runtime_mode(),
        )

    @application.post("/api/auth/logout", response_model=SimpleOkResponse, tags=["安全认证"])
    def auth_logout(auth_ctx: Dict[str, Any] = Depends(require_auth)) -> SimpleOkResponse:
        """安全注销当前管理员会话令牌。"""
        revoke_admin_session_token(auth_ctx.get("token"))
        write_audit_log(
            action="auth.logout",
            resource="admin",
            detail="管理员已主动退出登录并吊销当前会话",
            actor="admin",
            status="ok",
        )
        return SimpleOkResponse(ok=True, message="已安全退出登录")

    @application.post("/api/auth/password", response_model=SimpleOkResponse, tags=["安全认证"])
    def auth_change_password(
        payload: ChangePasswordRequest,
        _auth_ctx: Dict[str, Any] = Depends(require_auth),
    ) -> SimpleOkResponse:
        """校验旧口令并更新管理员口令哈希。"""
        with db_session() as conn:
            row = conn.execute(
                "SELECT password_hash, password_salt FROM admin_auth WHERE id = 1"
            ).fetchone()
            if not row or not verify_password(
                payload.old_password, row["password_hash"], row["password_salt"]
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="原管理员口令不正确",
                )
            new_hash, new_salt = hash_password(payload.new_password)
            conn.execute(
                """
                UPDATE admin_auth
                SET password_hash = ?, password_salt = ?, using_default_password = 0, updated_at = ?
                WHERE id = 1
                """,
                (new_hash, new_salt, utc_now_iso()),
            )
        write_audit_log(
            action="auth.password_change",
            resource="admin",
            detail="管理员口令已安全更新",
            actor="admin",
            status="ok",
        )
        return SimpleOkResponse(ok=True, message="管理员口令已更新")

    # ======================== 挂载业务功能子路由 ========================
    _mount_feature_routers(application)

    # ======================== 同源前端静态资产与 SPA 回退 ========================
    @application.get("/", include_in_schema=False)
    def serve_frontend_root():
        """返回前端首页；若尚未构建前端产物则返回中文指引 JSON。"""
        dist_dir = get_settings().frontend_dist_dir
        index_file = dist_dir / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
        return JSONResponse(
            {
                "service": "星穹算力台（colab-nexus）",
                "status": "backend_ready",
                "message": "后端服务已就绪，前端静态产物（frontend/dist）尚未构建，请先运行前端构建命令或访问 /docs 查看接口文档。",
            }
        )

    @application.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend_spa(full_path: str):
        """托管 frontend/dist 静态文件并为前端路由提供单页应用回退，严格隔离接口路径。"""
        normalized = full_path.lstrip("/")
        if (
            normalized.startswith("api/")
            or normalized == "api"
            or normalized.startswith("v1/")
            or normalized == "v1"
            or normalized == "mcp"
            or normalized.startswith("mcp/")
            or normalized in {"docs", "redoc", "openapi.json"}
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"请求的接口路径不存在：/{normalized}",
            )

        dist_dir = get_settings().frontend_dist_dir.resolve()
        if not dist_dir.is_dir():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="前端静态构建目录尚未就绪",
            )

        candidate = (dist_dir / normalized).resolve()
        try:
            candidate.relative_to(dist_dir)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="拒绝非法静态资源路径访问",
            ) from exc

        if candidate.is_file():
            return FileResponse(candidate)

        index_file = dist_dir / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="未找到对应静态资源",
        )

    return application


app = create_app()
