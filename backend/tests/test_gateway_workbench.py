# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）网关、MCP、远程工作台、配方中心与系统设置集成单元测试。

所有测试均通过独立临时数据库路径（COLAB_NEXUS_DB_PATH）完全隔离，
测试数据全部采用明显假值占位符（DEMO-*-TEST-ONLY），绝不触碰真实云端或宿主机目录。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Tuple

import pytest
from fastapi.testclient import TestClient

from app.config import DEFAULT_ADMIN_PASSWORD
from app.database import db_session, init_db
from app.main import create_app
from app.services import gateway as gateway_service
from app.services import webhook as webhook_service
from app.services import workbench as workbench_service


@pytest.fixture()
def app_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[TestClient, str]:
    """为每个测试用例构建独立隔离的数据库、沙箱、应用实例与管理员会话令牌。"""
    db_file = tmp_path / "test_nexus.db"
    monkeypatch.setenv("COLAB_NEXUS_DB_PATH", str(db_file))
    monkeypatch.setenv("COLAB_NEXUS_MODE", "simulation")
    monkeypatch.setenv("COLAB_NEXUS_SEED_DEMO", "true")
    monkeypatch.setenv("COLAB_NEXUS_VAULT_MASTER_KEY", "DEMO-VAULT-MASTER-KEY-TEST-ONLY")
    gateway_service.reset_runtime_state()
    init_db(seed_demo=True)

    app = create_app()
    with TestClient(app) as client:
        login_resp = client.post("/api/auth/login", json={"password": DEFAULT_ADMIN_PASSWORD})
        assert login_resp.status_code == 200
        token = login_resp.json()["token"]
        yield client, token
    gateway_service.reset_runtime_state()


def _auth_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ======================== 1. 统一多协议大模型网关测试 ========================
def test_gateway_models_openai_chat_and_streaming_sse(app_client: Tuple[TestClient, str]) -> None:
    """验证 /v1/models、非流式对话与 stream=true SSE 流式输出及计量日志落盘。"""
    client, admin_token = app_client

    # 无凭证必须被拒绝
    assert client.get("/v1/models").status_code == 401

    # 签发网关密钥并校验数据库不存明文
    issue_resp = client.post(
        "/api/gateway/keys",
        headers=_auth_headers(admin_token),
        json={"name": "研发测试密钥", "scopes": ["chat", "messages", "mcp"], "rate_limit_rpm": 60},
    )
    assert issue_resp.status_code == 201
    issue_data = issue_resp.json()
    raw_api_key = issue_data["api_key"]
    key_id = issue_data["key"]["id"]
    assert raw_api_key.startswith("sk-nexus-")

    with db_session() as conn:
        row = conn.execute("SELECT key_hash, key_prefix FROM gateway_keys WHERE id = ?", (key_id,)).fetchone()
        assert row is not None
        assert row["key_hash"] != raw_api_key
        assert raw_api_key not in row["key_prefix"]

    # 列表查询绝不泄露明文密钥
    list_keys = client.get("/api/gateway/keys", headers=_auth_headers(admin_token)).json()
    assert list_keys["total"] == 1
    assert raw_api_key not in json.dumps(list_keys, ensure_ascii=False)

    # /v1/models 发现列表
    models_resp = client.get("/v1/models", headers={"Authorization": f"Bearer {raw_api_key}"})
    assert models_resp.status_code == 200
    models_json = models_resp.json()
    assert models_json["object"] == "list"
    assert models_json["mode"] == "simulation"
    assert len(models_json["data"]) >= 4

    # 非流式 /v1/chat/completions
    chat_resp = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {raw_api_key}"},
        json={
            "model": "nexus-qwen2.5-14b",
            "messages": [{"role": "user", "content": "请汇报当前算力路由节点"}],
            "stream": False,
        },
    )
    assert chat_resp.status_code == 200
    chat_json = chat_resp.json()
    assert chat_json["object"] == "chat.completion"
    assert chat_json["x_nexus_meta"]["mode"] == "simulation"
    assert "仿真演练" in chat_json["choices"][0]["message"]["content"]
    assert chat_json["usage"]["total_tokens"] > 0

    # 流式 SSE /v1/chat/completions (stream=true)
    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {raw_api_key}"},
        json={
            "model": "nexus-qwen2.5-14b",
            "messages": [{"role": "user", "content": "流式输出冒烟测试"}],
            "stream": True,
        },
    ) as stream_resp:
        assert stream_resp.status_code == 200
        assert "text/event-stream" in stream_resp.headers["content-type"]
        raw_lines = [ln for ln in stream_resp.iter_lines() if ln]

    data_lines = [ln[5:].strip() for ln in raw_lines if ln.startswith("data:")]
    assert data_lines[-1] == "[DONE]"
    chunks = [json.loads(item) for item in data_lines[:-1]]
    assert chunks[0]["object"] == "chat.completion.chunk"
    assert chunks[0]["choices"][0]["delta"].get("role") == "assistant"
    reconstructed = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
    assert "仿真演练" in reconstructed

    # 校验请求计量日志已真实落盘
    overview = client.get("/api/gateway/config", headers=_auth_headers(admin_token)).json()
    assert len(overview["recent_requests"]) >= 2


def test_gateway_anthropic_messages_and_streaming(app_client: Tuple[TestClient, str]) -> None:
    """验证 Anthropic /v1/messages 协议（x-api-key 鉴权、非流式与 SSE 流式）。"""
    client, admin_token = app_client
    key_resp = client.post(
        "/api/gateway/keys",
        headers=_auth_headers(admin_token),
        json={"name": "Anthropic 测试密钥", "scopes": ["messages"], "rate_limit_rpm": 30},
    )
    api_key = key_resp.json()["api_key"]

    # 缺少 chat 作用域调 /v1/models 应返回 403
    denied = client.get("/v1/models", headers={"x-api-key": api_key})
    assert denied.status_code == 403

    # 非流式 /v1/messages
    resp = client.post(
        "/v1/messages",
        headers={"x-api-key": api_key},
        json={
            "model": "nexus-qwen2.5-14b",
            "system": "你是严谨的运维助手",
            "messages": [{"role": "user", "content": "检查显存状态"}],
            "max_tokens": 256,
            "stream": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "message"
    assert body["role"] == "assistant"
    assert body["content"][0]["type"] == "text"
    assert body["usage"]["input_tokens"] > 0

    # 流式 /v1/messages
    with client.stream(
        "POST",
        "/v1/messages",
        headers={"x-api-key": api_key},
        json={
            "model": "nexus-qwen2.5-14b",
            "messages": [{"role": "user", "content": "测试流式消息"}],
            "stream": True,
        },
    ) as stream_resp:
        assert stream_resp.status_code == 200
        text = "".join(stream_resp.iter_text())
    assert "event: message_start" in text
    assert "event: content_block_delta" in text
    assert "event: message_stop" in text


def test_gateway_five_routing_strategies_and_circuit_breaker(app_client: Tuple[TestClient, str]) -> None:
    """验证全部 5 种路由策略切换、故障熔断器自动切节点重试及密钥限速吊销。"""
    client, admin_token = app_client
    headers = _auth_headers(admin_token)

    def _ask_node(strategy: str) -> str:
        put_r = client.put(
            "/api/gateway/config",
            headers=headers,
            json={"routing_strategy": strategy, "circuit_breaker_threshold": 2, "max_retries": 2},
        )
        assert put_r.status_code == 200
        chat_r = client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "nexus-qwen2.5-14b", "messages": [{"role": "user", "content": strategy}]},
        )
        assert chat_r.status_code == 200
        return chat_r.json()["x_nexus_meta"]["node_id"]

    # 1. lowest_cost：应优先命中零算力费用的自有机房 4090（cu_per_hour=0.0）
    assert _ask_node("lowest_cost") == "node-demo-ssh-4090"

    # 2. highest_balance：应命中余额最高账号（acc-demo-1, 320.5 CU -> node-demo-a100）
    assert _ask_node("highest_balance") == "node-demo-a100"

    # 3. failover：应命中 running 且显存最大的主节点（node-demo-a100, 40GB）
    assert _ask_node("failover") == "node-demo-a100"

    # 4. lowest_latency：SSH 节点基线延迟最低，应命中 node-demo-ssh-4090
    gateway_service.reset_runtime_state()
    assert _ask_node("lowest_latency") == "node-demo-ssh-4090"

    # 5. round_robin：连续 3 次请求应轮流命中 3 个不同节点
    gateway_service.reset_runtime_state()
    rr_hits = [_ask_node("round_robin") for _ in range(3)]
    assert len(set(rr_hits)) == 3

    # 熔断器与自动切节点重试测试：给主节点 node-demo-a100 注入仿真故障
    gateway_service.reset_runtime_state()
    client.put(
        "/api/gateway/config",
        headers=headers,
        json={"routing_strategy": "failover", "circuit_breaker_threshold": 2, "max_retries": 2},
    )
    gateway_service.set_simulated_node_failure("node-demo-a100", True)

    r1 = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "nexus-qwen2.5-14b", "messages": [{"role": "user", "content": "故障切换第一次"}]},
    )
    assert r1.status_code == 200
    assert r1.json()["x_nexus_meta"]["node_id"] != "node-demo-a100"
    assert r1.json()["x_nexus_meta"]["retries"] >= 1

    r2 = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "nexus-qwen2.5-14b", "messages": [{"role": "user", "content": "故障切换第二次触发熔断"}]},
    )
    assert r2.status_code == 200
    assert gateway_service.is_circuit_open("node-demo-a100") is True

    # 熔断开启后第三次请求直接跳过故障主节点（retries == 0）
    r3 = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "nexus-qwen2.5-14b", "messages": [{"role": "user", "content": "熔断期间直接走健康备节点"}]},
    )
    assert r3.status_code == 200
    assert r3.json()["x_nexus_meta"]["retries"] == 0
    assert r3.json()["x_nexus_meta"]["node_id"] != "node-demo-a100"

    # 复位熔断器后主节点恢复服务
    reset_resp = client.post("/api/gateway/circuit-breakers/reset", headers=headers)
    assert reset_resp.status_code == 200
    assert gateway_service.is_circuit_open("node-demo-a100") is False

    # 密钥限速与吊销测试
    lim_key = client.post(
        "/api/gateway/keys",
        headers=headers,
        json={"name": "低频限速测试钥匙", "scopes": ["chat"], "rate_limit_rpm": 2},
    ).json()
    raw_k = lim_key["api_key"]
    kid = lim_key["key"]["id"]
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {raw_k}"}).status_code == 200
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {raw_k}"}).status_code == 200
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {raw_k}"}).status_code == 429

    # 停用后 401
    patch_r = client.patch(f"/api/gateway/keys/{kid}", headers=headers, json={"enabled": False})
    assert patch_r.status_code == 200
    assert patch_r.json()["enabled"] is False
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {raw_k}"}).status_code == 401

    # 吊销删除后 401
    del_r = client.delete(f"/api/gateway/keys/{kid}", headers=headers)
    assert del_r.status_code == 200
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {raw_k}"}).status_code == 401


# ======================== 2. 原生模型上下文协议（MCP）测试 ========================
def test_mcp_jsonrpc_protocol_and_all_eight_tools(app_client: Tuple[TestClient, str]) -> None:
    """验证 Streamable HTTP JSON-RPC 2.0 全部核心方法及内置 8 个工具实测。"""
    client, admin_token = app_client
    headers = _auth_headers(admin_token)

    # 接入配置片段
    snip = client.get("/api/mcp/snippet", headers=headers)
    assert snip.status_code == 200
    assert snip.json()["tools_count"] == 8
    assert "PLACEHOLDER" in json.dumps(snip.json()["config_json"])

    # initialize
    init_r = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert init_r.status_code == 200
    assert init_r.json()["result"]["serverInfo"]["name"] == "colab-nexus"

    # notifications/initialized（无 id 通知返回 202）
    notif_r = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif_r.status_code == 202

    # ping
    ping_r = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_r.status_code == 200
    assert ping_r.json()["result"]["status"] == "pong"

    # tools/list：必须具备全部 8 个约定工具
    list_r = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert list_r.status_code == 200
    tool_names = {t["name"] for t in list_r.json()["result"]["tools"]}
    expected_tools = {
        "pool_overview",
        "list_nodes",
        "claim_or_race_gpu",
        "release_node",
        "exec_code",
        "list_remote_files",
        "list_recipes",
        "deploy_recipe",
    }
    assert expected_tools.issubset(tool_names)

    def _call_tool(name: str, args: Dict | None = None) -> Dict:
        resp = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": f"call-{name}",
                "method": "tools/call",
                "params": {"name": name, "arguments": args or {}},
            },
        )
        assert resp.status_code == 200
        return resp.json()["result"]

    # 工具 1 & 2：pool_overview / list_nodes
    ov = _call_tool("pool_overview")
    assert ov["isError"] is False
    assert ov["structuredContent"]["accounts"]["total_cu_balance"] > 0

    ln = _call_tool("list_nodes", {"status": "running"})
    assert ln["isError"] is False
    assert ln["structuredContent"]["total"] >= 1

    def _get_acc1() -> Dict:
        accs = client.get("/api/accounts", headers=headers).json()["items"]
        return next(a for a in accs if a["id"] == "acc-demo-1")

    before_acc1 = _get_acc1()

    # 工具 3：claim_or_race_gpu（要求 80GB 显存，池中无现成 80GB，应触发仿真抢占新卡并加锁，同时重算燃烧率）
    claimed = _call_tool(
        "claim_or_race_gpu",
        {"min_vram_gb": 80, "gpu_priority": ["A100/H100-80GB"], "holder": "mcp-agent"},
    )
    assert claimed["isError"] is False
    new_node_id = claimed["structuredContent"]["node_id"]
    assert claimed["structuredContent"]["vram_total_gb"] >= 80.0

    # 新抢占的 80GB 卡挂在主力号下，燃烧率应立即重算上涨（11.77 + 19.60 = 31.37）
    after_claim_acc1 = _get_acc1()
    assert after_claim_acc1["burn_rate_per_hour"] > before_acc1["burn_rate_per_hour"]
    assert after_claim_acc1["burn_rate_per_hour"] == pytest.approx(31.37, abs=0.05)

    # 工具 5 & 6：exec_code / list_remote_files（含路径穿越拦截）
    ex = _call_tool("exec_code", {"node_id": new_node_id, "language": "python", "code": "print(6 * 7)"})
    assert ex["isError"] is False
    assert "42" in ex["structuredContent"]["stdout"]

    lf = _call_tool("list_remote_files", {"node_id": new_node_id, "path": ""})
    assert lf["isError"] is False
    assert any(item["name"] == "README.md" for item in lf["structuredContent"]["items"])

    bad_lf = _call_tool("list_remote_files", {"node_id": new_node_id, "path": "../../etc"})
    assert bad_lf["isError"] is True
    assert "穿越" in bad_lf["structuredContent"]["detail"]

    # 工具 7 & 8：list_recipes / deploy_recipe
    lr = _call_tool("list_recipes")
    assert lr["isError"] is False
    assert lr["structuredContent"]["total"] >= 5

    dep = _call_tool("deploy_recipe", {"recipe_id": "recipe-llm-gateway", "node_id": new_node_id})
    assert dep["isError"] is False
    assert dep["structuredContent"]["status"] == "running"

    # 工具 4：release_node（mcp-agent 自身持有锁免 force 释放，并真实冲销 90 天 FIFO 批次与重算燃烧率）
    rel = _call_tool("release_node", {"node_id": new_node_id, "reason": "单测释放自有锁"})
    assert rel["isError"] is False
    assert rel["structuredContent"]["billing_verified_stopped"] is True
    assert rel["structuredContent"]["verification_checks"] == 2
    settled_1 = rel["structuredContent"]["settled_cu"]
    assert settled_1 > 0

    after_rel1_acc1 = _get_acc1()
    assert after_rel1_acc1["cu_balance"] < before_acc1["cu_balance"]
    assert after_rel1_acc1["cu_balance"] == pytest.approx(round(before_acc1["cu_balance"] - settled_1, 2), abs=0.01)
    assert after_rel1_acc1["burn_rate_per_hour"] == pytest.approx(11.77, abs=0.05)

    # 第三方锁（gateway-pool）不带 force 必须拒绝（409），带 force=True 后释放并彻底清零该账号燃烧率且扣减不回滚
    blocked_rel = _call_tool("release_node", {"node_id": "node-demo-a100", "force": False})
    assert blocked_rel["isError"] is True
    assert blocked_rel["structuredContent"]["status_code"] == 409

    rel_a100 = _call_tool("release_node", {"node_id": "node-demo-a100", "force": True, "reason": "回归验证扣费与燃烧率"})
    assert rel_a100["isError"] is False
    settled_2 = rel_a100["structuredContent"]["settled_cu"]
    assert settled_2 > 0

    after_rel2_acc1 = _get_acc1()
    assert after_rel2_acc1["cu_balance"] < after_rel1_acc1["cu_balance"]
    assert after_rel2_acc1["cu_balance"] == pytest.approx(
        round(before_acc1["cu_balance"] - settled_1 - settled_2, 2), abs=0.01
    )
    assert after_rel2_acc1["burn_rate_per_hour"] == 0.0

    # 未知方法与未知工具错误码
    bad_method = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 9, "method": "no/such"})
    assert bad_method.json()["error"]["code"] == -32601
    bad_tool = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "unknown_tool"}},
    )
    assert bad_tool.json()["error"]["code"] == -32602


# ======================== 3. 远程节点工作台与路径穿越防护测试 ========================
def test_workbench_exec_files_path_traversal_terminal_and_ssh(app_client: Tuple[TestClient, str]) -> None:
    """验证代码执行、远程文件全量操作、路径穿越硬拦截、WebSocket 终端与 SSH 配置导出。"""
    client, admin_token = app_client
    headers = _auth_headers(admin_token)
    node_id = "node-demo-a100"

    # Python 沙箱执行（含虚拟 torch 显卡遥测）
    py_resp = client.post(
        f"/api/workbench/{node_id}/exec",
        headers=headers,
        json={"language": "python", "code": "import torch\nprint(torch.cuda.get_device_name(0))\nprint(10+20)"},
    )
    assert py_resp.status_code == 200
    assert py_resp.json()["exit_code"] == 0
    assert "A100-40GB" in py_resp.json()["stdout"]
    assert "30" in py_resp.json()["stdout"]

    # 沙箱应禁止危险宿主机模块导入
    block_resp = client.post(
        f"/api/workbench/{node_id}/exec",
        headers=headers,
        json={"language": "python", "code": "import subprocess\nprint('should not run')"},
    )
    assert block_resp.status_code == 200
    assert block_resp.json()["exit_code"] == 1
    assert "禁止导入" in block_resp.json()["stderr"]

    # Bash 运维指令回显与历史记录查询
    sh_resp = client.post(
        f"/api/workbench/{node_id}/exec",
        headers=headers,
        json={"language": "bash", "code": "nvidia-smi\npwd"},
    )
    assert sh_resp.status_code == 200
    assert "NVIDIA-SMI" in sh_resp.json()["stdout"]
    assert "/workspace" in sh_resp.json()["stdout"]

    hist = client.get(f"/api/workbench/{node_id}/exec/history", headers=headers).json()
    assert hist["total"] >= 3

    # 远程文件 CRUD：列目录 -> 新建目录 -> 编辑写入 -> 读取 -> 下载 -> 上传 -> 删除
    ls_root = client.get(f"/api/workbench/{node_id}/files", headers=headers)
    assert ls_root.status_code == 200
    assert any(it["name"] == "README.md" for it in ls_root.json()["items"])

    assert client.post(f"/api/workbench/{node_id}/files/mkdir", headers=headers, json={"path": "scripts"}).status_code == 200
    put_f = client.put(
        f"/api/workbench/{node_id}/files/content",
        headers=headers,
        json={"path": "scripts/hello.py", "content": "print('星穹算力台')\n"},
    )
    assert put_f.status_code == 200

    read_f = client.get(
        f"/api/workbench/{node_id}/files/content",
        headers=headers,
        params={"path": "scripts/hello.py"},
    )
    assert read_f.status_code == 200
    assert "星穹算力台" in read_f.json()["content"]

    dl_f = client.get(
        f"/api/workbench/{node_id}/files/content",
        headers=headers,
        params={"path": "scripts/hello.py", "download": "true"},
    )
    assert dl_f.status_code == 200
    assert "attachment;" in dl_f.headers["content-disposition"]

    up_f = client.post(
        f"/api/workbench/{node_id}/files/upload",
        headers=headers,
        data={"dir_path": "scripts"},
        files={"file": ("notes.txt", "测试上传内容".encode("utf-8"), "text/plain")},
    )
    assert up_f.status_code == 200
    assert up_f.json()["path"] == "scripts/notes.txt"

    del_f = client.delete(
        f"/api/workbench/{node_id}/files",
        headers=headers,
        params={"path": "scripts/notes.txt"},
    )
    assert del_f.status_code == 200

    # 路径穿越专项攻击向量：全部必须返回 400 或 403
    traversal_vectors = [
        "../secret.txt",
        "scripts/../../outside.txt",
        "..%2f..%2fetc%2fpasswd",
        "/etc/passwd",
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "safe\x00.txt",
    ]
    for bad_path in traversal_vectors:
        r_list = client.get(f"/api/workbench/{node_id}/files", headers=headers, params={"path": bad_path})
        assert r_list.status_code in (400, 403), f"列目录未拦截非法路径：{bad_path}"
        r_put = client.put(
            f"/api/workbench/{node_id}/files/content",
            headers=headers,
            json={"path": bad_path, "content": "pwn"},
        )
        assert r_put.status_code in (400, 403), f"写文件未拦截非法路径：{bad_path}"
        r_del = client.delete(f"/api/workbench/{node_id}/files", headers=headers, params={"path": bad_path})
        assert r_del.status_code in (400, 403), f"删文件未拦截非法路径：{bad_path}"

    # 上传恶意文件名也必须拦截
    bad_up = client.post(
        f"/api/workbench/{node_id}/files/upload",
        headers=headers,
        files={"file": ("../escape.sh", b"echo bad", "text/plain")},
    )
    assert bad_up.status_code in (400, 403)

    # WebSocket 交互终端：无令牌拒绝 + 有效令牌收发与断连清理
    with pytest.raises(Exception):
        with client.websocket_connect(f"/api/workbench/{node_id}/terminal?token=invalid-token") as ws:
            ws.receive_text()

    with client.websocket_connect(f"/api/workbench/{node_id}/terminal?token={admin_token}") as ws:
        welcome = ws.receive_text()
        assert "欢迎连接星穹算力台远程终端" in welcome
        ws.send_text("nvidia-smi")
        smi_out = ws.receive_text()
        assert "NVIDIA-SMI" in smi_out
        ws.send_text(json.dumps({"type": "input", "data": "pwd"}))
        pwd_out = ws.receive_text()
        assert "/workspace" in pwd_out
        ws.send_text("clear")
        clr_out = ws.receive_text()
        assert "\x1b[2J\x1b[H" in clr_out
        ws.send_text("exit")
        bye_out = ws.receive_text()
        assert "安全关闭" in bye_out
    assert len(workbench_service.ACTIVE_TERMINAL_SESSIONS) == 0

    # SSH 配置一键导出
    ssh_resp = client.get(f"/api/workbench/node-demo-ssh-4090/ssh-config", headers=headers)
    assert ssh_resp.status_code == 200
    ssh_json = ssh_resp.json()
    assert "Host " in ssh_json["ssh_config"]
    assert "198.51.100.42" in ssh_json["ssh_config"]
    assert "DEMO-SSH-KEY" not in ssh_json["ssh_config"]


# ======================== 4. 配方广场、显存防爆矩阵与试验场测试 ========================
def test_recipes_vram_matrix_import_deploy_and_playground(app_client: Tuple[TestClient, str]) -> None:
    """验证五档显卡显存防爆矩阵、工作流 JSON 导入、显存/磁盘硬拦截及试验场归档。"""
    client, admin_token = app_client
    headers = _auth_headers(admin_token)

    # 预置 5 类配方齐全
    recipes_resp = client.get("/api/recipes", headers=headers)
    assert recipes_resp.status_code == 200
    assert recipes_resp.json()["total"] >= 5

    # 五档显卡显存矩阵：32B bf16 模型在 T4/L4/A100-40GB 必须 blocked，在 80GB/96GB 应安全
    matrix_resp = client.post(
        "/api/recipes/vram-matrix",
        headers=headers,
        json={
            "model_params_b": 32.0,
            "quantization": "bf16",
            "context_length": 4096,
            "batch_size": 1,
            "extra_overhead_gb": 2.0,
            "estimated_disk_gb": 70.0,
        },
    )
    assert matrix_resp.status_code == 200
    mdata = matrix_resp.json()
    tier_map = {t["gpu_type"]: t for t in mdata["tiers"]}
    assert set(tier_map.keys()) == {"T4", "L4", "A100-40GB", "A100/H100-80GB", "G4-Blackwell-96GB"}
    assert tier_map["T4"]["status"] == "blocked"
    assert tier_map["L4"]["status"] == "blocked"
    assert tier_map["A100-40GB"]["status"] == "blocked"
    assert tier_map["A100/H100-80GB"]["status"] in {"safe", "tight"}
    assert mdata["recommended_gpu"] == "A100/H100-80GB"

    # 磁盘超 195GB 必须全部五档 blocked
    disk_overflow = client.post(
        "/api/recipes/vram-matrix",
        headers=headers,
        json={"model_params_b": 7.0, "quantization": "int4", "estimated_disk_gb": 210.0},
    ).json()
    assert disk_overflow["disk_exceeded"] is True
    assert all(t["status"] == "blocked" for t in disk_overflow["tiers"])
    assert disk_overflow["recommended_gpu"] is None

    # 导入自定义节点式绘图工作流 JSON 并校验参数自动抽取
    custom_workflow = {
        "3": {
            "class_type": "KSampler",
            "inputs": {"seed": 123456, "steps": 24, "cfg": 7.0, "model": ["4", 0]},
        },
        "6": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": "霓虹星空下的算力机房"},
        },
    }
    imp = client.post(
        "/api/recipes/import",
        headers=headers,
        json={
            "name": "自定义节点式高清出图流",
            "category": "image",
            "description": "测试粘贴导入并提取参数",
            "estimated_vram_gb": 28.0,
            "estimated_disk_gb": 42.0,
            "workflow_json": custom_workflow,
        },
    )
    assert imp.status_code == 201
    imported_recipe = imp.json()
    extracted_keys = {p["key"] for p in imported_recipe["extracted_params"]}
    assert {"3.seed", "3.steps", "3.cfg", "6.text"}.issubset(extracted_keys)

    # 显存防爆硬拦截：将 28GB 配方部署到 24GB 的 L4 节点应报 400 并给出安全备选显卡
    blocked_dep = client.post(
        "/api/recipes/deploy",
        headers=headers,
        json={"recipe_id": imported_recipe["id"], "node_id": "node-demo-l4"},
    )
    assert blocked_dep.status_code == 400
    assert "显存防爆硬拦截" in blocked_dep.json()["detail"]
    assert "A100-40GB" in blocked_dep.json()["detail"]

    # 部署到 40GB 的 A100 节点应成功
    ok_dep = client.post(
        "/api/recipes/deploy",
        headers=headers,
        json={"recipe_id": imported_recipe["id"], "node_id": "node-demo-a100", "params": {"3.steps": 16}},
    )
    assert ok_dep.status_code == 201
    assert ok_dep.json()["status"] == "running"
    assert ok_dep.json()["params"]["3.steps"] == 16

    # 磁盘超 195GB 配方在部署时也必须硬拦截
    huge_disk_recipe = client.post(
        "/api/recipes/import",
        headers=headers,
        json={
            "name": "超大权重测试配方",
            "category": "llm",
            "estimated_vram_gb": 12.0,
            "estimated_disk_gb": 220.0,
            "workflow_json": {"model": "demo-huge"},
        },
    ).json()
    disk_dep = client.post(
        "/api/recipes/deploy",
        headers=headers,
        json={"recipe_id": huge_disk_recipe["id"], "node_id": "node-demo-a100"},
    )
    assert disk_dep.status_code == 400
    assert "磁盘防爆硬拦截" in disk_dep.json()["detail"]

    # 试验场对话 + 生图任务提交与历史归档查询
    pg_chat = client.post(
        "/api/playground/chat",
        headers=headers,
        json={
            "model": "nexus-qwen2.5-14b",
            "messages": [{"role": "user", "content": "试验场快速测试"}],
            "node_id": "node-demo-a100",
        },
    )
    assert pg_chat.status_code == 200
    assert pg_chat.json()["node_id"] == "node-demo-a100"

    pg_img = client.post(
        "/api/playground/tasks",
        headers=headers,
        json={
            "task_type": "image",
            "model": "flux-schnell-fp8",
            "prompt": "赛博朋克蓝鲸算力中心",
            "params": {"resolution": "1024x1024", "steps": 8},
        },
    )
    assert pg_img.status_code == 201
    assert pg_img.json()["artifact_meta"]["preview_data_uri"].startswith("data:image/svg+xml;base64,")

    pg_list = client.get("/api/playground/tasks", headers=headers).json()
    assert pg_list["total"] >= 2


# ======================== 5. 系统设置、审计日志、告警钩子与脱敏备份测试 ========================
def test_system_settings_webhooks_audit_and_redacted_backup(app_client: Tuple[TestClient, str]) -> None:
    """验证模式切换、加密通知钩子与本地验签、审计分页以及脱敏配置导入导出。"""
    client, admin_token = app_client
    headers = _auth_headers(admin_token)

    demo_secret = "DEMO-WEBHOOK-SECRET-9999-TEST-ONLY"
    demo_proxy = "http://demo-acc:DEMO-PROXY-SECRET-8888@proxy.example.invalid:7890"

    # 更新系统设置（含代理、隐私打码与多渠道通知钩子）
    put_sys = client.put(
        "/api/system/settings",
        headers=headers,
        json={
            "mode": "simulation",
            "privacy_mask_default": True,
            "site_title": "星穹算力台·测试版",
            "default_proxy": demo_proxy,
            "webhooks": [
                {
                    "id": "wh-demo-1",
                    "name": "通用告警通道",
                    "channel": "webhook",
                    "url": "https://hooks.example.invalid/notify",
                    "enabled": True,
                    "events": ["low_balance", "auto_shutdown"],
                    "secret": demo_secret,
                },
                {
                    "id": "wh-demo-tg",
                    "name": "电报群通知",
                    "channel": "telegram",
                    "url": "https://api.telegram.example.invalid/botDEMO/sendMessage",
                    "enabled": True,
                    "events": ["racer_won"],
                },
            ],
        },
    )
    assert put_sys.status_code == 200
    sys_body = put_sys.json()
    assert sys_body["privacy_mask_default"] is True
    assert sys_body["site_title"] == "星穹算力台·测试版"
    # 严禁回传代理密码明文或钩子签名密钥明文
    dumped_sys = json.dumps(sys_body, ensure_ascii=False)
    assert "DEMO-PROXY-SECRET-8888" not in dumped_sys
    assert demo_secret not in dumped_sys
    assert sys_body["webhooks"][0]["has_secret"] is True

    # 一键测试通知钩子（simulation 模式本地 HMAC-SHA256 验签通过）
    for ch in ("webhook", "telegram", "wecom", "dingtalk"):
        wh_test = client.post(
            "/api/system/webhooks/test",
            headers=headers,
            json={
                "webhook_id": "wh-demo-1" if ch == "webhook" else None,
                "channel": ch,
                "url": "https://hooks.example.invalid/channel-test",
                "title": f"{ch} 测试告警",
                "message": "连通性与签名自检",
            },
        )
        assert wh_test.status_code == 200
        assert wh_test.json()["ok"] is True
        assert wh_test.json()["signature_verified"] is True
        assert wh_test.json()["signature_header"].startswith("sha256=")

    # 验证 HMAC 验签函数篡改检测（防止永远返回 True 的假验签）
    sig = webhook_service.compute_hmac_signature(demo_secret, "2026-12-07T00:00:00Z", '{"a":1}')
    assert webhook_service.verify_hmac_signature(demo_secret, "2026-12-07T00:00:00Z", '{"a":1}', sig) is True
    assert webhook_service.verify_hmac_signature(demo_secret, "2026-12-07T00:00:00Z", '{"a":2}', sig) is False

    # 导出脱敏配置快照：严禁包含任何凭据明文、密文或未脱敏邮箱
    exp_resp = client.get("/api/system/backup/export", headers=headers)
    assert exp_resp.status_code == 200
    snapshot = exp_resp.json()
    assert snapshot["redacted"] is True
    snapshot_text = json.dumps(snapshot, ensure_ascii=False)
    for forbidden in (
        demo_secret,
        "DEMO-PROXY-SECRET-8888",
        "DEMO-TOKEN-SIMULATION-ONLY",
        "DEMO-SSH-KEY",
        "demo-proplus@example.invalid",
        "secret_encrypted",
        "credentials_encrypted",
    ):
        assert forbidden not in snapshot_text, f"脱敏备份意外泄露敏感字段：{forbidden}"

    # 非法备份导入必须拒绝
    bad_imp = client.post(
        "/api/system/backup/import",
        headers=headers,
        json={"redacted": False, "settings": {"mode": "simulation"}},
    )
    assert bad_imp.status_code == 400

    bad_strategy = client.post(
        "/api/system/backup/import",
        headers=headers,
        json={"redacted": True, "gateway_config": {"routing_strategy": "invalid_strategy"}},
    )
    assert bad_strategy.status_code == 400

    # 修改设置后再导入先前快照，验证能真实恢复
    snapshot["settings"]["site_title"] = "已恢复的星穹站点"
    snapshot["gateway_config"]["routing_strategy"] = "lowest_cost"
    imp_ok = client.post("/api/system/backup/import", headers=headers, json=snapshot)
    assert imp_ok.status_code == 200
    assert "settings" in imp_ok.json()["restored_sections"]
    assert "gateway_config" in imp_ok.json()["restored_sections"]

    after_sys = client.get("/api/system/settings", headers=headers).json()
    assert after_sys["site_title"] == "已恢复的星穹站点"
    after_gw = client.get("/api/gateway/config", headers=headers).json()
    assert after_gw["config"]["routing_strategy"] == "lowest_cost"

    # 审计日志分页与动作筛选
    audit_resp = client.get(
        "/api/audit/logs",
        headers=headers,
        params={"action": "system.", "limit": 10, "offset": 0},
    )
    assert audit_resp.status_code == 200
    assert audit_resp.json()["total"] >= 3
    assert all("system." in item["action"] for item in audit_resp.json()["items"])
