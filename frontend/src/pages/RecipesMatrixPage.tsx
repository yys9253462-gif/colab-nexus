// 页面五：配方广场与五档显卡显存安全防爆评估矩阵
import React, { useCallback, useEffect, useState } from "react";
import {
  Cpu,
  ShieldAlert,
  ShieldCheck,
  AlertTriangle,
  Rocket,
  Upload,
  HardDrive,
  Sparkles,
  RefreshCw,
  CheckCircle2,
  ChevronDown,
  ChevronUp
} from "lucide-react";
import { apiRequest } from "../lib/api";
import { useApp } from "../context/AppContext";
import { formatShortTime } from "../lib/format";
import {
  EmptyState,
  Modal,
  ProgressBar,
  StatusBadge
} from "../components/UiPrimitives";
import type {
  NodeOut,
  PoolNodesResponse,
  RecipeCategory,
  RecipeDeploymentOut,
  RecipeOut,
  VramMatrixResponse
} from "../types/api";
import { NODE_STATUS_LABELS, RECIPE_CATEGORY_LABELS } from "../types/api";

const MODEL_PRESETS = [
  { label: "7B 轻量", params: 7, quant: "int8" as const, disk: 18 },
  { label: "14B 均衡", params: 14, quant: "int8" as const, disk: 35 },
  { label: "32B 强推理", params: 32, quant: "int4" as const, disk: 48 },
  { label: "70B 旗舰", params: 70, quant: "int4" as const, disk: 85 },
  { label: "70B 全精度", params: 70, quant: "bf16" as const, disk: 155 }
];

const SAMPLE_WORKFLOW_JSON = `{
  "3": {
    "class_type": "KSampler",
    "inputs": {
      "seed": 20261207,
      "steps": 12,
      "cfg": 6.5,
      "sampler_name": "euler"
    }
  },
  "6": {
    "class_type": "CLIPTextEncode",
    "inputs": {
      "prompt": "赛博星穹控制室，高精光线追踪，8K 超清质感"
    }
  }
}`;

export function RecipesMatrixPage() {
  const { mode, pushToast } = useApp();

  // 五档显存防爆矩阵参数
  const [matrixParams, setMatrixParams] = useState({
    model_params_b: 14,
    quantization: "int8" as "fp16" | "bf16" | "int8" | "int4" | "gguf_q4",
    context_length: 8192,
    batch_size: 1,
    extra_overhead_gb: 2.0,
    estimated_disk_gb: 35
  });
  const [matrixResult, setMatrixResult] = useState<VramMatrixResponse | null>(null);
  const [matrixLoading, setMatrixLoading] = useState(false);

  // 配方列表与部署记录
  const [category, setCategory] = useState("all");
  const [recipes, setRecipes] = useState<RecipeOut[]>([]);
  const [deployments, setDeployments] = useState<RecipeDeploymentOut[]>([]);
  const [nodes, setNodes] = useState<NodeOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedDepId, setExpandedDepId] = useState<string | null>(null);

  // 一键部署向导弹窗状态
  const [deployTarget, setDeployTarget] = useState<RecipeOut | null>(null);
  const [deployNodeId, setDeployNodeId] = useState<string>("");
  const [deployParams, setDeployParams] = useState<Record<string, unknown>>({});
  const [forceOverride, setForceOverride] = useState(false);
  const [deployError, setDeployError] = useState<string | null>(null);
  const [deploying, setDeploying] = useState(false);

  // 自定义工作流导入弹窗
  const [importOpen, setImportOpen] = useState(false);
  const [importForm, setImportForm] = useState({
    name: "自定义视觉渲染工作流",
    category: "image" as RecipeCategory,
    description: "粘贴节点工作流 JSON 自动抽取可调表单参数",
    default_gpu: "L4",
    estimated_vram_gb: 15,
    estimated_disk_gb: 32,
    workflow_text: SAMPLE_WORKFLOW_JSON
  });
  const [importing, setImporting] = useState(false);

  const evaluateMatrix = useCallback(async () => {
    setMatrixLoading(true);
    try {
      const res = await apiRequest<VramMatrixResponse>("/api/recipes/vram-matrix", {
        method: "POST",
        body: matrixParams
      });
      setMatrixResult(res);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "显存矩阵计算失败");
    } finally {
      setMatrixLoading(false);
    }
  }, [matrixParams, pushToast]);

  // 参数变化防抖 220ms 实时核算五档显卡矩阵
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void evaluateMatrix();
    }, 220);
    return () => window.clearTimeout(timer);
  }, [evaluateMatrix]);

  const loadCatalog = useCallback(async () => {
    setLoading(true);
    try {
      const query = category === "all" ? "" : `?category=${encodeURIComponent(category)}`;
      const [recRes, depRes, nodeRes] = await Promise.allSettled([
        apiRequest<{ items: RecipeOut[] }>(`/api/recipes${query}`),
        apiRequest<{ items: RecipeDeploymentOut[] }>("/api/recipes/deployments"),
        apiRequest<PoolNodesResponse>("/api/pool/nodes")
      ]);
      if (recRes.status === "fulfilled") setRecipes(recRes.value.items || []);
      if (depRes.status === "fulfilled") setDeployments(depRes.value.items || []);
      if (nodeRes.status === "fulfilled") setNodes(nodeRes.value.items || []);
    } finally {
      setLoading(false);
    }
  }, [category]);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog, mode]);

  const openDeployWizard = (recipe: RecipeOut) => {
    setDeployTarget(recipe);
    setDeployError(null);
    setForceOverride(false);
    const defaults: Record<string, unknown> = {};
    (recipe.extracted_params || []).forEach((p) => {
      defaults[p.key] = p.default ?? "";
    });
    setDeployParams(defaults);
    // 默认预选第一个可用节点（或留空自动匹配）
    setDeployNodeId("");
  };

  const handleConfirmDeploy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!deployTarget) return;
    setDeploying(true);
    setDeployError(null);
    try {
      const res = await apiRequest<RecipeDeploymentOut>("/api/recipes/deploy", {
        method: "POST",
        body: {
          recipe_id: deployTarget.id,
          node_id: deployNodeId || null,
          params: deployParams,
          force_override: forceOverride
        }
      });
      pushToast(
        "success",
        `配方「${res.recipe_name}」已在节点「${res.node_name}」拉起部署`
      );
      setDeployTarget(null);
      setExpandedDepId(res.id);
      await loadCatalog();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "配方部署失败";
      setDeployError(msg);
      pushToast("error", msg);
    } finally {
      setDeploying(false);
    }
  };

  const handleImportRecipe = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!importForm.name.trim()) {
      pushToast("error", "请填写配方名称");
      return;
    }
    let parsedWorkflow: Record<string, unknown>;
    try {
      parsedWorkflow = JSON.parse(importForm.workflow_text);
    } catch {
      pushToast("error", "工作流内容不是合法的 JSON 对象");
      return;
    }
    setImporting(true);
    try {
      const created = await apiRequest<RecipeOut>("/api/recipes/import", {
        method: "POST",
        body: {
          name: importForm.name.trim(),
          category: importForm.category,
          description: importForm.description.trim() || "自定义导入工作流",
          default_gpu: importForm.default_gpu,
          estimated_vram_gb: Number(importForm.estimated_vram_gb),
          estimated_disk_gb: Number(importForm.estimated_disk_gb),
          workflow_json: parsedWorkflow
        }
      });
      pushToast(
        "success",
        `导入成功：已自动提取 ${created.extracted_params.length} 个可调参数`
      );
      setImportOpen(false);
      await loadCatalog();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "导入自定义工作流失败");
    } finally {
      setImporting(false);
    }
  };

  const diskExceeded = Boolean(
    matrixResult?.disk_exceeded ?? matrixResult?.disk_blocked
  );

  return (
    <div className="space-y-6">
      {/* 页头 */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-nexus-text">
            配方广场与五档显存防爆矩阵
          </h2>
          <p className="mt-1 text-xs text-nexus-muted">
            部署前实时核算模型权重、上下文缓存与 195GB 磁盘红线，超限硬拦截并推荐安全卡型，开箱一键部署常用算力配方。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setImportOpen(true)}
            className="nexus-btn-primary"
          >
            <Upload className="h-4 w-4" />
            导入自定义工作流 JSON
          </button>
          <button
            type="button"
            onClick={() => void loadCatalog()}
            className="nexus-btn-secondary"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            刷新配方库
          </button>
        </div>
      </div>

      {/* ======================== 模块一：交互式五档显卡显存与磁盘安全评估矩阵 ======================== */}
      <section className="nexus-card p-5 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-500/15 text-indigo-400">
              <Cpu className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-nexus-text">
                五档显卡显存与 195GB 磁盘安全评估矩阵
              </h3>
              <p className="text-xs text-nexus-muted">
                拖动参数实时模拟显存占比，超出 92% 显存或 195GB 磁盘上限即红牌拦截
              </p>
            </div>
          </div>

          {/* 快捷规模预设 */}
          <div className="flex flex-wrap items-center gap-1.5">
            {MODEL_PRESETS.map((preset) => (
              <button
                key={preset.label}
                type="button"
                onClick={() =>
                  setMatrixParams((prev) => ({
                    ...prev,
                    model_params_b: preset.params,
                    quantization: preset.quant,
                    estimated_disk_gb: preset.disk
                  }))
                }
                className="rounded-lg border border-nexus-border bg-nexus-elevated px-2.5 py-1 text-xs text-nexus-secondary hover:border-sky-500/40 hover:text-sky-400 transition"
              >
                {preset.label}
              </button>
            ))}
          </div>
        </div>

        {/* 参数控制滑块网格 */}
        <div className="grid grid-cols-1 gap-4 rounded-xl border border-nexus-border bg-nexus-elevated/50 p-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="space-y-1.5">
            <div className="flex justify-between text-xs">
              <span className="text-nexus-secondary">模型参数规模</span>
              <span className="font-mono font-semibold text-sky-400">
                {matrixParams.model_params_b} B（十亿参数）
              </span>
            </div>
            <input
              type="range"
              min={1}
              max={120}
              step={1}
              value={matrixParams.model_params_b}
              onChange={(e) =>
                setMatrixParams({
                  ...matrixParams,
                  model_params_b: Number(e.target.value)
                })
              }
              className="w-full accent-sky-500"
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs text-nexus-secondary">量化精度档位</label>
            <select
              value={matrixParams.quantization}
              onChange={(e) =>
                setMatrixParams({
                  ...matrixParams,
                  quantization: e.target.value as typeof matrixParams.quantization
                })
              }
              className="nexus-select py-1.5 text-xs font-mono"
            >
              <option value="fp16">FP16 半精度（2.0 GB/B）</option>
              <option value="bf16">BF16 脑浮点（2.0 GB/B）</option>
              <option value="int8">INT8 整型量化（1.05 GB/B）</option>
              <option value="int4">INT4 极致量化（0.58 GB/B）</option>
              <option value="gguf_q4">GGUF Q4 量化（0.55 GB/B）</option>
            </select>
          </div>

          <div className="space-y-1.5">
            <div className="flex justify-between text-xs">
              <span className="text-nexus-secondary">上下文窗口长度</span>
              <span className="font-mono font-semibold text-nexus-text">
                {matrixParams.context_length} 词元
              </span>
            </div>
            <input
              type="range"
              min={2048}
              max={65536}
              step={2048}
              value={matrixParams.context_length}
              onChange={(e) =>
                setMatrixParams({
                  ...matrixParams,
                  context_length: Number(e.target.value)
                })
              }
              className="w-full accent-sky-500"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex justify-between text-xs">
              <span className="text-nexus-secondary">并发批次大小</span>
              <span className="font-mono font-semibold text-nexus-text">
                {matrixParams.batch_size} 路并发
              </span>
            </div>
            <input
              type="range"
              min={1}
              max={16}
              step={1}
              value={matrixParams.batch_size}
              onChange={(e) =>
                setMatrixParams({
                  ...matrixParams,
                  batch_size: Number(e.target.value)
                })
              }
              className="w-full accent-sky-500"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex justify-between text-xs">
              <span className="text-nexus-secondary">框架与插件额外开销</span>
              <span className="font-mono font-semibold text-nexus-text">
                {matrixParams.extra_overhead_gb.toFixed(1)} GB
              </span>
            </div>
            <input
              type="range"
              min={0}
              max={24}
              step={0.5}
              value={matrixParams.extra_overhead_gb}
              onChange={(e) =>
                setMatrixParams({
                  ...matrixParams,
                  extra_overhead_gb: Number(e.target.value)
                })
              }
              className="w-full accent-sky-500"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex justify-between text-xs">
              <span className="text-nexus-secondary">预计磁盘占用（上限 195 GB）</span>
              <span
                className={`font-mono font-semibold ${
                  matrixParams.estimated_disk_gb > 195
                    ? "text-rose-400"
                    : "text-emerald-400"
                }`}
              >
                {matrixParams.estimated_disk_gb} GB
              </span>
            </div>
            <input
              type="range"
              min={5}
              max={260}
              step={5}
              value={matrixParams.estimated_disk_gb}
              onChange={(e) =>
                setMatrixParams({
                  ...matrixParams,
                  estimated_disk_gb: Number(e.target.value)
                })
              }
              className="w-full accent-rose-500"
            />
          </div>
        </div>

        {/* 显存构成与综合研判建议条 */}
        {matrixResult && (
          <div
            className={`rounded-xl border p-4 text-xs ${
              diskExceeded || !matrixResult.recommended_gpu
                ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-200"
                : "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-200"
            }`}
          >
            <div className="flex flex-col justify-between gap-3 md:flex-row md:items-center">
              <div className="flex items-start gap-2.5">
                {diskExceeded || !matrixResult.recommended_gpu ? (
                  <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" />
                ) : (
                  <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" />
                )}
                <div>
                  <div className="text-sm font-semibold">
                    预计总显存需求：{matrixResult.required_vram_gb.toFixed(2)} GB
                    {matrixResult.recommended_gpu && (
                      <span className="ml-2 rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-xs">
                        推荐安全卡型：{matrixResult.recommended_gpu}
                      </span>
                    )}
                  </div>
                  <div className="mt-1 leading-relaxed opacity-90">
                    {matrixResult.advice || ""}
                  </div>
                </div>
              </div>

              {matrixResult.breakdown && (
                <div className="flex flex-wrap gap-2 font-mono text-[11px] shrink-0">
                  <span className="rounded-md bg-nexus-surface/70 px-2.5 py-1 text-nexus-text">
                    权重 {matrixResult.breakdown.weights_gb} GB
                  </span>
                  <span className="rounded-md bg-nexus-surface/70 px-2.5 py-1 text-nexus-text">
                    上下文缓存 {matrixResult.breakdown.kv_cache_gb} GB
                  </span>
                  <span className="rounded-md bg-nexus-surface/70 px-2.5 py-1 text-nexus-text">
                    运行时开销 {matrixResult.breakdown.runtime_overhead_gb} GB
                  </span>
                </div>
              )}
            </div>
          </div>
        )}

        {/* 五档显卡评估卡片网格 */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {(matrixResult?.tiers ?? []).map((tier) => {
            const vramTotal = tier.vram_gb ?? tier.vram_total_gb ?? 16;
            const pct = tier.vram_percent ?? tier.vram_usage_percent ?? 0;
            const isBlocked = tier.status === "blocked";
            const isTight = tier.status === "tight" || tier.status === "warning";
            const isRecommended = matrixResult?.recommended_gpu === tier.gpu_type;

            const borderClass = isBlocked
              ? "border-rose-500/45 bg-rose-500/5"
              : isRecommended
              ? "border-emerald-500/55 bg-emerald-500/5 ring-1 ring-emerald-500/25"
              : isTight
              ? "border-amber-500/40 bg-amber-500/5"
              : "border-nexus-border bg-nexus-elevated/40";

            return (
              <div
                key={tier.gpu_type}
                className={`rounded-xl border p-3.5 space-y-2.5 transition ${borderClass}`}
              >
                <div className="flex items-start justify-between gap-1">
                  <div>
                    <div className="font-mono text-xs font-bold text-nexus-text">
                      {tier.gpu_type}
                    </div>
                    <div className="text-[10px] text-nexus-muted">
                      {vramTotal} GB 显存
                      {tier.cu_per_hour ? ` · ${tier.cu_per_hour} 单位/时` : ""}
                    </div>
                  </div>
                  <StatusBadge
                    tone={isBlocked ? "danger" : isTight ? "warning" : "success"}
                    label={
                      isBlocked
                        ? "红牌拦截"
                        : isRecommended
                        ? "推荐首选"
                        : isTight
                        ? "显存偏紧"
                        : "安全充裕"
                    }
                  />
                </div>

                <ProgressBar
                  value={Math.min(pct, 100)}
                  max={100}
                  rightText={`${pct.toFixed(1)}%`}
                  tone={isBlocked ? "rose" : isTight ? "amber" : "emerald"}
                />

                <p className="text-[11px] leading-relaxed text-nexus-muted">
                  {tier.reason}
                </p>
              </div>
            );
          })}
          {matrixLoading && !matrixResult && (
            <div className="col-span-full py-6 text-center text-xs text-nexus-muted">
              正在核算五档显卡显存与磁盘安全指标...
            </div>
          )}
        </div>
      </section>

      {/* ======================== 模块二：预置应用配方广场 ======================== */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
            <Sparkles className="h-4 w-4 text-sky-400" />
            开箱即用应用配方广场
          </div>

          <div className="flex flex-wrap gap-1.5 text-xs">
            {Object.entries(RECIPE_CATEGORY_LABELS).map(([k, label]) => (
              <button
                key={k}
                type="button"
                onClick={() => setCategory(k)}
                className={`rounded-lg border px-3 py-1.5 font-medium transition ${
                  category === k
                    ? "border-sky-500/45 bg-sky-500/15 text-sky-500 dark:text-sky-300"
                    : "border-nexus-border bg-nexus-surface text-nexus-muted hover:text-nexus-text"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {recipes.length === 0 ? (
          <EmptyState
            icon={<Cpu className="h-5 w-5" />}
            title="当前分类暂无配方"
            description="可以切换分类筛选，或点击右上角「导入自定义工作流 JSON」添加你自己的配方。"
          />
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {recipes.map((recipe) => (
              <div
                key={recipe.id}
                className="nexus-card-hover flex flex-col justify-between p-5"
              >
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h4 className="text-sm font-semibold text-nexus-text">
                        {recipe.name}
                      </h4>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px]">
                        <span className="rounded bg-sky-500/12 px-2 py-0.5 text-sky-500 dark:text-sky-300">
                          {RECIPE_CATEGORY_LABELS[recipe.category] || recipe.category}
                        </span>
                        <span className="rounded bg-nexus-elevated px-2 py-0.5 font-mono text-nexus-secondary">
                          建议 {recipe.default_gpu}
                        </span>
                        {!recipe.builtin && (
                          <span className="rounded bg-indigo-500/15 px-2 py-0.5 text-indigo-400">
                            自定义导入
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  <p className="text-xs leading-relaxed text-nexus-muted">
                    {recipe.description}
                  </p>

                  <div className="grid grid-cols-2 gap-2 rounded-xl border border-nexus-border bg-nexus-elevated/55 p-2.5 text-xs">
                    <div className="flex items-center gap-1.5 text-nexus-secondary">
                      <Cpu className="h-3.5 w-3.5 text-sky-400" />
                      预计显存{" "}
                      <strong className="font-mono text-nexus-text">
                        {recipe.estimated_vram_gb} GB
                      </strong>
                    </div>
                    <div className="flex items-center gap-1.5 text-nexus-secondary">
                      <HardDrive className="h-3.5 w-3.5 text-emerald-400" />
                      预计磁盘{" "}
                      <strong className="font-mono text-nexus-text">
                        {recipe.estimated_disk_gb} GB
                      </strong>
                    </div>
                  </div>

                  {recipe.extracted_params.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {recipe.extracted_params.slice(0, 4).map((p) => (
                        <span
                          key={p.key}
                          className="rounded border border-nexus-border bg-nexus-surface px-2 py-0.5 text-[10px] text-nexus-muted"
                        >
                          {p.label}
                        </span>
                      ))}
                      {recipe.extracted_params.length > 4 && (
                        <span className="text-[10px] text-nexus-muted">
                          +{recipe.extracted_params.length - 4} 项参数
                        </span>
                      )}
                    </div>
                  )}
                </div>

                <div className="mt-4 border-t border-nexus-border pt-3.5">
                  <button
                    type="button"
                    onClick={() => openDeployWizard(recipe)}
                    className="nexus-btn-primary w-full text-xs"
                  >
                    <Rocket className="h-3.5 w-3.5" />
                    一键部署向导
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* ======================== 模块三：部署历史与实时日志 ======================== */}
      <section className="nexus-card p-5 space-y-3">
        <h3 className="text-sm font-semibold text-nexus-text">
          近期配方一键部署记录（{deployments.length}）
        </h3>
        {deployments.length === 0 ? (
          <div className="py-6 text-center text-xs text-nexus-muted">
            尚未执行过配方部署，点击上方任意配方卡片的「一键部署向导」即可体验防爆校验与一键拉起。
          </div>
        ) : (
          <div className="space-y-2.5">
            {deployments.map((dep) => {
              const expanded = expandedDepId === dep.id;
              return (
                <div
                  key={dep.id}
                  className="rounded-xl border border-nexus-border bg-nexus-elevated/45 p-3.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                      <span className="font-semibold text-nexus-text">
                        {dep.recipe_name}
                      </span>
                      <span className="rounded bg-nexus-surface px-2 py-0.5 text-[11px] text-nexus-secondary">
                        目标节点：{dep.node_name || dep.node_id}
                      </span>
                      <StatusBadge tone="success" label="部署就绪" />
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[11px] text-nexus-muted">
                        {formatShortTime(dep.created_at)}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedDepId(expanded ? null : dep.id)
                        }
                        className="inline-flex items-center gap-1 rounded border border-nexus-border bg-nexus-surface px-2 py-1 text-[11px] text-nexus-secondary"
                      >
                        部署日志
                        {expanded ? (
                          <ChevronUp className="h-3 w-3" />
                        ) : (
                          <ChevronDown className="h-3 w-3" />
                        )}
                      </button>
                    </div>
                  </div>
                  {dep.access_url && (
                    <div className="mt-1.5 font-mono text-[11px] text-sky-400">
                      服务入口：{dep.access_url}
                    </div>
                  )}
                  {expanded && (
                    <div className="mt-2.5 rounded-lg bg-[#070b12] p-3 font-mono text-[11px] text-slate-300 space-y-1">
                      {dep.logs.map((line, i) => (
                        <div key={i}>{line}</div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* ======================== 弹窗：一键部署向导 ======================== */}
      <Modal
        open={Boolean(deployTarget)}
        onClose={() => setDeployTarget(null)}
        title={`一键部署向导 · ${deployTarget?.name || ""}`}
        subtitle={
          deployTarget
            ? `预计显存 ${deployTarget.estimated_vram_gb} GB · 预计磁盘 ${deployTarget.estimated_disk_gb} GB · 推荐卡型 ${deployTarget.default_gpu}`
            : undefined
        }
        size="md"
      >
        {deployTarget && (
          <form onSubmit={handleConfirmDeploy} className="space-y-4">
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                选择目标算力节点（留空则自动匹配显存充足节点）
              </label>
              <select
                value={deployNodeId}
                onChange={(e) => setDeployNodeId(e.target.value)}
                className="nexus-select text-xs"
              >
                <option value="">自动挑选最匹配的健康显卡节点</option>
                {nodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.name} · {n.gpu_type}（显存 {n.vram_total_gb} GB ·{" "}
                    {NODE_STATUS_LABELS[n.status]}）
                  </option>
                ))}
              </select>
            </div>

            {/* 动态提取的可调参数表单 */}
            {deployTarget.extracted_params.length > 0 && (
              <div className="space-y-3 rounded-xl border border-nexus-border bg-nexus-elevated/50 p-3.5">
                <div className="text-xs font-medium text-nexus-text">
                  配方运行参数配置
                </div>
                {deployTarget.extracted_params.map((field) => {
                  const val = deployParams[field.key];
                  return (
                    <div key={field.key}>
                      <label className="mb-1 block text-xs text-nexus-secondary">
                        {field.label}
                      </label>
                      {field.type === "boolean" ? (
                        <label className="inline-flex items-center gap-2 text-xs text-nexus-text">
                          <input
                            type="checkbox"
                            checked={Boolean(val)}
                            onChange={(e) =>
                              setDeployParams({
                                ...deployParams,
                                [field.key]: e.target.checked
                              })
                            }
                            className="h-4 w-4 accent-sky-500"
                          />
                          启用此开关
                        </label>
                      ) : field.type === "select" && field.options ? (
                        <select
                          value={String(val ?? "")}
                          onChange={(e) =>
                            setDeployParams({
                              ...deployParams,
                              [field.key]: e.target.value
                            })
                          }
                          className="nexus-select text-xs"
                        >
                          {field.options.map((opt) => (
                            <option key={opt} value={opt}>
                              {opt}
                            </option>
                          ))}
                        </select>
                      ) : field.type === "number" ? (
                        <input
                          type="number"
                          value={Number(val ?? 0)}
                          onChange={(e) =>
                            setDeployParams({
                              ...deployParams,
                              [field.key]: Number(e.target.value)
                            })
                          }
                          className="nexus-input font-mono text-xs"
                        />
                      ) : (
                        <input
                          type="text"
                          value={String(val ?? "")}
                          onChange={(e) =>
                            setDeployParams({
                              ...deployParams,
                              [field.key]: e.target.value
                            })
                          }
                          className="nexus-input text-xs"
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {deployError && (
              <div className="rounded-xl border border-rose-500/45 bg-rose-500/10 p-3.5 text-xs text-rose-600 dark:text-rose-200 space-y-2">
                <div className="flex items-start gap-2 font-semibold">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                  <span>{deployError}</span>
                </div>
                <label className="flex items-center gap-2 pl-6 text-[11px]">
                  <input
                    type="checkbox"
                    checked={forceOverride}
                    onChange={(e) => setForceOverride(e.target.checked)}
                    className="accent-rose-500"
                  />
                  我已评估风险，强行覆盖显存/磁盘安全阈值继续部署
                </label>
              </div>
            )}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeployTarget(null)}
                className="nexus-btn-secondary"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={deploying}
                className="nexus-btn-primary"
              >
                <Rocket className="h-4 w-4" />
                {deploying ? "正在防爆校验并部署..." : "确认部署"}
              </button>
            </div>
          </form>
        )}
      </Modal>

      {/* ======================== 弹窗：导入自定义工作流 JSON ======================== */}
      <Modal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="导入自定义工作流 JSON"
        subtitle="支持节点式绘图工作流或扁平参数配置，入库时自动提取中文可调表单字段"
        size="lg"
      >
        <form onSubmit={handleImportRecipe} className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">配方名称</label>
              <input
                value={importForm.name}
                onChange={(e) =>
                  setImportForm({ ...importForm, name: e.target.value })
                }
                className="nexus-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">所属分类</label>
              <select
                value={importForm.category}
                onChange={(e) =>
                  setImportForm({
                    ...importForm,
                    category: e.target.value as RecipeCategory
                  })
                }
                className="nexus-select"
              >
                <option value="image">视觉绘图</option>
                <option value="llm">大语言模型</option>
                <option value="video">音视频工坊</option>
                <option value="audio">语音转写配音</option>
                <option value="notebook">交互笔记本</option>
                <option value="custom">自定义分类</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                预估显存需求（GB）
              </label>
              <input
                type="number"
                step="0.5"
                value={importForm.estimated_vram_gb}
                onChange={(e) =>
                  setImportForm({
                    ...importForm,
                    estimated_vram_gb: Number(e.target.value)
                  })
                }
                className="nexus-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                预估磁盘占用（GB）
              </label>
              <input
                type="number"
                step="1"
                value={importForm.estimated_disk_gb}
                onChange={(e) =>
                  setImportForm({
                    ...importForm,
                    estimated_disk_gb: Number(e.target.value)
                  })
                }
                className="nexus-input font-mono"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">配方简介</label>
            <input
              value={importForm.description}
              onChange={(e) =>
                setImportForm({ ...importForm, description: e.target.value })
              }
              className="nexus-input"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              工作流 JSON 定义
            </label>
            <textarea
              rows={9}
              value={importForm.workflow_text}
              onChange={(e) =>
                setImportForm({ ...importForm, workflow_text: e.target.value })
              }
              spellCheck={false}
              className="nexus-input font-mono text-xs"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setImportOpen(false)}
              className="nexus-btn-secondary"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={importing}
              className="nexus-btn-primary"
            >
              {importing ? "正在解析导入..." : "解析并导入配方广场"}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
