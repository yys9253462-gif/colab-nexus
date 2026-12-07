// 页面一：总览驾驶舱（聚合计算单元余额、燃烧速率、90 天过期预警、算力与显存实时趋势图、游离实例与忘关机告警条）
import React, { useCallback, useEffect, useState } from "react";
import {
  Coins,
  Flame,
  Clock3,
  Cpu,
  AlertTriangle,
  Radar,
  ShieldCheck,
  PowerOff,
  RefreshCw,
  ArrowUpRight,
  Zap,
  TerminalSquare
} from "lucide-react";
import { apiRequest } from "../lib/api";
import { useApp } from "../context/AppContext";
import {
  formatDurationSeconds,
  formatNum,
  formatShortTime
} from "../lib/format";
import {
  EmptyState,
  ProgressBar,
  StatusBadge
} from "../components/UiPrimitives";
import {
  HorizontalBarChart,
  TrendAreaChart
} from "../components/MiniCharts";
import type {
  AccountsListResponse,
  GuardEvaluateResponse,
  GuardPolicyOut,
  LedgerSummaryResponse,
  NodeOut,
  NodeReleaseResponse,
  OrphanScanResponse,
  PoolNodesResponse
} from "../types/api";
import { NODE_STATUS_LABELS } from "../types/api";

export function DashboardPage() {
  const {
    mode,
    setActivePage,
    openNodeInWorkbench,
    refreshGlobal,
    pushToast
  } = useApp();

  const [loading, setLoading] = useState(true);
  const [accountsRes, setAccountsRes] = useState<AccountsListResponse | null>(null);
  const [poolRes, setPoolRes] = useState<PoolNodesResponse | null>(null);
  const [ledgerRes, setLedgerRes] = useState<LedgerSummaryResponse | null>(null);
  const [guardPolicy, setGuardPolicy] = useState<GuardPolicyOut | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [acc, pool, ledger, guard] = await Promise.allSettled([
        apiRequest<AccountsListResponse>("/api/accounts"),
        apiRequest<PoolNodesResponse>("/api/pool/nodes"),
        apiRequest<LedgerSummaryResponse>("/api/ledger/summary?days=30"),
        apiRequest<GuardPolicyOut>("/api/guard/policy")
      ]);
      if (acc.status === "fulfilled") setAccountsRes(acc.value);
      if (pool.status === "fulfilled") setPoolRes(pool.value);
      if (ledger.status === "fulfilled") setLedgerRes(ledger.value);
      if (guard.status === "fulfilled") setGuardPolicy(guard.value);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "加载驾驶舱数据失败");
    } finally {
      setLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    void loadData();
  }, [loadData, mode]);

  const handleScanOrphans = async () => {
    setBusyAction("scan");
    try {
      const res = await apiRequest<OrphanScanResponse>("/api/pool/scan-orphans", {
        method: "POST"
      });
      pushToast(
        res.orphans_found.length > 0 ? "info" : "success",
        `${res.message}（巡检 ${res.scanned_accounts} 个账号，检出 ${res.orphans_found.length} 个游离实例）`
      );
      await Promise.all([loadData(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "游离实例扫描失败");
    } finally {
      setBusyAction(null);
    }
  };

  const handleEvaluateGuard = async () => {
    setBusyAction("guard");
    try {
      const res = await apiRequest<GuardEvaluateResponse>("/api/guard/evaluate", {
        method: "POST"
      });
      pushToast(
        "success",
        `成本守卫巡检完成：核查 ${res.checked_nodes} 个节点，自动停机 ${res.shutdown_nodes.length} 个，活动告警 ${res.alerts.length} 条`
      );
      await Promise.all([loadData(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "成本守卫巡检失败");
    } finally {
      setBusyAction(null);
    }
  };

  const handleQuickRelease = async (node: NodeOut) => {
    setBusyAction(`release-${node.id}`);
    try {
      const res = await apiRequest<NodeReleaseResponse>(
        `/api/pool/nodes/${node.id}/release`,
        {
          method: "POST",
          body: { force: true, reason: "驾驶舱告警条一键防忘关机释放" }
        }
      );
      pushToast(
        "success",
        `${node.name} 已安全释放（复核 ${res.verification_checks} 次确认停费，本次结算 ${formatNum(res.settled_cu, 2)} 计算单元）`
      );
      await Promise.all([loadData(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "一键释放节点失败");
    } finally {
      setBusyAction(null);
    }
  };

  const totalBalance =
    accountsRes?.summary?.total_cu_balance ?? ledgerRes?.total_cu_balance ?? 0;
  const burnRate =
    accountsRes?.summary?.total_burn_rate_per_hour ??
    ledgerRes?.burn_rate_per_hour ??
    0;
  const estHours =
    accountsRes?.summary?.estimated_hours_remaining ??
    ledgerRes?.estimated_hours_remaining ??
    (burnRate > 0 ? totalBalance / burnRate : null);
  const expiringSoon =
    accountsRes?.summary?.expiring_soon_cu ?? ledgerRes?.expiring_soon_cu ?? 0;

  const nodes = poolRes?.items ?? [];
  const stats = poolRes?.stats ?? {
    running: nodes.filter((n) => n.status === "running").length,
    warm: nodes.filter((n) => n.status === "warm").length,
    stopped: nodes.filter((n) => n.status === "stopped").length,
    orphan: nodes.filter((n) => n.status === "orphan").length,
    total_vram_gb: nodes.reduce((s, n) => s + n.vram_total_gb, 0),
    used_vram_gb: nodes.reduce((s, n) => s + n.vram_used_gb, 0)
  };

  // 需要关注的高危节点：游离实例、异常实例、或未锁且闲置较长的计费节点
  const idleThresholdSec = (guardPolicy?.idle_shutdown_minutes ?? 15) * 60 * 0.6;
  const warningNodes = nodes.filter(
    (n) =>
      n.status === "orphan" ||
      n.status === "error" ||
      ((n.status === "running" || n.status === "warm") &&
        n.cu_per_hour > 0 &&
        n.idle_seconds >= idleThresholdSec)
  );
  const activeAlerts = guardPolicy?.active_alerts ?? [];

  const trendData = (ledgerRes?.daily_trend ?? []).map((item) => ({
    label: item.date,
    value: item.cu_consumed,
    subLabel:
      item.duration_minutes !== undefined
        ? `累计运行 ${item.duration_minutes.toFixed(0)} 分钟`
        : undefined
  }));

  const nodeVramBars = nodes.map((n) => ({
    label: `${n.name} (${n.gpu_type})`,
    value: n.vram_used_gb,
    maxValue: n.vram_total_gb || 1,
    detail: `显存 ${n.vram_used_gb.toFixed(1)}/${n.vram_total_gb} GB · 负载 ${n.gpu_util_percent.toFixed(0)}%`,
    accent:
      n.status === "orphan"
        ? ("rose" as const)
        : n.vram_used_gb / (n.vram_total_gb || 1) > 0.8
        ? ("amber" as const)
        : ("sky" as const)
  }));

  const gpuCostBars = (ledgerRes?.by_gpu ?? []).map((item) => ({
    label: item.gpu_type,
    value: item.cu_consumed,
    detail: `${item.cu_consumed.toFixed(2)} 计算单元 · ${item.duration_minutes.toFixed(0)} 分钟`,
    accent: "indigo" as const
  }));

  return (
    <div className="space-y-6">
      {/* 顶部标题与快捷操作条 */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-nexus-text">
            星穹算力总览驾驶舱
          </h2>
          <p className="mt-1 text-xs text-nexus-muted">
            聚合多账号计算单元余额、实时燃烧续航、90 天批次过期预警与跨账号防忘关机巡检。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() => void handleScanOrphans()}
            className="nexus-btn-secondary"
          >
            <Radar
              className={`h-4 w-4 text-sky-400 ${
                busyAction === "scan" ? "animate-spin" : ""
              }`}
            />
            扫描游离实例
          </button>
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() => void handleEvaluateGuard()}
            className="nexus-btn-secondary"
          >
            <ShieldCheck className="h-4 w-4 text-emerald-400" />
            立即守卫巡检
          </button>
          <button
            type="button"
            onClick={() => setActivePage("racer-guard")}
            className="nexus-btn-primary"
          >
            <Zap className="h-4 w-4" />
            发起多号竞速抢卡
          </button>
        </div>
      </div>

      {/* 跨账号忘关机与游离实例告警横幅 */}
      {(warningNodes.length > 0 || activeAlerts.length > 0 || expiringSoon > 0) && (
        <div className="rounded-2xl border border-amber-500/35 bg-amber-500/10 p-4">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
            <div className="flex items-start gap-3">
              <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-500/20 text-amber-500 dark:text-amber-300">
                <AlertTriangle className="h-5 w-5" />
              </div>
              <div className="space-y-1.5">
                <div className="text-sm font-semibold text-amber-700 dark:text-amber-200">
                  成本安全与游离实例实时告警
                </div>
                <div className="flex flex-wrap gap-2 text-xs text-amber-800/90 dark:text-amber-100/85">
                  {expiringSoon > 0 && (
                    <span className="rounded-md bg-amber-500/20 px-2 py-0.5">
                      有 {expiringSoon.toFixed(1)} 计算单元将在 14 天内按 90 天先进先出规则过期，建议优先消耗
                    </span>
                  )}
                  {activeAlerts.map((al, i) => (
                    <span key={i} className="rounded-md bg-rose-500/20 px-2 py-0.5 text-rose-700 dark:text-rose-200">
                      {al.title ? `${al.title}：` : ""}
                      {al.message}
                    </span>
                  ))}
                  {warningNodes.length === 0 && activeAlerts.length === 0 && (
                    <span className="text-amber-700/90 dark:text-amber-200/80">
                      当前未发现忘关机或云端游离实例，守卫规则已处于全天候守护状态。
                    </span>
                  )}
                </div>
              </div>
            </div>

            {warningNodes.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                {warningNodes.map((wn) => (
                  <button
                    key={wn.id}
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void handleQuickRelease(wn)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-1.5 text-xs font-medium text-rose-600 dark:text-rose-200 hover:bg-rose-500/25 transition"
                  >
                    <PowerOff className="h-3.5 w-3.5" />
                    一键释放 {wn.name}（{NODE_STATUS_LABELS[wn.status]}）
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* 四张高密指标卡 */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="nexus-card p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-nexus-muted">
              多账号聚合剩余计算单元
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400">
              <Coins className="h-4 w-4" />
            </div>
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-nexus-text num-tabular">
              {loading ? "…" : totalBalance.toFixed(1)}
            </span>
            <span className="text-xs text-nexus-muted">计算单元</span>
          </div>
          <div className="mt-2 flex items-center justify-between text-xs text-nexus-muted">
            <span>
              健康账号 {accountsRes?.summary?.active_count ?? 0} 个 · 冻结{" "}
              {accountsRes?.summary?.frozen_count ?? 0} 个
            </span>
            <button
              type="button"
              onClick={() => setActivePage("accounts-pool")}
              className="inline-flex items-center gap-0.5 text-sky-400 hover:underline"
            >
              管理
              <ArrowUpRight className="h-3 w-3" />
            </button>
          </div>
        </div>

        <div className="nexus-card p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-nexus-muted">
              实时燃烧速率与预计续航
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-400">
              <Flame className="h-4 w-4" />
            </div>
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-nexus-text num-tabular">
              {loading ? "…" : burnRate.toFixed(2)}
            </span>
            <span className="text-xs text-nexus-muted">计算单元 / 小时</span>
          </div>
          <div className="mt-2 text-xs text-nexus-muted">
            预计剩余续航：
            <span className="font-mono font-medium text-nexus-secondary num-tabular">
              {estHours !== null && Number.isFinite(estHours)
                ? `${estHours.toFixed(1)} 小时`
                : "当前无持续消耗"}
            </span>
          </div>
        </div>

        <div className="nexus-card p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-nexus-muted">
              90 天批次即将到期预警
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/15 text-rose-400">
              <Clock3 className="h-4 w-4" />
            </div>
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span
              className={`text-2xl font-bold num-tabular ${
                expiringSoon > 0 ? "text-amber-500 dark:text-amber-400" : "text-nexus-text"
              }`}
            >
              {loading ? "…" : expiringSoon.toFixed(1)}
            </span>
            <span className="text-xs text-nexus-muted">计算单元（14 天内）</span>
          </div>
          <div className="mt-2 text-xs text-nexus-muted">
            今日已消耗：
            <span className="font-mono font-medium text-nexus-secondary num-tabular">
              {(ledgerRes?.today_cu_spent ?? 0).toFixed(2)}
            </span>{" "}
            / 每日上限 {guardPolicy?.daily_cu_limit ?? 100}
          </div>
        </div>

        <div className="nexus-card p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-nexus-muted">
              混合算力池与总显存水位
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-400">
              <Cpu className="h-4 w-4" />
            </div>
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-nexus-text num-tabular">
              {stats.running + stats.warm}
            </span>
            <span className="text-xs text-nexus-muted">
              运行 {stats.running} · 热池 {stats.warm} · 游离 {stats.orphan}
            </span>
          </div>
          <div className="mt-2.5">
            <ProgressBar
              value={stats.used_vram_gb}
              max={stats.total_vram_gb || 1}
              rightText={`${stats.used_vram_gb.toFixed(1)} / ${stats.total_vram_gb.toFixed(0)} GB 显存`}
            />
          </div>
        </div>
      </div>

      {/* 趋势图表与显存实时分布 */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="nexus-card p-5 xl:col-span-7">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h3 className="text-sm font-semibold text-nexus-text">
                近 30 天算力消耗趋势
              </h3>
              <p className="text-xs text-nexus-muted">
                按日汇总计算单元消耗，悬停曲线节点查看详细运行分钟数
              </p>
            </div>
            <button
              type="button"
              onClick={() => void loadData()}
              className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              刷新
            </button>
          </div>
          <TrendAreaChart data={trendData} unit="计算单元" height={205} />
        </div>

        <div className="nexus-card p-5 xl:col-span-5">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h3 className="text-sm font-semibold text-nexus-text">
                混合池节点实时显存与算力负载
              </h3>
              <p className="text-xs text-nexus-muted">
                统一监控协作笔记本显卡与自有安全外壳显卡机
              </p>
            </div>
            <button
              type="button"
              onClick={() => setActivePage("accounts-pool")}
              className="text-xs text-sky-400 hover:underline"
            >
              全部节点
            </button>
          </div>
          <HorizontalBarChart
            items={nodeVramBars}
            emptyText="算力池中暂无活跃显卡节点"
          />
        </div>
      </div>

      {/* 节点速览表与显卡档位消耗占比 */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="nexus-card p-5 xl:col-span-8">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h3 className="text-sm font-semibold text-nexus-text">
                活跃与热池节点即时调度表
              </h3>
              <p className="text-xs text-nexus-muted">
                支持一键进入远程工作台，或安全释放并执行二次停费核验
              </p>
            </div>
          </div>

          {nodes.length === 0 ? (
            <EmptyState
              icon={<Cpu className="h-5 w-5" />}
              title="暂无受管算力节点"
              description="前往并发抢卡台一键竞速抢占云端显卡，或在混合算力池纳管自有安全外壳显卡服务器。"
              action={
                <button
                  type="button"
                  onClick={() => setActivePage("racer-guard")}
                  className="nexus-btn-primary"
                >
                  前往并发抢卡
                </button>
              }
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-xs">
                <thead>
                  <tr className="border-b border-nexus-border text-nexus-muted">
                    <th className="pb-2.5 font-medium">节点与来源</th>
                    <th className="pb-2.5 font-medium">显卡与显存</th>
                    <th className="pb-2.5 font-medium">状态与独占锁</th>
                    <th className="pb-2.5 font-medium">热池 / 闲置</th>
                    <th className="pb-2.5 text-right font-medium">快捷调度</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-nexus-border">
                  {nodes.map((node) => {
                    const tone =
                      node.status === "running"
                        ? "success"
                        : node.status === "warm"
                        ? "info"
                        : node.status === "orphan" || node.status === "error"
                        ? "danger"
                        : "neutral";
                    return (
                      <tr key={node.id} className="hover:bg-nexus-elevated/40">
                        <td className="py-3 pr-3">
                          <div className="font-medium text-nexus-text">
                            {node.name}
                          </div>
                          <div className="mt-0.5 text-[11px] text-nexus-muted">
                            {node.source_type === "colab"
                              ? `协作笔记本 · ${node.account_alias || node.account_id || "未关联"}`
                              : `自有安全外壳显卡机`}
                          </div>
                        </td>
                        <td className="py-3 pr-3 font-mono num-tabular">
                          <div className="text-nexus-text">{node.gpu_type}</div>
                          <div className="text-[11px] text-nexus-muted">
                            {node.vram_used_gb.toFixed(1)}/{node.vram_total_gb} GB · 负载{" "}
                            {node.gpu_util_percent.toFixed(0)}%
                          </div>
                        </td>
                        <td className="py-3 pr-3">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <StatusBadge
                              tone={tone}
                              label={NODE_STATUS_LABELS[node.status]}
                              pulse={node.status === "running" || node.status === "warm"}
                            />
                            {node.lock_holder && (
                              <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-500 dark:text-indigo-300">
                                锁：{node.lock_holder}
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="py-3 pr-3 font-mono text-[11px] text-nexus-secondary num-tabular">
                          {node.status === "warm"
                            ? `热池余 ${formatDurationSeconds(node.warm_ttl_seconds)}`
                            : `闲置 ${formatDurationSeconds(node.idle_seconds)}`}
                        </td>
                        <td className="py-3 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => openNodeInWorkbench(node.id)}
                              className="inline-flex items-center gap-1 rounded-md border border-nexus-border bg-nexus-elevated px-2.5 py-1 text-[11px] text-nexus-text hover:border-sky-500/40 transition"
                            >
                              <TerminalSquare className="h-3 w-3 text-sky-400" />
                              工作台
                            </button>
                            {node.status !== "stopped" && (
                              <button
                                type="button"
                                disabled={busyAction !== null}
                                onClick={() => void handleQuickRelease(node)}
                                className="inline-flex items-center gap-1 rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] text-rose-500 dark:text-rose-300 hover:bg-rose-500/20 transition"
                              >
                                <PowerOff className="h-3 w-3" />
                                释放
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="nexus-card p-5 xl:col-span-4">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h3 className="text-sm font-semibold text-nexus-text">
                按显卡档位累计消耗
              </h3>
              <p className="text-xs text-nexus-muted">
                最近 30 天内不同算力规格投入占比
              </p>
            </div>
            <button
              type="button"
              onClick={() => setActivePage("ledger-audit")}
              className="text-xs text-sky-400 hover:underline"
            >
              账单明细
            </button>
          </div>
          <HorizontalBarChart
            items={gpuCostBars}
            unit="计算单元"
            emptyText="暂无历史消耗流水"
          />

          <div className="mt-5 border-t border-nexus-border pt-4">
            <div className="mb-2 text-xs font-medium text-nexus-secondary">
              最近账单记录
            </div>
            <div className="space-y-2">
              {(ledgerRes?.recent_records ?? []).slice(0, 4).map((rec) => (
                <div
                  key={rec.id}
                  className="flex items-center justify-between gap-2 rounded-lg bg-nexus-elevated/60 px-2.5 py-1.5 text-[11px]"
                >
                  <div className="min-w-0 truncate text-nexus-secondary">
                    {rec.gpu_type} · {rec.note || rec.account_alias}
                  </div>
                  <div className="shrink-0 font-mono text-sky-400 num-tabular">
                    -{rec.cu_consumed.toFixed(2)} · {formatShortTime(rec.created_at)}
                  </div>
                </div>
              ))}
              {(ledgerRes?.recent_records ?? []).length === 0 && (
                <div className="text-xs text-nexus-muted">暂无近期账单流水</div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
