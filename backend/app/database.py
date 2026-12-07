# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）SQLite WAL 模式数据库底座与演示种子数据初始化模块。"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

from app.config import DEFAULT_ADMIN_PASSWORD, get_settings
from app.security import (
    encrypt_json_payload,
    encrypt_secret,
    generate_random_strong_password,
    hash_password,
    mask_proxy_url,
    save_vault_file,
    utc_now,
    utc_now_iso,
)

logger = logging.getLogger("colab_nexus.database")


SCHEMA_SQL = """
-- 管理员认证表（单例 id=1）
CREATE TABLE IF NOT EXISTS admin_auth (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    using_default_password INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

-- 管理员会话令牌表（仅存 SHA-256 哈希）
CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_admin_sessions_expires ON admin_sessions (expires_at);

-- 系统全局设置键值表
CREATE TABLE IF NOT EXISTS system_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 多账号安全保险库表
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    alias TEXT NOT NULL,
    email TEXT NOT NULL,
    tier TEXT NOT NULL DEFAULT 'pro',
    role TEXT NOT NULL DEFAULT 'compute',
    storage_account_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    proxy_encrypted TEXT NOT NULL DEFAULT '',
    proxy_url_masked TEXT,
    credentials_encrypted TEXT NOT NULL DEFAULT '',
    cu_balance REAL NOT NULL DEFAULT 0.0,
    cu_total_granted REAL NOT NULL DEFAULT 0.0,
    burn_rate_per_hour REAL NOT NULL DEFAULT 0.0,
    cooldown_until TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_accounts_status ON accounts (status);
CREATE INDEX IF NOT EXISTS idx_accounts_role ON accounts (role);

-- 三步 PKCE 开放授权临时会话表
CREATE TABLE IF NOT EXISTS oauth_pkce_sessions (
    session_id TEXT PRIMARY KEY,
    state TEXT NOT NULL UNIQUE,
    code_verifier TEXT NOT NULL,
    code_challenge TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_oauth_pkce_expires ON oauth_pkce_sessions (expires_at);

-- 计算单元 90 天先进先出（FIFO）滚动过期批次表
CREATE TABLE IF NOT EXISTS cu_batches (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    granted_cu REAL NOT NULL,
    remaining_cu REAL NOT NULL,
    granted_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_cu_batches_account_exp ON cu_batches (account_id, expires_at);

-- 混合算力池节点表（谷歌协作笔记本实例 + 自有安全外壳显卡服务器）
CREATE TABLE IF NOT EXISTS pool_nodes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'colab',
    account_id TEXT,
    gpu_type TEXT NOT NULL,
    vram_total_gb REAL NOT NULL DEFAULT 16.0,
    vram_used_gb REAL NOT NULL DEFAULT 0.0,
    disk_total_gb REAL NOT NULL DEFAULT 195.0,
    disk_used_gb REAL NOT NULL DEFAULT 0.0,
    gpu_util_percent REAL NOT NULL DEFAULT 0.0,
    cu_per_hour REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'running',
    lock_holder TEXT,
    locked_at TEXT,
    warm_ttl_seconds INTEGER NOT NULL DEFAULT 0,
    idle_seconds INTEGER NOT NULL DEFAULT 0,
    endpoint_url TEXT,
    ssh_host TEXT,
    ssh_port INTEGER NOT NULL DEFAULT 22,
    ssh_user TEXT,
    ssh_auth_type TEXT,
    ssh_credential_encrypted TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'simulation',
    verified_stopped INTEGER NOT NULL DEFAULT 0,
    last_heartbeat_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pool_nodes_status ON pool_nodes (status);
CREATE INDEX IF NOT EXISTS idx_pool_nodes_account ON pool_nodes (account_id);
CREATE INDEX IF NOT EXISTS idx_pool_nodes_source ON pool_nodes (source_type);

-- 并发抢卡任务表
CREATE TABLE IF NOT EXISTS racer_tasks (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    account_ids_json TEXT NOT NULL DEFAULT '[]',
    gpu_priority_json TEXT NOT NULL DEFAULT '[]',
    min_vram_gb REAL NOT NULL DEFAULT 16.0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    interval_seconds REAL NOT NULL DEFAULT 1.0,
    winner_account_id TEXT,
    winner_node_id TEXT,
    winner_gpu_type TEXT,
    winner_vram_gb REAL,
    cancelled_peers_count INTEGER NOT NULL DEFAULT 0,
    released_duplicates_count INTEGER NOT NULL DEFAULT 0,
    downgrade_rejections INTEGER NOT NULL DEFAULT 0,
    cooldown_skips INTEGER NOT NULL DEFAULT 0,
    logs_json TEXT NOT NULL DEFAULT '[]',
    mode TEXT NOT NULL DEFAULT 'simulation',
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_racer_tasks_created ON racer_tasks (created_at DESC);

-- 成本守卫规则表（单例 id=1）
CREATE TABLE IF NOT EXISTS guard_policies (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    warm_pool_ttl_minutes INTEGER NOT NULL DEFAULT 20,
    idle_shutdown_minutes INTEGER NOT NULL DEFAULT 15,
    session_cu_limit REAL NOT NULL DEFAULT 25.0,
    daily_cu_limit REAL NOT NULL DEFAULT 100.0,
    low_balance_threshold REAL NOT NULL DEFAULT 15.0,
    orphan_scan_interval_seconds INTEGER NOT NULL DEFAULT 300,
    auto_shutdown_enabled INTEGER NOT NULL DEFAULT 1,
    enforce_double_check_stop INTEGER NOT NULL DEFAULT 1,
    last_check_at TEXT,
    updated_at TEXT NOT NULL
);

-- 算力账单流水表
CREATE TABLE IF NOT EXISTS ledger_records (
    id TEXT PRIMARY KEY,
    account_id TEXT,
    account_alias TEXT NOT NULL DEFAULT '',
    node_id TEXT,
    gpu_type TEXT NOT NULL,
    duration_minutes REAL NOT NULL DEFAULT 0.0,
    cu_consumed REAL NOT NULL DEFAULT 0.0,
    mode TEXT NOT NULL DEFAULT 'simulation',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_created ON ledger_records (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger_records (account_id);

-- 统一网关接口密钥表（仅存 SHA-256 哈希与掩码前缀）
CREATE TABLE IF NOT EXISTS gateway_keys (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    key_prefix TEXT NOT NULL,
    scopes_json TEXT NOT NULL DEFAULT '["chat","messages","mcp"]',
    rate_limit_rpm INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_used_at TEXT,
    created_at TEXT NOT NULL
);

-- 统一网关路由与熔断配置表（单例 id=1）
CREATE TABLE IF NOT EXISTS gateway_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    routing_strategy TEXT NOT NULL DEFAULT 'lowest_latency',
    circuit_breaker_threshold INTEGER NOT NULL DEFAULT 3,
    circuit_breaker_cooldown_seconds INTEGER NOT NULL DEFAULT 60,
    max_retries INTEGER NOT NULL DEFAULT 2,
    timeout_seconds INTEGER NOT NULL DEFAULT 60,
    updated_at TEXT NOT NULL
);

-- 统一网关请求计量日志表
CREATE TABLE IF NOT EXISTS gateway_requests (
    id TEXT PRIMARY KEY,
    protocol TEXT NOT NULL,
    model TEXT NOT NULL,
    node_id TEXT,
    routing_strategy TEXT NOT NULL,
    status_code INTEGER NOT NULL DEFAULT 200,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'simulation',
    error_message TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gateway_requests_created ON gateway_requests (created_at DESC);

-- 远程工作台代码执行历史表
CREATE TABLE IF NOT EXISTS workbench_executions (
    id TEXT PRIMARY KEY,
    node_id TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'python',
    code TEXT NOT NULL,
    exit_code INTEGER NOT NULL DEFAULT 0,
    stdout TEXT NOT NULL DEFAULT '',
    stderr TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'simulation',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_exec_node ON workbench_executions (node_id, created_at DESC);

-- 配方广场表（预置配方 + 自定义导入工作流）
CREATE TABLE IF NOT EXISTS recipes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    builtin INTEGER NOT NULL DEFAULT 0,
    default_gpu TEXT NOT NULL DEFAULT 'L4',
    estimated_vram_gb REAL NOT NULL DEFAULT 16.0,
    estimated_disk_gb REAL NOT NULL DEFAULT 30.0,
    workflow_json TEXT NOT NULL DEFAULT '{}',
    extracted_params_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recipes_category ON recipes (category);

-- 配方一键部署任务表
CREATE TABLE IF NOT EXISTS recipe_deployments (
    id TEXT PRIMARY KEY,
    recipe_id TEXT NOT NULL,
    recipe_name TEXT NOT NULL,
    node_id TEXT NOT NULL,
    node_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    params_json TEXT NOT NULL DEFAULT '{}',
    access_url TEXT,
    logs_json TEXT NOT NULL DEFAULT '[]',
    mode TEXT NOT NULL DEFAULT 'simulation',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recipe_deployments_created ON recipe_deployments (created_at DESC);

-- 试验场任务与历史产物表
CREATE TABLE IF NOT EXISTS playground_tasks (
    id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'completed',
    output_text TEXT NOT NULL DEFAULT '',
    artifact_meta_json TEXT NOT NULL DEFAULT '{}',
    node_id TEXT,
    mode TEXT NOT NULL DEFAULT 'simulation',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_playground_tasks_created ON playground_tasks (created_at DESC);

-- 全系统操作审计日志表
CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL DEFAULT 'admin',
    action TEXT NOT NULL,
    resource TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    detail TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs (action);
"""


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """获取配置好 WAL 并发模式与字典行工厂的 SQLite 连接。"""
    target_path = db_path or get_settings().db_path
    target_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target_path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


@contextmanager
def db_session(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """数据库事务上下文管理器，自动提交或异常回滚并关闭连接。"""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_setting(key: str, default: Any = None) -> Any:
    """读取系统键值对设置（自动反序列化 JSON）。"""
    with db_session() as conn:
        row = conn.execute(
            "SELECT value_json FROM system_settings WHERE key = ?",
            (key,),
        ).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value_json"])
    except json.JSONDecodeError:
        return default


def set_setting(key: str, value: Any) -> None:
    """写入或更新系统键值对设置。"""
    now_iso = utc_now_iso()
    serialized = json.dumps(value, ensure_ascii=False)
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO system_settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (key, serialized, now_iso),
        )


def get_runtime_mode() -> str:
    """读取当前全局运行模式（simulation 仿真演练 / live 真实云端）。"""
    mode = str(get_setting("mode", get_settings().default_mode)).strip().lower()
    return mode if mode in {"simulation", "live"} else "simulation"


def set_runtime_mode(mode: str) -> str:
    """切换并持久化全局运行模式。"""
    normalized = mode.strip().lower()
    if normalized not in {"simulation", "live"}:
        raise ValueError("运行模式仅支持 simulation（仿真演练）或 live（真实云端）")
    set_setting("mode", normalized)
    return normalized


def write_audit_log(
    action: str,
    resource: str,
    detail: str,
    actor: str = "admin",
    status: str = "ok",
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """写入一条标准化操作审计日志，返回记录编号。"""
    log_id = f"aud-{uuid.uuid4().hex[:12]}"
    now_iso = utc_now_iso()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (id, actor, action, resource, status, detail, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                log_id,
                actor,
                action,
                resource,
                status,
                detail,
                json.dumps(metadata or {}, ensure_ascii=False),
                now_iso,
            ),
        )
    return log_id


def _ensure_builtin_recipes(conn: sqlite3.Connection, now_iso: str) -> None:
    """确保五类预置开箱即用配方已入库（幂等）。"""
    builtin_recipes = [
        (
            "recipe-llm-gateway",
            "开源大语言模型推理网关",
            "llm",
            "一键启动高吞吐大语言模型推理服务，自动接入星穹统一对话与智能体接口，内置显存量化防爆参数。",
            1,
            "A100-40GB",
            22.0,
            45.0,
            {
                "engine": "vllm",
                "model_id": "Qwen/Qwen2.5-14B-Instruct",
                "quantization": "int8",
                "max_model_len": 8192,
                "port": 8000,
            },
            [
                {"key": "model_id", "label": "模型标识", "type": "string", "default": "Qwen/Qwen2.5-14B-Instruct"},
                {"key": "quantization", "label": "量化精度", "type": "select", "default": "int8", "options": ["bf16", "int8", "int4"]},
                {"key": "max_model_len", "label": "上下文窗口", "type": "number", "default": 8192},
            ],
        ),
        (
            "recipe-node-drawing",
            "节点式视觉绘图工坊",
            "image",
            "预装主流文生图与图生图节点画布环境，支持工作流导入、批次出图与自动产物归档。",
            1,
            "L4",
            15.5,
            38.0,
            {
                "engine": "node-canvas",
                "checkpoint": "flux-schnell-fp8",
                "steps": 8,
                "resolution": "1024x1024",
            },
            [
                {"key": "checkpoint", "label": "基础绘图模型", "type": "string", "default": "flux-schnell-fp8"},
                {"key": "steps", "label": "采样步数", "type": "number", "default": 8},
                {"key": "resolution", "label": "输出分辨率", "type": "string", "default": "1024x1024"},
            ],
        ),
        (
            "recipe-video-studio",
            "音视频生成与渲染工坊",
            "video",
            "适配高显存节点的多帧视频生成与超分流水线，内置显存卸载优化，防止长视频显存溢出。",
            1,
            "A100-40GB",
            31.0,
            68.0,
            {
                "engine": "video-pipeline",
                "frames": 49,
                "fps": 24,
                "enable_cpu_offload": True,
            },
            [
                {"key": "frames", "label": "生成帧数", "type": "number", "default": 49},
                {"key": "fps", "label": "视频帧率", "type": "number", "default": 24},
                {"key": "enable_cpu_offload", "label": "开启内存卸载防爆", "type": "boolean", "default": True},
            ],
        ),
        (
            "recipe-audio-voice",
            "语音批量转写与配音室",
            "audio",
            "低显存高效运行的多语种字幕识别与高拟真语音合成套件，适合轻量显卡长时间稳定运行。",
            1,
            "T4",
            7.5,
            18.0,
            {
                "engine": "speech-suite",
                "asr_model": "whisper-large-v3-turbo",
                "tts_voice": "zh-CN-warm",
                "batch_size": 8,
            },
            [
                {"key": "asr_model", "label": "识别模型", "type": "string", "default": "whisper-large-v3-turbo"},
                {"key": "tts_voice", "label": "合成音色", "type": "string", "default": "zh-CN-warm"},
                {"key": "batch_size", "label": "并发批次大小", "type": "number", "default": 8},
            ],
        ),
        (
            "recipe-jupyter-lab",
            "免登交互式科学计算笔记本",
            "notebook",
            "预置常用深度学习与数据分析运行库，支持与本地编辑器安全外壳无缝直连与远端文件浏览。",
            1,
            "T4",
            4.0,
            15.0,
            {
                "engine": "jupyterlab",
                "python_version": "3.11",
                "mount_storage": True,
            },
            [
                {"key": "python_version", "label": "解释器版本", "type": "string", "default": "3.11"},
                {"key": "mount_storage", "label": "挂载分离存储账号云盘", "type": "boolean", "default": True},
            ],
        ),
    ]
    for item in builtin_recipes:
        conn.execute(
            """
            INSERT OR IGNORE INTO recipes (
                id, name, category, description, builtin, default_gpu,
                estimated_vram_gb, estimated_disk_gb, workflow_json,
                extracted_params_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item[0],
                item[1],
                item[2],
                item[3],
                item[4],
                item[5],
                item[6],
                item[7],
                json.dumps(item[8], ensure_ascii=False),
                json.dumps(item[9], ensure_ascii=False),
                now_iso,
                now_iso,
            ),
        )


def seed_demo_data(conn: sqlite3.Connection) -> None:
    """在空库且开启仿真演练种子数据时，写入高保真可交互演示数据（全部使用假域名与占位凭据）。"""
    existing = conn.execute("SELECT COUNT(*) AS cnt FROM accounts").fetchone()
    if existing and int(existing["cnt"]) > 0:
        return

    now = utc_now()
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    # 加密占位凭据（仅用于仿真模式演示，严禁使用真实令牌）
    demo_cred_1 = encrypt_json_payload(
        {"type": "simulation_oauth", "token": "DEMO-TOKEN-SIMULATION-ONLY-1"}
    )
    demo_cred_2 = encrypt_json_payload(
        {"type": "simulation_oauth", "token": "DEMO-TOKEN-SIMULATION-ONLY-2"}
    )
    demo_cred_3 = encrypt_json_payload(
        {"type": "simulation_oauth", "token": "DEMO-TOKEN-SIMULATION-ONLY-3"}
    )
    demo_proxy_raw = "http://demo-user:DEMO-PROXY-PASS@proxy-jp.example.invalid:8080"
    demo_proxy_enc = encrypt_secret(demo_proxy_raw)
    demo_proxy_masked = mask_proxy_url(demo_proxy_raw)

    # 同步写入独立加密保险库文件，验证 0600 隔离存储路径
    save_vault_file("account", "acc-demo-1", {"type": "simulation_oauth", "token": "DEMO-TOKEN-SIMULATION-ONLY-1"})
    save_vault_file("account", "acc-demo-2", {"type": "simulation_oauth", "token": "DEMO-TOKEN-SIMULATION-ONLY-2"})
    save_vault_file("account", "acc-demo-3", {"type": "simulation_oauth", "token": "DEMO-TOKEN-SIMULATION-ONLY-3"})

    accounts_seed = [
        (
            "acc-demo-3",
            "云端硬盘存储专用号",
            "demo-drive@example.invalid",
            "free",
            "storage",
            None,
            "active",
            "",
            None,
            demo_cred_3,
            0.0,
            0.0,
            0.0,
            None,
            None,
            now_iso,
            now_iso,
        ),
        (
            "acc-demo-1",
            "主力算力号（专业加强）",
            "demo-proplus@example.invalid",
            "pro_plus",
            "compute",
            "acc-demo-3",
            "active",
            demo_proxy_enc,
            demo_proxy_masked,
            demo_cred_1,
            320.5,
            500.0,
            5.3,
            None,
            None,
            now_iso,
            now_iso,
        ),
        (
            "acc-demo-2",
            "备用竞速号（专业版）",
            "demo-pro@example.invalid",
            "pro",
            "compute",
            "acc-demo-3",
            "active",
            "",
            None,
            demo_cred_2,
            86.0,
            100.0,
            2.1,
            None,
            None,
            now_iso,
            now_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO accounts (
            id, alias, email, tier, role, storage_account_id, status,
            proxy_encrypted, proxy_url_masked, credentials_encrypted,
            cu_balance, cu_total_granted, burn_rate_per_hour,
            cooldown_until, last_error, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        accounts_seed,
    )

    # 90 天先进先出计算单元批次（含一笔 8 天后即将到期预警批次）
    batches_seed = [
        (
            "batch-demo-1a",
            "acc-demo-1",
            100.0,
            25.0,
            (now - timedelta(days=82)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now + timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "早期算力包（即将过期）",
        ),
        (
            "batch-demo-1b",
            "acc-demo-1",
            400.0,
            295.5,
            (now - timedelta(days=22)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now + timedelta(days=68)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "专业加强版月度额度",
        ),
        (
            "batch-demo-2a",
            "acc-demo-2",
            100.0,
            86.0,
            (now - timedelta(days=36)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now + timedelta(days=54)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "专业版基础算力包",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO cu_batches (id, account_id, granted_cu, remaining_cu, granted_at, expires_at, note)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        batches_seed,
    )

    # 混合算力池演示节点（2 个协作笔记本实例 + 1 个自有安全外壳显卡机）
    demo_ssh_cred = encrypt_secret("DEMO-SSH-KEY-SIMULATION-ONLY")
    nodes_seed = [
        (
            "node-demo-a100",
            "东京推理主力 A100",
            "colab",
            "acc-demo-1",
            "A100-40GB",
            40.0,
            18.4,
            195.0,
            46.2,
            64.0,
            11.77,
            "running",
            "gateway-pool",
            now_iso,
            0,
            45,
            "http://127.0.0.1:8765/sim-node/node-demo-a100",
            None,
            22,
            None,
            None,
            "",
            "simulation",
            0,
            now_iso,
            now_iso,
            now_iso,
        ),
        (
            "node-demo-l4",
            "热池待命节点 L4",
            "colab",
            "acc-demo-2",
            "L4",
            24.0,
            3.2,
            195.0,
            21.5,
            12.0,
            4.82,
            "warm",
            None,
            None,
            960,
            180,
            "http://127.0.0.1:8765/sim-node/node-demo-l4",
            None,
            22,
            None,
            None,
            "",
            "simulation",
            0,
            now_iso,
            now_iso,
            now_iso,
        ),
        (
            "node-demo-ssh-4090",
            "自有机房 4090 节点",
            "ssh",
            None,
            "RTX-4090",
            24.0,
            7.8,
            500.0,
            112.0,
            38.0,
            0.0,
            "running",
            None,
            None,
            0,
            60,
            "http://198.51.100.42:8000",
            "198.51.100.42",
            22,
            "nexus",
            "private_key",
            demo_ssh_cred,
            "simulation",
            0,
            now_iso,
            now_iso,
            now_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO pool_nodes (
            id, name, source_type, account_id, gpu_type, vram_total_gb, vram_used_gb,
            disk_total_gb, disk_used_gb, gpu_util_percent, cu_per_hour, status,
            lock_holder, locked_at, warm_ttl_seconds, idle_seconds, endpoint_url,
            ssh_host, ssh_port, ssh_user, ssh_auth_type, ssh_credential_encrypted,
            mode, verified_stopped, last_heartbeat_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        nodes_seed,
    )

    # 近 7 天演示算力消耗账单流水
    ledger_seed = [
        ("led-demo-1", "acc-demo-1", "主力算力号（专业加强）", "node-demo-a100", "A100-40GB", 42.0, 8.24, "simulation", "大模型推理压力测试", 6),
        ("led-demo-2", "acc-demo-2", "备用竞速号（专业版）", "node-demo-l4", "L4", 55.0, 4.42, "simulation", "节点绘图工作流出图", 5),
        ("led-demo-3", "acc-demo-1", "主力算力号（专业加强）", "node-demo-a100", "A100-40GB", 65.0, 12.75, "simulation", "长上下文对话网关服务", 4),
        ("led-demo-4", "acc-demo-2", "备用竞速号（专业版）", "node-demo-l4", "L4", 30.0, 2.41, "simulation", "语音字幕批量转写", 3),
        ("led-demo-5", "acc-demo-1", "主力算力号（专业加强）", "node-demo-a100", "A100-40GB", 50.0, 9.81, "simulation", "微调试验与评测", 2),
        ("led-demo-6", "acc-demo-2", "备用竞速号（专业版）", "node-demo-l4", "L4", 48.0, 3.86, "simulation", "热池预热与推理回放", 1),
        ("led-demo-7", "acc-demo-1", "主力算力号（专业加强）", "node-demo-a100", "A100-40GB", 28.0, 5.49, "simulation", "今日实时推理会话", 0),
    ]
    for rec in ledger_seed:
        ts = (now - timedelta(days=rec[9])).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            """
            INSERT INTO ledger_records (
                id, account_id, account_alias, node_id, gpu_type,
                duration_minutes, cu_consumed, mode, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (rec[0], rec[1], rec[2], rec[3], rec[4], rec[5], rec[6], rec[7], rec[8], ts),
        )

    # 演示审计日志
    conn.execute(
        """
        INSERT INTO audit_logs (id, actor, action, resource, status, detail, metadata_json, created_at)
        VALUES (?, 'system', 'system.bootstrap', 'database', 'ok', ?, ?, ?)
        """,
        (
            f"aud-{uuid.uuid4().hex[:12]}",
            "星穹算力台仿真演练环境初始化完成，已加载演示账号、混合节点与预置配方",
            json.dumps({"mode": "simulation", "seeded": True}, ensure_ascii=False),
            now_iso,
        ),
    )


def init_db(seed_demo: Optional[bool] = None) -> None:
    """初始化数据库表结构、默认管理员认证、全局设置与可选仿真演示数据。"""
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    settings.sandbox_dir.mkdir(parents=True, exist_ok=True)

    now_iso = utc_now_iso()
    should_seed = settings.seed_demo if seed_demo is None else seed_demo

    with db_session() as conn:
        conn.executescript(SCHEMA_SQL)

        # 1. 初始化管理员口令记录
        auth_row = conn.execute("SELECT id FROM admin_auth WHERE id = 1").fetchone()
        if not auth_row:
            if settings.admin_password_env:
                initial_password = settings.admin_password_env
                using_default = initial_password == DEFAULT_ADMIN_PASSWORD or initial_password.startswith("DEMO-")
            elif settings.bootstrap_random_password:
                initial_password = generate_random_strong_password()
                using_default = False
                logger.warning("首次启动已生成随机管理员强口令（仅打印一次）：%s", initial_password)
            else:
                initial_password = DEFAULT_ADMIN_PASSWORD
                using_default = True
            pw_hash, pw_salt = hash_password(initial_password)
            conn.execute(
                """
                INSERT INTO admin_auth (id, password_hash, password_salt, using_default_password, updated_at)
                VALUES (1, ?, ?, ?, ?)
                """,
                (pw_hash, pw_salt, 1 if using_default else 0, now_iso),
            )

        # 2. 初始化默认系统全局设置
        default_settings: Dict[str, Any] = {
            "mode": settings.default_mode,
            "privacy_mask_default": False,
            "site_title": "星穹算力台",
            "default_proxy": settings.default_proxy,
            "webhooks": [],
        }
        for key, value in default_settings.items():
            conn.execute(
                """
                INSERT OR IGNORE INTO system_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, json.dumps(value, ensure_ascii=False), now_iso),
            )

        # 3. 初始化默认成本守卫规则
        conn.execute(
            """
            INSERT OR IGNORE INTO guard_policies (
                id, warm_pool_ttl_minutes, idle_shutdown_minutes,
                session_cu_limit, daily_cu_limit, low_balance_threshold,
                orphan_scan_interval_seconds, auto_shutdown_enabled,
                enforce_double_check_stop, last_check_at, updated_at
            ) VALUES (1, 20, 15, 25.0, 100.0, 15.0, 300, 1, 1, ?, ?)
            """,
            (now_iso, now_iso),
        )

        # 4. 初始化默认统一网关配置
        conn.execute(
            """
            INSERT OR IGNORE INTO gateway_config (
                id, routing_strategy, circuit_breaker_threshold,
                circuit_breaker_cooldown_seconds, max_retries, timeout_seconds, updated_at
            ) VALUES (1, 'lowest_latency', 3, 60, 2, 60, ?)
            """,
            (now_iso,),
        )

        # 5. 确保内置五类配方库始终就绪
        _ensure_builtin_recipes(conn, now_iso)

        # 6. 仿真模式下按开关注入可交互演示数据
        if should_seed:
            seed_demo_data(conn)
