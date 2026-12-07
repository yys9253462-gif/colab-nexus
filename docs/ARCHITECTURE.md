# 星穹算力台（colab-nexus）系统架构设计文档

本文档阐述星穹算力台（`colab-nexus`，谷歌协作笔记本多账号混合算力与全能网页工作台）的整体分层架构、双模式驱动边界、并发竞速状态机、安全隔离体系与同源部署拓扑。

---

## 一、整体分层架构

系统采用前后端分离开发、生产同源单一进程托管的极简高内聚架构，后端基于 `FastAPI`（轻量异步网页接口框架）与 `SQLite WAL`（预写日志高并发嵌入式数据库），前端基于 `React + TypeScript + Vite + Tailwind CSS`（现代组件化界面工程），编译后的静态文件落盘于 `frontend/dist/` 并由后端直接同源分发。

```mermaid
flowchart TD
    Browser["网页控制面板（React + TypeScript）"] -->|"HTTP / SSE / WebSocket"| MainApp["FastAPI 后端主入口（main.py）"]
    AgentClient["外部编程智能体 / 对话客户端"] -->|"/v1/* 与 /mcp"| MainApp

    subgraph CoreBase["底座与安全层（architect）"]
        MainApp --> Config["配置中心（config.py）"]
        MainApp --> Security["口令认证与加密保险库（security.py）"]
        MainApp --> Database["SQLite WAL 数据库底座（database.py）"]
        MainApp --> Models["共享数据模型（models.py）"]
    end

    subgraph PoolEngine["算力池与守卫引擎（pool-engine）"]
        R_Acc["账号保险库路由（routers/accounts.py）"] --> S_Vault["保险库服务（vault.py）"]
        R_Pool["混合算力池路由（routers/pool.py）"] --> S_Colab["协作笔记本驱动（colab_driver.py）"]
        R_Pool --> S_SSH["自有安全外壳节点（ssh_node.py）"]
        R_Racer["抢卡与守卫路由（routers/racer.py）"] --> S_Racer["并发竞速抢卡器（racer.py）"]
        R_Racer --> S_Guard["成本守卫协程（cost_guard.py）"]
        R_Ledger["账单核算路由（routers/ledger.py）"] --> S_Ledger["90天先进先出账本（quota_ledger.py）"]
    end

    subgraph GatewayWB["网关、协议与工作台（gateway-workbench）"]
        R_GW["统一大模型网关（routers/gateway.py）"] --> S_GW["多策略路由与熔断（gateway.py）"]
        R_MCP["智能体协议路由（routers/mcp.py）"] --> S_MCP["MCP JSON-RPC 服务端（mcp_server.py）"]
        R_WB["远程工作台路由（routers/workbench.py）"] --> S_WB["沙箱执行与文件管理（workbench.py）"]
        R_Rec["配方与试验场路由（routers/recipes.py）"] --> S_Rec["五档显存防爆矩阵（recipes.py）"]
        R_Sys["审计与系统设置（routers/system.py）"] --> S_Hook["多渠道通知钩子（webhook.py）"]
    end

    MainApp --> PoolEngine
    MainApp --> GatewayWB
    PoolEngine --> Database
    GatewayWB --> Database
    S_Vault --> EncFiles["独立加密凭据文件（data/vault/*.enc）"]
```

---

## 二、双运行模式清晰边界

系统在全局设置与所有核心接口中强制携带 `mode`（运行模式）标识，彻底杜绝仿真测试数据冒充真实云端状态：

| 维度 | `simulation`（仿真演练模式，默认） | `live`（真实云端模式） |
|---|---|---|
| 定位 | 零门槛上手、全链路功能演练、自动化回归验收 | 接入真实谷歌协作笔记本账号与自有显卡服务器 |
| 真实费用消耗 | 零消耗，所有计算单元扣减仅在本地账本演练 | 真实分配远端显卡实例并记录真实消耗与停费复核 |
| 账号与节点驱动 | 预置 3 个仿真账号（`.invalid` 保留假域名）与 3 个混合节点 | 通过每账号独立代理与 `httpx` 异步驱动真实交互 |
| 工作台与大模型网关 | 隔离沙箱目录安全执行、高保真流式/非流式响应与真实计量 | 转发至远端节点接口、安全外壳通道或交互式内核 |
| 透明性铁律 | 接口响应与顶部状态栏均显式标明「仿真演练模式」 | 切换前明确提示风险并可随时一键切回仿真模式 |

---

## 三、多账号并发竞速抢卡与防降级时序

```mermaid
sequenceDiagram
    participant U as 控制台/智能体
    participant R as 并发抢卡器（racer.py）
    participant A1 as 账号1（专业加强）
    participant A2 as 账号2（专业版）
    participant P as 混合算力池与事件流

    U->>R: 提交抢卡任务（优先级 A100 > L4，最低显存 24GB）
    R->>R: 过滤冻结账号、零余额账号与冷却中账号
    par 并发异步探测
        R->>A1: 探测申请目标显卡
        R->>A2: 探测申请目标显卡
    end
    A2-->>R: 分配到 T4（16GB < 24GB 显存下限）
    R->>A2: 触发防降级拦截：立即释放并计入降级拦截计数
    A1-->>R: 分配到 A100-40GB（满足下限）
    R->>R: 原子锁定胜出节点，取消其余在途协程
    R->>P: 写入池节点、加独占锁并推送 SSE 抢卡成功日志
    P-->>U: 实时显示中标节点与防降级/冷却统计
```

---

## 四、纵深安全防护设计

1. **管理员口令与会话**：管理员口令使用 `PBKDF2-HMAC-SHA256`（26 万次迭代加随机盐值）哈希存储；会话令牌与网关接口密钥（`sk-nexus-...`）在数据库中**仅存 SHA-256 不可逆摘要**，支持随时单条吊销。
2. **无头加密保险库**：开放授权凭据、出口代理认证信息与安全外壳私钥全部经 `Fernet`（带完整性认证的对称加密）落盘至独立加密目录 `data/vault/`，并尽力收紧为仅所有者可读写权限（`0600` 语义），完全不依赖桌面钥匙串，适合无头服务器部署。
3. **凭据永不回传与录屏打码**：所有查询接口均经脱敏函数过滤，只暴露布尔状态与前缀掩码；界面额外提供「一键录屏隐私打码开关」，方便演示或排障截图时实时模糊邮箱、代理与主机地址。
4. **远端文件防穿越**：远程工作台文件读写、上传、删除接口均强制做规范化路径解析与根目录边界校验，任何包含 `..`、绝对路径逃逸、符号链接越界或空字节的请求均直接拦截拒绝。
5. **容器最小权限原则**：容器镜像采用非 root 专用账号运行，部署编排文件默认移除全部 Linux 额外特权能力（`cap_drop: [ALL]`）、开启 `no-new-privileges`（禁止提权）、仅监听本机回环端口并由前置反向代理统一终止加密连接。
