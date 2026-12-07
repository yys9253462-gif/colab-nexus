# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）全局运行配置模块。

支持通过环境变量动态覆盖数据目录、数据库路径、运行模式与安全参数，
确保本地开发、生产容器部署与自动化测试之间的严格隔离。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import List


# 仓库根目录（backend/app/config.py 向上三层）
REPO_ROOT = Path(__file__).resolve().parents[2]
# 默认演示初始管理员口令（仅用于本地开箱体验，前端与状态接口会提示尽快修改）
DEFAULT_ADMIN_PASSWORD = "nexus-admin-2026"


def _parse_bool(value: str | None, default: bool) -> bool:
    """解析常见布尔环境变量字符串。"""
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(value: str | None, default: List[str]) -> List[str]:
    """解析逗号分隔的字符串列表环境变量。"""
    if not value or not value.strip():
        return list(default)
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    """不可变运行时配置对象。"""

    app_name: str
    version: str
    host: str
    port: int
    default_mode: str
    seed_demo: bool
    data_dir: Path
    db_path: Path
    vault_dir: Path
    sandbox_dir: Path
    frontend_dist_dir: Path
    log_level: str
    admin_password_env: str
    bootstrap_random_password: bool
    session_secret_env: str
    vault_master_key_env: str
    token_ttl_hours: int
    cors_origins: List[str]
    default_proxy: str
    default_webhook_url: str
    default_webhook_secret: str


def get_settings() -> Settings:
    """实时读取环境变量并构建配置快照（便于测试环境动态切换路径）。"""
    raw_data_dir = os.getenv("COLAB_NEXUS_DATA_DIR", "").strip()
    if raw_data_dir:
        data_dir = Path(raw_data_dir).expanduser().resolve()
    else:
        data_dir = (REPO_ROOT / "data").resolve()

    raw_db_path = os.getenv("COLAB_NEXUS_DB_PATH", "").strip()
    if raw_db_path:
        db_path = Path(raw_db_path).expanduser().resolve()
        # 当测试单独指定临时数据库路径时，将保险库与沙箱目录一并隔离至数据库所在目录
        effective_data_dir = db_path.parent
    else:
        effective_data_dir = data_dir
        db_path = (effective_data_dir / "nexus.db").resolve()

    vault_dir = (effective_data_dir / "vault").resolve()
    sandbox_dir = (effective_data_dir / "sandbox").resolve()

    raw_frontend_dist = os.getenv("COLAB_NEXUS_FRONTEND_DIST", "").strip()
    frontend_dist_dir = (
        Path(raw_frontend_dist).expanduser().resolve()
        if raw_frontend_dist
        else (REPO_ROOT / "frontend" / "dist").resolve()
    )

    mode = os.getenv("COLAB_NEXUS_MODE", "simulation").strip().lower()
    if mode not in {"simulation", "live"}:
        mode = "simulation"

    default_cors = [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:8765",
        "http://localhost:8765",
    ]

    return Settings(
        app_name="星穹算力台",
        version="0.1.0",
        host=os.getenv("COLAB_NEXUS_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=int(os.getenv("COLAB_NEXUS_PORT", "8765")),
        default_mode=mode,
        seed_demo=_parse_bool(os.getenv("COLAB_NEXUS_SEED_DEMO"), default=True),
        data_dir=effective_data_dir,
        db_path=db_path,
        vault_dir=vault_dir,
        sandbox_dir=sandbox_dir,
        frontend_dist_dir=frontend_dist_dir,
        log_level=(os.getenv("COLAB_NEXUS_LOG_LEVEL", "INFO").strip() or "INFO").upper(),
        admin_password_env=os.getenv("COLAB_NEXUS_ADMIN_PASSWORD", "").strip(),
        bootstrap_random_password=_parse_bool(
            os.getenv("COLAB_NEXUS_BOOTSTRAP_RANDOM_PASSWORD"), default=False
        ),
        session_secret_env=os.getenv("COLAB_NEXUS_SESSION_SECRET", "").strip(),
        vault_master_key_env=os.getenv("COLAB_NEXUS_VAULT_MASTER_KEY", "").strip(),
        token_ttl_hours=max(1, int(os.getenv("COLAB_NEXUS_TOKEN_TTL_HOURS", "168"))),
        cors_origins=_parse_csv(os.getenv("COLAB_NEXUS_CORS_ORIGINS"), default_cors),
        default_proxy=os.getenv("COLAB_NEXUS_DEFAULT_PROXY", "").strip(),
        default_webhook_url=os.getenv("COLAB_NEXUS_WEBHOOK_URL", "").strip(),
        default_webhook_secret=os.getenv("COLAB_NEXUS_WEBHOOK_SECRET", "").strip(),
    )
