# 星穹算力台（colab-nexus）

> **谷歌协作笔记本多账号混合算力与全能网页工作台**  
> 集多账号加密保险库、混合显卡算力池、亚秒级并发抢卡与成本守卫、统一多协议大模型网关、原生智能体协议、远程节点工作台与显存防爆配方广场于一体的轻量级开源控制台。

[![开源协议](https://img.shields.io/badge/协议-MIT-blue.svg)](LICENSE)
[![后端框架](https://img.shields.io/badge/后端-FastAPI%20%2B%20SQLite%20WAL-009688.svg)](pyproject.toml)
[![前端框架](https://img.shields.io/badge/前端-React%20%2B%20TypeScript%20%2B%20Tailwind-38bdf8.svg)](frontend/)

---

## 一、核心融合能力（八大模块）

1. **多账号无头安全保险库**：免桌面钥匙串，独立加密文件存储（`0600` 权限隔离语义）；支持网页三步 `PKCE`（代码交换证明密钥）开放授权链接生成与回调换证、本地授权文件导入、单号冻结/解冻、每账号独立出口代理通道与连通性自检、存算账号分离绑定，以及计算单元余额与 **90 天先进先出（FIFO）滚动过期追踪**。
2. **混合算力池与防幽灵计费**：统一纳管谷歌协作笔记本云端显卡实例与自有安全外壳（`SSH`）显卡服务器；提供跨账号游离实例扫描、热池保活倒计时、防撞卡独占锁，以及释放节点时的**强制二次停费核验**。
3. **亚秒级并发抢卡与多级成本守卫**：支持多账号并发竞速探测、显卡档位优先级与最低显存防隐形降级拦截、单账号限流（`429/412`）独立冷却隔离、先得即锁并自动释放同轮多余显卡；通过 `SSE`（服务端推送事件流）实时滚动输出抢卡日志；配套闲置自动停机、单会话/每日计算单元上限与低余额红线熔断。
4. **统一多协议大模型网关**：同时提供兼容开放接口规范的 `/v1/models`、`/v1/chat/completions`（完整支持流式与非流式）以及兼容消息规范的 `/v1/messages`；内置 **5 种智能路由策略**（轮询、最低延迟、最低算力成本、余额优先、主备切换）与节点异常熔断重试；支持签发与吊销独立网关密钥（`sk-nexus-...`）。
5. **原生模型上下文协议（`MCP`）服务端**：在 `/mcp` 原生实现流式超文本 `JSON-RPC 2.0`（轻量远程过程调用协议），内置算力池查询、节点列表、自动抢卡、安全释放、代码执行、远端文件浏览、配方查询与一键部署 8 大工具，各类编程智能体一行配置即可调度显卡算力。
6. **远程节点全能工作台**：集成代码执行台与历史记录、严格防路径穿越的远程文件管理器（浏览/上传/下载/在线编辑/删除）、基于 `WebSocket`（双向实时套接字）的交互式网页终端，以及一键导出本地 `~/.ssh/config` 安全外壳连接配置。
7. **配方广场、五档显存防爆矩阵与试验场**：预置开源大模型推理网关、节点式绘图工坊、音视频生成工坊、语音批量转写配音与免登交互笔记本 5 类开箱配方，支持导入自定义工作流自动提取表单参数；内置五档显卡（`T4 16GB` / `L4 24GB` / `A100 40GB` / `A100/H100 80GB` / `G4 96GB`）与 `195GB` 磁盘上限防爆核算，超限自动拦截并推荐安全卡型。
8. **账单审计、隐私打码与双运行模式**：按账号与显卡档位汇总消耗趋势、支持导出带 `BOM`（字节序标记）的防乱码表格文件（`CSV`）、全系统操作审计日志、多渠道通知钩子与一键测试告警、脱敏配置导入导出；支持在 **仿真演练模式（`simulation`，零消耗开箱体验）** 与 **真实云端模式（`live`）** 之间一键切换，顶部常驻深浅主题与录屏隐私打码开关。

---

## 二、快速开始

### 方式一：本地极速启动（推荐开发与体验）

**环境要求**：`Python >= 3.11`（推荐搭配 `uv` 极速包管理器）、`Node.js >= 20`（用于构建前端界面）。  
**开源仓库**：`https://github.com/yys9253462-gif/colab-nexus`（也可在发行版 `Releases` 页面直接下载已校验的 `tar.gz` 压缩包）。

#### 1. Windows（PowerShell 5.1+）

```powershell
# 1. 克隆公开仓库并进入目录，按需复制环境变量示例文件
git clone https://github.com/yys9253462-gif/colab-nexus.git
Set-Location colab-nexus
Copy-Item .env.example .env

# 2. 一键安装依赖、构建前端并启动服务（默认监听 http://127.0.0.1:8765）
.\scripts\start.ps1 -BuildFrontend
```

#### 2. Linux / macOS（Bash）

```bash
# 1. 克隆公开仓库并复制环境变量示例文件
git clone https://github.com/yys9253462-gif/colab-nexus.git
cd colab-nexus
cp .env.example .env

# 2. 一键启动（发行包与仓库内 scripts/start.sh 均已内置可执行权限，默认监听 http://127.0.0.1:8765）
./scripts/start.sh --build-frontend
```

#### 3. 首次登录说明

- 服务启动后访问 `http://127.0.0.1:8765` 即可进入全中文网页控制面板（接口文档见 `/docs`）。
- 若未在 `.env` 中配置 `COLAB_NEXUS_ADMIN_PASSWORD`（管理员初始口令环境变量），本地开箱体验默认采用演示口令 `nexus-admin-2026`，登录成功后请尽快前往「系统设置」修改为高强度个人口令。
- 若希望首次启动自动生成高熵随机口令并打印至启动日志，请在 `.env` 中将 `COLAB_NEXUS_BOOTSTRAP_RANDOM_PASSWORD` 设为 `true`。

---

### 方式二：容器编排部署（Docker Compose）

```bash
# 1. 复制并修改环境变量（务必替换为强管理员口令与随机加密密钥）
cp .env.example .env

# 2. 构建镜像并后台启动（容器默认仅绑定本机 127.0.0.1:8765，请配合前置反代提供加密访问）
docker compose up -d --build

# 3. 查看健康状态与日志
docker compose ps
docker compose logs -f colab-nexus
```

前置反向代理配置模板已内置在 [Caddyfile.example](deploy/Caddyfile.example) 与 [nginx.conf.example](deploy/nginx.conf.example)，已针对 `SSE`（事件流）与 `WebSocket`（交互式终端）关闭代理缓冲并放宽长连接超时。

---

## 三、开发与自动化测试

```powershell
# 运行全套后端单元测试（Windows PowerShell）
.\.venv\Scripts\python.exe -m pytest -v

# 单独校验前端类型检查与生产构建
Set-Location frontend
npm install
npx tsc --noEmit
npm run build
```

---

## 四、目录结构一览

```text
colab-nexus/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 应用主入口、鉴权接口与前端静态托管
│   │   ├── config.py            # 环境变量与动态路径配置
│   │   ├── database.py          # SQLite WAL 建表、事务管理与仿真演示种子
│   │   ├── models.py            # 全模块共享数据模型（Pydantic）
│   │   ├── security.py          # 口令哈希、会话校验、本地对称加密保险库与脱敏工具
│   │   ├── routers/             # 九大业务接口路由（账号/算力池/抢卡/账单/网关/MCP/工作台/配方/系统）
│   │   └── services/            # 底层驱动、竞速抢卡、成本守卫、路由熔断与通知钩子实现
│   └── tests/                   # 后端自动化测试套件
├── frontend/                    # React + TypeScript + Tailwind 现代网页控制面板
├── deploy/                      # Caddy 与 Nginx 生产反向代理配置示例
├── scripts/                     # Windows（start.ps1）与 Linux/macOS（start.sh）启动脚本
├── docs/
│   ├── ARCHITECTURE.md          # 系统架构与安全设计文档
│   └── API_CONTRACT.md          # 前后端接口与数据库契约冻结规范
├── Dockerfile                   # 多阶段非特权安全容器镜像构建文件
├── docker-compose.yml           # 最小权限容器编排文件
├── pyproject.toml               # Python 依赖与测试配置
├── NOTICE                       # 干净实现声明与社区设计灵感致谢
└── LICENSE                      # MIT 开源许可证
```

---

## 五、开源声明与安全提醒

- 本仓库为完全自主干净编写的 **MIT 协议** 开源项目，未复制任何第三方 `AGPL`/`GPL` 源码；设计灵感致谢详见 [NOTICE](NOTICE)。
- 请勿将 `.env`、数据库文件（`data/*.db`）或加密保险库（`data/vault/`）提交至任何公开代码仓库。
- 生产环境使用真实云端模式时，请务必启用强管理员口令、前置 `HTTPS`（加密超文本传输协议）反向代理，并合理配置「成本守卫」的单会话上限与闲置停机时长。
