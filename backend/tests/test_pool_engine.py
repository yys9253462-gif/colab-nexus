# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）多账号保险库与混合算力池引擎全链路单元测试。

覆盖范围：
1. 多账号无头安全保险库：增删改查、0600 独立加密文件隔离、凭据与代理脱敏、冻结硬阻断；
2. 网页三步 PKCE 开放授权（含完整回调链接抽取 code 与防重放）及本地 JSON 凭据导入；
3. 混合算力池：自有安全外壳显卡机纳管、原子独占锁防撞卡、探活、强制二次停费复核与游离扫描；
4. 亚秒级多账号并发竞速抢卡：先得即锁取消慢请求、同轮多号同时成功释放多余卡、
   显存防隐形降级拦截重试、单号 429 独立冷却隔离不拖慢健康账号、SSE 事件流格式验证；
5. 多级成本守卫：闲置超时自动停机、每日预算上限熔断、低余额红线与游离实例告警；
6. 90 天先进先出（FIFO）滚动过期批次扣费核算与 UTF-8 带 BOM 中文 CSV 账单导出。

全部测试凭据均为明显假值占位符（DEMO-*-TEST-ONLY），测试数据库完全隔离在临时目录中。
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from pathlib import Path
from typing import Dict, Tuple

import pytest
from fastapi.testclient import TestClient

from app.config import DEFAULT_ADMIN_PASSWORD, get_settings
from app.database import db_session, init_db
from app.main import create_app
from app.security import utc_now
from app.services.colab_driver import (
    clear_simulation_scripts,
    set_simulation_orphans,
    set_simulation_script,
)
from app.services.quota_ledger import deduct_cu_fifo, sync_account_cu_from_batches


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[TestClient, Dict[str, str], Path]:
    """为每个测试用例构造独立临时 SQLite 数据库与加密保险库目录，并返回已登录客户端。"""
    db_file = tmp_path / "test_nexus.db"
    monkeypatch.setenv("COLAB_NEXUS_DB_PATH", str(db_file))
    monkeypatch.setenv("COLAB_NEXUS_MODE", "simulation")
    monkeypatch.setenv("COLAB_NEXUS_SEED_DEMO", "true")
    monkeypatch.setenv("COLAB_NEXUS_VAULT_MASTER_KEY", "DEMO-MASTER-KEY-TEST-ONLY-2026")
    clear_simulation_scripts()

    init_db(seed_demo=True)
    app = create_app()
    with TestClient(app) as client:
        login_resp = client.post("/api/auth/login", json={"password": DEFAULT_ADMIN_PASSWORD})
        assert login_resp.status_code == 200
        token = login_resp.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        yield client, headers, tmp_path

    clear_simulation_scripts()


def test_accounts_crud_vault_encryption_and_freeze_blocking(test_env) -> None:
    """验证账号增删改冻、独立加密文件落盘、敏感字段永不回传及冻结硬阻断。"""
    client, headers, tmp_path = test_env

    # 1. 未携带会话令牌必须被 401 拒绝
    unauth = client.get("/api/accounts")
    assert unauth.status_code == 401

    # 2. 创建带代理口令与明文凭据的新账号，并绑定存算分离存储号
    secret_token = "DEMO-OAUTH-SECRET-TOKEN-TEST-ONLY"
    proxy_password = "DEMO-PROXY-SECRET-PASS"
    create_resp = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "alias": "测试主力计算号",
            "email": "test-compute@example.invalid",
            "tier": "pro_plus",
            "role": "compute",
            "storage_account_id": "acc-demo-3",
            "proxy_url": f"socks5://demo-u:{proxy_password}@proxy.example.invalid:1080",
            "cu_balance": 200.0,
            "credentials_json": {"access_token": secret_token, "refresh_token": "DEMO-REF-TEST-ONLY"},
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    acc_id = created["id"]

    # 确认对外视图绝不含明文凭据与明文代理密码
    raw_text = create_resp.text
    assert secret_token not in raw_text
    assert proxy_password not in raw_text
    assert created["has_credentials"] is True
    assert created["has_proxy"] is True
    assert created["proxy_url_masked"] == "socks5://***@proxy.example.invalid:1080"
    assert created["storage_account_id"] == "acc-demo-3"

    # 确认独立加密保险库文件已落盘且磁盘密文中不含明文令牌
    vault_file = get_settings().vault_dir / f"account_{acc_id}.enc"
    assert vault_file.is_file()
    assert secret_token not in vault_file.read_text(encoding="utf-8")

    # 3. 代理连通性自检在活跃态通过
    proxy_ok = client.post(f"/api/accounts/{acc_id}/proxy/test", headers=headers)
    assert proxy_ok.status_code == 200
    assert proxy_ok.json()["ok"] is True
    assert proxy_ok.json()["mode"] == "simulation"

    # 4. 局部更新账号别名与订阅档位
    patch_resp = client.patch(
        f"/api/accounts/{acc_id}",
        headers=headers,
        json={"alias": "测试主力计算号-已升级", "tier": "enterprise"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["alias"] == "测试主力计算号-已升级"
    assert patch_resp.json()["tier"] == "enterprise"

    # 5. 冻结账号后：状态变 frozen，代理自检被 403 硬拦截
    freeze_resp = client.post(f"/api/accounts/{acc_id}/freeze", headers=headers)
    assert freeze_resp.status_code == 200
    assert freeze_resp.json()["status"] == "frozen"

    blocked_proxy = client.post(f"/api/accounts/{acc_id}/proxy/test", headers=headers)
    assert blocked_proxy.status_code == 403
    assert blocked_proxy.json()["code"] == "ACCOUNT_FROZEN"

    # 6. 解冻恢复活跃
    unfreeze_resp = client.post(f"/api/accounts/{acc_id}/unfreeze", headers=headers)
    assert unfreeze_resp.status_code == 200
    assert unfreeze_resp.json()["status"] == "active"

    # 7. 安全删除后数据库与磁盘加密文件一并清除
    del_resp = client.delete(f"/api/accounts/{acc_id}", headers=headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["ok"] is True
    assert not vault_file.exists()


def test_pkce_three_step_flow_replay_guard_and_local_import(test_env) -> None:
    """验证网页三步 PKCE 开放授权全流程、完整回调链接抽取 code、防重放与本地导入。"""
    client, headers, _ = test_env

    # 第一步：发起 PKCE
    start_resp = client.post(
        "/api/accounts/oauth/pkce/start",
        headers=headers,
        json={
            "alias": "PKCE 新授权账号",
            "email": "pkce-user@example.invalid",
            "tier": "pro",
            "role": "compute",
            "proxy_url": "http://proxy-sg.example.invalid:8080",
        },
    )
    assert start_resp.status_code == 200
    start_data = start_resp.json()
    assert start_data["mode"] == "simulation"
    assert "code_challenge=" in start_data["auth_url"]
    assert "code_challenge_method=S256" in start_data["auth_url"]

    # 错误 state 提交必须被拒绝
    bad_state = client.post(
        "/api/accounts/oauth/pkce/callback",
        headers=headers,
        json={
            "session_id": start_data["session_id"],
            "state": "WRONG-STATE-TEST-ONLY",
            "code": "DEMO-AUTH-CODE-123",
        },
    )
    assert bad_state.status_code == 400

    # 第三步：粘贴完整回调链接，自动抽取 code 完成换证入库
    full_callback_url = (
        f"http://127.0.0.1:8765/api/accounts/oauth/callback"
        f"?code=DEMO-PKCE-CODE-TEST-ONLY&state={start_data['state']}"
    )
    cb_resp = client.post(
        "/api/accounts/oauth/pkce/callback",
        headers=headers,
        json={
            "session_id": start_data["session_id"],
            "state": start_data["state"],
            "code": full_callback_url,
        },
    )
    assert cb_resp.status_code == 200
    cb_data = cb_resp.json()
    assert cb_data["ok"] is True
    assert cb_data["mode"] == "simulation"
    assert cb_data["account"]["has_credentials"] is True
    assert cb_data["account"]["alias"] == "PKCE 新授权账号"

    # 防重放：同一会话二次提交必须被 400 拒绝
    replay_resp = client.post(
        "/api/accounts/oauth/pkce/callback",
        headers=headers,
        json={
            "session_id": start_data["session_id"],
            "state": start_data["state"],
            "code": "DEMO-PKCE-CODE-TEST-ONLY",
        },
    )
    assert replay_resp.status_code == 400

    # 本地 JSON 凭据导入
    imp_resp = client.post(
        "/api/accounts/import",
        headers=headers,
        json={
            "alias": "本地导入凭据号",
            "email": "local-import@example.invalid",
            "tier": "pro_plus",
            "role": "hybrid",
            "cu_balance": 150.0,
            "credentials_json": {
                "client_id": "DEMO-CLIENT-ID-TEST-ONLY",
                "refresh_token": "DEMO-REFRESH-IMPORT-TEST-ONLY",
            },
        },
    )
    assert imp_resp.status_code == 200
    assert imp_resp.json()["ok"] is True
    assert "DEMO-REFRESH-IMPORT-TEST-ONLY" not in imp_resp.text
    assert imp_resp.json()["account"]["has_credentials"] is True


def test_hybrid_pool_ssh_node_lock_release_double_check_and_orphans(test_env) -> None:
    """验证混合算力池自有 SSH 显卡机纳管、原子锁 409 防撞卡、释放二次停费核验与游离扫描。"""
    client, headers, _ = test_env

    # 1. 纳管自有 SSH 显卡服务器（明文私钥绝不回传）
    fake_ssh_key = "DEMO-SSH-PRIVATE-KEY-TEST-ONLY"
    ssh_resp = client.post(
        "/api/pool/ssh-nodes",
        headers=headers,
        json={
            "name": "机房自建 4090D",
            "ssh_host": "198.51.100.88",
            "ssh_port": 2222,
            "ssh_user": "gpuops",
            "auth_type": "private_key",
            "credential": fake_ssh_key,
            "gpu_type": "RTX-4090",
            "vram_total_gb": 24.0,
            "disk_total_gb": 1000.0,
        },
    )
    assert ssh_resp.status_code == 201
    assert fake_ssh_key not in ssh_resp.text
    ssh_node_id = ssh_resp.json()["id"]
    assert (get_settings().vault_dir / f"ssh_node_{ssh_node_id}.enc").is_file()

    # 2. 探活刷新遥测
    probe_resp = client.post(f"/api/pool/nodes/{ssh_node_id}/probe", headers=headers)
    assert probe_resp.status_code == 200
    assert probe_resp.json()["ok"] is True
    assert probe_resp.json()["mode"] == "simulation"

    # 3. 独占锁防撞卡：holder-A 加锁后，holder-B 申请必须返回 409 NODE_LOCKED
    lock_a = client.post(
        f"/api/pool/nodes/{ssh_node_id}/lock",
        headers=headers,
        json={"holder": "job-alpha", "reason": "模型推理服务"},
    )
    assert lock_a.status_code == 200
    assert lock_a.json()["node"]["lock_holder"] == "job-alpha"

    lock_b = client.post(
        f"/api/pool/nodes/{ssh_node_id}/lock",
        headers=headers,
        json={"holder": "job-beta", "reason": "抢占撞卡测试"},
    )
    assert lock_b.status_code == 409
    assert lock_b.json()["code"] == "NODE_LOCKED"

    # 锁定态未传 force=true 释放必须被 409 拦截
    blocked_rel = client.post(
        f"/api/pool/nodes/{ssh_node_id}/release",
        headers=headers,
        json={"force": False, "reason": "尝试释放已锁节点"},
    )
    assert blocked_rel.status_code == 409

    # 解锁后释放协作笔记本节点（node-demo-l4），验证强制二次停费复核与账单结算
    rel_colab = client.post(
        "/api/pool/nodes/node-demo-l4/release",
        headers=headers,
        json={"force": False, "reason": "实验完毕安全停机"},
    )
    assert rel_colab.status_code == 200
    rel_data = rel_colab.json()
    assert rel_data["billing_verified_stopped"] is True
    assert rel_data["verification_checks"] == 2
    assert rel_data["node"]["status"] == "stopped"
    assert rel_data["node"]["verified_stopped"] is True
    assert rel_data["settled_cu"] > 0

    # 4. 跨账号游离实例扫描捕获
    set_simulation_orphans(
        [
            {
                "runtime_id": "sim-orphan-9001",
                "account_id": "acc-demo-1",
                "gpu_type": "A100-40GB",
                "vram_total_gb": 40.0,
                "disk_total_gb": 195.0,
                "cu_per_hour": 11.77,
                "endpoint_url": "http://127.0.0.1:8765/sim-node/sim-orphan-9001",
            }
        ]
    )
    scan_resp = client.post("/api/pool/scan-orphans", headers=headers)
    assert scan_resp.status_code == 200
    scan_data = scan_resp.json()
    assert scan_data["scanned_accounts"] >= 2
    orphan_ids = [item["id"] for item in scan_data["orphans_found"]]
    assert "sim-orphan-9001" in orphan_ids


def test_racer_concurrent_winner_cancels_slow_peers(test_env) -> None:
    """验证多账号并发竞速：先得即原子锁定并立刻取消慢速兄弟请求，绝不等待慢节点。"""
    client, headers, _ = test_env

    # acc-demo-1 20ms 快速胜出 A100-40GB；acc-demo-2 故意慢 2.5 秒
    set_simulation_script(
        "acc-demo-1",
        [{"action": "allocate", "gpu_type": "A100-40GB", "vram_gb": 40.0, "delay_seconds": 0.02}],
    )
    set_simulation_script(
        "acc-demo-2",
        [{"action": "allocate", "gpu_type": "L4", "vram_gb": 24.0, "delay_seconds": 2.5}],
    )

    t0 = time.perf_counter()
    resp = client.post(
        "/api/racer/tasks",
        headers=headers,
        json={
            "name": "双号竞速先得即锁测试",
            "account_ids": ["acc-demo-1", "acc-demo-2"],
            "gpu_priority": ["A100-40GB", "L4"],
            "min_vram_gb": 24.0,
            "max_attempts": 2,
            "interval_seconds": 0.05,
            "auto_lock_holder": "racer-fast-win",
            "execute_sync": True,
        },
    )
    elapsed = time.perf_counter() - t0
    assert resp.status_code == 201
    task = resp.json()
    assert task["status"] == "succeeded"
    assert task["winner_account_id"] == "acc-demo-1"
    assert task["winner_gpu_type"] == "A100-40GB"
    assert task["cancelled_peers_count"] == 1
    # 必须远小于慢节点的 2.5 秒，证明慢请求确实被立即取消
    assert elapsed < 1.0

    # 核实胜出节点已原子写入算力池并持有独占锁
    nodes_resp = client.get("/api/pool/nodes", headers=headers)
    winner_nodes = [n for n in nodes_resp.json()["items"] if n["id"] == task["winner_node_id"]]
    assert len(winner_nodes) == 1
    assert winner_nodes[0]["lock_holder"] == "racer-fast-win"


def test_racer_simultaneous_wins_release_duplicates_and_keep_best(test_env) -> None:
    """验证同轮多号同时成功：保留最高优先级最优显卡，自动释放多余显卡防双重计费。"""
    client, headers, _ = test_env

    # 两个账号均 0 延迟在同一事件循环拍内同时返回成功：一个给 L4，一个给更优的 A100-40GB
    set_simulation_script(
        "acc-demo-1",
        [{"action": "allocate", "gpu_type": "L4", "vram_gb": 24.0, "delay_seconds": 0.0}],
    )
    set_simulation_script(
        "acc-demo-2",
        [{"action": "allocate", "gpu_type": "A100-40GB", "vram_gb": 40.0, "delay_seconds": 0.0}],
    )

    resp = client.post(
        "/api/racer/tasks",
        headers=headers,
        json={
            "name": "同轮多号同时成功去重测试",
            "account_ids": ["acc-demo-1", "acc-demo-2"],
            "gpu_priority": ["A100-40GB", "L4"],
            "min_vram_gb": 24.0,
            "max_attempts": 1,
            "interval_seconds": 0.05,
            "execute_sync": True,
        },
    )
    assert resp.status_code == 201
    task = resp.json()
    assert task["status"] == "succeeded"
    assert task["winner_gpu_type"] == "A100-40GB"
    assert task["winner_account_id"] == "acc-demo-2"
    assert task["released_duplicates_count"] == 1
    assert any(log["type"] == "duplicate_released" for log in task["logs"])


def test_racer_downgrade_interception_and_rate_limit_isolation(test_env) -> None:
    """验证显存防隐形降级拦截重试、单号 429 冷却隔离不拖慢健康账号、冻结/零余额拦截与 SSE 流。"""
    client, headers, _ = test_env

    # 1. 防隐形降级拦截测试：第 1 次给 T4(16GB < 24GB) 被拦截释放，第 2 次给 L4(24GB) 胜出
    set_simulation_script(
        "acc-demo-1",
        [
            {"action": "downgrade", "gpu_type": "T4", "vram_gb": 16.0, "delay_seconds": 0.01},
            {"action": "allocate", "gpu_type": "L4", "vram_gb": 24.0, "delay_seconds": 0.01},
        ],
    )
    dg_resp = client.post(
        "/api/racer/tasks",
        headers=headers,
        json={
            "name": "防隐形降级拦截测试",
            "account_ids": ["acc-demo-1"],
            "gpu_priority": ["L4", "A100-40GB"],
            "min_vram_gb": 24.0,
            "max_attempts": 3,
            "interval_seconds": 0.05,
            "execute_sync": True,
        },
    )
    assert dg_resp.status_code == 201
    dg_task = dg_resp.json()
    assert dg_task["status"] == "succeeded"
    assert dg_task["downgrade_rejections"] == 1
    assert dg_task["winner_gpu_type"] == "L4"
    assert dg_task["winner_vram_gb"] >= 24.0

    # 2. 创建零余额号与冻结号，配合 429 限流号与健康号同轮竞速
    zero_acc = client.post(
        "/api/accounts",
        headers=headers,
        json={"alias": "零余额测试号", "email": "zero@example.invalid", "tier": "free", "cu_balance": 0.0},
    ).json()
    frozen_acc = client.post(
        "/api/accounts",
        headers=headers,
        json={"alias": "已冻结测试号", "email": "frozen@example.invalid", "tier": "pro", "cu_balance": 50.0},
    ).json()
    client.post(f"/api/accounts/{frozen_acc['id']}/freeze", headers=headers)

    # acc-demo-1 触发 429 冷却 60 秒；acc-demo-2 仅需 30ms 即正常抢到 A100-40GB
    set_simulation_script(
        "acc-demo-1",
        [{"action": "rate_limit", "status_code": 429, "cooldown_seconds": 60, "delay_seconds": 0.005}],
    )
    set_simulation_script(
        "acc-demo-2",
        [{"action": "allocate", "gpu_type": "A100-40GB", "vram_gb": 40.0, "delay_seconds": 0.03}],
    )

    iso_resp = client.post(
        "/api/racer/tasks",
        headers=headers,
        json={
            "name": "单号429冷却隔离与冻结零余额拦截测试",
            "account_ids": ["acc-demo-1", "acc-demo-2", zero_acc["id"], frozen_acc["id"]],
            "gpu_priority": ["A100-40GB", "L4"],
            "min_vram_gb": 24.0,
            "max_attempts": 2,
            "interval_seconds": 0.05,
            "execute_sync": True,
        },
    )
    assert iso_resp.status_code == 201
    iso_task = iso_resp.json()
    assert iso_task["status"] == "succeeded"
    assert iso_task["winner_account_id"] == "acc-demo-2"
    assert iso_task["cooldown_skips"] >= 1
    log_types = {entry["type"] for entry in iso_task["logs"]}
    assert "rate_limited" in log_types
    assert "account_skipped" in log_types

    # 确认触发 429 的 acc-demo-1 已处于独立 cooldown 冷却状态，而 acc-demo-2 仍保持 active
    accs = {item["id"]: item for item in client.get("/api/accounts", headers=headers).json()["items"]}
    assert accs["acc-demo-1"]["status"] == "cooldown"
    assert accs["acc-demo-1"]["cooldown_until"] is not None
    assert accs["acc-demo-2"]["status"] == "active"

    # 3. 验证 SSE 实时事件流接口支持查询参数 token 鉴权与标准事件帧格式
    raw_token = headers["Authorization"].split(" ", 1)[1]
    sse_resp = client.get(f"/api/racer/stream?token={raw_token}&replay=3&once=true")
    assert sse_resp.status_code == 200
    assert "text/event-stream" in sse_resp.headers["content-type"]
    assert "event: racer_log" in sse_resp.text
    assert "stream_connected" in sse_resp.text


def test_cost_guard_idle_shutdown_and_daily_limit_circuit_breaker(test_env) -> None:
    """验证成本守卫闲置超时自动停机（带二次停费核验）、低余额红线告警与每日预算熔断。"""
    client, headers, _ = test_env

    # 1. 更新成本守卫策略：闲置 10 分钟停机，低余额红线 90 CU（使 86 CU 的备用号触发低余额告警）
    pol_resp = client.put(
        "/api/guard/policy",
        headers=headers,
        json={
            "warm_pool_ttl_minutes": 15,
            "idle_shutdown_minutes": 10,
            "session_cu_limit": 25.0,
            "daily_cu_limit": 100.0,
            "low_balance_threshold": 90.0,
            "auto_shutdown_enabled": True,
            "enforce_double_check_stop": True,
        },
    )
    assert pol_resp.status_code == 200
    assert pol_resp.json()["idle_shutdown_minutes"] == 10

    # 2. 将演示节点 node-demo-l4 闲置时间拨至 720 秒（12 分钟 > 10 分钟阈值）
    with db_session() as conn:
        conn.execute(
            "UPDATE pool_nodes SET idle_seconds = 720, warm_ttl_seconds = 0 WHERE id = 'node-demo-l4'"
        )

    eval_resp = client.post("/api/guard/evaluate", headers=headers)
    assert eval_resp.status_code == 200
    eval_data = eval_resp.json()
    shutdown_ids = [item["node_id"] for item in eval_data["shutdown_nodes"]]
    assert "node-demo-l4" in shutdown_ids
    for item in eval_data["shutdown_nodes"]:
        assert item["billing_verified_stopped"] is True
        assert item["verification_checks"] == 2

    alert_types = {a["type"] for a in eval_data["alerts"]}
    assert "low_balance" in alert_types
    assert "idle_timeout" in alert_types or "warm_pool_expired" in alert_types

    # 3. 调低每日计算单元上限至 1.0 CU（演示库今日已有消耗），触发每日总上限熔断自动停掉剩余活跃节点
    client.put(
        "/api/guard/policy",
        headers=headers,
        json={"daily_cu_limit": 1.0, "auto_shutdown_enabled": True},
    )
    eval_daily = client.post("/api/guard/evaluate", headers=headers).json()
    daily_shutdown_ids = [item["node_id"] for item in eval_daily["shutdown_nodes"]]
    assert "node-demo-a100" in daily_shutdown_ids
    assert any(a["type"] == "daily_cu_limit_exceeded" for a in eval_daily["alerts"])


def test_quota_90day_fifo_expiry_and_csv_bom_export(test_env) -> None:
    """验证 90 天 FIFO 滚动过期账本核算（剔除已过期批次 + 最先到期优先扣减）及带 BOM 中文 CSV 导出。"""
    client, headers, _ = test_env

    # 新建零初始余额账号，手工写入三笔不同到期日批次验证严格 FIFO 与过期清零
    acc = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "alias": "90天账本精准核验号",
            "email": "fifo@example.invalid",
            "tier": "pro",
            "role": "compute",
            "cu_balance": 0.0,
        },
    ).json()
    acc_id = acc["id"]
    now = utc_now()

    with db_session() as conn:
        conn.executemany(
            """
            INSERT INTO cu_batches (id, account_id, granted_cu, remaining_cu, granted_at, expires_at, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "b-expired",
                    acc_id,
                    30.0,
                    30.0,
                    (now - timedelta(days=95)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    (now - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "已过90天作废批次",
                ),
                (
                    "b-soon",
                    acc_id,
                    20.0,
                    20.0,
                    (now - timedelta(days=84)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    (now + timedelta(days=6)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "6天后到期优先冲销批次",
                ),
                (
                    "b-fresh",
                    acc_id,
                    80.0,
                    80.0,
                    (now - timedelta(days=15)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    (now + timedelta(days=75)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "新购75天有效批次",
                ),
            ],
        )

        bal, exp_soon, _ = sync_account_cu_from_batches(conn, acc_id, now=now)
        assert bal == pytest.approx(100.0)
        assert exp_soon == pytest.approx(20.0)

        # 扣减 35 CU：必须跳过已过期批次，先扣完 20 CU 临期批次，再从新购批次扣 15 CU
        res = deduct_cu_fifo(conn, acc_id, 35.0, now=now)
        assert res["deducted_cu"] == pytest.approx(35.0)
        assert res["remaining_balance"] == pytest.approx(65.0)

        rows = {
            r["id"]: float(r["remaining_cu"])
            for r in conn.execute(
                "SELECT id, remaining_cu FROM cu_batches WHERE account_id = ?",
                (acc_id,),
            ).fetchall()
        }
        assert rows["b-expired"] == pytest.approx(0.0)
        assert rows["b-soon"] == pytest.approx(0.0)
        assert rows["b-fresh"] == pytest.approx(65.0)

    # 通过接口追加一笔新 90 天批次，验证余额累加
    batch_resp = client.post(
        f"/api/accounts/{acc_id}/batches",
        headers=headers,
        json={"granted_cu": 50.0, "valid_days": 90, "note": "增购50算力包"},
    )
    assert batch_resp.status_code == 200
    assert batch_resp.json()["cu_balance"] == pytest.approx(115.0)

    # 验证账单汇总、明细接口与 UTF-8 带 BOM 中文 CSV 导出
    summary = client.get("/api/ledger/summary?days=30", headers=headers)
    assert summary.status_code == 200
    s_data = summary.json()
    assert s_data["mode"] == "simulation"
    assert s_data["total_cu_balance"] > 0
    assert len(s_data["by_account"]) >= 1
    assert len(s_data["by_gpu"]) >= 1
    assert len(s_data["daily_trend"]) == 30

    records = client.get("/api/ledger/records?limit=10", headers=headers)
    assert records.status_code == 200
    assert records.json()["total"] >= 7

    csv_resp = client.get("/api/ledger/export.csv", headers=headers)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    raw_bytes = csv_resp.content
    # 必须带 UTF-8 BOM（EF BB BF）
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    csv_text = raw_bytes.decode("utf-8-sig")
    assert "记录编号,时间,账号别名,节点编号,显卡档位,时长分钟,消耗计算单元,运行模式,备注" in csv_text
    assert "仿真演练" in csv_text


def test_racer_async_cancel_all_downgrade_fail_and_pool_lifecycle(test_env) -> None:
    """验证异步抢卡主动取消、全轮降级拦截失败、节点启停删及健康检查路由挂载。"""
    client, headers, _ = test_env

    # 1. 验证 main.py 已成功挂载全部四大引擎路由
    health = client.get("/api/health").json()
    for router_name in ("accounts", "pool", "racer", "ledger"):
        assert router_name in health["mounted_routers"]

    # 2. 全轮均为隐形降级时必须失败，绝不交付低于下限的显卡
    set_simulation_script(
        "acc-demo-1",
        [
            {"action": "downgrade", "gpu_type": "T4", "vram_gb": 16.0, "delay_seconds": 0.01},
            {"action": "downgrade", "gpu_type": "T4", "vram_gb": 16.0, "delay_seconds": 0.01},
        ],
    )
    fail_resp = client.post(
        "/api/racer/tasks",
        headers=headers,
        json={
            "name": "持续降级拦截必败测试",
            "account_ids": ["acc-demo-1"],
            "gpu_priority": ["A100-40GB"],
            "min_vram_gb": 40.0,
            "max_attempts": 2,
            "interval_seconds": 0.05,
            "execute_sync": True,
        },
    )
    assert fail_resp.status_code == 201
    fail_task = fail_resp.json()
    assert fail_task["status"] == "failed"
    assert fail_task["winner_node_id"] is None
    assert fail_task["downgrade_rejections"] == 2

    # 3. 异步后台抢卡任务主动取消
    set_simulation_script(
        "acc-demo-1",
        [{"action": "allocate", "gpu_type": "A100-40GB", "vram_gb": 40.0, "delay_seconds": 5.0}],
    )
    bg_resp = client.post(
        "/api/racer/tasks",
        headers=headers,
        json={
            "name": "异步任务主动取消测试",
            "account_ids": ["acc-demo-1"],
            "gpu_priority": ["A100-40GB"],
            "min_vram_gb": 24.0,
            "max_attempts": 3,
            "interval_seconds": 0.1,
            "execute_sync": False,
        },
    )
    assert bg_resp.status_code == 201
    bg_id = bg_resp.json()["id"]

    cancel_resp = client.post(f"/api/racer/tasks/{bg_id}/cancel", headers=headers)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    detail = client.get(f"/api/racer/tasks/{bg_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["status"] == "cancelled"

    tasks_list = client.get("/api/racer/tasks", headers=headers)
    assert tasks_list.status_code == 200
    assert tasks_list.json()["total"] >= 2

    # 4. 节点解锁 -> 启动热池节点 -> 删除节点闭环
    unlock_resp = client.post(
        "/api/pool/nodes/node-demo-a100/unlock",
        headers=headers,
        json={"holder": "gateway-pool", "force": False},
    )
    assert unlock_resp.status_code == 200
    assert unlock_resp.json()["node"]["lock_holder"] is None

    start_resp = client.post("/api/pool/nodes/node-demo-l4/start", headers=headers)
    assert start_resp.status_code == 200
    assert start_resp.json()["node"]["status"] == "running"

    del_resp = client.delete("/api/pool/nodes/node-demo-ssh-4090", headers=headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_id"] == "node-demo-ssh-4090"


def test_live_driver_xssi_strip_rate_limit_and_double_check(
    test_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证真实云端（live）底层驱动的 XSSI 前缀剥离、429 识别与释放二次停费复核逻辑。"""
    import httpx

    from app.database import set_runtime_mode
    from app.services import colab_driver

    _, _, _ = test_env
    assert colab_driver.strip_xssi_prefix(")]}'\n{\"ok\":true}") == '{"ok":true}'

    # 临时切换至 live 模式并通过自定义传输层验证真实 httpx 调用链
    set_runtime_mode("live")

    def _mock_429_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "90"}, text="Too Many Requests")

    monkeypatch.setattr(
        colab_driver,
        "_build_httpx_client",
        lambda _proxy, timeout_seconds=20.0: httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_429_handler)
        ),
    )
    with pytest.raises(colab_driver.ColabRateLimitError) as exc_info:
        asyncio.run(colab_driver.allocate_runtime("acc-demo-1", ["A100-40GB"], min_vram_gb=24.0))
    assert exc_info.value.status_code == 429
    assert exc_info.value.cooldown_seconds == 90

    # 验证 live 模式释放节点执行 2 次云端清单复核确认停费
    call_log = []

    def _mock_release_handler(request: httpx.Request) -> httpx.Response:
        call_log.append((request.method, str(request.url)))
        if request.method == "POST":
            return httpx.Response(200, text=")]}'\n{\"unassigned\":true}")
        return httpx.Response(200, text=")]}'\n{\"assignments\":[]}")

    monkeypatch.setattr(
        colab_driver,
        "_build_httpx_client",
        lambda _proxy, timeout_seconds=20.0: httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_release_handler)
        ),
    )
    rel_res = asyncio.run(
        colab_driver.verify_and_release_runtime(
            node_id="live-node-1",
            account_id="acc-demo-1",
            enforce_double_check=True,
        )
    )
    assert rel_res["mode"] == "live"
    assert rel_res["billing_verified_stopped"] is True
    assert rel_res["verification_checks"] == 2
    assert sum(1 for method, _ in call_log if method == "GET") == 2

