# 星穹算力台（colab-nexus）前后端接口契约与数据模型冻结规范

> **状态**：已冻结（版本 `v0.1.0`）  
> **适用角色**：架构底座（`@architect`）、算力池引擎（`@pool-engine`）、网关与工作台（`@gateway-workbench`）、网页前端（`@frontend`）、独立验收官（`@verifier`）  
> **核心原则**：所有模块严格按本契约实现请求路径、字段名称、状态码与数据库表结构；如需变更，必须在公告板向 `@architect` 提出并经同步后更新本文。

---

## 一、全局约定与鉴权规范

### 1.1 通用规范

1. **字符编码与换行**：接口请求与响应均采用 UTF-8（通用字符集转换格式）编码 JSON（轻量级数据交换格式）；所有源码与文档文件统一采用 LF（纯换行符，严禁 CR 回车符）。
2. **时间格式**：全站时间字段统一为 ISO 8601（国际标准日期时间格式）UTC（协调世界时）字符串，例如 `2026-12-07T10:30:00Z`。
3. **运行模式透明标识**：系统严格区分两种运行模式：
   - `simulation`（仿真演练模式，默认开启，零真实云端消耗，内置可交互演示账号与节点）；
   - `live`（真实云端模式，通过 `httpx` 异步客户端直连谷歌协作笔记本底层接口及自有安全外壳服务器）。
   - 核心业务接口响应体均包含 `"mode": "simulation" | "live"` 字段，仿真数据严禁伪装成真实云端。
4. **错误响应格式**：所有 4xx/5xx 错误响应体至少包含中文可读的 `detail` 字段，可选附带错误码 `code`：
   ```json
   {
     "detail": "节点当前已被其他任务独占锁定，无法重复抢占",
     "code": "NODE_LOCKED"
   }
   ```
5. **敏感凭据永不回传原则**：
   - OAuth（开放授权）访问令牌、刷新令牌、SSH（安全外壳）密码与私钥、代理口令、Webhook（通知钩子）签名密钥与网关密钥明文**严禁出现在任何列表或详情查询接口中**。
   - 查询接口仅返回脱敏掩码或状态标记（如 `has_credentials`、`proxy_url_masked`、`key_prefix`、`secret_masked`）。
   - 网关接口密钥仅在 `POST /api/gateway/keys` 签发响应中一次性返回明文 `api_key`。

### 1.2 鉴权方式

| 接口类别 | 路径范围 | 鉴权方式 |
|---|---|---|
| 公开探活与登录 | `GET /api/health`、`GET /api/auth/status`、`POST /api/auth/login` | 无需鉴权 |
| 常规管理接口 | 其余 `/api/*` | 请求头 `Authorization: Bearer <会话令牌>` |
| 长连接流式接口 | `GET /api/racer/stream`（事件流）、`WS /api/workbench/{node_id}/terminal`（双向套接字） | 支持请求头 `Authorization: Bearer <会话令牌>` **或** 查询参数 `?token=<会话令牌>` |
| 多协议网关与智能体协议 | `/v1/models`、`/v1/chat/completions`、`/v1/messages`、`/mcp` | 支持 `Authorization: Bearer sk-nexus-...`、Anthropic 请求头 `x-api-key: sk-nexus-...`，**同时兼容管理员会话令牌**（方便网页试验场免二次配密钥直连） |

---

## 二、路由模块归属矩阵

| 路由模块文件 | 归属成员 | 负责路由前缀与范围 |
|---|---|---|
| `backend/app/main.py` | `@architect` | `GET /api/health`、`/api/auth/*`、静态前端 `frontend/dist` 托管与单页应用回退 |
| `backend/app/routers/accounts.py` | `@pool-engine` | `/api/accounts/*`（多账号保险库、三步 PKCE 开放授权、代理自检、90 天批次） |
| `backend/app/routers/pool.py` | `@pool-engine` | `/api/pool/*`（混合节点列表、SSH 显卡机纳管、探活、独占锁、启停释放二次复核、游离扫描） |
| `backend/app/routers/racer.py` | `@pool-engine` | `/api/racer/*`（并发竞速抢卡任务与事件流）、`/api/guard/*`（成本守卫规则与立即巡检） |
| `backend/app/routers/ledger.py` | `@pool-engine` | `/api/ledger/*`（账单总览趋势、消耗明细、UTF-8 带字节序标记表格导出） |
| `backend/app/routers/gateway.py` | `@gateway-workbench` | `/v1/models`、`/v1/chat/completions`、`/v1/messages`、`/api/gateway/*` |
| `backend/app/routers/mcp.py` | `@gateway-workbench` | `POST /mcp`（流式超文本协议 JSON-RPC 2.0）、`GET /api/mcp/snippet` |
| `backend/app/routers/workbench.py` | `@gateway-workbench` | `/api/workbench/{node_id}/*`（代码执行、远程文件管理、网页终端、安全外壳配置导出） |
| `backend/app/routers/recipes.py` | `@gateway-workbench` | `/api/recipes/*`（配方广场、五档显存防爆矩阵、自定义导入与部署）、`/api/playground/*` |
| `backend/app/routers/system.py` | `@gateway-workbench` | `/api/audit/logs`、`/api/system/*`（运行模式、设置、通知钩子测试、脱敏备份导入导出） |

> **挂载约定**：各路由文件必须导出名为 `router`（`fastapi.APIRouter` 实例）的变量，且路由路径已在路由自身中完整声明（或通过 `prefix` 声明完整路径，挂载时 `main.py` 直接执行 `app.include_router(module.router)`，不额外二次叠加前缀）。

---

## 三、数据库表结构冻结（SQLite WAL 模式）

所有表由 `backend/app/database.py` 统一初始化，启用 `PRAGMA journal_mode=WAL`（预写日志并发模式）、`PRAGMA foreign_keys=ON`（外键约束）与 `PRAGMA busy_timeout=5000`（5 秒锁等待）。

| 表名 | 用途 | 关键字段 |
|---|---|---|
| `admin_auth` | 管理员认证单例（`id=1`） | `password_hash`, `password_salt`, `using_default_password`, `updated_at` |
| `admin_sessions` | 管理员会话令牌 | `token_hash` (PK), `created_at`, `expires_at`, `revoked` |
| `system_settings` | 全局键值对配置 | `key` (PK), `value_json`, `updated_at` |
| `accounts` | 多账号安全保险库 | `id` (PK), `alias`, `email`, `tier`, `role`, `storage_account_id`, `status`, `proxy_encrypted`, `proxy_url_masked`, `credentials_encrypted`, `cu_balance`, `cu_total_granted`, `burn_rate_per_hour`, `cooldown_until`, `last_error`, `created_at`, `updated_at` |
| `oauth_pkce_sessions` | 三步 PKCE 开放授权会话 | `session_id` (PK), `state`, `code_verifier`, `code_challenge`, `payload_json`, `expires_at`, `consumed`, `created_at` |
| `cu_batches` | 计算单元 90 天先进先出批次 | `id` (PK), `account_id` (FK), `granted_cu`, `remaining_cu`, `granted_at`, `expires_at`, `note` |
| `pool_nodes` | 混合算力池节点（协作笔记本 + SSH） | `id` (PK), `name`, `source_type`, `account_id`, `gpu_type`, `vram_total_gb`, `vram_used_gb`, `disk_total_gb`, `disk_used_gb`, `gpu_util_percent`, `cu_per_hour`, `status`, `lock_holder`, `locked_at`, `warm_ttl_seconds`, `idle_seconds`, `endpoint_url`, `ssh_host`, `ssh_port`, `ssh_user`, `ssh_auth_type`, `ssh_credential_encrypted`, `mode`, `verified_stopped`, `last_heartbeat_at`, `created_at`, `updated_at` |
| `racer_tasks` | 并发竞速抢卡任务 | `id` (PK), `name`, `status`, `account_ids_json`, `gpu_priority_json`, `min_vram_gb`, `max_attempts`, `interval_seconds`, `winner_account_id`, `winner_node_id`, `winner_gpu_type`, `winner_vram_gb`, `cancelled_peers_count`, `released_duplicates_count`, `downgrade_rejections`, `cooldown_skips`, `logs_json`, `mode`, `created_at`, `finished_at` |
| `guard_policies` | 成本守卫规则单例（`id=1`） | `warm_pool_ttl_minutes`, `idle_shutdown_minutes`, `session_cu_limit`, `daily_cu_limit`, `low_balance_threshold`, `orphan_scan_interval_seconds`, `auto_shutdown_enabled`, `enforce_double_check_stop`, `last_check_at`, `updated_at` |
| `ledger_records` | 算力消耗账单流水 | `id` (PK), `account_id`, `account_alias`, `node_id`, `gpu_type`, `duration_minutes`, `cu_consumed`, `mode`, `note`, `created_at` |
| `gateway_keys` | 统一网关接口密钥 | `id` (PK), `name`, `key_hash` (UNIQUE), `key_prefix`, `scopes_json`, `rate_limit_rpm`, `enabled`, `last_used_at`, `created_at` |
| `gateway_config` | 网关路由与熔断配置单例（`id=1`） | `routing_strategy`, `circuit_breaker_threshold`, `circuit_breaker_cooldown_seconds`, `max_retries`, `timeout_seconds`, `updated_at` |
| `gateway_requests` | 网关请求与计量日志 | `id` (PK), `protocol`, `model`, `node_id`, `routing_strategy`, `status_code`, `prompt_tokens`, `completion_tokens`, `latency_ms`, `mode`, `error_message`, `created_at` |
| `workbench_executions` | 远程工作台代码执行历史 | `id` (PK), `node_id`, `language`, `code`, `exit_code`, `stdout`, `stderr`, `duration_ms`, `mode`, `created_at` |
| `recipes` | 应用配方库（预置 + 自定义导入） | `id` (PK), `name`, `category`, `description`, `builtin`, `default_gpu`, `estimated_vram_gb`, `estimated_disk_gb`, `workflow_json`, `extracted_params_json`, `created_at`, `updated_at` |
| `recipe_deployments` | 配方一键部署记录 | `id` (PK), `recipe_id`, `recipe_name`, `node_id`, `node_name`, `status`, `params_json`, `access_url`, `logs_json`, `mode`, `created_at` |
| `playground_tasks` | 试验场多模态任务与历史产物 | `id` (PK), `task_type`, `model`, `prompt`, `params_json`, `status`, `output_text`, `artifact_meta_json`, `node_id`, `mode`, `created_at` |
| `audit_logs` | 全系统安全与操作审计日志 | `id` (PK), `actor`, `action`, `resource`, `status`, `detail`, `metadata_json`, `created_at` |

---

## 四、分模块接口详细契约

### 4.1 健康检查与认证安全（`main.py`）

- **`GET /api/health`**（公开）
  - 响应 `200`：`{"status": "ok", "service": "colab-nexus", "version": "0.1.0", "mode": "simulation", "timestamp": "...", "db_ok": true, "frontend_ready": false}`
- **`GET /api/auth/status`**（公开）
  - 响应 `200`：`{"authenticated": false, "initialized": true, "using_default_password": true, "mode": "simulation", "privacy_mask_default": false, "username": "admin", "hint": "..."}`
- **`POST /api/auth/login`**（公开）
  - 请求：`{"password": "..."}`
  - 响应 `200`：`{"token": "...", "token_type": "bearer", "expires_at": "...", "using_default_password": true, "mode": "simulation"}`
  - 错误 `401`：`{"detail": "管理员口令错误"}`
- **`POST /api/auth/logout`**（需鉴权）
  - 响应 `200`：`{"ok": true, "message": "已安全退出登录"}`
- **`POST /api/auth/password`**（需鉴权）
  - 请求：`{"old_password": "...", "new_password": "..."}`（`new_password` 长度至少 8 位）
  - 响应 `200`：`{"ok": true, "message": "管理员口令已更新"}`

---

### 4.2 多账号安全保险库（`routers/accounts.py`）

- **`GET /api/accounts`**（可选查询参数：`status`, `tier`, `role`）
  - 响应 `200`：
    ```json
    {
      "mode": "simulation",
      "items": [
        {
          "id": "acc-demo-1",
          "alias": "主力算力号（专业加强）",
          "email": "demo-proplus@example.invalid",
          "tier": "pro_plus",
          "role": "compute",
          "storage_account_id": "acc-demo-3",
          "status": "active",
          "proxy_url_masked": "http://***@proxy-jp.example.invalid:8080",
          "has_proxy": true,
          "has_credentials": true,
          "cu_balance": 320.5,
          "cu_total_granted": 500.0,
          "burn_rate_per_hour": 5.3,
          "estimated_hours_remaining": 60.5,
          "expiring_soon_cu": 25.0,
          "cooldown_until": null,
          "last_error": null,
          "created_at": "2026-12-07T08:00:00Z",
          "updated_at": "2026-12-07T10:00:00Z",
          "cu_batches": [
            {
              "id": "batch-demo-1",
              "granted_cu": 100.0,
              "remaining_cu": 25.0,
              "granted_at": "2026-09-18T00:00:00Z",
              "expires_at": "2026-12-17T00:00:00Z",
              "days_left": 10,
              "note": "90 天周期算力包"
            }
          ]
        }
      ],
      "total": 1,
      "summary": {
        "total_cu_balance": 320.5,
        "active_count": 1,
        "frozen_count": 0,
        "expiring_soon_cu": 25.0,
        "total_burn_rate_per_hour": 5.3,
        "estimated_hours_remaining": 60.5
      }
    }
    ```
- **`POST /api/accounts`**（创建账号）
  - 请求：`{"alias": "...", "email": "...", "tier": "free|pro|pro_plus|enterprise", "role": "compute|storage|hybrid", "storage_account_id": null, "proxy_url": null, "cu_balance": 100.0, "credentials_json": null}`
  - 响应 `201`：`AccountOut`
- **`PATCH /api/accounts/{account_id}`**（局部更新别名、档位、角色、存算分离绑定、代理、计算单元余额）
  - 响应 `200`：`AccountOut`
- **`DELETE /api/accounts/{account_id}`**（安全清除账号、加密凭据及批次）
  - 响应 `200`：`{"ok": true, "deleted_id": "...", "message": "账号及加密凭据已安全清除"}`
- **`POST /api/accounts/{account_id}/freeze`** / **`POST /api/accounts/{account_id}/unfreeze`**
  - 响应 `200`：`AccountOut`（冻结状态 `status="frozen"`，彻底阻断抢卡探测与云端接口调用）
- **`POST /api/accounts/oauth/pkce/start`**（三步开放授权第 1 步）
  - 请求：`{"alias": "...", "email": "...", "tier": "pro", "role": "compute", "proxy_url": null}`
  - 响应 `200`：`{"session_id": "...", "state": "...", "code_challenge": "...", "auth_url": "...", "mode": "simulation", "expires_at": "...", "instructions": "..."}`
- **`POST /api/accounts/oauth/pkce/callback`**（三步开放授权第 3 步换证入库）
  - 请求：`{"session_id": "...", "state": "...", "code": "..."}`（允许直接传入完整回调链接，服务端自动抽取 `code` 参数）
  - 响应 `200`：`{"ok": true, "mode": "simulation", "account": AccountOut, "message": "开放授权换证成功，凭据已加密入库"}`
- **`POST /api/accounts/import`**（本地已有授权文件 JSON 导入）
  - 请求：`{"alias": "...", "email": "...", "tier": "pro", "role": "compute", "proxy_url": null, "credentials_json": {...}}`
  - 响应 `200`：`{"ok": true, "account": AccountOut, "message": "本地凭据导入并加密存储成功"}`
- **`POST /api/accounts/{account_id}/proxy/test`**（独立代理连通性自检）
  - 响应 `200`：`{"ok": true, "mode": "simulation", "account_id": "...", "proxy_masked": "...", "latency_ms": 42, "message": "代理通道连通正常"}`
- **`POST /api/accounts/{account_id}/batches`**（新增一笔 90 天有效期计算单元批次）
  - 请求：`{"granted_cu": 100.0, "valid_days": 90, "note": "增购计算单元包"}`
  - 响应 `200`：`AccountOut`

---

### 4.3 混合算力池（`routers/pool.py`）

- **`GET /api/pool/nodes`**（可选：`source_type`, `status`, `gpu_type`）
  - 响应 `200`：`{"mode": "simulation", "items": [NodeOut...], "total": 3, "stats": {"running": 2, "warm": 1, "stopped": 0, "orphan": 0, "total_vram_gb": 88, "used_vram_gb": 29.4}}`
- **`POST /api/pool/ssh-nodes`**（纳管自有安全外壳显卡机）
  - 请求：`{"name": "...", "ssh_host": "198.51.100.10", "ssh_port": 22, "ssh_user": "root", "auth_type": "private_key|password", "credential": "DEMO-SSH-KEY-TEST-ONLY", "gpu_type": "RTX-4090", "vram_total_gb": 24, "disk_total_gb": 500, "endpoint_url": null}`
  - 响应 `201`：`NodeOut`
- **`POST /api/pool/nodes/{node_id}/probe`**（探活并刷新显存/磁盘/负载遥测）
  - 响应 `200`：`{"ok": true, "mode": "simulation", "node": NodeOut, "latency_ms": 28, "message": "节点遥测刷新成功"}`
- **`POST /api/pool/nodes/{node_id}/lock`**（申请节点独占锁防撞卡）
  - 请求：`{"holder": "training-job-1", "reason": "模型微调"}`
  - 响应 `200`：`{"ok": true, "node": NodeOut}`（已被他人持有时返回 `409`）
- **`POST /api/pool/nodes/{node_id}/unlock`**（释放独占锁）
  - 请求：`{"holder": "training-job-1", "force": false}`
  - 响应 `200`：`{"ok": true, "node": NodeOut}`
- **`POST /api/pool/nodes/{node_id}/start`**（启动节点或热池转活跃）
  - 响应 `200`：`{"ok": true, "mode": "simulation", "node": NodeOut, "message": "节点已启动"}`
- **`POST /api/pool/nodes/{node_id}/release`**（释放停机并执行强制二次停费复核）
  - 请求：`{"force": false, "reason": "任务完成"}`
  - 响应 `200`：`{"ok": true, "mode": "simulation", "node": NodeOut, "billing_verified_stopped": true, "verification_checks": 2, "settled_cu": 0.45, "message": "节点已释放并通过二次停费核验"}`
- **`DELETE /api/pool/nodes/{node_id}`**（移除节点）
  - 响应 `200`：`{"ok": true, "deleted_id": "..."}`
- **`POST /api/pool/scan-orphans`**（跨账号扫描游离实例）
  - 响应 `200`：`{"ok": true, "mode": "simulation", "scanned_accounts": 2, "orphans_found": [NodeOut...], "message": "跨账号游离实例巡检完成"}`

---

### 4.4 并发抢卡器与成本守卫（`routers/racer.py`）

- **`GET /api/racer/tasks`**
  - 响应 `200`：`{"mode": "simulation", "items": [RacerTaskOut...], "total": ...}`
- **`POST /api/racer/tasks`**
  - 请求：`{"name": "抢占 A100 主力卡", "account_ids": [], "gpu_priority": ["A100-40GB", "L4", "T4"], "min_vram_gb": 24, "max_attempts": 5, "interval_seconds": 0.5, "auto_lock_holder": "racer", "execute_sync": false}`
  - 响应 `201`：`RacerTaskOut`
- **`GET /api/racer/tasks/{task_id}`**
  - 响应 `200`：`RacerTaskOut`
- **`POST /api/racer/tasks/{task_id}/cancel`**
  - 响应 `200`：`RacerTaskOut`
- **`GET /api/racer/stream`**（SSE 实时事件流，支持 `?token=`）
  - 响应头：`Content-Type: text/event-stream; charset=utf-8`
  - 事件体：`event: racer_log\ndata: {"type": "...", "task_id": "...", "account_id": "...", "node_id": "...", "message": "...", "timestamp": "..."}\n\n`
  - 常见 `type` 值：`task_started`、`probe`、`downgrade_rejected`、`account_cooldown_skip`、`account_skipped`、`rate_limited`、`winner_locked`、`duplicate_released`、`task_succeeded`、`task_failed`、`task_cancelled`、`guard_action`、`heartbeat`
- **`GET /api/guard/policy`**
  - 响应 `200`：`GuardPolicyOut`
- **`PUT /api/guard/policy`**
  - 请求：`GuardPolicyUpdate`
  - 响应 `200`：`GuardPolicyOut`
- **`POST /api/guard/evaluate`**（手动立即触发一次成本守卫巡检与自动停机评估）
  - 响应 `200`：`{"ok": true, "mode": "simulation", "checked_nodes": 3, "shutdown_nodes": [], "alerts": [], "evaluated_at": "..."}`

---

### 4.5 账单核算与明细导出（`routers/ledger.py`）

- **`GET /api/ledger/summary`**（查询参数：`days=30`）
  - 响应 `200`：`{"mode": "simulation", "total_cu_balance": ..., "total_cu_spent": ..., "today_cu_spent": ..., "burn_rate_per_hour": ..., "estimated_hours_remaining": ..., "expiring_soon_cu": ..., "by_account": [...], "by_gpu": [...], "daily_trend": [...], "recent_records": [...]}`
- **`GET /api/ledger/records`**（查询参数：`account_id`, `gpu_type`, `limit=50`, `offset=0`）
  - 响应 `200`：`{"mode": "simulation", "items": [LedgerRecordOut...], "total": ...}`
- **`GET /api/ledger/export.csv`**
  - 响应 `200`：UTF-8 带 BOM（字节序标记）文本，`Content-Type: text/csv; charset=utf-8`，中文表头（记录编号、时间、账号别名、节点编号、显卡档位、时长分钟、消耗计算单元、运行模式、备注）。

---

### 4.6 统一多协议大模型网关（`routers/gateway.py`）

- **`GET /v1/models`**
  - 响应 `200`：`{"object": "list", "mode": "simulation", "data": [{"id": "...", "object": "model", "created": 1765000000, "owned_by": "colab-nexus", "backend_gpu": "A100-40GB"}]}`
- **`POST /v1/chat/completions`**
  - 请求：标准 OpenAI 对话补全结构（`model`, `messages`, `stream`, `temperature`, `max_tokens`）
  - 非流式 `200`：标准 `chat.completion` JSON（附带 `x_nexus_meta` 元信息）
  - 流式 `200`：`text/event-stream` 逐块 `chat.completion.chunk`，末尾输出 `data: [DONE]\n\n`
- **`POST /v1/messages`**
  - 请求：标准 Anthropic 消息结构（`model`, `messages`, `max_tokens`, `system`, `stream`）
  - 响应 `200`：标准 Anthropic `message` JSON 或 SSE 事件流
- **`GET /api/gateway/keys`**
  - 响应 `200`：`{"items": [GatewayKeyOut...], "total": ...}`
- **`POST /api/gateway/keys`**
  - 请求：`{"name": "...", "scopes": ["chat", "messages", "mcp"], "rate_limit_rpm": 60}`
  - 响应 `201`：`{"key": GatewayKeyOut, "api_key": "sk-nexus-...", "notice": "密钥明文仅本次展示，请妥善保管"}`
- **`PATCH /api/gateway/keys/{key_id}`**
  - 请求：`{"name": "...", "enabled": true, "rate_limit_rpm": 120}`
  - 响应 `200`：`GatewayKeyOut`
- **`DELETE /api/gateway/keys/{key_id}`**
  - 响应 `200`：`{"ok": true, "deleted_id": "..."}`
- **`GET /api/gateway/config`** / **`PUT /api/gateway/config`**
  - 路由策略枚举：`round_robin`（轮询）、`lowest_latency`（最低延迟）、`lowest_cost`（最低算力成本）、`highest_balance`（余额优先）、`failover`（主备切换）
  - 响应 `200`：`{"mode": "simulation", "config": GatewayConfigOut, "circuit_breakers": [...], "recent_requests": [...]}`

---

### 4.7 原生模型上下文协议（`routers/mcp.py`）

- **`POST /mcp`**（Streamable HTTP JSON-RPC 2.0）
  - 支持方法：`initialize`、`notifications/initialized`、`ping`、`tools/list`、`tools/call`
  - 必含 8 个内置工具：`pool_overview`、`list_nodes`、`claim_or_race_gpu`、`release_node`、`exec_code`、`list_remote_files`、`list_recipes`、`deploy_recipe`
- **`GET /api/mcp/snippet`**
  - 响应 `200`：`{"endpoint": "/mcp", "protocol": "Streamable HTTP JSON-RPC 2.0", "tools_count": 8, "config_json": {...}, "instructions": "..."}`

---

### 4.8 远程节点工作台（`routers/workbench.py`）

- **`POST /api/workbench/{node_id}/exec`**
  - 请求：`{"language": "python|bash", "code": "...", "timeout_seconds": 30}`
  - 响应 `200`：`WorkbenchExecOut`
- **`GET /api/workbench/{node_id}/exec/history`**
  - 响应 `200`：`{"items": [WorkbenchExecOut...], "total": ...}`
- **`GET /api/workbench/{node_id}/files`**（查询参数：`path=""`）
  - 响应 `200`：`{"node_id": "...", "path": "...", "items": [{"name": "...", "path": "...", "is_dir": false, "size": 128, "updated_at": "..."}]}`
- **`GET /api/workbench/{node_id}/files/content`**（查询参数：`path=...&download=false`）
  - 文本模式返回 `{"node_id": "...", "path": "...", "content": "...", "size": ...}`；`download=true` 返回文件流响应。
- **`PUT /api/workbench/{node_id}/files/content`**
  - 请求：`{"path": "...", "content": "..."}`
  - 响应 `200`：`{"ok": true, "path": "...", "size": ...}`
- **`POST /api/workbench/{node_id}/files/upload`**（表单字段：`file` + 可选 `dir_path`）
  - 响应 `200`：`{"ok": true, "path": "...", "size": ...}`
- **`POST /api/workbench/{node_id}/files/mkdir`**
  - 请求：`{"path": "..."}`
  - 响应 `200`：`{"ok": true, "path": "..."}`
- **`DELETE /api/workbench/{node_id}/files`**（查询参数：`path=...`）
  - 响应 `200`：`{"ok": true, "deleted_path": "..."}`
  - **路径安全铁律**：所有文件接口必须拦截 `..`、盘符/根路径越权、符号链接逃逸与空字节，拒绝时返回 `400` 或 `403` 中文提示。
- **`WS /api/workbench/{node_id}/terminal?token=<session_token>`**
  - 双向文本终端：客户端发送纯文本命令或 `{"type": "input", "data": "..."}`，服务端推送终端回显文本。
- **`GET /api/workbench/{node_id}/ssh-config`**
  - 响应 `200`：`{"node_id": "...", "host_alias": "...", "ssh_config": "Host ...\n  HostName ...\n", "connect_command": "ssh ...", "vscode_remote_uri": "vscode://vscode-remote/ssh-remote+.../workspace"}`

---

### 4.9 配方广场、显存防爆矩阵与试验场（`routers/recipes.py`）

- **`GET /api/recipes`**（可选：`category`）
  - 响应 `200`：`{"items": [RecipeOut...], "total": ...}`
- **`POST /api/recipes/import`**
  - 请求：`{"name": "...", "category": "image|llm|video|audio|notebook|custom", "description": "...", "workflow_json": {...}, "estimated_vram_gb": 14.0, "estimated_disk_gb": 28.0}`
  - 响应 `201`：`RecipeOut`
- **`GET /api/recipes/vram-matrix`** / **`POST /api/recipes/vram-matrix`**
  - 核算五档显卡：`T4`（16GB）、`L4`（24GB）、`A100-40GB`（40GB）、`A100/H100-80GB`（80GB）、`G4-Blackwell-96GB`（96GB），磁盘上限 `195GB`。
  - 超限档位返回 `status: "blocked"` 并在部署时硬拦截。
- **`POST /api/recipes/deploy`**
  - 请求：`{"recipe_id": "...", "node_id": "...", "params": {}, "force_override": false}`
  - 响应 `201`：`RecipeDeploymentOut`（若目标节点显存不足或磁盘超 195GB 且未显式覆盖则返回 `400` 拦截）
- **`GET /api/recipes/deployments`**
  - 响应 `200`：`{"items": [RecipeDeploymentOut...], "total": ...}`
- **`POST /api/playground/chat`**
  - 请求：`{"model": "...", "messages": [...], "node_id": null, "temperature": 0.7, "max_tokens": 512}`
  - 响应 `200`：`{"mode": "simulation", "model": "...", "node_id": "...", "reply": "...", "usage": {...}, "latency_ms": ..., "task_id": "..."}`
- **`GET /api/playground/tasks`** / **`POST /api/playground/tasks`**
  - 提交生图/音频/视频/对话任务并归档，列表按时间倒序返回。

---

### 4.10 审计日志与系统设置（`routers/system.py`）

- **`GET /api/audit/logs`**（查询参数：`action`, `actor`, `limit=50`, `offset=0`）
  - 响应 `200`：`{"items": [AuditLogOut...], "total": ...}`
- **`GET /api/system/settings`** / **`PUT /api/system/settings`**
  - 字段：`mode`（`simulation` | `live`）、`privacy_mask_default`（bool）、`site_title`（str）、`default_proxy_masked`（str）、`webhooks`（list[WebhookConfig]：`id`, `name`, `channel`: `webhook|telegram|wecom|dingtalk`, `url`, `enabled`, `events`, `has_secret`, `secret_masked`）
- **`POST /api/system/webhooks/test`**
  - 请求：`{"webhook_id": null, "channel": "webhook|telegram|wecom|dingtalk", "url": "...", "secret": null, "title": "星穹算力台连通测试", "message": "..."}`
  - 响应 `200`：`{"ok": true, "mode": "simulation", "channel": "...", "signature_header": "...", "status_code": 200, "message": "测试告警发送成功（仿真模式本地验签通过）"}`
- **`GET /api/system/backup/export`**
  - 响应 `200`：`{"exported_at": "...", "version": "0.1.0", "redacted": true, "settings": {...}, "guard_policy": {...}, "gateway_config": {...}, "custom_recipes": [...], "accounts_summary": [...]}`（严禁包含任何真实凭据、令牌或密钥）
- **`POST /api/system/backup/import`**
  - 请求：与导出结构兼容的 JSON 快照
  - 响应 `200`：`{"ok": true, "restored_sections": [...], "message": "脱敏配置已校验并恢复"}`
