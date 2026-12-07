// 星穹算力台（colab-nexus）前后端共享接口 TypeScript 类型定义
// 严格对齐 docs/API_CONTRACT.md 与 backend/app/models.py

export type RuntimeMode = "simulation" | "live";
export type AccountTier = "free" | "pro" | "pro_plus" | "enterprise";
export type AccountRole = "compute" | "storage" | "hybrid";
export type AccountStatus = "active" | "frozen" | "cooldown" | "expired";
export type NodeSourceType = "colab" | "ssh";
export type NodeStatus = "running" | "warm" | "stopped" | "orphan" | "error";
export type RoutingStrategy =
  | "round_robin"
  | "lowest_latency"
  | "lowest_cost"
  | "highest_balance"
  | "failover";
export type WebhookChannel = "webhook" | "telegram" | "wecom" | "dingtalk";
export type RecipeCategory = "llm" | "image" | "video" | "audio" | "notebook" | "custom";

export type PageKey =
  | "dashboard"
  | "accounts-pool"
  | "racer-guard"
  | "workbench"
  | "recipes-matrix"
  | "gateway-playground"
  | "ledger-audit"
  | "settings";

// ======================== 认证与健康检查 ========================
export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  mode: RuntimeMode;
  timestamp: string;
  db_ok: boolean;
  frontend_ready: boolean;
  mounted_routers?: string[];
}

export interface AuthStatusResponse {
  authenticated: boolean;
  initialized: boolean;
  using_default_password: boolean;
  mode: RuntimeMode;
  privacy_mask_default: boolean;
  username: string;
  hint: string;
}

export interface LoginResponse {
  token: string;
  token_type: string;
  expires_at: string;
  using_default_password: boolean;
  mode: RuntimeMode;
}

// ======================== 多账号安全保险库 ========================
export interface CUBatchOut {
  id: string;
  granted_cu: number;
  remaining_cu: number;
  granted_at: string;
  expires_at: string;
  days_left: number;
  note: string;
}

export interface AccountOut {
  id: string;
  alias: string;
  email: string;
  tier: AccountTier;
  role: AccountRole;
  storage_account_id: string | null;
  status: AccountStatus;
  proxy_url_masked: string | null;
  has_proxy: boolean;
  has_credentials: boolean;
  cu_balance: number;
  cu_total_granted: number;
  burn_rate_per_hour: number;
  estimated_hours_remaining: number | null;
  expiring_soon_cu: number;
  cooldown_until: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  cu_batches: CUBatchOut[];
}

export interface AccountsSummary {
  total_cu_balance: number;
  active_count: number;
  frozen_count: number;
  expiring_soon_cu: number;
  total_burn_rate_per_hour: number;
  estimated_hours_remaining: number | null;
}

export interface AccountsListResponse {
  mode: RuntimeMode;
  items: AccountOut[];
  total: number;
  summary: AccountsSummary;
}

export interface PKCEStartResponse {
  session_id: string;
  state: string;
  code_challenge: string;
  auth_url: string;
  mode: RuntimeMode;
  expires_at: string;
  instructions: string;
}

export interface PKCECallbackResponse {
  ok: boolean;
  mode: RuntimeMode;
  account: AccountOut;
  message: string;
}

export interface ProxyTestResponse {
  ok: boolean;
  mode: RuntimeMode;
  account_id: string;
  proxy_masked?: string | null;
  latency_ms?: number;
  message: string;
}

// ======================== 混合算力池 ========================
export interface NodeOut {
  id: string;
  name: string;
  source_type: NodeSourceType;
  account_id: string | null;
  account_alias: string | null;
  gpu_type: string;
  vram_total_gb: number;
  vram_used_gb: number;
  disk_total_gb: number;
  disk_used_gb: number;
  gpu_util_percent: number;
  cu_per_hour: number;
  status: NodeStatus;
  lock_holder: string | null;
  locked_at: string | null;
  warm_ttl_seconds: number;
  idle_seconds: number;
  endpoint_url: string | null;
  ssh_host: string | null;
  ssh_port: number;
  ssh_user: string | null;
  mode: RuntimeMode;
  verified_stopped: boolean;
  last_heartbeat_at: string;
  created_at: string;
}

export interface PoolStats {
  running: number;
  warm: number;
  stopped: number;
  orphan: number;
  total_vram_gb: number;
  used_vram_gb: number;
}

export interface PoolNodesResponse {
  mode: RuntimeMode;
  items: NodeOut[];
  total: number;
  stats: PoolStats;
}

export interface NodeReleaseResponse {
  ok: boolean;
  mode: RuntimeMode;
  node: NodeOut;
  billing_verified_stopped: boolean;
  verification_checks: number;
  settled_cu: number;
  message: string;
}

export interface OrphanScanResponse {
  ok: boolean;
  mode: RuntimeMode;
  scanned_accounts: number;
  orphans_found: NodeOut[];
  message: string;
}

// ======================== 并发抢卡器与成本守卫 ========================
export interface RacerLogItem {
  type?: string;
  task_id?: string;
  account_id?: string;
  node_id?: string;
  level?: string;
  message: string;
  timestamp: string;
}

export interface RacerTaskOut {
  id: string;
  name: string;
  status: "pending" | "running" | "succeeded" | "failed" | "cancelled";
  account_ids: string[];
  gpu_priority: string[];
  min_vram_gb: number;
  max_attempts: number;
  interval_seconds: number;
  winner_account_id: string | null;
  winner_node_id: string | null;
  winner_gpu_type: string | null;
  winner_vram_gb: number | null;
  cancelled_peers_count: number;
  released_duplicates_count: number;
  downgrade_rejections: number;
  cooldown_skips: number;
  logs: RacerLogItem[];
  mode: RuntimeMode;
  created_at: string;
  finished_at: string | null;
}

export interface RacerTasksResponse {
  mode: RuntimeMode;
  items: RacerTaskOut[];
  total: number;
}

export interface GuardAlertItem {
  level?: string;
  type?: string;
  code?: string;
  node_id?: string;
  account_id?: string;
  title?: string;
  message: string;
}

export interface GuardPolicyOut {
  warm_pool_ttl_minutes: number;
  idle_shutdown_minutes: number;
  session_cu_limit: number;
  daily_cu_limit: number;
  low_balance_threshold: number;
  orphan_scan_interval_seconds: number;
  auto_shutdown_enabled: boolean;
  enforce_double_check_stop: boolean;
  last_check_at: string | null;
  active_alerts: GuardAlertItem[];
}

export interface GuardEvaluateResponse {
  ok: boolean;
  mode: RuntimeMode;
  checked_nodes: number;
  shutdown_nodes: string[];
  alerts: GuardAlertItem[];
  evaluated_at: string;
}

// ======================== 账单核算 ========================
export interface LedgerRecordOut {
  id: string;
  account_id: string | null;
  account_alias: string;
  node_id: string | null;
  gpu_type: string;
  duration_minutes: number;
  cu_consumed: number;
  mode: RuntimeMode;
  note: string;
  created_at: string;
}

export interface LedgerByAccount {
  account_id: string | null;
  account_alias: string;
  cu_consumed: number;
  duration_minutes: number;
  records_count?: number;
}

export interface LedgerByGpu {
  gpu_type: string;
  cu_consumed: number;
  duration_minutes: number;
  records_count?: number;
}

export interface LedgerDailyTrend {
  date: string;
  cu_consumed: number;
  duration_minutes?: number;
}

export interface LedgerSummaryResponse {
  mode: RuntimeMode;
  total_cu_balance: number;
  total_cu_spent: number;
  today_cu_spent: number;
  burn_rate_per_hour: number;
  estimated_hours_remaining: number | null;
  expiring_soon_cu: number;
  by_account: LedgerByAccount[];
  by_gpu: LedgerByGpu[];
  daily_trend: LedgerDailyTrend[];
  recent_records: LedgerRecordOut[];
}

// ======================== 统一多协议大模型网关与智能体协议 ========================
export interface ModelCard {
  id: string;
  object: string;
  created: number;
  owned_by: string;
  backend_gpu?: string;
}

export interface GatewayKeyOut {
  id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  rate_limit_rpm: number;
  enabled: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface GatewayKeyCreateResponse {
  key: GatewayKeyOut;
  api_key: string;
  notice: string;
}

export interface GatewayConfigOut {
  routing_strategy: RoutingStrategy;
  circuit_breaker_threshold: number;
  circuit_breaker_cooldown_seconds: number;
  max_retries: number;
  timeout_seconds: number;
  updated_at: string;
}

export interface CircuitBreakerState {
  node_id: string;
  node_name?: string;
  gpu_type?: string;
  state: string;
  failure_count?: number;
  failures?: number;
  success_count?: number;
  avg_latency_ms?: number | null;
  cooldown_until?: string | null;
  last_error?: string | null;
}

export interface GatewayRequestLog {
  id: string;
  protocol: string;
  model: string;
  node_id: string | null;
  routing_strategy: string;
  status_code: number;
  prompt_tokens: number;
  completion_tokens: number;
  latency_ms: number;
  mode: RuntimeMode;
  error_message: string | null;
  created_at: string;
}

export interface GatewayConfigResponse {
  mode: RuntimeMode;
  config: GatewayConfigOut;
  circuit_breakers: CircuitBreakerState[];
  recent_requests: GatewayRequestLog[];
}

export interface McpSnippetResponse {
  endpoint: string;
  protocol: string;
  tools_count: number;
  config_json: Record<string, unknown>;
  instructions: string;
}

// ======================== 远程节点工作台 ========================
export interface WorkbenchExecOut {
  id: string;
  node_id: string;
  language: string;
  code: string;
  exit_code: number;
  stdout: string;
  stderr: string;
  duration_ms: number;
  mode: RuntimeMode;
  created_at: string;
}

export interface RemoteFileItem {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
  updated_at: string;
}

export interface SshConfigResponse {
  node_id: string;
  host_alias: string;
  ssh_config: string;
  connect_command: string;
  vscode_remote_uri: string;
}

// ======================== 配方广场、显存矩阵与试验场 ========================
export interface RecipeParamSchema {
  key: string;
  label: string;
  type: "string" | "number" | "boolean" | "select" | string;
  default?: unknown;
  options?: string[];
}

export interface RecipeOut {
  id: string;
  name: string;
  category: string;
  description: string;
  builtin: boolean;
  default_gpu: string;
  estimated_vram_gb: number;
  estimated_disk_gb: number;
  workflow_json: Record<string, unknown>;
  extracted_params: RecipeParamSchema[];
  created_at: string;
  updated_at: string;
}

export interface RecipeDeploymentOut {
  id: string;
  recipe_id: string;
  recipe_name: string;
  node_id: string;
  node_name: string;
  status: string;
  params: Record<string, unknown>;
  access_url: string | null;
  logs: string[];
  mode: RuntimeMode;
  created_at: string;
}

export interface VramTierEval {
  gpu_type: string;
  label?: string;
  architecture?: string;
  vram_gb?: number;
  vram_total_gb?: number;
  cu_per_hour?: number;
  vram_ratio?: number;
  vram_percent?: number;
  vram_usage_percent?: number;
  headroom_gb?: number;
  status: "safe" | "tight" | "warning" | "blocked" | string;
  reason?: string;
}

export interface VramMatrixResponse {
  required_vram_gb: number;
  breakdown?: {
    weights_gb: number;
    kv_cache_gb: number;
    runtime_overhead_gb: number;
  };
  estimated_disk_gb: number;
  disk_limit_gb: number;
  disk_exceeded?: boolean;
  disk_blocked?: boolean;
  recommended_gpu: string | null;
  safe_alternatives?: string[];
  advice?: string;
  tiers: VramTierEval[];
}

export interface PlaygroundTaskOut {
  id: string;
  task_type: string;
  model: string;
  prompt: string;
  params: Record<string, unknown>;
  status: string;
  output_text: string;
  artifact_meta: Record<string, unknown>;
  node_id: string | null;
  mode: RuntimeMode;
  created_at: string;
}

// ======================== 审计与系统设置 ========================
export interface AuditLogOut {
  id: string;
  actor: string;
  action: string;
  resource: string;
  status: string;
  detail: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface WebhookConfigOut {
  id: string;
  name: string;
  channel: WebhookChannel;
  url: string;
  enabled: boolean;
  events: string[];
  has_secret: boolean;
  secret_masked?: string | null;
}

export interface SystemSettingsResponse {
  mode: RuntimeMode;
  privacy_mask_default: boolean;
  site_title: string;
  default_proxy_masked: string | null;
  webhooks: WebhookConfigOut[];
}

export interface WebhookTestResponse {
  ok: boolean;
  mode: RuntimeMode;
  channel: string;
  signature_header?: string;
  status_code?: number;
  message: string;
}

// ======================== 中文语义标签字典 ========================
export const TIER_LABELS: Record<AccountTier, string> = {
  free: "免费版",
  pro: "专业版",
  pro_plus: "专业加强版",
  enterprise: "超级企业版"
};

export const ROLE_LABELS: Record<AccountRole, string> = {
  compute: "纯算力号",
  storage: "纯存储号",
  hybrid: "存算一体号"
};

export const ACCOUNT_STATUS_LABELS: Record<AccountStatus, string> = {
  active: "健康可用",
  frozen: "已冻结",
  cooldown: "限流冷却",
  expired: "已过期"
};

export const NODE_STATUS_LABELS: Record<NodeStatus, string> = {
  running: "运行中",
  warm: "热池待命",
  stopped: "已停机",
  orphan: "游离实例",
  error: "异常告警"
};

export const ROUTING_STRATEGY_INFO: Record<
  RoutingStrategy,
  { name: string; desc: string }
> = {
  round_robin: {
    name: "均匀轮询调度",
    desc: "在全部健康算力节点间依次分发请求，均衡负载与带宽压力。"
  },
  lowest_latency: {
    name: "最低延迟优先",
    desc: "优先路由至实时心跳与历史响应最快的节点，适合交互对话。"
  },
  lowest_cost: {
    name: "最低算力成本",
    desc: "优先消耗自有安全外壳显卡机与低单位消耗节点，省钱省计算单元。"
  },
  highest_balance: {
    name: "高余额账号优先",
    desc: "优先消耗剩余计算单元更充裕账号名下的节点，延长池内续航。"
  },
  failover: {
    name: "主备容灾切换",
    desc: "固定使用主节点承接流量，仅当触发熔断或故障时自动无缝切至备节点。"
  }
};

export const RECIPE_CATEGORY_LABELS: Record<string, string> = {
  all: "全部配方",
  llm: "大语言模型",
  image: "视觉绘图",
  video: "音视频工坊",
  audio: "语音转写配音",
  notebook: "交互笔记本",
  custom: "自定义导入"
};

export const WEBHOOK_CHANNEL_LABELS: Record<WebhookChannel, string> = {
  webhook: "通用回调钩子",
  telegram: "电报机器人",
  wecom: "企业微信群",
  dingtalk: "钉钉群机器人"
};

export const WEBHOOK_EVENT_LABELS: Record<string, string> = {
  low_balance: "低余额红线预警",
  auto_shutdown: "成本守卫自动停机",
  orphan_detected: "发现云端游离实例",
  racer_won: "并发抢卡成功锁卡"
};
