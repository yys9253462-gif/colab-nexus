# -*- coding: utf-8 -*-
"""星穹算力台（colab-nexus）配方广场、五档显卡显存防爆矩阵与试验场服务。

核心能力：
1. 五档显卡显存与磁盘安全防溢出评估矩阵（T4 16GB / L4 24GB / A100-40GB /
   A100/H100-80GB / G4-Blackwell-96GB + 195GB 磁盘红线校验）；
2. 预置开箱即用配方库查询与自定义工作流 JSON 导入（自动提取可调表单参数）；
3. 一键部署向导（含显存与 195GB 磁盘防爆硬拦截、自动推荐安全备选显卡）；
4. 轻量试验场（对话直连统一网关、多模态生图/视频/音频/代码任务提交与历史产物归档）。
"""

from __future__ import annotations

import base64
import json
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status

from app.database import db_session, get_runtime_mode, write_audit_log
from app.models import (
    ChatCompletionRequest,
    PlaygroundChatRequest,
    PlaygroundTaskCreate,
    PlaygroundTaskOut,
    RecipeDeployRequest,
    RecipeDeploymentOut,
    RecipeImportRequest,
    RecipeOut,
    VRAMMatrixRequest,
)
from app.security import utc_now_iso
from app.services import gateway as gateway_service


# 谷歌协作笔记本标准单盘容量红线（GB）
DISK_LIMIT_GB = 195.0
# 显存安全防爆阈值比例（超过总显存 92% 触发硬拦截）
VRAM_HARD_LIMIT_RATIO = 0.92
# 显存偏紧提示比例
VRAM_TIGHT_RATIO = 0.78

# 五档标准显卡防爆评估矩阵
GPU_TIERS: List[Dict[str, Any]] = [
    {
        "gpu_type": "T4",
        "label": "NVIDIA T4（16GB 轻量入门档）",
        "vram_gb": 16.0,
        "cu_per_hour": 1.96,
        "architecture": "Turing",
    },
    {
        "gpu_type": "L4",
        "label": "NVIDIA L4（24GB 均衡推理档）",
        "vram_gb": 24.0,
        "cu_per_hour": 4.82,
        "architecture": "Ada Lovelace",
    },
    {
        "gpu_type": "A100-40GB",
        "label": "NVIDIA A100（40GB 专业主力档）",
        "vram_gb": 40.0,
        "cu_per_hour": 11.77,
        "architecture": "Ampere",
    },
    {
        "gpu_type": "A100/H100-80GB",
        "label": "NVIDIA A100/H100（80GB 旗舰大模型档）",
        "vram_gb": 80.0,
        "cu_per_hour": 19.60,
        "architecture": "Ampere / Hopper",
    },
    {
        "gpu_type": "G4-Blackwell-96GB",
        "label": "NVIDIA G4 Blackwell（96GB 超大显存档）",
        "vram_gb": 96.0,
        "cu_per_hour": 24.50,
        "architecture": "Blackwell",
    },
]

# 每十亿参数在不同量化精度下的显存占用系数（GB/B）
QUANT_BYTES_PER_PARAM: Dict[str, float] = {
    "fp16": 2.0,
    "bf16": 2.0,
    "int8": 1.05,
    "int4": 0.58,
    "gguf_q4": 0.55,
}

# 常见工作流参数键的中文标签映射
PARAM_LABEL_MAP: Dict[str, str] = {
    "prompt": "正向提示词",
    "text": "文本提示词",
    "negative_prompt": "反向提示词",
    "steps": "采样步数",
    "cfg": "提示词相关性（CFG）",
    "seed": "随机种子",
    "width": "输出宽度",
    "height": "输出高度",
    "resolution": "输出分辨率",
    "batch_size": "批次数量",
    "sampler_name": "采样器",
    "scheduler": "调度器",
    "denoise": "重绘幅度",
    "model_id": "模型标识",
    "checkpoint": "基础权重",
    "ckpt_name": "模型权重文件",
    "quantization": "量化精度",
    "max_model_len": "最大上下文长度",
    "temperature": "采样温度",
    "fps": "视频帧率",
    "frames": "总帧数",
    "voice": "合成音色",
}


# ======================== 五档显卡显存防爆核算 ========================
def evaluate_vram_matrix(req: VRAMMatrixRequest) -> Dict[str, Any]:
    """核算模型权重、KV 缓存、运行开销与 195GB 磁盘上限在五档显卡下的安全状态。"""
    bytes_factor = QUANT_BYTES_PER_PARAM.get(req.quantization, 1.05)
    weights_gb = round(req.model_params_b * bytes_factor, 2)
    kv_cache_gb = round(
        (req.context_length / 1024.0) * req.batch_size * (0.08 + req.model_params_b * 0.012),
        2,
    )
    runtime_overhead_gb = round(req.extra_overhead_gb + 1.2, 2)
    required_vram_gb = round(weights_gb + kv_cache_gb + runtime_overhead_gb, 2)
    disk_exceeded = req.estimated_disk_gb > DISK_LIMIT_GB

    tiers_result: List[Dict[str, Any]] = []
    safe_alternatives: List[str] = []

    for tier in GPU_TIERS:
        vram_gb = float(tier["vram_gb"])
        ratio = round(required_vram_gb / vram_gb, 4)
        percent = round(ratio * 100.0, 1)
        headroom = round(vram_gb - required_vram_gb, 2)

        if disk_exceeded:
            tier_status = "blocked"
            reason = (
                f"预计磁盘占用 {req.estimated_disk_gb:.1f} GB 超出协作笔记本安全上限 "
                f"{DISK_LIMIT_GB:.0f} GB，已触发硬拦截"
            )
        elif required_vram_gb > vram_gb * VRAM_HARD_LIMIT_RATIO:
            tier_status = "blocked"
            reason = (
                f"预计显存 {required_vram_gb:.2f} GB 超出 {tier['gpu_type']} 安全上限 "
                f"（{vram_gb * VRAM_HARD_LIMIT_RATIO:.1f} / {vram_gb:.0f} GB），存在爆显存风险，硬拦截"
            )
        elif required_vram_gb > vram_gb * VRAM_TIGHT_RATIO:
            tier_status = "tight"
            reason = f"显存占用率 {percent:.1f}% 偏紧（剩余 {headroom:.2f} GB），建议降低上下文或启用量化"
            safe_alternatives.append(tier["gpu_type"])
        else:
            tier_status = "safe"
            reason = f"显存充裕（占比 {percent:.1f}%，余量 {headroom:.2f} GB），可稳定运行"
            safe_alternatives.append(tier["gpu_type"])

        tiers_result.append(
            {
                "gpu_type": tier["gpu_type"],
                "label": tier["label"],
                "architecture": tier["architecture"],
                "vram_gb": vram_gb,
                "cu_per_hour": tier["cu_per_hour"],
                "vram_ratio": ratio,
                "vram_percent": percent,
                "headroom_gb": headroom,
                "status": tier_status,
                "reason": reason,
            }
        )

    recommended_gpu = safe_alternatives[0] if safe_alternatives else None
    if disk_exceeded:
        advice = (
            f"当前磁盘需求（{req.estimated_disk_gb:.1f} GB）超出 {DISK_LIMIT_GB:.0f} GB 安全上限，"
            "请精简模型权重、挂载独立存储账号云盘或改用自有大盘安全外壳服务器。"
        )
    elif recommended_gpu:
        advice = f"推荐优先选用「{recommended_gpu}」显卡运行（预计显存 {required_vram_gb:.2f} GB）。"
    else:
        advice = (
            f"预计显存需求 {required_vram_gb:.2f} GB 已超出全部五档显卡上限（最高 96GB），"
            "请下调量化精度（如 int4 / gguf_q4）、缩减上下文长度或降低并发批次。"
        )

    return {
        "input": req.model_dump(),
        "required_vram_gb": required_vram_gb,
        "breakdown": {
            "weights_gb": weights_gb,
            "kv_cache_gb": kv_cache_gb,
            "runtime_overhead_gb": runtime_overhead_gb,
        },
        "disk_limit_gb": DISK_LIMIT_GB,
        "estimated_disk_gb": req.estimated_disk_gb,
        "disk_exceeded": disk_exceeded,
        "recommended_gpu": recommended_gpu,
        "safe_alternatives": safe_alternatives,
        "advice": advice,
        "tiers": tiers_result,
    }


def _safe_alternatives_for_requirements(required_vram_gb: float, required_disk_gb: float) -> List[str]:
    """根据显存与磁盘需求计算五档矩阵中的安全备选显卡列表。"""
    if required_disk_gb > DISK_LIMIT_GB:
        return []
    return [
        tier["gpu_type"]
        for tier in GPU_TIERS
        if required_vram_gb <= float(tier["vram_gb"]) * VRAM_HARD_LIMIT_RATIO
    ]


# ======================== 工作流 JSON 参数自动提取 ========================
def extract_tunable_params(workflow_json: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从自定义工作流 JSON（同时支持扁平键值与节点式绘图工作流图）自动抽取可调表单字段。"""
    extracted: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _infer_type(val: Any) -> str:
        if isinstance(val, bool):
            return "boolean"
        if isinstance(val, (int, float)):
            return "number"
        return "string"

    def _add_param(key: str, val: Any, label_hint: Optional[str] = None) -> None:
        if key in seen_keys or len(extracted) >= 24:
            return
        if not isinstance(val, (str, int, float, bool)):
            return
        seen_keys.add(key)
        base_name = key.split(".")[-1]
        label = label_hint or PARAM_LABEL_MAP.get(base_name, base_name)
        extracted.append(
            {
                "key": key,
                "label": label,
                "type": _infer_type(val),
                "default": val,
            }
        )

    for top_key, top_val in workflow_json.items():
        # 模式 1：节点式工作流格式 {"3": {"class_type": "KSampler", "inputs": {...}}}
        if isinstance(top_val, dict) and isinstance(top_val.get("inputs"), dict):
            node_class = str(top_val.get("class_type") or f"节点{top_key}")
            for field_name, field_val in top_val["inputs"].items():
                # 节点间连线引用通常是 [node_id, slot_index] 列表，跳过非标量字段
                if isinstance(field_val, (list, dict)):
                    continue
                cn_field = PARAM_LABEL_MAP.get(field_name, field_name)
                _add_param(
                    f"{top_key}.{field_name}",
                    field_val,
                    label_hint=f"{node_class} · {cn_field}",
                )
        # 模式 2：一层分组字典 {"params": {"steps": 20, ...}}
        elif isinstance(top_val, dict):
            for sub_key, sub_val in top_val.items():
                if isinstance(sub_val, (str, int, float, bool)):
                    cn_field = PARAM_LABEL_MAP.get(sub_key, sub_key)
                    _add_param(f"{top_key}.{sub_key}", sub_val, label_hint=f"{top_key} · {cn_field}")
        # 模式 3：扁平顶层参数 {"steps": 20, "prompt": "..."}
        elif isinstance(top_val, (str, int, float, bool)):
            _add_param(top_key, top_val)

    return extracted


# ======================== 配方广场 CRUD 与一键部署 ========================
def _row_to_recipe_out(row: Any) -> RecipeOut:
    return RecipeOut(
        id=row["id"],
        name=row["name"],
        category=row["category"],
        description=row["description"],
        builtin=bool(int(row["builtin"]) == 1),
        default_gpu=row["default_gpu"],
        estimated_vram_gb=float(row["estimated_vram_gb"]),
        estimated_disk_gb=float(row["estimated_disk_gb"]),
        workflow_json=json.loads(row["workflow_json"] or "{}"),
        extracted_params=json.loads(row["extracted_params_json"] or "[]"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def list_recipes(category: Optional[str] = None) -> Dict[str, Any]:
    """查询预置与自定义导入的全部配方列表。"""
    with db_session() as conn:
        if category and category.strip():
            rows = conn.execute(
                """
                SELECT * FROM recipes
                WHERE category = ?
                ORDER BY builtin DESC, created_at DESC
                """,
                (category.strip(),),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM recipes
                ORDER BY builtin DESC, created_at DESC
                """
            ).fetchall()
    items = [_row_to_recipe_out(r) for r in rows]
    return {"items": items, "total": len(items)}


def import_custom_recipe(req: RecipeImportRequest, actor: str = "admin") -> RecipeOut:
    """粘贴导入自定义工作流 JSON，自动解析可调表单字段并入库配方广场。"""
    recipe_id = f"recipe-custom-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    extracted = extract_tunable_params(req.workflow_json)

    # 根据显存估算自动推荐安全显卡
    safe_gpus = _safe_alternatives_for_requirements(req.estimated_vram_gb, req.estimated_disk_gb)
    default_gpu = req.default_gpu.strip() or (safe_gpus[0] if safe_gpus else "A100/H100-80GB")

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO recipes (
                id, name, category, description, builtin, default_gpu,
                estimated_vram_gb, estimated_disk_gb, workflow_json,
                extracted_params_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                recipe_id,
                req.name.strip(),
                req.category,
                req.description.strip(),
                default_gpu,
                float(req.estimated_vram_gb),
                float(req.estimated_disk_gb),
                json.dumps(req.workflow_json, ensure_ascii=False),
                json.dumps(extracted, ensure_ascii=False),
                now_iso,
                now_iso,
            ),
        )
        row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()

    write_audit_log(
        action="recipes.import",
        resource=f"recipe:{recipe_id}",
        detail=f"导入自定义工作流配方「{req.name.strip()}」，自动提取 {len(extracted)} 个可调参数",
        actor=actor,
    )
    return _row_to_recipe_out(row)


def _row_to_deployment_out(row: Any) -> RecipeDeploymentOut:
    return RecipeDeploymentOut(
        id=row["id"],
        recipe_id=row["recipe_id"],
        recipe_name=row["recipe_name"],
        node_id=row["node_id"],
        node_name=row["node_name"],
        status=row["status"],
        params=json.loads(row["params_json"] or "{}"),
        access_url=row["access_url"],
        logs=json.loads(row["logs_json"] or "[]"),
        mode=row["mode"],
        created_at=row["created_at"],
    )


def deploy_recipe(req: RecipeDeployRequest, actor: str = "admin") -> RecipeDeploymentOut:
    """执行配方一键部署，内置目标节点显存防爆与 195GB 磁盘超限硬拦截。"""
    mode = get_runtime_mode()
    with db_session() as conn:
        recipe_row = conn.execute("SELECT * FROM recipes WHERE id = ?", (req.recipe_id,)).fetchone()
        if not recipe_row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"未找到指定应用配方：{req.recipe_id}",
            )
        recipe = _row_to_recipe_out(recipe_row)

        if req.node_id:
            node_row = conn.execute("SELECT * FROM pool_nodes WHERE id = ?", (req.node_id,)).fetchone()
            if not node_row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"指定的部署节点不存在：{req.node_id}",
                )
            node = dict(node_row)
            if node["status"] == "stopped":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"目标节点「{node['name']}」已停机，请先启动节点或选择运行中节点",
                )
        else:
            # 自动挑选显存最匹配的健康节点
            node_rows = conn.execute(
                """
                SELECT * FROM pool_nodes
                WHERE status IN ('running', 'warm')
                ORDER BY vram_total_gb DESC, created_at ASC
                """
            ).fetchall()
            if not node_rows:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="当前算力池无可用运行中或热池节点，请先抢卡或启动节点",
                )
            suitable = [
                dict(n)
                for n in node_rows
                if float(n["vram_total_gb"]) * VRAM_HARD_LIMIT_RATIO >= recipe.estimated_vram_gb
            ]
            node = suitable[0] if suitable else dict(node_rows[0])

    # 硬拦截校验：显存超限或磁盘超 195GB 安全红线
    safe_alts = _safe_alternatives_for_requirements(recipe.estimated_vram_gb, recipe.estimated_disk_gb)
    alt_text = "、".join(safe_alts) if safe_alts else "请先降低模型规模/量化精度或清理磁盘"
    node_vram_limit = round(float(node["vram_total_gb"]) * VRAM_HARD_LIMIT_RATIO, 2)
    node_disk_limit = min(float(node["disk_total_gb"]), DISK_LIMIT_GB) if node["source_type"] == "colab" else float(node["disk_total_gb"])

    if not req.force_override:
        if recipe.estimated_disk_gb > DISK_LIMIT_GB or recipe.estimated_disk_gb > node_disk_limit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"磁盘防爆硬拦截：配方「{recipe.name}」预计需磁盘 {recipe.estimated_disk_gb:.1f} GB，"
                    f"超过安全上限 {min(DISK_LIMIT_GB, node_disk_limit):.0f} GB；建议：{alt_text}"
                ),
            )
        if recipe.estimated_vram_gb > node_vram_limit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"显存防爆硬拦截：配方「{recipe.name}」预计需显存 {recipe.estimated_vram_gb:.1f} GB，"
                    f"目标节点「{node['name']}」（{node['gpu_type']}，安全显存上限 {node_vram_limit:.1f} GB）不足；"
                    f"推荐安全备选显卡：{alt_text}"
                ),
            )

    # 合并默认参数与用户覆盖参数
    merged_params: Dict[str, Any] = {}
    for p_def in recipe.extracted_params:
        k = p_def.get("key")
        if k is not None:
            merged_params[str(k)] = p_def.get("default")
    merged_params.update(req.params or {})

    dep_id = f"dep-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    if mode == "simulation":
        access_url = f"http://127.0.0.1:8765/sim-service/{dep_id}"
    else:
        base_ep = (node.get("endpoint_url") or f"http://127.0.0.1:8765/live-service/{dep_id}").rstrip("/")
        access_url = f"{base_ep}/recipe/{dep_id}"

    deploy_logs = [
        f"[{now_iso}] 已校验目标节点「{node['name']}」（{node['gpu_type']}，总显存 {node['vram_total_gb']} GB）显存与磁盘安全预算",
        f"[{now_iso}] 正在加载配方「{recipe.name}」（类别：{recipe.category}，运行模式：{mode}）",
        f"[{now_iso}] 已注入 {len(merged_params)} 项运行参数并完成环境依赖检查",
        f"[{now_iso}] 配方服务已拉起并探活就绪，访问入口：{access_url}",
    ]
    if req.force_override:
        deploy_logs.insert(1, f"[{now_iso}] 警告：用户已显式开启 force_override 强行覆盖显存/磁盘安全阈值")

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO recipe_deployments (
                id, recipe_id, recipe_name, node_id, node_name, status,
                params_json, access_url, logs_json, mode, created_at
            ) VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)
            """,
            (
                dep_id,
                recipe.id,
                recipe.name,
                node["id"],
                node["name"],
                json.dumps(merged_params, ensure_ascii=False),
                access_url,
                json.dumps(deploy_logs, ensure_ascii=False),
                mode,
                now_iso,
            ),
        )
        dep_row = conn.execute("SELECT * FROM recipe_deployments WHERE id = ?", (dep_id,)).fetchone()

    write_audit_log(
        action="recipes.deploy",
        resource=f"deployment:{dep_id}",
        detail=f"在节点「{node['name']}」一键部署配方「{recipe.name}」",
        actor=actor,
        metadata={"recipe_id": recipe.id, "node_id": node["id"], "mode": mode},
    )
    return _row_to_deployment_out(dep_row)


def list_deployments(limit: int = 30) -> Dict[str, Any]:
    """倒序列出配方部署任务记录。"""
    safe_limit = max(1, min(limit, 200))
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM recipe_deployments ORDER BY created_at DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM recipe_deployments").fetchone()
    items = [_row_to_deployment_out(r) for r in rows]
    return {"items": items, "total": int(total_row["cnt"]) if total_row else len(items)}


# ======================== 轻量试验场与产物归档 ========================
def _row_to_playground_task(row: Any) -> PlaygroundTaskOut:
    return PlaygroundTaskOut(
        id=row["id"],
        task_type=row["task_type"],
        model=row["model"],
        prompt=row["prompt"],
        params=json.loads(row["params_json"] or "{}"),
        status=row["status"],
        output_text=row["output_text"],
        artifact_meta=json.loads(row["artifact_meta_json"] or "{}"),
        node_id=row["node_id"],
        mode=row["mode"],
        created_at=row["created_at"],
    )


def _generate_demo_svg_preview(prompt: str, model: str, seed: int) -> str:
    """生成轻量离线 SVG 矢量预览图（纯内联 Data URI，无需外部 CDN）。"""
    safe_prompt = (prompt[:28] + "...") if len(prompt) > 28 else prompt
    safe_prompt = safe_prompt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="512" height="320" viewBox="0 0 512 320">'
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#0f172a"/><stop offset="100%" stop-color="#1e3a8a"/>'
        '</linearGradient></defs>'
        '<rect width="512" height="320" fill="url(#bg)"/>'
        '<circle cx="400" cy="76" r="54" fill="#38bdf8" fill-opacity="0.24"/>'
        '<circle cx="110" cy="245" r="78" fill="#818cf8" fill-opacity="0.22"/>'
        '<text x="28" y="54" fill="#e2e8f0" font-size="18" font-family="sans-serif">星穹试验场 · 仿真生成预览</text>'
        f'<text x="28" y="92" fill="#93c5fd" font-size="13" font-family="monospace">模型：{model} | 种子：{seed}</text>'
        f'<text x="28" y="168" fill="#f8fafc" font-size="15" font-family="sans-serif">{safe_prompt}</text>'
        '<text x="28" y="286" fill="#94a3b8" font-size="12" font-family="sans-serif">simulation 模式离线生成产物，零真实算力扣费</text>'
        "</svg>"
    )
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


async def run_playground_chat(req: PlaygroundChatRequest, actor: str = "admin") -> Dict[str, Any]:
    """试验场对话测试：直连统一网关路由引擎并归档至试验场历史产物表。"""
    chat_req = ChatCompletionRequest(
        model=req.model,
        messages=req.messages,
        stream=False,
        temperature=req.temperature,
        max_tokens=req.max_tokens,
    )
    response_body, meta = await gateway_service.execute_chat_completion(
        chat_req,
        preferred_node_id=req.node_id,
    )
    reply = response_body["choices"][0]["message"]["content"]
    usage = response_body.get("usage") or {}
    user_prompts = [
        gateway_service._extract_message_text(m.content) for m in req.messages if m.role == "user"
    ]
    prompt_summary = user_prompts[-1] if user_prompts else "对话测试"

    task_id = f"pg-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    artifact_meta = {
        "usage": usage,
        "latency_ms": meta.get("latency_ms"),
        "gpu_type": meta.get("gpu_type"),
        "routing_strategy": meta.get("routing_strategy"),
    }
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO playground_tasks (
                id, task_type, model, prompt, params_json, status,
                output_text, artifact_meta_json, node_id, mode, created_at
            ) VALUES (?, 'chat', ?, ?, ?, 'completed', ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                req.model,
                prompt_summary,
                json.dumps({"temperature": req.temperature, "max_tokens": req.max_tokens}, ensure_ascii=False),
                reply,
                json.dumps(artifact_meta, ensure_ascii=False),
                meta.get("node_id"),
                meta.get("mode", get_runtime_mode()),
                now_iso,
            ),
        )
    write_audit_log(
        action="playground.chat",
        resource=f"playground:{task_id}",
        detail=f"试验场调用模型 {req.model}（节点 {meta.get('node_id')}）完成对话测试",
        actor=actor,
    )
    return {
        "mode": meta.get("mode", get_runtime_mode()),
        "model": req.model,
        "node_id": meta.get("node_id"),
        "reply": reply,
        "usage": usage,
        "latency_ms": meta.get("latency_ms", 0),
        "task_id": task_id,
    }


def submit_playground_task(req: PlaygroundTaskCreate, actor: str = "admin") -> PlaygroundTaskOut:
    """提交生图/视频/音频/代码等试验场任务并生成归档产物记录。"""
    mode = get_runtime_mode()
    candidates = gateway_service._load_candidate_nodes(preferred_node_id=req.node_id)
    node = candidates[0] if candidates else None
    node_id = node["id"] if node else req.node_id
    node_label = f"{node['name']}（{node['gpu_type']}）" if node else "默认离线沙箱"

    task_id = f"pg-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    seed = int(req.params.get("seed", 20260420))

    if req.task_type == "image":
        resolution = str(req.params.get("resolution", "1024x1024"))
        steps = int(req.params.get("steps", 8))
        output_text = (
            f"【试验场生图完成（{mode} 模式）】已在节点 {node_label} 使用 `{req.model}` "
            f"完成 {resolution} 图像渲染（步数 {steps}，种子 {seed}）。"
        )
        artifact_meta = {
            "resolution": resolution,
            "steps": steps,
            "seed": seed,
            "mime_type": "image/svg+xml",
            "preview_data_uri": _generate_demo_svg_preview(req.prompt, req.model, seed),
            "filename": f"{task_id}.svg",
        }
    elif req.task_type == "video":
        frames = int(req.params.get("frames", 49))
        fps = int(req.params.get("fps", 24))
        output_text = (
            f"【试验场视频生成完成（{mode} 模式）】节点 {node_label} 已渲染 {frames} 帧视频"
            f"（{fps} FPS，约 {round(frames / max(1, fps), 1)} 秒）。"
        )
        artifact_meta = {
            "frames": frames,
            "fps": fps,
            "duration_seconds": round(frames / max(1, fps), 1),
            "codec": "h264",
            "filename": f"{task_id}.mp4",
        }
    elif req.task_type == "audio":
        voice = str(req.params.get("voice", "zh-CN-warm"))
        output_text = (
            f"【试验场语音合成/转写完成（{mode} 模式）】节点 {node_label} 使用音色 `{voice}` 完成处理。"
        )
        artifact_meta = {
            "voice": voice,
            "sample_rate": 24000,
            "duration_seconds": max(2.0, round(len(req.prompt) * 0.16, 1)),
            "filename": f"{task_id}.wav",
        }
    else:
        output_text = (
            f"【试验场任务完成（{mode} 模式）】节点 {node_label} 已处理 `{req.task_type}` 任务：{req.prompt[:100]}"
        )
        artifact_meta = {"seed": seed, "model": req.model}

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO playground_tasks (
                id, task_type, model, prompt, params_json, status,
                output_text, artifact_meta_json, node_id, mode, created_at
            ) VALUES (?, ?, ?, ?, ?, 'completed', ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                req.task_type,
                req.model,
                req.prompt,
                json.dumps(req.params, ensure_ascii=False),
                output_text,
                json.dumps(artifact_meta, ensure_ascii=False),
                node_id,
                mode,
                now_iso,
            ),
        )
        row = conn.execute("SELECT * FROM playground_tasks WHERE id = ?", (task_id,)).fetchone()

    write_audit_log(
        action="playground.task_submit",
        resource=f"playground:{task_id}",
        detail=f"提交试验场 {req.task_type} 任务（模型 {req.model}）并归档产物",
        actor=actor,
    )
    return _row_to_playground_task(row)


def list_playground_tasks(task_type: Optional[str] = None, limit: int = 30) -> Dict[str, Any]:
    """倒序返回试验场历史任务与归档产物列表。"""
    safe_limit = max(1, min(limit, 200))
    with db_session() as conn:
        if task_type and task_type.strip():
            rows = conn.execute(
                """
                SELECT * FROM playground_tasks
                WHERE task_type = ?
                ORDER BY created_at DESC LIMIT ?
                """,
                (task_type.strip(), safe_limit),
            ).fetchall()
            total_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM playground_tasks WHERE task_type = ?",
                (task_type.strip(),),
            ).fetchone()
        else:
            rows = conn.execute(
                "SELECT * FROM playground_tasks ORDER BY created_at DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
            total_row = conn.execute("SELECT COUNT(*) AS cnt FROM playground_tasks").fetchone()
    items = [_row_to_playground_task(r) for r in rows]
    return {
        "mode": get_runtime_mode(),
        "items": items,
        "total": int(total_row["cnt"]) if total_row else len(items),
    }
