# 星穹算力台（colab-nexus）独立全链路验收与安全审计报告

- **验收日期**：2026-12-07
- **仓库路径**：`F:\github\colab-nexus`（本地主干分支 `main`，最新代码提交 `12921c2`）
- **验收角色**：独立质量验收、真实验证与安全审计官（`@verifier`，全程只查不改任何业务源码）
- **总体结论**：**通过（全部五大验收项全绿零遗留缺陷；验收中检出的 2 项真实功能缺陷与 1 项协议识别优化均已闭环修复并独立复测通过）**

---

## 一、验收中发现并闭环修复的缺陷清单

| 编号 | 发现阶段 | 责任模块 | 问题描述与复现铁证 | 闭环复测结果 |
|---|---|---|---|---|
| DEF-01 | 后端跨模块代码审计与复现 | `@gateway-workbench` | `backend/app/services/mcp_server.py` 中 `_tool_release_node` 直接修改 `accounts.cu_balance`，绕过 `quota_ledger.deduct_cu_fifo` 批次冲销、`recalculate_account_burn_rate` 燃烧率重算及 `live` 模式二次停费复核。复现输出：`BEFORE: 320.5 SETTLED: 1.177 AFTER_GET_ACCOUNT: 320.5 BURN_RATE: 5.3`（下次查账号余额被批次表覆盖回滚）。 | 已改为异步复用 `ssh_node.release_node` 并在抢卡后同步重算燃烧率。复测输出：`BEFORE: 320.5 SETTLED: 0.1962 AFTER_GET_ACCOUNT: 320.3 BURN_RATE: 0.0`（`RETEST_OK=True`），新增回归断言通过。 |
| DEF-02 | 开源协议合规审计 | `@architect` | 根目录 `LICENSE` 文件顶部附加 2 行中文 `#` 注释，可能导致代码托管平台自动识别许可证为 `NOASSERTION` 而非标准 MIT。 | 已恢复为 21 行标准纯 MIT 原文（以 `MIT License` 开头），中文说明完整保留在 `NOTICE` 与 `README.md`。 |
| DEF-03 | 真实浏览器交互与截图复审 | `@frontend` | `frontend/src/pages/RacerGuardPage.tsx` 监听的 SSE（服务器推送事件）终态刷新事件名（`won`/`task_finished`）与后端 `racer.py` 实际推送事件名（`winner_locked`/`task_succeeded`/`task_failed`/`task_cancelled`）不一致，导致异步并发抢卡完成后任务卡片停留在「并发抢卡中」且顶栏活跃节点数未自动更新；同时 `handleLaunchRace` 拼接 `created.logs` 导致 `task_started` 日志重复打印两遍。 | 已补全终态刷新事件集合并增加四元组日志去重，重新构建 `frontend/dist` 并提交 `12921c2`。Playwright 真浏览器复测：`active_nodes` 自动从 `3` 涨至 `4`，任务卡片自动切换「已锁卡成功」，终端启动日志计数 `terminal_start_log_count=1`（`RETEST_17_PASSED=True`）。 |

---

## 二、五大验收项实测铁证

### 验收项 1：开源协议、凭据安全、跨平台换行符与简体中文规范

| 检查维度 | 实测方法与命令要点 | 实测输出与结论 |
|---|---|---|
| 开源协议与干净实现 | 核验 `LICENSE`、`NOTICE` 及全仓 72 个源码/文档文件正则检索 AGPL/GPL 版权头 | `LICENSE` 为标准 MIT 协议；`NOTICE` 完整致谢 7 个社区灵感项目；`PATTERN[gpl_header]=0`（零第三方 AGPL/GPL 照抄）。 |
| 凭据与个人隐私扫描（含阳性对照） | Python 扫描 72 个全仓文件：先验阳性对照词 `colab-nexus`，再精准匹配 24 项本机真实敏感值（含服务器密钥目录 IP、私有域名、私有账号/邮箱）及 7 类密钥形态正则 + 非保留网段 IPv4 扫描 | `SCANNED=72`、`POS_CTRL=48`（扫描器有效）、`PRIV_CHECKED=24`、`PRIV_HITS=[]`、`NON_DEMO_IP_HITS=[]`；GitHub/OpenAI/AWS/Google/JWT/私钥/真实邮箱/外部 CDN 全部 `0` 命中；`.git` 历史删档盲区与磁盘敏感点文件（`.env`/`*.pem`/`*.key`）均为空。 |
| 跨平台换行符与编码 | Python 二进制逐字节核查全仓文本文件 `b'\r'` 与异常控制字符（严禁 `grep $'\r'`），并测试 `scripts/start.ps1` 在 PowerShell 5.1 下的解析及 `scripts/start.sh` 权限位 | `CR_FILES=[]`（72/72 全部纯 LF 零回车符）、`CTRL_ISSUES=[]`；`scripts/start.ps1` 含 UTF-8 BOM 且 `ParseErrors=0` 中文解析无乱码；`scripts/start.sh` 索引权限位为 `100755`。 |
| 简体中文与零外链规范 | 审查文档与真实浏览器渲染的 8 个核心页面文案及 `external_cdn` 正则扫描 | 文档与界面默认文案全程简体中文，无乱码、无漏翻；`PATTERN[external_cdn]=0`（纯离线/内网可用）。 |

---

### 验收项 2：后端自动化测试与「反向改错报红验证」铁律

1. **全套后端单元测试复跑**：
   - 命令：`.\.venv\Scripts\python.exe -m pytest -v`
   - 结果：**`17 passed`（100% 通过，零失败、零跳过）**，涵盖 `test_pool_engine.py`（10 项）与 `test_gateway_workbench.py`（7 项）。
2. **独立反向改错报红验证（位于会话临时目录，未改动仓库任何业务源码）**：
   - 对照组：3 项核心防护原单测在未破坏逻辑时全部 `PASSED`。
   - 反向用例 1（`monkeypatch` 破坏 `workbench.resolve_safe_path` 路径穿越拦截）：精准报红失败 → `AssertionError: 列目录未拦截非法路径：../secret.txt (assert 404 in (400, 403))`。
   - 反向用例 2（`monkeypatch` 将 `recipes.VRAM_HARD_LIMIT_RATIO` 放宽至 `5.0`）：精准报红失败 → `AssertionError: assert 'tight' == 'blocked'`。
   - 反向用例 3（`monkeypatch` 破坏 `pool.lock_node` 独占锁冲突拦截）：精准报红失败 → `AssertionError: assert 200 == 409`。
   - 结论：充分证明核心安全与成本防护测试均具备真实检错能力，绝非永远绿的假测试。

---

### 验收项 3：前后端一体化真实运行与接口全链路冒烟

使用独立隔离数据库路径真实启动 `uvicorn app.main:app` 监听 `127.0.0.1:18766` 并同源挂载 `frontend/dist`（测试结束后进程已彻底终止，`PORT_18766_REMAINING=0`）：

- **健康检查与同源托管**：`status=ok`、`db_ok=True`、`frontend_ready=True`，自动挂载全部 `9` 个业务子路由（OpenAPI 暴露 `72` 项 HTTP 操作 / `60` 个路径 + `1` 个 WebSocket 交互终端）；`/` 与 `/workbench` 均返回 200 前端 HTML，未知接口 `/api/nonexistent-endpoint` 返回 404 JSON。
- **登录鉴权**：无令牌访问 `/api/accounts` 返回 `401`，错误口令返回 `401`，默认口令 `nexus-admin-2026` 登录返回 `200` 与会话令牌，`/api/auth/status` 返回 `authenticated=True`。
- **多账号保险库与三步 PKCE**：账号增/冻/解冻/删全通且代理密码与凭据零明文回传；PKCE 生成 `code_challenge` 授权链、回调自动抽取 `code` 换证返回 `200`，二次重放返回 `400` 拦截。
- **混合算力池与二次停费复核**：自有安全外壳显卡机纳管返回 `201`（零私钥泄露）、独占锁并发冲突返回 `409`、热池节点 `node-demo-l4` 释放返回 `billing_verified_stopped=True`（`verification_checks=2`）。
- **并发竞速抢卡与实时事件流**：同步抢卡胜出 `A100-40GB (40.0GB)` 满足 `min_vram_gb=24.0` 防降级下限，`/api/racer/stream` 输出标准 `event: racer_log` SSE 帧。
- **统一大模型接口与密钥吊销**：签发 `sk-nexus-...` 密钥，`/v1/models` 返回 `4` 个模型，`/v1/chat/completions` 非流式与 `stream=true`（含 `chat.completion.chunk` 与 `data: [DONE]`）全通，`/v1/messages`（Anthropic 协议）返回 `200`，密钥吊销后立刻返回 `401`。
- **智能体协议（MCP JSON-RPC 2.0）**：`initialize`、`tools/list`（内置 `8` 个工具齐全）、`tools/call` 实测通过；`release_node` 后查询 `/api/accounts` 实测余额由 `320.5` 实扣至 `320.3`。
- **远程工作台**：Python 沙箱代码执行返回 `exit_code=0`；4 类路径穿越攻击（`../secret.txt`、`%2e%2e/secret.txt`、`C:\Windows\win.ini`、`/etc/passwd`）4/4 拦截；WebSocket 终端握手收欢迎语并执行 `nvidia-smi` 返回模拟显卡遥测；`ssh-config` 正确生成 `Host colab-nexus-*`。
- **显存防爆矩阵与配方部署**：32B INT8 模型精确拦截 `T4`/`L4`；220GB 磁盘需求触发 `disk_exceeded=True` 全五档拦截；合规配方一键部署返回 `201`。
- **账单导出与系统设置**：`/api/ledger/export.csv` 返回 UTF-8 带 BOM（`\xef\xbb\xbf`）中文表头表格；`/api/system/webhooks/test` 返回 `sha256=` HMAC 签名且验签通过；`/api/system/backup/export` 返回 `redacted=True` 脱敏快照。

---

### 验收项 4：真实无头浏览器（Playwright Chromium 151）界面巡检与截图

在真实同源服务运行期间（固定视口 `1440×900` 桌面端 + `390×844` 移动端抽检，测试完毕所有测试端口 `Listen` 计数均为 `0`）：

- **零错误硬指标**：全部 8 个主页面及全部二级子标签（远程文件管理器、交互式网页终端、路由策略·熔断与密钥、智能体协议 `/mcp`、安全审计日志）累计：
  - 控制台错误 `console.error`：**`0`**
  - 页面未捕获异常 `pageerror`：**`0`**
  - 失败网络请求（4xx/5xx）：**`0`**
  - 桌面端（1440×900）与移动端（390×844）水平溢出：**`0 px`**，移动端汉堡菜单正常展示
- **关键交互真实生效**：
  - 登录页「一键填入默认初始口令」并进入主界面正常；
  - 深浅主题切换生效（深色背景 `rgb(8, 11, 18)` ↔ 浅色背景 `rgb(244, 246, 250)`）；
  - 一键隐私打码生效（开启后按钮显示「隐私打码已开」，邮箱/代理/主机地址 `5` 处敏感信息全部实时高斯模糊脱敏）；
  - 并发抢卡台实时发起异步竞速，SSE 终端零重复实时输出胜出与取消兄弟请求日志，任务统计自动刷新为「已锁卡成功」，顶栏活跃节点数自动由 `3` 增至 `4`；
  - 远程工作台代码执行实时回显输出并入历史，文件树与 WebSocket 终端均连通；
  - 配方与五档显存防爆矩阵实时计算并红牌拦截 `T4 (124.2%)`；
  - 在线流式对话试验场真实流式返回中文调度响应；
  - 全局 `Ctrl+K` 快捷检索面板响应正常。
- **验收完整页面截图清单（同一 `1440×900` 视口、`full_page=True`，经逐张人工复审无遮挡无叠字）**：
  - `01_dashboard.png`：总览驾驶舱深色主题与多账号余额视图
  - `03_racer_guard.png`：混合算力池与并发抢卡守卫视图
  - `05_recipes_matrix.png`：配方广场与五档显存防爆矩阵视图
  - `06_gateway_playground.png`：统一接口网关与在线试验场视图
  - （附带留档：`02_accounts_pool.png` 多账号保险库与混合算力池视图、`04_workbench.png` 远程节点三合一工作台视图）

---

### 验收项 5：本地仓库推送前 6 项核对清单（仅核对，未执行推送）

| 序号 | 核对项 | 核查命令与实测结果 | 状态 |
|---|---|---|---|
| 1 | 工作区状态（`git status`） | 写入本报告前代码工作区完全干净；写入本报告后仅新增 `docs/VERIFICATION_REPORT.md` 1 个验收报告文件，零脏代码、零运行时数据库或构建产物残留追踪。 | 通过 |
| 2 | 本地提交记录（`git log`） | 主干 `main` 共有 3 条清晰原子提交：`e692d4b`（全栈初始版本）、`2594cbe`（`scripts/start.sh` 100755 权限）、`12921c2`（并发抢卡 SSE 终态对齐与日志去重）；作者与提交者邮箱均为 GitHub 隐私 `noreply` 地址，零暴露真实私人邮箱。 | 通过 |
| 3 | 远端与推送状态（`git remote -v`） | 未配置任何远端仓库，未执行任何 `git push`，完全遵守「等待用户明确批准后再推送」纪律。 | 通过 |
| 4 | 文件清单与大文件检查 | 已追踪入库文件 `72` 个（不含 `.venv`、`node_modules`、`frontend/dist`、`data`）；体积最大文件为 `frontend/package-lock.json`（`94,367` 字节，约 92 KB），零超过 200 KB 大文件或二进制垃圾。 | 通过 |
| 5 | 凭据与敏感信息扫描 | 阳性对照命中 `48` 个文件；24 项本机真实敏感值 `0` 命中；全部通用密钥正则、真实邮箱、非保留网段 IP、外部 CDN、AGPL/GPL 声明头均 `0` 命中。 | 通过 |
| 6 | 跨平台换行符与权限位 | 全仓 72 个已入库文本文件及本报告均为 UTF-8 编码、纯 LF 换行符（`CR=0`）、零非法控制字符；`.gitattributes` 按单模式逐行配置 `eol=lf`；`scripts/start.sh` 具备 `100755` 执行权限；`scripts/start.ps1` 通过 PowerShell 5.1 语法解析。 | 通过 |

---

## 三、终验签发意见

星穹算力台（`colab-nexus` `v0.1.0`）架构清晰、模块解耦严谨、安全防线到位、界面精致且全链路实测零错误。**准予终验通过**；本地仓库已满足全部推送前六项安全与质量基线要求，可将本验收报告一并纳入本地提交后等待老大确认是否创建远端仓库并推送。
