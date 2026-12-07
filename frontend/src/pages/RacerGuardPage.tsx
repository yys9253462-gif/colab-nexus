// 页面三：并发抢卡与成本守卫台（多账号聚合竞速、SSE 实时抢卡终端、成本守卫熔断策略与立即巡检）
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Zap,
  ShieldCheck,
  Radio,
  ArrowUp,
  ArrowDown,
  Play,
  Square,
  Trash2,
  Pause,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  Sliders,
  TerminalSquare
} from "lucide-react";
import { apiRequest, buildSseUrl } from "../lib/api";
import { useApp } from "../context/AppContext";
import { formatShortTime } from "../lib/format";
import { EmptyState, StatusBadge } from "../components/UiPrimitives";
import type {
  AccountOut,
  AccountsListResponse,
  GuardEvaluateResponse,
  GuardPolicyOut,
  RacerLogItem,
  RacerTaskOut,
  RacerTasksResponse
} from "../types/api";
import { ACCOUNT_STATUS_LABELS, TIER_LABELS } from "../types/api";

const ALL_GPU_TIERS = [
  "G4-Blackwell-96GB",
  "A100/H100-80GB",
  "A100-40GB",
  "L4",
  "T4"
];

// 需要触发任务列表与全局顶栏摘要刷新的终态事件类型集合（严格对齐 backend/app/services/racer.py）
const TERMINAL_REFRESH_EVENTS = new Set([
  "winner_locked",
  "task_succeeded",
  "task_failed",
  "task_cancelled",
  "won",
  "task_finished",
  "failed",
  "cancelled"
]);

// 基于四元组键对事件流日志去重，防止 SSE 推送与同步返回日志重复打印
function mergeUniqueStreamLogs(
  prev: RacerLogItem[],
  incoming: RacerLogItem[]
): RacerLogItem[] {
  const seen = new Set(
    prev.map(
      (item) =>
        `${item.task_id ?? ""}|${item.type ?? ""}|${item.timestamp ?? ""}|${item.message}`
    )
  );
  const next = [...prev];
  for (const item of incoming) {
    const key = `${item.task_id ?? ""}|${item.type ?? ""}|${item.timestamp ?? ""}|${item.message}`;
    if (!seen.has(key)) {
      seen.add(key);
      next.push(item);
    }
  }
  return next.slice(-150);
}

const TASK_STATUS_MAP: Record<
  RacerTaskOut["status"],
  { label: string; tone: "info" | "success" | "danger" | "warning" | "neutral" }
> = {
  pending: { label: "排队中", tone: "neutral" },
  running: { label: "并发抢卡中", tone: "info" },
  succeeded: { label: "已锁卡成功", tone: "success" },
  failed: { label: "未抢到显卡", tone: "danger" },
  cancelled: { label: "已人工取消", tone: "warning" }
};

export function RacerGuardPage() {
  const { mode, openNodeInWorkbench, refreshGlobal, pushToast } = useApp();

  const [accounts, setAccounts] = useState<AccountOut[]>([]);
  const [tasks, setTasks] = useState<RacerTaskOut[]>([]);
  const [policy, setPolicy] = useState<GuardPolicyOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [savingPolicy, setSavingPolicy] = useState(false);
  const [evaluating, setEvaluating] = useState(false);
  const [lastEvalSummary, setLastEvalSummary] =
    useState<GuardEvaluateResponse | null>(null);

  // 抢卡任务表单
  const [taskName, setTaskName] = useState("多号并发抢占高显存主力卡");
  const [selectedAccountIds, setSelectedAccountIds] = useState<string[]>([]);
  const [gpuPriority, setGpuPriority] = useState<string[]>([
    "A100-40GB",
    "L4",
    "T4"
  ]);
  const [antiDowngrade, setAntiDowngrade] = useState(true);
  const [minVramGb, setMinVramGb] = useState(24);
  const [maxAttempts, setMaxAttempts] = useState(5);
  const [intervalSeconds, setIntervalSeconds] = useState(0.5);
  const [executeSync, setExecuteSync] = useState(false);
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);

  // 实时 SSE 日志终端状态
  const [sseConnected, setSseConnected] = useState(false);
  const [ssePaused, setSsePaused] = useState(false);
  const [streamLogs, setStreamLogs] = useState<RacerLogItem[]>([]);
  const [sseReconnectSeq, setSseReconnectSeq] = useState(0);
  const logBoxRef = useRef<HTMLDivElement>(null);
  const ssePausedRef = useRef(false);

  useEffect(() => {
    ssePausedRef.current = ssePaused;
  }, [ssePaused]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [accRes, taskRes, guardRes] = await Promise.allSettled([
        apiRequest<AccountsListResponse>("/api/accounts"),
        apiRequest<RacerTasksResponse>("/api/racer/tasks"),
        apiRequest<GuardPolicyOut>("/api/guard/policy")
      ]);
      if (accRes.status === "fulfilled") {
        setAccounts(accRes.value.items || []);
      }
      if (taskRes.status === "fulfilled") {
        setTasks(taskRes.value.items || []);
      }
      if (guardRes.status === "fulfilled") {
        setPolicy(guardRes.value);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll, mode]);

  // 真实订阅 /api/racer/stream SSE 事件流
  useEffect(() => {
    const url = buildSseUrl("/api/racer/stream");
    const es = new EventSource(url);

    const pushLogEvent = (rawData: string) => {
      if (ssePausedRef.current) return;
      try {
        const parsed = JSON.parse(rawData) as RacerLogItem;
        if (parsed && typeof parsed.message === "string") {
          setStreamLogs((prev) => mergeUniqueStreamLogs(prev, [parsed]));
          if (parsed.type && TERMINAL_REFRESH_EVENTS.has(parsed.type)) {
            void loadAll();
            void refreshGlobal();
          }
          return;
        }
      } catch {
        // 非结构化纯文本事件兜底
      }
      if (rawData.trim()) {
        setStreamLogs((prev) => [
          ...prev.slice(-149),
          {
            type: "info",
            message: rawData,
            timestamp: new Date().toISOString()
          }
        ]);
      }
    };

    es.onopen = () => {
      setSseConnected(true);
    };
    es.onerror = () => {
      setSseConnected(false);
    };
    es.onmessage = (evt) => pushLogEvent(evt.data);
    es.addEventListener("racer_log", (evt) => {
      pushLogEvent((evt as MessageEvent).data);
    });

    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [loadAll, refreshGlobal, sseReconnectSeq]);

  // 新日志到达时自动滚到底部
  useEffect(() => {
    if (!ssePaused && logBoxRef.current) {
      logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight;
    }
  }, [streamLogs, ssePaused]);

  const toggleAccountCheck = (id: string) => {
    setSelectedAccountIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const toggleGpuTier = (gpu: string) => {
    setGpuPriority((prev) => {
      if (prev.includes(gpu)) {
        if (prev.length <= 1) return prev;
        return prev.filter((x) => x !== gpu);
      }
      return [...prev, gpu];
    });
  };

  const moveGpuTier = (index: number, delta: -1 | 1) => {
    setGpuPriority((prev) => {
      const nextIdx = index + delta;
      if (nextIdx < 0 || nextIdx >= prev.length) return prev;
      const copy = [...prev];
      [copy[index], copy[nextIdx]] = [copy[nextIdx], copy[index]];
      return copy;
    });
  };

  const handleLaunchRace = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      const created = await apiRequest<RacerTaskOut>("/api/racer/tasks", {
        method: "POST",
        body: {
          name: taskName.trim() || "多账号并发竞速抢卡",
          account_ids: selectedAccountIds,
          gpu_priority: gpuPriority,
          min_vram_gb: antiDowngrade ? Number(minVramGb) : 4,
          max_attempts: Number(maxAttempts),
          interval_seconds: Number(intervalSeconds),
          auto_lock_holder: "racer-console",
          execute_sync: executeSync
        }
      });
      pushToast(
        "success",
        created.status === "succeeded"
          ? `抢卡任务「${created.name}」已成功锁卡：${created.winner_gpu_type}`
          : `并发竞速任务「${created.name}」已下发，请在实时终端查看探测进展`
      );
      if (executeSync && created.logs && created.logs.length > 0) {
        setStreamLogs((prev) => mergeUniqueStreamLogs(prev, created.logs));
      }
      setExpandedTaskId(created.id);
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "发起抢卡任务失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancelTask = async (taskId: string) => {
    try {
      await apiRequest<RacerTaskOut>(`/api/racer/tasks/${taskId}/cancel`, {
        method: "POST"
      });
      pushToast("info", "已向该抢卡任务发送取消信号");
      await loadAll();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "取消任务失败");
    }
  };

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!policy) return;
    setSavingPolicy(true);
    try {
      const updated = await apiRequest<GuardPolicyOut>("/api/guard/policy", {
        method: "PUT",
        body: {
          warm_pool_ttl_minutes: Number(policy.warm_pool_ttl_minutes),
          idle_shutdown_minutes: Number(policy.idle_shutdown_minutes),
          session_cu_limit: Number(policy.session_cu_limit),
          daily_cu_limit: Number(policy.daily_cu_limit),
          low_balance_threshold: Number(policy.low_balance_threshold),
          orphan_scan_interval_seconds: Number(
            policy.orphan_scan_interval_seconds
          ),
          auto_shutdown_enabled: policy.auto_shutdown_enabled,
          enforce_double_check_stop: policy.enforce_double_check_stop
        }
      });
      setPolicy(updated);
      pushToast("success", "成本守卫策略已持久化并即时生效");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "保存守卫策略失败");
    } finally {
      setSavingPolicy(false);
    }
  };

  const handleEvaluateNow = async () => {
    setEvaluating(true);
    try {
      const res = await apiRequest<GuardEvaluateResponse>("/api/guard/evaluate", {
        method: "POST"
      });
      setLastEvalSummary(res);
      pushToast(
        "success",
        `守卫巡检完成：核查 ${res.checked_nodes} 节点，停机 ${res.shutdown_nodes.length} 台，告警 ${res.alerts.length} 条`
      );
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "守卫巡检失败");
    } finally {
      setEvaluating(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* 页头 */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-nexus-text">
            并发抢卡与成本守卫台
          </h2>
          <p className="mt-1 text-xs text-nexus-muted">
            多账号并发竞速探测（先得即锁、多余卡自动释放、防隐形降级拦截与单号冷却隔离）+ 全自动成本熔断守卫。
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadAll()}
          className="nexus-btn-secondary self-start sm:self-auto"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          刷新任务与规则
        </button>
      </div>

      {/* 上半区：左发起竞速任务表单 + 右实时 SSE 抢卡滚动终端 */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        {/* 左侧：多账号并发竞速任务表单 */}
        <form
          onSubmit={handleLaunchRace}
          className="nexus-card p-5 space-y-4 xl:col-span-5"
        >
          <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
            <Zap className="h-4 w-4 text-amber-400" />
            新建多账号聚合竞速任务
          </div>

          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">任务名称</label>
            <input
              value={taskName}
              onChange={(e) => setTaskName(e.target.value)}
              className="nexus-input"
              placeholder="例如：抢占 A100 主力推理卡"
            />
          </div>

          {/* 多账号勾选列表 */}
          <div>
            <div className="mb-1.5 flex items-center justify-between text-xs">
              <span className="text-nexus-secondary">
                参与竞速账号（留空默认自动调度全部健康有余额算力号）
              </span>
              {selectedAccountIds.length > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedAccountIds([])}
                  className="text-sky-400 hover:underline"
                >
                  清空勾选
                </button>
              )}
            </div>
            <div className="max-h-36 space-y-1.5 overflow-y-auto rounded-xl border border-nexus-border bg-nexus-elevated/50 p-2">
              {accounts.map((acc) => {
                const checked = selectedAccountIds.includes(acc.id);
                const disabledLook =
                  acc.status === "frozen" || acc.role === "storage";
                return (
                  <label
                    key={acc.id}
                    className={`flex cursor-pointer items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs transition ${
                      checked
                        ? "bg-sky-500/15 text-nexus-text"
                        : "hover:bg-nexus-surface text-nexus-secondary"
                    } ${disabledLook ? "opacity-60" : ""}`}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleAccountCheck(acc.id)}
                        className="rounded border-nexus-border accent-sky-500"
                      />
                      <span className="truncate font-medium">{acc.alias}</span>
                      <span className="shrink-0 rounded bg-nexus-surface px-1.5 py-0.5 text-[10px] text-nexus-muted">
                        {TIER_LABELS[acc.tier]}
                      </span>
                    </div>
                    <span className="shrink-0 font-mono text-[11px] num-tabular">
                      {acc.cu_balance.toFixed(1)} 单位 · {ACCOUNT_STATUS_LABELS[acc.status]}
                    </span>
                  </label>
                );
              })}
              {accounts.length === 0 && (
                <div className="py-3 text-center text-xs text-nexus-muted">
                  暂无账号，请先在账号保险库添加账号
                </div>
              )}
            </div>
          </div>

          {/* 显卡档位优先级 */}
          <div>
            <label className="mb-1.5 block text-xs text-nexus-secondary">
              目标显卡档位优先级（按自上而下顺序优选）
            </label>
            <div className="mb-2 flex flex-wrap gap-1.5">
              {ALL_GPU_TIERS.map((gpu) => {
                const active = gpuPriority.includes(gpu);
                return (
                  <button
                    key={gpu}
                    type="button"
                    onClick={() => toggleGpuTier(gpu)}
                    className={`rounded-md border px-2 py-1 font-mono text-[11px] transition ${
                      active
                        ? "border-sky-500/45 bg-sky-500/15 text-sky-500 dark:text-sky-300"
                        : "border-nexus-border bg-nexus-elevated text-nexus-muted hover:text-nexus-text"
                    }`}
                  >
                    {active ? "✓ " : "+ "}
                    {gpu}
                  </button>
                );
              })}
            </div>
            <div className="space-y-1">
              {gpuPriority.map((gpu, idx) => (
                <div
                  key={gpu}
                  className="flex items-center justify-between rounded-lg border border-nexus-border bg-nexus-elevated/60 px-3 py-1.5 text-xs"
                >
                  <div className="flex items-center gap-2">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full bg-sky-500/20 font-mono text-[10px] font-semibold text-sky-400">
                      {idx + 1}
                    </span>
                    <span className="font-mono font-medium text-nexus-text">
                      {gpu}
                    </span>
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={idx === 0}
                      onClick={() => moveGpuTier(idx, -1)}
                      className="rounded p-1 text-nexus-muted hover:bg-nexus-surface hover:text-nexus-text disabled:opacity-30"
                      aria-label="提高优先级"
                    >
                      <ArrowUp className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={idx === gpuPriority.length - 1}
                      onClick={() => moveGpuTier(idx, 1)}
                      className="rounded p-1 text-nexus-muted hover:bg-nexus-surface hover:text-nexus-text disabled:opacity-30"
                      aria-label="降低优先级"
                    >
                      <ArrowDown className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* 最低显存防降级与重试间隔 */}
          <div className="rounded-xl border border-nexus-border bg-nexus-elevated/50 p-3 space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-xs font-medium text-nexus-text">
                  最低显存防隐形降级拦截
                </div>
                <div className="text-[11px] text-nexus-muted">
                  实测显存低于阈值自动释放并继续重试，绝不默默降级扣费
                </div>
              </div>
              <input
                type="checkbox"
                checked={antiDowngrade}
                onChange={(e) => setAntiDowngrade(e.target.checked)}
                className="h-4 w-4 accent-sky-500"
              />
            </div>

            {antiDowngrade && (
              <div className="space-y-1">
                <div className="flex justify-between text-xs">
                  <span className="text-nexus-muted">最低可用显存下限</span>
                  <span className="font-mono font-semibold text-sky-400">
                    {minVramGb} GB
                  </span>
                </div>
                <input
                  type="range"
                  min={8}
                  max={96}
                  step={4}
                  value={minVramGb}
                  onChange={(e) => setMinVramGb(Number(e.target.value))}
                  className="w-full accent-sky-500"
                />
              </div>
            )}

            <div className="grid grid-cols-2 gap-3 pt-1">
              <div>
                <label className="mb-1 block text-[11px] text-nexus-muted">
                  最大自动排队轮数
                </label>
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={maxAttempts}
                  onChange={(e) => setMaxAttempts(Number(e.target.value))}
                  className="nexus-input font-mono text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-nexus-muted">
                  排队探测间隔（秒）
                </label>
                <input
                  type="number"
                  min={0.1}
                  max={60}
                  step={0.1}
                  value={intervalSeconds}
                  onChange={(e) => setIntervalSeconds(Number(e.target.value))}
                  className="nexus-input font-mono text-xs"
                />
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs text-nexus-secondary">
              <input
                type="checkbox"
                checked={executeSync}
                onChange={(e) => setExecuteSync(e.target.checked)}
                className="accent-sky-500"
              />
              同步等待本轮竞速结果（关闭则后台异步执行并走实时事件流推送）
            </label>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="nexus-btn-primary w-full py-2.5"
          >
            <Play className="h-4 w-4" />
            {submitting ? "正在发起并发竞速探测..." : "立即启动并发竞速抢卡"}
          </button>
        </form>

        {/* 右侧：实时 SSE 抢卡日志滚动终端 + 任务记录 */}
        <div className="flex flex-col gap-5 xl:col-span-7">
          {/* 实时 SSE 日志终端 */}
          <div className="nexus-card flex flex-col overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-nexus-border px-4 py-3">
              <div className="flex items-center gap-2">
                <Radio
                  className={`h-4 w-4 ${
                    sseConnected ? "text-emerald-400 animate-pulse" : "text-amber-400"
                  }`}
                />
                <span className="text-sm font-semibold text-nexus-text">
                  实时抢卡事件流终端
                </span>
                <StatusBadge
                  tone={sseConnected ? "success" : "warning"}
                  label={sseConnected ? "实时流已连接" : "重连等待中"}
                  pulse={sseConnected}
                />
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setSsePaused((v) => !v)}
                  className="nexus-btn-secondary px-2.5 py-1 text-xs"
                >
                  {ssePaused ? (
                    <>
                      <Play className="h-3 w-3" />
                      恢复滚动
                    </>
                  ) : (
                    <>
                      <Pause className="h-3 w-3" />
                      暂停
                    </>
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => setSseReconnectSeq((n) => n + 1)}
                  className="nexus-btn-secondary px-2.5 py-1 text-xs"
                >
                  重连
                </button>
                <button
                  type="button"
                  onClick={() => setStreamLogs([])}
                  className="nexus-btn-secondary px-2.5 py-1 text-xs"
                >
                  <Trash2 className="h-3 w-3" />
                  清屏
                </button>
              </div>
            </div>

            <div
              ref={logBoxRef}
              className="h-64 overflow-y-auto bg-[#070b12] p-4 font-mono text-xs leading-relaxed text-slate-200"
            >
              {streamLogs.length === 0 ? (
                <div className="text-slate-500">
                  [系统就绪] 已订阅星穹实时抢卡事件流（/api/racer/stream）。点击左侧「立即启动并发竞速抢卡」后，将在此实时滚动展示各账号探测、防降级校验、冷却隔离与锁卡日志...
                </div>
              ) : (
                streamLogs.map((log, i) => {
                  const color =
                    log.type === "winner_locked" ||
                    log.type === "task_succeeded" ||
                    log.type === "won" ||
                    log.level === "success"
                      ? "text-emerald-400"
                      : log.type === "downgrade_rejected" ||
                        log.type === "account_cooldown_skip" ||
                        log.type === "cooldown_skip" ||
                        log.type === "account_skipped" ||
                        log.type === "task_cancelled" ||
                        log.level === "warn"
                      ? "text-amber-300"
                      : log.type === "task_failed" ||
                        log.type === "error" ||
                        log.level === "error"
                      ? "text-rose-400"
                      : "text-sky-300";
                  return (
                    <div key={i} className="mb-1 flex gap-2">
                      <span className="shrink-0 text-slate-500">
                        [{formatShortTime(log.timestamp)}]
                      </span>
                      <span className={color}>{log.message}</span>
                    </div>
                  );
                })
              )}
            </div>
          </div>

          {/* 历史与活动竞速任务表 */}
          <div className="nexus-card p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-nexus-text">
                抢卡任务记录与竞争统计（共 {tasks.length} 次）
              </h3>
            </div>

            {tasks.length === 0 ? (
              <EmptyState
                icon={<Zap className="h-5 w-5" />}
                title="尚无抢卡记录"
                description="填写左侧参数发起多账号并发竞速后，所有胜出卡型、防降级拦截与多余卡自动释放统计都会留痕。"
              />
            ) : (
              <div className="space-y-2.5 max-h-80 overflow-y-auto pr-1">
                {tasks.map((task) => {
                  const meta = TASK_STATUS_MAP[task.status];
                  const expanded = expandedTaskId === task.id;
                  return (
                    <div
                      key={task.id}
                      className="rounded-xl border border-nexus-border bg-nexus-elevated/45 p-3.5 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-nexus-text">
                            {task.name}
                          </span>
                          <StatusBadge
                            tone={meta.tone}
                            label={meta.label}
                            pulse={task.status === "running"}
                          />
                          <span className="font-mono text-[11px] text-nexus-muted">
                            最低显存 {task.min_vram_gb} GB
                          </span>
                        </div>
                        <div className="flex items-center gap-1.5">
                          {task.winner_node_id && (
                            <button
                              type="button"
                              onClick={() => openNodeInWorkbench(task.winner_node_id!)}
                              className="inline-flex items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-1 text-[11px] text-emerald-500 dark:text-emerald-300"
                            >
                              <TerminalSquare className="h-3 w-3" />
                              打开胜出节点
                            </button>
                          )}
                          {(task.status === "running" || task.status === "pending") && (
                            <button
                              type="button"
                              onClick={() => void handleCancelTask(task.id)}
                              className="inline-flex items-center gap-1 rounded-md border border-rose-500/35 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-400"
                            >
                              <Square className="h-3 w-3" />
                              中止
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedTaskId(expanded ? null : task.id)
                            }
                            className="rounded-md border border-nexus-border bg-nexus-surface px-2 py-1 text-[11px] text-nexus-secondary"
                          >
                            {expanded ? "收起详情" : "详情日志"}
                          </button>
                        </div>
                      </div>

                      <div className="mt-2 flex flex-wrap gap-3 text-[11px] text-nexus-muted">
                        <span>
                          胜出显卡：
                          <strong className="font-mono text-nexus-text">
                            {task.winner_gpu_type
                              ? `${task.winner_gpu_type} (${task.winner_vram_gb ?? "?"} GB)`
                              : "未锁定"}
                          </strong>
                        </span>
                        <span>取消在途同伴：{task.cancelled_peers_count}</span>
                        <span>释放多余卡：{task.released_duplicates_count}</span>
                        <span>防降级拦截：{task.downgrade_rejections}</span>
                        <span>限流冷却跳过：{task.cooldown_skips}</span>
                      </div>

                      {expanded && (
                        <div className="mt-3 rounded-lg bg-[#080c14] p-2.5 font-mono text-[11px] text-slate-300 space-y-1 max-h-40 overflow-y-auto">
                          {(task.logs || []).length === 0 ? (
                            <div className="text-slate-500">该任务暂无详细日志条目</div>
                          ) : (
                            task.logs.map((lg, idx) => (
                              <div key={idx}>
                                <span className="text-slate-500">
                                  [{formatShortTime(lg.timestamp)}]{" "}
                                </span>
                                {lg.message}
                              </div>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 下半区：成本守卫规则卡片 */}
      <section className="nexus-card p-5 space-y-4">
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-400">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-nexus-text">
                多级成本守卫与防幽灵计费策略
              </h3>
              <p className="text-xs text-nexus-muted">
                控制热池保活交接时长、闲置自动停机阈值、单次/每日计算单元上限与低余额红线熔断。
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={evaluating}
              onClick={() => void handleEvaluateNow()}
              className="nexus-btn-secondary text-xs"
            >
              <Sliders className="h-3.5 w-3.5 text-sky-400" />
              {evaluating ? "正在执行巡检..." : "立即触发守卫巡检"}
            </button>
          </div>
        </div>

        {lastEvalSummary && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-700 dark:text-emerald-200">
            <span className="inline-flex items-center gap-1.5">
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              最近巡检（{formatShortTime(lastEvalSummary.evaluated_at)}）：共核查{" "}
              {lastEvalSummary.checked_nodes} 台节点，自动停机{" "}
              {lastEvalSummary.shutdown_nodes.length} 台，当前触发{" "}
              {lastEvalSummary.alerts.length} 条告警。
            </span>
          </div>
        )}

        {policy && (
          <form onSubmit={handleSavePolicy} className="space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">
                  热池保活交接时长（分钟）
                </label>
                <input
                  type="number"
                  min={1}
                  max={120}
                  value={policy.warm_pool_ttl_minutes}
                  onChange={(e) =>
                    setPolicy({
                      ...policy,
                      warm_pool_ttl_minutes: Number(e.target.value)
                    })
                  }
                  className="nexus-input font-mono"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">
                  闲置自动停机阈值（分钟）
                </label>
                <input
                  type="number"
                  min={1}
                  max={240}
                  value={policy.idle_shutdown_minutes}
                  onChange={(e) =>
                    setPolicy({
                      ...policy,
                      idle_shutdown_minutes: Number(e.target.value)
                    })
                  }
                  className="nexus-input font-mono"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">
                  单次会话计算单元上限
                </label>
                <input
                  type="number"
                  step="0.5"
                  min={1}
                  value={policy.session_cu_limit}
                  onChange={(e) =>
                    setPolicy({
                      ...policy,
                      session_cu_limit: Number(e.target.value)
                    })
                  }
                  className="nexus-input font-mono"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">
                  每日总计算单元熔断上限
                </label>
                <input
                  type="number"
                  step="1"
                  min={1}
                  value={policy.daily_cu_limit}
                  onChange={(e) =>
                    setPolicy({
                      ...policy,
                      daily_cu_limit: Number(e.target.value)
                    })
                  }
                  className="nexus-input font-mono"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">
                  低余额红线预警阈值（计算单元）
                </label>
                <input
                  type="number"
                  step="1"
                  min={0}
                  value={policy.low_balance_threshold}
                  onChange={(e) =>
                    setPolicy({
                      ...policy,
                      low_balance_threshold: Number(e.target.value)
                    })
                  }
                  className="nexus-input font-mono"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">
                  跨账号游离实例巡检间隔（秒）
                </label>
                <input
                  type="number"
                  min={15}
                  max={3600}
                  value={policy.orphan_scan_interval_seconds}
                  onChange={(e) =>
                    setPolicy({
                      ...policy,
                      orphan_scan_interval_seconds: Number(e.target.value)
                    })
                  }
                  className="nexus-input font-mono"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-nexus-border bg-nexus-elevated/55 px-4 py-3">
              <div className="flex flex-wrap items-center gap-5 text-xs">
                <label className="inline-flex cursor-pointer items-center gap-2 text-nexus-text">
                  <input
                    type="checkbox"
                    checked={policy.auto_shutdown_enabled}
                    onChange={(e) =>
                      setPolicy({
                        ...policy,
                        auto_shutdown_enabled: e.target.checked
                      })
                    }
                    className="h-4 w-4 accent-emerald-500"
                  />
                  启用闲置超限自动停机保护
                </label>

                <label className="inline-flex cursor-pointer items-center gap-2 text-nexus-text">
                  <input
                    type="checkbox"
                    checked={policy.enforce_double_check_stop}
                    onChange={(e) =>
                      setPolicy({
                        ...policy,
                        enforce_double_check_stop: e.target.checked
                      })
                    }
                    className="h-4 w-4 accent-emerald-500"
                  />
                  强制节点释放后执行二次停费核验
                </label>
              </div>

              <button
                type="submit"
                disabled={savingPolicy}
                className="nexus-btn-primary"
              >
                {savingPolicy ? "正在保存..." : "保存守卫规则"}
              </button>
            </div>

            {policy.active_alerts && policy.active_alerts.length > 0 && (
              <div className="space-y-1.5 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-200">
                <div className="flex items-center gap-1.5 font-semibold">
                  <AlertTriangle className="h-4 w-4 text-amber-400" />
                  当前活动守卫告警（{policy.active_alerts.length}）
                </div>
                {policy.active_alerts.map((a, idx) => (
                  <div key={idx} className="pl-5">
                    • {a.message}
                  </div>
                ))}
              </div>
            )}
          </form>
        )}
      </section>
    </div>
  );
}
