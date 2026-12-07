# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）全模块共享 Pydantic 数据模型定义。

本文件与 docs/API_CONTRACT.md 保持严格同步，供全部后端服务与路由模块共同引用。
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


# ======================== 通用枚举别名 ========================
RuntimeMode = Literal["simulation", "live"]
AccountTier = Literal["free", "pro", "pro_plus", "enterprise"]
AccountRole = Literal["compute", "storage", "hybrid"]
AccountStatus = Literal["active", "frozen", "cooldown", "expired"]
NodeSourceType = Literal["colab", "ssh"]
NodeStatus = Literal["running", "warm", "stopped", "orphan", "error"]
RoutingStrategy = Literal[
    "round_robin",
    "lowest_latency",
    "lowest_cost",
    "highest_balance",
    "failover",
]
WebhookChannel = Literal["webhook", "telegram", "wecom", "dingtalk"]
RecipeCategory = Literal["llm", "image", "video", "audio", "notebook", "custom"]


# ======================== 认证与健康检查 ========================
class HealthResponse(BaseModel):
    """健康探活响应体。"""

    status: str = "ok"
    service: str = "colab-nexus"
    version: str = "0.1.0"
    mode: RuntimeMode = "simulation"
    timestamp: str
    db_ok: bool = True
    frontend_ready: bool = False
    mounted_routers: List[str] = Field(default_factory=list)


class AuthStatusResponse(BaseModel):
    """当前认证状态与登录引导信息。"""

    authenticated: bool
    initialized: bool = True
    using_default_password: bool = True
    mode: RuntimeMode = "simulation"
    privacy_mask_default: bool = False
    username: str = "admin"
    hint: str = ""


class LoginRequest(BaseModel):
    """管理员登录请求。"""

    password: str = Field(..., min_length=1, description="管理员口令")


class LoginResponse(BaseModel):
    """管理员登录成功响应。"""

    token: str
    token_type: str = "bearer"
    expires_at: str
    using_default_password: bool
    mode: RuntimeMode


class ChangePasswordRequest(BaseModel):
    """修改管理员口令请求。"""

    old_password: str = Field(..., min_length=1, description="原管理员口令")
    new_password: str = Field(..., min_length=8, max_length=128, description="新管理员口令（至少 8 位）")


class SimpleOkResponse(BaseModel):
    """通用成功响应。"""

    ok: bool = True
    message: str = "操作成功"


# ======================== 多账号安全保险库 ========================
class CUBatchOut(BaseModel):
    """计算单元 90 天先进先出批次明细。"""

    id: str
    granted_cu: float
    remaining_cu: float
    granted_at: str
    expires_at: str
    days_left: int
    note: str = ""


class CUBatchCreate(BaseModel):
    """追加计算单元充值批次请求。"""

    granted_cu: float = Field(..., gt=0, description="新增计算单元数量")
    valid_days: int = Field(default=90, ge=1, le=365, description="有效天数，默认 90 天")
    note: str = Field(default="新增算力充值包", max_length=200)


class AccountOut(BaseModel):
    """对外展示的账号安全视图（永不包含真实凭据或代理明文密码）。"""

    id: str
    alias: str
    email: str
    tier: AccountTier
    role: AccountRole
    storage_account_id: Optional[str] = None
    status: AccountStatus
    proxy_url_masked: Optional[str] = None
    has_proxy: bool = False
    has_credentials: bool = False
    cu_balance: float = 0.0
    cu_total_granted: float = 0.0
    burn_rate_per_hour: float = 0.0
    estimated_hours_remaining: Optional[float] = None
    expiring_soon_cu: float = 0.0
    cooldown_until: Optional[str] = None
    last_error: Optional[str] = None
    created_at: str
    updated_at: str
    cu_batches: List[CUBatchOut] = Field(default_factory=list)


class AccountCreate(BaseModel):
    """新增账号请求。"""

    alias: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., min_length=3, max_length=160)
    tier: AccountTier = "pro"
    role: AccountRole = "compute"
    storage_account_id: Optional[str] = None
    proxy_url: Optional[str] = None
    cu_balance: float = Field(default=100.0, ge=0.0)
    credentials_json: Optional[Dict[str, Any]] = None


class AccountUpdate(BaseModel):
    """局部更新账号配置请求。"""

    alias: Optional[str] = Field(default=None, min_length=1, max_length=80)
    tier: Optional[AccountTier] = None
    role: Optional[AccountRole] = None
    storage_account_id: Optional[str] = None
    proxy_url: Optional[str] = None
    cu_balance: Optional[float] = Field(default=None, ge=0.0)
    burn_rate_per_hour: Optional[float] = Field(default=None, ge=0.0)


class PKCEStartRequest(BaseModel):
    """网页三步 PKCE 开放授权第一步请求。"""

    alias: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., min_length=3, max_length=160)
    tier: AccountTier = "pro"
    role: AccountRole = "compute"
    storage_account_id: Optional[str] = None
    proxy_url: Optional[str] = None


class PKCEStartResponse(BaseModel):
    """网页三步 PKCE 开放授权链接响应。"""

    session_id: str
    state: str
    code_challenge: str
    auth_url: str
    mode: RuntimeMode
    expires_at: str
    instructions: str


class PKCECallbackRequest(BaseModel):
    """网页三步 PKCE 开放授权第三步回调换证请求。"""

    session_id: str
    state: str
    code: str = Field(..., min_length=2, description="授权码或完整回调链接")


class AccountImportRequest(BaseModel):
    """本地已有授权凭据文件导入请求。"""

    alias: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., min_length=3, max_length=160)
    tier: AccountTier = "pro"
    role: AccountRole = "compute"
    storage_account_id: Optional[str] = None
    proxy_url: Optional[str] = None
    cu_balance: float = Field(default=100.0, ge=0.0)
    credentials_json: Dict[str, Any] = Field(..., description="本地导入的开放授权凭据字典")


# ======================== 混合算力池 ========================
class NodeOut(BaseModel):
    """混合算力节点对外视图（不含安全外壳明文私钥或口令）。"""

    id: str
    name: str
    source_type: NodeSourceType
    account_id: Optional[str] = None
    account_alias: Optional[str] = None
    gpu_type: str
    vram_total_gb: float
    vram_used_gb: float
    disk_total_gb: float
    disk_used_gb: float
    gpu_util_percent: float
    cu_per_hour: float
    status: NodeStatus
    lock_holder: Optional[str] = None
    locked_at: Optional[str] = None
    warm_ttl_seconds: int = 0
    idle_seconds: int = 0
    endpoint_url: Optional[str] = None
    ssh_host: Optional[str] = None
    ssh_port: int = 22
    ssh_user: Optional[str] = None
    mode: RuntimeMode
    verified_stopped: bool = False
    last_heartbeat_at: str
    created_at: str


class SSHNodeCreate(BaseModel):
    """纳管自有安全外壳显卡服务器请求。"""

    name: str = Field(..., min_length=1, max_length=80)
    ssh_host: str = Field(..., min_length=1, max_length=200)
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_user: str = Field(default="root", min_length=1, max_length=64)
    auth_type: Literal["private_key", "password"] = "private_key"
    credential: str = Field(..., min_length=1, description="私钥文本或密码，入库自动加密")
    gpu_type: str = Field(default="RTX-4090", max_length=40)
    vram_total_gb: float = Field(default=24.0, gt=0)
    disk_total_gb: float = Field(default=500.0, gt=0)
    endpoint_url: Optional[str] = None


class NodeLockRequest(BaseModel):
    """申请独占锁请求。"""

    holder: str = Field(..., min_length=1, max_length=80)
    reason: str = Field(default="任务独占使用", max_length=200)


class NodeUnlockRequest(BaseModel):
    """释放独占锁请求。"""

    holder: Optional[str] = None
    force: bool = False


class NodeReleaseRequest(BaseModel):
    """安全停机释放与二次停费核验请求。"""

    force: bool = False
    reason: str = Field(default="手动释放节点", max_length=200)


# ======================== 并发抢卡器与成本守卫 ========================
class RacerTaskCreate(BaseModel):
    """创建多账号并发竞速抢卡任务请求。"""

    name: str = Field(default="多账号并发抢卡任务", min_length=1, max_length=100)
    account_ids: List[str] = Field(default_factory=list, description="留空表示自动选取全部健康有余额算力号")
    gpu_priority: List[str] = Field(default_factory=lambda: ["A100-40GB", "L4", "T4"])
    min_vram_gb: float = Field(default=16.0, ge=4.0, le=128.0)
    max_attempts: int = Field(default=5, ge=1, le=50)
    interval_seconds: float = Field(default=0.5, ge=0.05, le=60.0)
    auto_lock_holder: str = Field(default="racer", max_length=64)
    execute_sync: bool = Field(default=False, description="是否同步等待本轮竞速完成后再返回")


class RacerTaskOut(BaseModel):
    """抢卡任务状态与过程日志输出。"""

    id: str
    name: str
    status: Literal["pending", "running", "succeeded", "failed", "cancelled"]
    account_ids: List[str]
    gpu_priority: List[str]
    min_vram_gb: float
    max_attempts: int
    interval_seconds: float
    winner_account_id: Optional[str] = None
    winner_node_id: Optional[str] = None
    winner_gpu_type: Optional[str] = None
    winner_vram_gb: Optional[float] = None
    cancelled_peers_count: int = 0
    released_duplicates_count: int = 0
    downgrade_rejections: int = 0
    cooldown_skips: int = 0
    logs: List[Dict[str, Any]] = Field(default_factory=list)
    mode: RuntimeMode
    created_at: str
    finished_at: Optional[str] = None


class GuardPolicyOut(BaseModel):
    """成本守卫规则配置与实时告警摘要。"""

    warm_pool_ttl_minutes: int
    idle_shutdown_minutes: int
    session_cu_limit: float
    daily_cu_limit: float
    low_balance_threshold: float
    orphan_scan_interval_seconds: int
    auto_shutdown_enabled: bool
    enforce_double_check_stop: bool
    last_check_at: Optional[str] = None
    active_alerts: List[Dict[str, Any]] = Field(default_factory=list)


class GuardPolicyUpdate(BaseModel):
    """更新成本守卫规则请求。"""

    warm_pool_ttl_minutes: Optional[int] = Field(default=None, ge=1, le=120)
    idle_shutdown_minutes: Optional[int] = Field(default=None, ge=1, le=240)
    session_cu_limit: Optional[float] = Field(default=None, gt=0)
    daily_cu_limit: Optional[float] = Field(default=None, gt=0)
    low_balance_threshold: Optional[float] = Field(default=None, ge=0)
    orphan_scan_interval_seconds: Optional[int] = Field(default=None, ge=15, le=3600)
    auto_shutdown_enabled: Optional[bool] = None
    enforce_double_check_stop: Optional[bool] = None


# ======================== 账单核算 ========================
class LedgerRecordOut(BaseModel):
    """单条算力消耗账单流水。"""

    id: str
    account_id: Optional[str] = None
    account_alias: str
    node_id: Optional[str] = None
    gpu_type: str
    duration_minutes: float
    cu_consumed: float
    mode: RuntimeMode
    note: str = ""
    created_at: str


# ======================== 统一多协议大模型网关 ========================
class ChatMessage(BaseModel):
    """通用对话消息项。"""

    role: str
    content: Any


class ChatCompletionRequest(BaseModel):
    """OpenAI 兼容对话补全请求。"""

    model: str = "nexus-qwen2.5-14b"
    messages: List[ChatMessage]
    stream: bool = False
    temperature: float = 0.7
    max_tokens: int = 512


class AnthropicMessageRequest(BaseModel):
    """Anthropic 消息协议兼容请求。"""

    model: str = "nexus-qwen2.5-14b"
    messages: List[ChatMessage]
    max_tokens: int = 512
    system: Optional[str] = None
    stream: bool = False
    temperature: float = 0.7


class GatewayKeyCreate(BaseModel):
    """签发统一网关接口密钥请求。"""

    name: str = Field(..., min_length=1, max_length=80)
    scopes: List[str] = Field(default_factory=lambda: ["chat", "messages", "mcp"])
    rate_limit_rpm: int = Field(default=60, ge=1, le=6000)


class GatewayKeyUpdate(BaseModel):
    """修改网关密钥启停或限速请求。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    enabled: Optional[bool] = None
    rate_limit_rpm: Optional[int] = Field(default=None, ge=1, le=6000)


class GatewayKeyOut(BaseModel):
    """网关接口密钥安全视图（不含明文）。"""

    id: str
    name: str
    key_prefix: str
    scopes: List[str]
    rate_limit_rpm: int
    enabled: bool
    last_used_at: Optional[str] = None
    created_at: str


class GatewayConfigOut(BaseModel):
    """网关路由策略与熔断参数。"""

    routing_strategy: RoutingStrategy
    circuit_breaker_threshold: int
    circuit_breaker_cooldown_seconds: int
    max_retries: int
    timeout_seconds: int
    updated_at: str


class GatewayConfigUpdate(BaseModel):
    """更新网关路由策略与熔断参数。"""

    routing_strategy: Optional[RoutingStrategy] = None
    circuit_breaker_threshold: Optional[int] = Field(default=None, ge=1, le=20)
    circuit_breaker_cooldown_seconds: Optional[int] = Field(default=None, ge=5, le=600)
    max_retries: Optional[int] = Field(default=None, ge=0, le=5)
    timeout_seconds: Optional[int] = Field(default=None, ge=5, le=300)


# ======================== 远程节点工作台 ========================
class WorkbenchExecRequest(BaseModel):
    """远程节点代码执行请求。"""

    language: Literal["python", "bash"] = "python"
    code: str = Field(..., min_length=1)
    timeout_seconds: int = Field(default=30, ge=1, le=300)


class WorkbenchExecOut(BaseModel):
    """代码执行结果与历史记录。"""

    id: str
    node_id: str
    language: str
    code: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    mode: RuntimeMode
    created_at: str


class FileWriteRequest(BaseModel):
    """在线创建或保存远端文本文件请求。"""

    path: str = Field(..., min_length=1)
    content: str = ""


class MkdirRequest(BaseModel):
    """创建远端目录请求。"""

    path: str = Field(..., min_length=1)


# ======================== 配方广场、显存矩阵与试验场 ========================
class VRAMMatrixRequest(BaseModel):
    """五档显卡显存与磁盘防爆核算请求。"""

    model_params_b: float = Field(default=14.0, gt=0.1, le=1000.0)
    quantization: Literal["fp16", "bf16", "int8", "int4", "gguf_q4"] = "int8"
    context_length: int = Field(default=8192, ge=512, le=262144)
    batch_size: int = Field(default=1, ge=1, le=64)
    extra_overhead_gb: float = Field(default=2.0, ge=0.0, le=64.0)
    estimated_disk_gb: float = Field(default=35.0, ge=1.0, le=500.0)


class RecipeImportRequest(BaseModel):
    """自定义工作流 JSON 导入请求。"""

    name: str = Field(..., min_length=1, max_length=100)
    category: RecipeCategory = "custom"
    description: str = Field(default="用户自定义导入工作流", max_length=500)
    default_gpu: str = Field(default="L4", max_length=40)
    estimated_vram_gb: float = Field(default=14.0, gt=0)
    estimated_disk_gb: float = Field(default=28.0, gt=0)
    workflow_json: Dict[str, Any]


class RecipeOut(BaseModel):
    """应用配方详情。"""

    id: str
    name: str
    category: str
    description: str
    builtin: bool
    default_gpu: str
    estimated_vram_gb: float
    estimated_disk_gb: float
    workflow_json: Dict[str, Any]
    extracted_params: List[Dict[str, Any]]
    created_at: str
    updated_at: str


class RecipeDeployRequest(BaseModel):
    """配方一键部署请求。"""

    recipe_id: str
    node_id: Optional[str] = None
    params: Dict[str, Any] = Field(default_factory=dict)
    force_override: bool = False


class RecipeDeploymentOut(BaseModel):
    """配方部署任务记录。"""

    id: str
    recipe_id: str
    recipe_name: str
    node_id: str
    node_name: str
    status: str
    params: Dict[str, Any]
    access_url: Optional[str] = None
    logs: List[str]
    mode: RuntimeMode
    created_at: str


class PlaygroundChatRequest(BaseModel):
    """试验场快速对话测试请求。"""

    model: str = "nexus-qwen2.5-14b"
    messages: List[ChatMessage]
    node_id: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 512


class PlaygroundTaskCreate(BaseModel):
    """试验场生图/视频/语音/推理任务提交请求。"""

    task_type: Literal["chat", "image", "video", "audio", "code"] = "image"
    model: str = "flux-schnell-fp8"
    prompt: str = Field(..., min_length=1)
    params: Dict[str, Any] = Field(default_factory=dict)
    node_id: Optional[str] = None


class PlaygroundTaskOut(BaseModel):
    """试验场历史产物记录。"""

    id: str
    task_type: str
    model: str
    prompt: str
    params: Dict[str, Any]
    status: str
    output_text: str
    artifact_meta: Dict[str, Any]
    node_id: Optional[str] = None
    mode: RuntimeMode
    created_at: str


# ======================== 审计与系统设置 ========================
class AuditLogOut(BaseModel):
    """系统审计日志条目。"""

    id: str
    actor: str
    action: str
    resource: str
    status: str
    detail: str
    metadata: Dict[str, Any]
    created_at: str


class WebhookItemIn(BaseModel):
    """通知钩子配置输入。"""

    id: Optional[str] = None
    name: str = Field(..., min_length=1, max_length=80)
    channel: WebhookChannel = "webhook"
    url: str = Field(..., min_length=4, max_length=500)
    enabled: bool = True
    events: List[str] = Field(default_factory=lambda: ["low_balance", "auto_shutdown", "orphan_detected", "racer_won"])
    secret: Optional[str] = None


class WebhookTestRequest(BaseModel):
    """一键测试通知钩子请求。"""

    webhook_id: Optional[str] = None
    channel: WebhookChannel = "webhook"
    url: Optional[str] = None
    secret: Optional[str] = None
    title: str = "星穹算力台测试告警"
    message: str = "这是一条来自星穹算力台的连通性与签名自检通知。"


class SystemSettingsUpdate(BaseModel):
    """更新系统全局设置请求。"""

    mode: Optional[RuntimeMode] = None
    privacy_mask_default: Optional[bool] = None
    site_title: Optional[str] = Field(default=None, min_length=1, max_length=60)
    default_proxy: Optional[str] = None
    webhooks: Optional[List[WebhookItemIn]] = None
