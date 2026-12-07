// 页面六：统一接口网关与试验场（5 种路由策略与熔断监控、接口密钥签发吊销、智能体协议一键接入、流式对话与多模态任务试验场）
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Network,
  KeyRound,
  Plus,
  Trash2,
  Copy,
  Check,
  Send,
  StopCircle,
  Sparkles,
  Bot,
  RotateCcw,
  RefreshCw,
  Image as ImageIcon,
  Power,
  Activity
} from "lucide-react";
import { apiRequest, streamChatCompletion } from "../lib/api";
import { useApp } from "../context/AppContext";
import { copyToClipboard, formatShortTime } from "../lib/format";
import {
  MaskedText,
  Modal,
  StatusBadge
} from "../components/UiPrimitives";
import type {
  GatewayConfigResponse,
  GatewayKeyCreateResponse,
  GatewayKeyOut,
  McpSnippetResponse,
  ModelCard,
  PlaygroundTaskOut,
  RoutingStrategy
} from "../types/api";
import { ROUTING_STRATEGY_INFO } from "../types/api";

interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  meta?: Record<string, unknown>;
}

const STRATEGIES: RoutingStrategy[] = [
  "lowest_latency",
  "round_robin",
  "lowest_cost",
  "highest_balance",
  "failover"
];

export function GatewayPlaygroundPage() {
  const { mode, pushToast } = useApp();

  const [sectionTab, setSectionTab] = useState<"playground" | "gateway" | "mcp">(
    "playground"
  );

  // 网关路由配置、密钥、模型、MCP
  const [gwOverview, setGwOverview] = useState<GatewayConfigResponse | null>(null);
  const [keys, setKeys] = useState<GatewayKeyOut[]>([]);
  const [models, setModels] = useState<ModelCard[]>([]);
  const [mcpSnippet, setMcpSnippet] = useState<McpSnippetResponse | null>(null);
  const [mcpProbeTools, setMcpProbeTools] = useState<
    Array<{ name: string; description?: string }>
  >([]);
  const [probingMcp, setProbingMcp] = useState(false);

  // 网关配置保存与密钥签发
  const [savingConfig, setSavingConfig] = useState(false);
  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyRpm, setNewKeyRpm] = useState(60);
  const [newKeyScopes, setNewKeyScopes] = useState<string[]>([
    "chat",
    "messages",
    "mcp"
  ]);
  const [issuedKeyModal, setIssuedKeyModal] =
    useState<GatewayKeyCreateResponse | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  // 在线流式对话试验场
  const [playgroundSub, setPlaygroundSub] = useState<"chat" | "tasks">("chat");
  const [selectedModel, setSelectedModel] = useState("nexus-qwen2.5-14b");
  const [temperature, setTemperature] = useState(0.7);
  const [maxTokens, setMaxTokens] = useState(512);
  const [chatInput, setChatInput] = useState("");
  const [chatTurns, setChatTurns] = useState<ChatTurn[]>([
    {
      role: "assistant",
      content:
        "欢迎来到星穹统一模型试验场！你可以直接输入问题体验 `/v1/chat/completions` 真实流式输出，当前路由策略将自动调度至混合算力池中的最优显卡节点。"
    }
  ]);
  const [streaming, setStreaming] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const chatEndRef = useRef<HTMLDivElement>(null);

  // 多模态任务工坊
  const [tasks, setTasks] = useState<PlaygroundTaskOut[]>([]);
  const [taskType, setTaskType] = useState<"image" | "video" | "audio" | "code">(
    "image"
  );
  const [taskModel, setTaskModel] = useState("flux-schnell-fp8");
  const [taskPrompt, setTaskPrompt] = useState(
    "一座悬浮在星穹轨道上的未来算力中心，冷蓝金属光泽，精密工业设计"
  );
  const [submittingTask, setSubmittingTask] = useState(false);

  const loadAll = useCallback(async () => {
    const [cfgRes, keysRes, modRes, mcpRes, taskRes] = await Promise.allSettled([
      apiRequest<GatewayConfigResponse>("/api/gateway/config"),
      apiRequest<{ items: GatewayKeyOut[] }>("/api/gateway/keys"),
      apiRequest<{ data: ModelCard[] }>("/v1/models"),
      apiRequest<McpSnippetResponse>("/api/mcp/snippet"),
      apiRequest<{ items: PlaygroundTaskOut[] }>("/api/playground/tasks")
    ]);
    if (cfgRes.status === "fulfilled") setGwOverview(cfgRes.value);
    if (keysRes.status === "fulfilled") setKeys(keysRes.value.items || []);
    if (modRes.status === "fulfilled") {
      const list = modRes.value.data || [];
      setModels(list);
      if (list.length > 0) {
        setSelectedModel((prev) =>
          list.some((m) => m.id === prev) ? prev : list[0].id
        );
      }
    }
    if (mcpRes.status === "fulfilled") setMcpSnippet(mcpRes.value);
    if (taskRes.status === "fulfilled") setTasks(taskRes.value.items || []);
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll, mode]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [chatTurns]);

  // ======================== 网关路由策略与熔断 ========================
  const handleSaveGatewayConfig = async (
    overrideStrategy?: RoutingStrategy
  ) => {
    if (!gwOverview) return;
    setSavingConfig(true);
    try {
      const cfg = gwOverview.config;
      const updated = await apiRequest<GatewayConfigResponse>(
        "/api/gateway/config",
        {
          method: "PUT",
          body: {
            routing_strategy: overrideStrategy ?? cfg.routing_strategy,
            circuit_breaker_threshold: Number(cfg.circuit_breaker_threshold),
            circuit_breaker_cooldown_seconds: Number(
              cfg.circuit_breaker_cooldown_seconds
            ),
            max_retries: Number(cfg.max_retries),
            timeout_seconds: Number(cfg.timeout_seconds)
          }
        }
      );
      setGwOverview(updated);
      pushToast(
        "success",
        `路由策略已更新为「${ROUTING_STRATEGY_INFO[updated.config.routing_strategy].name}」`
      );
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "保存网关配置失败");
    } finally {
      setSavingConfig(false);
    }
  };

  const handleResetCircuitBreakers = async () => {
    try {
      await apiRequest("/api/gateway/circuit-breakers/reset", { method: "POST" });
      pushToast("success", "全部节点异常熔断器已手动复位");
      await loadAll();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "复位熔断器失败");
    }
  };

  // ======================== 接口密钥治理 ========================
  const handleIssueKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newKeyName.trim()) {
      pushToast("error", "请输入密钥备注名称");
      return;
    }
    try {
      const res = await apiRequest<GatewayKeyCreateResponse>("/api/gateway/keys", {
        method: "POST",
        body: {
          name: newKeyName.trim(),
          scopes: newKeyScopes.length > 0 ? newKeyScopes : ["chat", "messages", "mcp"],
          rate_limit_rpm: Number(newKeyRpm) || 60
        }
      });
      setIssuedKeyModal(res);
      setNewKeyName("");
      pushToast("success", "新接口密钥已签发，请立即复制保存明文");
      await loadAll();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "签发密钥失败");
    }
  };

  const handleToggleKey = async (k: GatewayKeyOut) => {
    try {
      await apiRequest(`/api/gateway/keys/${k.id}`, {
        method: "PATCH",
        body: { enabled: !k.enabled }
      });
      pushToast("success", `密钥「${k.name}」已${k.enabled ? "停用" : "启用"}`);
      await loadAll();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "切换密钥状态失败");
    }
  };

  const handleDeleteKey = async (k: GatewayKeyOut) => {
    try {
      await apiRequest(`/api/gateway/keys/${k.id}`, { method: "DELETE" });
      pushToast("success", `密钥「${k.name}」已永久吊销`);
      await loadAll();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "吊销密钥失败");
    }
  };

  // ======================== MCP 工具探测 ========================
  const handleProbeMcp = async () => {
    setProbingMcp(true);
    try {
      const res = await apiRequest<{
        result?: { tools?: Array<{ name: string; description?: string }> };
      }>("/mcp", {
        method: "POST",
        body: {
          jsonrpc: "2.0",
          id: "probe-tools-1",
          method: "tools/list",
          params: {}
        }
      });
      const list = res?.result?.tools ?? [];
      setMcpProbeTools(list);
      pushToast("success", `智能体协议握手成功，实时发现 ${list.length} 个内置工具`);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "探测智能体协议失败");
    } finally {
      setProbingMcp(false);
    }
  };

  // ======================== 试验场流式对话 ========================
  const handleSendChat = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const prompt = chatInput.trim();
    if (!prompt || streaming) return;

    const nextTurns: ChatTurn[] = [
      ...chatTurns,
      { role: "user", content: prompt },
      { role: "assistant", content: "" }
    ];
    setChatTurns(nextTurns);
    setChatInput("");
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const historyPayload = nextTurns
        .slice(0, -1)
        .filter((t) => t.content.trim().length > 0)
        .map((t) => ({ role: t.role, content: t.content }));

      await streamChatCompletion(
        {
          model: selectedModel,
          messages: historyPayload,
          temperature,
          max_tokens: maxTokens,
          stream: true
        },
        {
          signal: controller.signal,
          onDelta: (chunk) => {
            setChatTurns((prev) => {
              const copy = [...prev];
              const last = copy[copy.length - 1];
              if (last && last.role === "assistant") {
                copy[copy.length - 1] = {
                  ...last,
                  content: last.content + chunk
                };
              }
              return copy;
            });
          },
          onMeta: (meta) => {
            setChatTurns((prev) => {
              const copy = [...prev];
              const last = copy[copy.length - 1];
              if (last && last.role === "assistant") {
                copy[copy.length - 1] = { ...last, meta };
              }
              return copy;
            });
          }
        }
      );
      await loadAll();
    } catch (err) {
      if (err instanceof Error && err.message !== "请求已取消") {
        pushToast("error", err.message);
        setChatTurns((prev) => {
          const copy = [...prev];
          const last = copy[copy.length - 1];
          if (last && last.role === "assistant" && !last.content) {
            copy[copy.length - 1] = {
              ...last,
              content: `[请求异常] ${err.message}`
            };
          }
          return copy;
        });
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  // ======================== 多模态任务提交 ========================
  const handleSubmitTask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!taskPrompt.trim()) return;
    setSubmittingTask(true);
    try {
      await apiRequest<PlaygroundTaskOut>("/api/playground/tasks", {
        method: "POST",
        body: {
          task_type: taskType,
          model: taskModel.trim() || "flux-schnell-fp8",
          prompt: taskPrompt.trim(),
          params:
            taskType === "image"
              ? { resolution: "1024x1024", steps: 8 }
              : taskType === "video"
              ? { frames: 49, fps: 24 }
              : {}
        }
      });
      pushToast("success", "试验场任务已提交并归档至历史产物列表");
      await loadAll();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "提交任务失败");
    } finally {
      setSubmittingTask(false);
    }
  };

  const copyWithFeedback = async (id: string, text: string) => {
    await copyToClipboard(text);
    setCopiedId(id);
    window.setTimeout(() => setCopiedId(null), 1600);
    pushToast("success", "已复制到剪贴板");
  };

  return (
    <div className="space-y-6">
      {/* 顶部标题与三大区块切换 */}
      <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-nexus-text">
            统一接口网关与在线试验场
          </h2>
          <p className="mt-1 text-xs text-nexus-muted">
            对外提供标准大模型对话与消息接口、5 种智能路由策略与熔断保护、原生智能体协议接入及实时流式试验场。
          </p>
        </div>

        <div className="inline-flex rounded-xl border border-nexus-border bg-nexus-surface p-1 text-xs">
          {(
            [
              ["playground", "流式对话与任务试验场"],
              ["gateway", "路由策略·熔断与密钥"],
              ["mcp", "智能体协议（/mcp）"]
            ] as const
          ).map(([k, label]) => (
            <button
              key={k}
              type="button"
              onClick={() => setSectionTab(k)}
              className={`rounded-lg px-3 py-1.5 font-medium transition ${
                sectionTab === k
                  ? "bg-sky-500/15 text-sky-500 dark:text-sky-300"
                  : "text-nexus-muted hover:text-nexus-text"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* ======================== 分区 1：流式对话与多模态试验场 ======================== */}
      {sectionTab === "playground" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex rounded-lg border border-nexus-border bg-nexus-elevated p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setPlaygroundSub("chat")}
                className={`rounded-md px-3 py-1.5 font-medium transition ${
                  playgroundSub === "chat"
                    ? "bg-nexus-surface text-sky-400 shadow-sm"
                    : "text-nexus-muted hover:text-nexus-text"
                }`}
              >
                多模型流式对话试验场
              </button>
              <button
                type="button"
                onClick={() => setPlaygroundSub("tasks")}
                className={`rounded-md px-3 py-1.5 font-medium transition ${
                  playgroundSub === "tasks"
                    ? "bg-nexus-surface text-sky-400 shadow-sm"
                    : "text-nexus-muted hover:text-nexus-text"
                }`}
              >
                多模态任务与历史产物（{tasks.length}）
              </button>
            </div>

            {gwOverview && (
              <div className="text-xs text-nexus-muted">
                当前网关路由策略：
                <strong className="text-sky-400">
                  {ROUTING_STRATEGY_INFO[gwOverview.config.routing_strategy].name}
                </strong>
              </div>
            )}
          </div>

          {playgroundSub === "chat" ? (
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
              {/* 参数配置侧栏 */}
              <div className="nexus-card p-5 space-y-4 xl:col-span-4">
                <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
                  <Sparkles className="h-4 w-4 text-sky-400" />
                  推理模型与采样参数
                </div>

                <div>
                  <label className="mb-1 block text-xs text-nexus-secondary">
                    目标模型（来自 /v1/models）
                  </label>
                  <select
                    value={selectedModel}
                    onChange={(e) => setSelectedModel(e.target.value)}
                    className="nexus-select font-mono text-xs"
                  >
                    {models.length === 0 && (
                      <option value="nexus-qwen2.5-14b">nexus-qwen2.5-14b</option>
                    )}
                    {models.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.id}
                        {m.backend_gpu ? ` (${m.backend_gpu})` : ""}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1">
                  <div className="flex justify-between text-xs">
                    <span className="text-nexus-secondary">采样温度</span>
                    <span className="font-mono text-sky-400">
                      {temperature.toFixed(2)}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={1.5}
                    step={0.05}
                    value={temperature}
                    onChange={(e) => setTemperature(Number(e.target.value))}
                    className="w-full accent-sky-500"
                  />
                </div>

                <div className="space-y-1">
                  <div className="flex justify-between text-xs">
                    <span className="text-nexus-secondary">最大输出词元数</span>
                    <span className="font-mono text-nexus-text">{maxTokens}</span>
                  </div>
                  <input
                    type="range"
                    min={64}
                    max={2048}
                    step={64}
                    value={maxTokens}
                    onChange={(e) => setMaxTokens(Number(e.target.value))}
                    className="w-full accent-sky-500"
                  />
                </div>

                <div className="border-t border-nexus-border pt-3 space-y-2">
                  <div className="text-xs font-medium text-nexus-secondary">
                    一键测试提示词
                  </div>
                  {[
                    "请简述星穹算力台多账号并发抢卡与显存防爆的原理。",
                    "用 Python 写一段检测 PyTorch 显卡显存占用的精简脚本。",
                    "对比最低延迟与最低算力成本两种网关路由策略的适用场景。"
                  ].map((sample) => (
                    <button
                      key={sample}
                      type="button"
                      onClick={() => setChatInput(sample)}
                      className="w-full rounded-lg border border-nexus-border bg-nexus-elevated/60 px-3 py-2 text-left text-[11px] text-nexus-secondary hover:border-sky-500/40 hover:text-nexus-text transition"
                    >
                      {sample}
                    </button>
                  ))}
                </div>
              </div>

              {/* 实时流式对话主窗口 */}
              <div className="nexus-card flex h-[520px] flex-col overflow-hidden xl:col-span-8">
                <div className="flex items-center justify-between border-b border-nexus-border px-4 py-3 text-xs">
                  <span className="font-semibold text-nexus-text">
                    实时流式推理对话（POST /v1/chat/completions · stream=true）
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setChatTurns([
                        {
                          role: "assistant",
                          content: "对话上下文已清空，请随时输入新的测试问题。"
                        }
                      ])
                    }
                    className="text-nexus-muted hover:text-nexus-text"
                  >
                    清空对话
                  </button>
                </div>

                <div className="flex-1 space-y-3 overflow-y-auto p-4">
                  {chatTurns.map((turn, idx) => (
                    <div
                      key={idx}
                      className={`flex ${
                        turn.role === "user" ? "justify-end" : "justify-start"
                      }`}
                    >
                      <div
                        className={`max-w-[85%] rounded-2xl px-4 py-3 text-xs leading-relaxed whitespace-pre-wrap ${
                          turn.role === "user"
                            ? "bg-gradient-to-r from-sky-500 to-indigo-500 text-white"
                            : "border border-nexus-border bg-nexus-elevated text-nexus-text"
                        }`}
                      >
                        {turn.content || (streaming ? "正在流式生成中..." : "")}
                        {turn.meta && (
                          <div className="mt-2 border-t border-nexus-border/60 pt-1.5 font-mono text-[10px] text-nexus-muted">
                            路由节点：{String(turn.meta.node_id ?? "—")} · 策略：
                            {String(turn.meta.routing_strategy ?? "—")} · 延迟：
                            {String(turn.meta.latency_ms ?? "—")} 毫秒
                          </div>
                        )}
                      </div>
                    </div>
                  ))}
                  <div ref={chatEndRef} />
                </div>

                <form
                  onSubmit={handleSendChat}
                  className="flex items-center gap-2 border-t border-nexus-border bg-nexus-surface p-3"
                >
                  <input
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    placeholder="输入测试消息，回车发送流式对话请求..."
                    className="nexus-input flex-1"
                  />
                  {streaming ? (
                    <button
                      type="button"
                      onClick={() => abortRef.current?.abort()}
                      className="nexus-btn-danger"
                    >
                      <StopCircle className="h-4 w-4" />
                      停止
                    </button>
                  ) : (
                    <button type="submit" className="nexus-btn-primary">
                      <Send className="h-4 w-4" />
                      流式发送
                    </button>
                  )}
                </form>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
              <form
                onSubmit={handleSubmitTask}
                className="nexus-card p-5 space-y-4 xl:col-span-5"
              >
                <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
                  <ImageIcon className="h-4 w-4 text-indigo-400" />
                  提交多模态任务（自动归档产物）
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs text-nexus-secondary">
                      任务类型
                    </label>
                    <select
                      value={taskType}
                      onChange={(e) => {
                        const t = e.target.value as typeof taskType;
                        setTaskType(t);
                        setTaskModel(
                          t === "image"
                            ? "flux-schnell-fp8"
                            : t === "video"
                            ? "wan2.1-i2v-14b"
                            : t === "audio"
                            ? "whisper-large-v3-turbo"
                            : "nexus-qwen2.5-coder"
                        );
                      }}
                      className="nexus-select text-xs"
                    >
                      <option value="image">视觉绘图生成</option>
                      <option value="video">短视频渲染</option>
                      <option value="audio">语音转写与合成</option>
                      <option value="code">代码辅助推理</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-nexus-secondary">
                      目标模型
                    </label>
                    <input
                      value={taskModel}
                      onChange={(e) => setTaskModel(e.target.value)}
                      className="nexus-input font-mono text-xs"
                    />
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs text-nexus-secondary">
                    任务提示词 / 输入内容
                  </label>
                  <textarea
                    rows={4}
                    value={taskPrompt}
                    onChange={(e) => setTaskPrompt(e.target.value)}
                    className="nexus-input text-xs"
                  />
                </div>
                <button
                  type="submit"
                  disabled={submittingTask}
                  className="nexus-btn-primary w-full"
                >
                  {submittingTask ? "正在调度算力节点渲染..." : "提交多模态任务"}
                </button>
              </form>

              <div className="nexus-card p-5 space-y-3 xl:col-span-7">
                <h3 className="text-sm font-semibold text-nexus-text">
                  试验场历史产物归档（{tasks.length}）
                </h3>
                <div className="max-h-[460px] space-y-3 overflow-y-auto pr-1">
                  {tasks.length === 0 ? (
                    <div className="py-10 text-center text-xs text-nexus-muted">
                      暂无试验场任务产物，在左侧提交一次生图或语音任务即可查看归档卡片。
                    </div>
                  ) : (
                    tasks.map((t) => {
                      const previewUri =
                        typeof t.artifact_meta?.preview_data_uri === "string"
                          ? t.artifact_meta.preview_data_uri
                          : null;
                      return (
                        <div
                          key={t.id}
                          className="rounded-xl border border-nexus-border bg-nexus-elevated/45 p-3.5 text-xs space-y-2"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <StatusBadge tone="info" label={t.task_type} />
                              <span className="font-mono font-medium text-nexus-text">
                                {t.model}
                              </span>
                            </div>
                            <span className="font-mono text-[11px] text-nexus-muted">
                              {formatShortTime(t.created_at)}
                            </span>
                          </div>
                          <div className="text-nexus-secondary">
                            提示词：{t.prompt}
                          </div>
                          <div className="text-nexus-muted">{t.output_text}</div>
                          {previewUri && (
                            <img
                              src={previewUri}
                              alt="试验场生成预览产物"
                              className="mt-2 max-h-44 rounded-lg border border-nexus-border"
                            />
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ======================== 分区 2：5 种路由策略、熔断监控与密钥治理 ======================== */}
      {sectionTab === "gateway" && (
        <div className="space-y-6">
          {/* 5 种路由策略选择与熔断参数 */}
          {gwOverview && (
            <section className="nexus-card p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
                  <Network className="h-4 w-4 text-sky-400" />
                  五种智能路由调度策略与熔断参数
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleResetCircuitBreakers()}
                    className="nexus-btn-secondary text-xs"
                  >
                    <RotateCcw className="h-3.5 w-3.5 text-amber-400" />
                    复位全部熔断器
                  </button>
                  <button
                    type="button"
                    disabled={savingConfig}
                    onClick={() => void handleSaveGatewayConfig()}
                    className="nexus-btn-primary text-xs"
                  >
                    {savingConfig ? "保存中..." : "保存路由配置"}
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
                {STRATEGIES.map((st) => {
                  const selected = gwOverview.config.routing_strategy === st;
                  const info = ROUTING_STRATEGY_INFO[st];
                  return (
                    <button
                      key={st}
                      type="button"
                      onClick={() => {
                        setGwOverview({
                          ...gwOverview,
                          config: {
                            ...gwOverview.config,
                            routing_strategy: st
                          }
                        });
                        void handleSaveGatewayConfig(st);
                      }}
                      className={`rounded-xl border p-3.5 text-left transition ${
                        selected
                          ? "border-sky-500 bg-sky-500/12 ring-1 ring-sky-500/30"
                          : "border-nexus-border bg-nexus-elevated/45 hover:border-nexus-border-strong"
                      }`}
                    >
                      <div className="text-xs font-semibold text-nexus-text">
                        {info.name}
                      </div>
                      <p className="mt-1.5 text-[11px] leading-relaxed text-nexus-muted">
                        {info.desc}
                      </p>
                    </button>
                  );
                })}
              </div>

              <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                <div>
                  <label className="mb-1 block text-xs text-nexus-secondary">
                    连续失败熔断阈值（次）
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={gwOverview.config.circuit_breaker_threshold}
                    onChange={(e) =>
                      setGwOverview({
                        ...gwOverview,
                        config: {
                          ...gwOverview.config,
                          circuit_breaker_threshold: Number(e.target.value)
                        }
                      })
                    }
                    className="nexus-input font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-nexus-secondary">
                    熔断冷却恢复时间（秒）
                  </label>
                  <input
                    type="number"
                    min={5}
                    max={600}
                    value={gwOverview.config.circuit_breaker_cooldown_seconds}
                    onChange={(e) =>
                      setGwOverview({
                        ...gwOverview,
                        config: {
                          ...gwOverview.config,
                          circuit_breaker_cooldown_seconds: Number(e.target.value)
                        }
                      })
                    }
                    className="nexus-input font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-nexus-secondary">
                    异常切换最大重试次数
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={5}
                    value={gwOverview.config.max_retries}
                    onChange={(e) =>
                      setGwOverview({
                        ...gwOverview,
                        config: {
                          ...gwOverview.config,
                          max_retries: Number(e.target.value)
                        }
                      })
                    }
                    className="nexus-input font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-nexus-secondary">
                    单次转发超时上限（秒）
                  </label>
                  <input
                    type="number"
                    min={5}
                    max={300}
                    value={gwOverview.config.timeout_seconds}
                    onChange={(e) =>
                      setGwOverview({
                        ...gwOverview,
                        config: {
                          ...gwOverview.config,
                          timeout_seconds: Number(e.target.value)
                        }
                      })
                    }
                    className="nexus-input font-mono text-xs"
                  />
                </div>
              </div>

              {/* 节点熔断健康状态表 */}
              <div className="border-t border-nexus-border pt-4">
                <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-nexus-secondary">
                  <Activity className="h-3.5 w-3.5 text-emerald-400" />
                  实时节点熔断器状态（{gwOverview.circuit_breakers.length}）
                </div>
                <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
                  {gwOverview.circuit_breakers.map((cb) => {
                    const failCount = cb.failure_count ?? cb.failures ?? 0;
                    const tone =
                      cb.state === "closed"
                        ? "success"
                        : cb.state === "half_open"
                        ? "warning"
                        : "danger";
                    const label =
                      cb.state === "closed"
                        ? "正常闭合"
                        : cb.state === "half_open"
                        ? "半开试探"
                        : "熔断隔离中";
                    return (
                      <div
                        key={cb.node_id}
                        className="flex items-center justify-between rounded-xl border border-nexus-border bg-nexus-elevated/55 px-3 py-2.5 text-xs"
                      >
                        <div className="min-w-0">
                          <div className="truncate font-medium text-nexus-text">
                            {cb.node_name || cb.node_id}
                          </div>
                          <div className="font-mono text-[11px] text-nexus-muted">
                            失败 {failCount} 次 · 成功 {cb.success_count ?? 0} 次
                            {cb.avg_latency_ms ? ` · ${cb.avg_latency_ms}ms` : ""}
                          </div>
                        </div>
                        <StatusBadge tone={tone} label={label} />
                      </div>
                    );
                  })}
                </div>
              </div>
            </section>
          )}

          {/* 接口密钥签发与吊销列表 */}
          <section className="nexus-card p-5 space-y-4">
            <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
              <KeyRound className="h-4 w-4 text-amber-400" />
              统一网关接口密钥治理（仅存不可逆摘要，支持权限与每分钟限速）
            </div>

            <form
              onSubmit={handleIssueKey}
              className="grid grid-cols-1 gap-3 rounded-xl border border-nexus-border bg-nexus-elevated/50 p-4 md:grid-cols-12 md:items-end"
            >
              <div className="md:col-span-4">
                <label className="mb-1 block text-xs text-nexus-secondary">
                  密钥名称
                </label>
                <input
                  value={newKeyName}
                  onChange={(e) => setNewKeyName(e.target.value)}
                  placeholder="例如：代码智能体专用密钥"
                  className="nexus-input text-xs"
                />
              </div>
              <div className="md:col-span-2">
                <label className="mb-1 block text-xs text-nexus-secondary">
                  每分钟限速
                </label>
                <input
                  type="number"
                  min={1}
                  max={6000}
                  value={newKeyRpm}
                  onChange={(e) => setNewKeyRpm(Number(e.target.value))}
                  className="nexus-input font-mono text-xs"
                />
              </div>
              <div className="md:col-span-4">
                <label className="mb-1 block text-xs text-nexus-secondary">
                  允许访问范围
                </label>
                <div className="flex flex-wrap gap-2 py-1.5 text-xs">
                  {(
                    [
                      ["chat", "对话接口"],
                      ["messages", "消息接口"],
                      ["mcp", "智能体协议"]
                    ] as const
                  ).map(([scope, label]) => (
                    <label key={scope} className="inline-flex items-center gap-1">
                      <input
                        type="checkbox"
                        checked={newKeyScopes.includes(scope)}
                        onChange={() =>
                          setNewKeyScopes((prev) =>
                            prev.includes(scope)
                              ? prev.filter((x) => x !== scope)
                              : [...prev, scope]
                          )
                        }
                        className="accent-sky-500"
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </div>
              <div className="md:col-span-2">
                <button type="submit" className="nexus-btn-primary w-full text-xs">
                  <Plus className="h-3.5 w-3.5" />
                  签发密钥
                </button>
              </div>
            </form>

            <div className="overflow-x-auto">
              <table className="w-full min-w-[600px] text-left text-xs">
                <thead>
                  <tr className="border-b border-nexus-border text-nexus-muted">
                    <th className="pb-2.5 font-medium">名称</th>
                    <th className="pb-2.5 font-medium">前缀掩码</th>
                    <th className="pb-2.5 font-medium">授权范围与限速</th>
                    <th className="pb-2.5 font-medium">状态</th>
                    <th className="pb-2.5 text-right font-medium">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-nexus-border">
                  {keys.map((k) => (
                    <tr key={k.id}>
                      <td className="py-2.5 font-medium text-nexus-text">
                        {k.name}
                      </td>
                      <td className="py-2.5 font-mono">
                        <MaskedText value={k.key_prefix} kind="key" />
                      </td>
                      <td className="py-2.5 text-nexus-secondary">
                        {k.scopes.join(" / ")} · {k.rate_limit_rpm} 次/分
                      </td>
                      <td className="py-2.5">
                        <StatusBadge
                          tone={k.enabled ? "success" : "neutral"}
                          label={k.enabled ? "已启用" : "已停用"}
                        />
                      </td>
                      <td className="py-2.5 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => void handleToggleKey(k)}
                            className="rounded-md border border-nexus-border bg-nexus-elevated px-2 py-1 text-[11px] text-nexus-secondary hover:text-nexus-text"
                          >
                            <Power className="inline h-3 w-3 mr-1" />
                            {k.enabled ? "停用" : "启用"}
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleDeleteKey(k)}
                            className="rounded-md p-1.5 text-nexus-muted hover:bg-rose-500/15 hover:text-rose-400"
                            title="吊销密钥"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {keys.length === 0 && (
                    <tr>
                      <td
                        colSpan={5}
                        className="py-6 text-center text-xs text-nexus-muted"
                      >
                        暂未签发外部网关密钥（本网页试验场已自动复用管理员会话令牌）
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {/* 近期网关请求计量日志 */}
          {gwOverview && gwOverview.recent_requests.length > 0 && (
            <section className="nexus-card p-5 space-y-3">
              <h3 className="text-sm font-semibold text-nexus-text">
                近期网关请求计量明细（最新 {gwOverview.recent_requests.length} 条）
              </h3>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[640px] text-left text-xs">
                  <thead>
                    <tr className="border-b border-nexus-border text-nexus-muted">
                      <th className="pb-2">时间</th>
                      <th className="pb-2">协议与模型</th>
                      <th className="pb-2">调度策略与节点</th>
                      <th className="pb-2">词元计量</th>
                      <th className="pb-2 text-right">延迟与状态</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-nexus-border font-mono text-[11px]">
                    {gwOverview.recent_requests.slice(0, 12).map((req) => (
                      <tr key={req.id}>
                        <td className="py-2 text-nexus-muted">
                          {formatShortTime(req.created_at)}
                        </td>
                        <td className="py-2 text-nexus-text">
                          {req.protocol} · {req.model}
                        </td>
                        <td className="py-2 text-nexus-secondary">
                          {req.routing_strategy} → {req.node_id || "自动"}
                        </td>
                        <td className="py-2 text-nexus-secondary">
                          入 {req.prompt_tokens} / 出 {req.completion_tokens}
                        </td>
                        <td className="py-2 text-right">
                          <span
                            className={
                              req.status_code < 400
                                ? "text-emerald-400"
                                : "text-rose-400"
                            }
                          >
                            {req.status_code} · {req.latency_ms}ms
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>
      )}

      {/* ======================== 分区 3：原生智能体协议（/mcp）一键接入 ======================== */}
      {sectionTab === "mcp" && (
        <section className="nexus-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-cyan-500/15 text-cyan-400">
                <Bot className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-sm font-semibold text-nexus-text">
                  原生智能体协议服务端（Streamable HTTP JSON-RPC 2.0）
                </h3>
                <p className="text-xs text-nexus-muted">
                  一行配置即可让各类编程智能体直接查询算力池、触发抢卡、执行远端代码与释放显卡。
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={probingMcp}
                onClick={() => void handleProbeMcp()}
                className="nexus-btn-primary text-xs"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${probingMcp ? "animate-spin" : ""}`}
                />
                实测 /mcp 工具握手
              </button>
              {mcpSnippet && (
                <button
                  type="button"
                  onClick={() =>
                    void copyWithFeedback(
                      "mcp_json",
                      JSON.stringify(mcpSnippet.config_json, null, 2)
                    )
                  }
                  className="nexus-btn-secondary text-xs"
                >
                  {copiedId === "mcp_json" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-400" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                  一键复制接入配置
                </button>
              )}
            </div>
          </div>

          {mcpSnippet && (
            <div className="space-y-3">
              <div className="rounded-xl border border-sky-500/30 bg-sky-500/10 p-3.5 text-xs text-sky-700 dark:text-sky-200">
                {mcpSnippet.instructions}（接口路径：{mcpSnippet.endpoint} · 内置{" "}
                {mcpSnippet.tools_count} 项算力控制工具）
              </div>
              <pre className="overflow-x-auto rounded-xl border border-nexus-border bg-[#070b12] p-4 font-mono text-xs text-cyan-200">
                {JSON.stringify(mcpSnippet.config_json, null, 2)}
              </pre>
            </div>
          )}

          {mcpProbeTools.length > 0 && (
            <div className="space-y-2 border-t border-nexus-border pt-4">
              <div className="text-xs font-semibold text-emerald-400">
                实测返回可用智能体工具清单（共 {mcpProbeTools.length} 个）：
              </div>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                {mcpProbeTools.map((tool) => (
                  <div
                    key={tool.name}
                    className="rounded-xl border border-nexus-border bg-nexus-elevated/55 p-3 text-xs"
                  >
                    <div className="font-mono font-semibold text-sky-400">
                      {tool.name}
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-nexus-muted">
                      {tool.description || "星穹内置算力池智能体工具"}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      {/* 弹窗：新签发密钥一次性明文展示 */}
      <Modal
        open={Boolean(issuedKeyModal)}
        onClose={() => setIssuedKeyModal(null)}
        title="接口密钥签发成功"
        subtitle="安全提醒：以下明文仅在本次弹窗中展示一次，关闭后系统无法再次找回"
        size="sm"
        footer={
          <button
            type="button"
            onClick={() => setIssuedKeyModal(null)}
            className="nexus-btn-primary"
          >
            我已妥善保存
          </button>
        }
      >
        {issuedKeyModal && (
          <div className="space-y-3 text-xs">
            <div className="rounded-xl border border-amber-500/35 bg-amber-500/10 p-3 text-amber-700 dark:text-amber-200">
              {issuedKeyModal.notice}
            </div>
            <div className="break-all rounded-xl border border-nexus-border bg-[#070b12] p-3.5 font-mono text-xs text-emerald-300">
              {issuedKeyModal.api_key}
            </div>
            <button
              type="button"
              onClick={() =>
                void copyWithFeedback("issued_key", issuedKeyModal.api_key)
              }
              className="nexus-btn-secondary w-full"
            >
              {copiedId === "issued_key" ? (
                <Check className="h-4 w-4 text-emerald-400" />
              ) : (
                <Copy className="h-4 w-4" />
              )}
              一键复制完整密钥明文
            </button>
          </div>
        )}
      </Modal>
    </div>
  );
}
