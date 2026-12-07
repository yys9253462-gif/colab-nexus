// 页面七：账单核算与系统安全审计日志（按账号与硬件档位统计图、CSV 账单导出、审计日志检索与分页）
import React, { useCallback, useEffect, useState } from "react";
import {
  ReceiptText,
  Download,
  ShieldAlert,
  RefreshCw,
  Search,
  ChevronLeft,
  ChevronRight
} from "lucide-react";
import { apiDownloadFile, apiRequest } from "../lib/api";
import { useApp } from "../context/AppContext";
import { formatDateTime } from "../lib/format";
import { StatusBadge } from "../components/UiPrimitives";
import {
  HorizontalBarChart,
  TrendAreaChart
} from "../components/MiniCharts";
import type {
  AuditLogOut,
  LedgerRecordOut,
  LedgerSummaryResponse
} from "../types/api";

export function LedgerAuditPage() {
  const { mode, pushToast } = useApp();

  const [activeTab, setActiveTab] = useState<"ledger" | "audit">("ledger");
  const [days, setDays] = useState(30);
  const [summary, setSummary] = useState<LedgerSummaryResponse | null>(null);
  const [records, setRecords] = useState<LedgerRecordOut[]>([]);
  const [recordsTotal, setRecordsTotal] = useState(0);
  const [filterGpu, setFilterGpu] = useState("");
  const [loadingLedger, setLoadingLedger] = useState(true);
  const [exportingCsv, setExportingCsv] = useState(false);

  // 审计日志状态
  const [auditLogs, setAuditLogs] = useState<AuditLogOut[]>([]);
  const [auditTotal, setAuditTotal] = useState(0);
  const [auditActionFilter, setAuditActionFilter] = useState("");
  const [auditActorFilter, setAuditActorFilter] = useState("");
  const [auditOffset, setAuditOffset] = useState(0);
  const [loadingAudit, setLoadingAudit] = useState(false);
  const AUDIT_PAGE_SIZE = 20;

  const loadLedger = useCallback(async () => {
    setLoadingLedger(true);
    try {
      const gpuQuery = filterGpu
        ? `&gpu_type=${encodeURIComponent(filterGpu)}`
        : "";
      const [sumRes, recRes] = await Promise.all([
        apiRequest<LedgerSummaryResponse>(`/api/ledger/summary?days=${days}`),
        apiRequest<{ items: LedgerRecordOut[]; total: number }>(
          `/api/ledger/records?limit=50&offset=0${gpuQuery}`
        )
      ]);
      setSummary(sumRes);
      setRecords(recRes.items || []);
      setRecordsTotal(recRes.total ?? 0);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "加载账单数据失败");
    } finally {
      setLoadingLedger(false);
    }
  }, [days, filterGpu, pushToast]);

  const loadAudit = useCallback(async () => {
    setLoadingAudit(true);
    try {
      const params = new URLSearchParams({
        limit: String(AUDIT_PAGE_SIZE),
        offset: String(auditOffset)
      });
      if (auditActionFilter.trim()) params.set("action", auditActionFilter.trim());
      if (auditActorFilter.trim()) params.set("actor", auditActorFilter.trim());

      const res = await apiRequest<{ items: AuditLogOut[]; total: number }>(
        `/api/audit/logs?${params.toString()}`
      );
      setAuditLogs(res.items || []);
      setAuditTotal(res.total ?? 0);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "加载审计日志失败");
    } finally {
      setLoadingAudit(false);
    }
  }, [auditActionFilter, auditActorFilter, auditOffset, pushToast]);

  useEffect(() => {
    void loadLedger();
  }, [loadLedger, mode]);

  useEffect(() => {
    void loadAudit();
  }, [loadAudit, mode]);

  const handleExportCsv = async () => {
    setExportingCsv(true);
    try {
      await apiDownloadFile(
        "/api/ledger/export.csv",
        `星穹算力台账单_${new Date().toISOString().slice(0, 10)}.csv`
      );
      pushToast("success", "中文账单 CSV（带 UTF-8 字节序标记）已开始下载");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "导出账单失败");
    } finally {
      setExportingCsv(false);
    }
  };

  const accountBars = (summary?.by_account ?? []).map((item) => ({
    label: item.account_alias || item.account_id || "未归属账号",
    value: item.cu_consumed,
    detail: `${item.cu_consumed.toFixed(2)} 计算单元 · ${item.duration_minutes.toFixed(0)} 分钟`,
    accent: "sky" as const
  }));

  const gpuBars = (summary?.by_gpu ?? []).map((item) => ({
    label: item.gpu_type,
    value: item.cu_consumed,
    detail: `${item.cu_consumed.toFixed(2)} 计算单元 · ${item.duration_minutes.toFixed(0)} 分钟`,
    accent: "indigo" as const
  }));

  const trendPoints = (summary?.daily_trend ?? []).map((d) => ({
    label: d.date,
    value: d.cu_consumed,
    subLabel:
      d.duration_minutes !== undefined
        ? `累计时长 ${d.duration_minutes.toFixed(0)} 分钟`
        : undefined
  }));

  return (
    <div className="space-y-6">
      {/* 顶部标题与标签切换 */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-nexus-text">
            账单核算与系统安全审计
          </h2>
          <p className="mt-1 text-xs text-nexus-muted">
            按账号与硬件档位精准核算计算单元消耗，支持带中文表头的表格账单导出与全链路安全审计回溯。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-xl border border-nexus-border bg-nexus-surface p-1 text-xs">
            <button
              type="button"
              onClick={() => setActiveTab("ledger")}
              className={`rounded-lg px-3 py-1.5 font-medium transition ${
                activeTab === "ledger"
                  ? "bg-sky-500/15 text-sky-500 dark:text-sky-300"
                  : "text-nexus-muted hover:text-nexus-text"
              }`}
            >
              账单消耗核算
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("audit")}
              className={`rounded-lg px-3 py-1.5 font-medium transition ${
                activeTab === "audit"
                  ? "bg-sky-500/15 text-sky-500 dark:text-sky-300"
                  : "text-nexus-muted hover:text-nexus-text"
              }`}
            >
              安全审计日志（{auditTotal}）
            </button>
          </div>

          <button
            type="button"
            disabled={exportingCsv}
            onClick={() => void handleExportCsv()}
            className="nexus-btn-primary text-xs"
          >
            <Download className="h-4 w-4" />
            {exportingCsv ? "导出中..." : "一键导出 CSV 账单"}
          </button>
        </div>
      </div>

      {/* ======================== 分区一：账单消耗统计与明细 ======================== */}
      {activeTab === "ledger" && (
        <div className="space-y-5">
          {/* 概览卡片 */}
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <div className="nexus-card p-4">
              <div className="text-xs text-nexus-muted">当前池内总余额</div>
              <div className="mt-2 font-mono text-2xl font-bold text-nexus-text num-tabular">
                {(summary?.total_cu_balance ?? 0).toFixed(1)}
              </div>
              <div className="mt-1 text-[11px] text-nexus-muted">计算单元</div>
            </div>
            <div className="nexus-card p-4">
              <div className="text-xs text-nexus-muted">统计周期累计消耗</div>
              <div className="mt-2 font-mono text-2xl font-bold text-sky-400 num-tabular">
                {(summary?.total_cu_spent ?? 0).toFixed(2)}
              </div>
              <div className="mt-1 text-[11px] text-nexus-muted">
                近 {days} 天汇总
              </div>
            </div>
            <div className="nexus-card p-4">
              <div className="text-xs text-nexus-muted">今日已消耗</div>
              <div className="mt-2 font-mono text-2xl font-bold text-amber-400 num-tabular">
                {(summary?.today_cu_spent ?? 0).toFixed(2)}
              </div>
              <div className="mt-1 text-[11px] text-nexus-muted">
                当前燃烧 {(summary?.burn_rate_per_hour ?? 0).toFixed(2)} / 时
              </div>
            </div>
            <div className="nexus-card p-4">
              <div className="text-xs text-nexus-muted">90 天临期计算单元</div>
              <div className="mt-2 font-mono text-2xl font-bold text-rose-400 num-tabular">
                {(summary?.expiring_soon_cu ?? 0).toFixed(1)}
              </div>
              <div className="mt-1 text-[11px] text-nexus-muted">
                建议优先安排消耗
              </div>
            </div>
          </div>

          {/* 每日趋势与两维分布图 */}
          <div className="nexus-card p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
                <ReceiptText className="h-4 w-4 text-sky-400" />
                每日计算单元消耗趋势
              </div>
              <div className="flex items-center gap-1.5 text-xs">
                {[7, 30, 90].map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => setDays(d)}
                    className={`rounded-md border px-2.5 py-1 transition ${
                      days === d
                        ? "border-sky-500/45 bg-sky-500/15 text-sky-400"
                        : "border-nexus-border bg-nexus-elevated text-nexus-muted"
                    }`}
                  >
                    近 {d} 天
                  </button>
                ))}
              </div>
            </div>
            <TrendAreaChart data={trendPoints} unit="计算单元" height={195} />
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <div className="nexus-card p-5 space-y-3">
              <h3 className="text-sm font-semibold text-nexus-text">
                按账号消耗占比统计
              </h3>
              <HorizontalBarChart
                items={accountBars}
                unit="计算单元"
                emptyText="暂无按账号归集消耗"
              />
            </div>

            <div className="nexus-card p-5 space-y-3">
              <h3 className="text-sm font-semibold text-nexus-text">
                按硬件显卡档位消耗占比
              </h3>
              <HorizontalBarChart
                items={gpuBars}
                unit="计算单元"
                emptyText="暂无按显卡归集消耗"
              />
            </div>
          </div>

          {/* 账单流水明细表 */}
          <div className="nexus-card p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-nexus-text">
                算力消耗流水明细（共 {recordsTotal} 条）
              </h3>
              <div className="flex items-center gap-2">
                <select
                  value={filterGpu}
                  onChange={(e) => setFilterGpu(e.target.value)}
                  className="nexus-select w-44 py-1.5 text-xs"
                >
                  <option value="">全部显卡档位</option>
                  {(summary?.by_gpu ?? []).map((g) => (
                    <option key={g.gpu_type} value={g.gpu_type}>
                      {g.gpu_type}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => void loadLedger()}
                  className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${loadingLedger ? "animate-spin" : ""}`}
                  />
                </button>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full min-w-[700px] text-left text-xs">
                <thead>
                  <tr className="border-b border-nexus-border text-nexus-muted">
                    <th className="pb-2.5 font-medium">时间</th>
                    <th className="pb-2.5 font-medium">账号别名</th>
                    <th className="pb-2.5 font-medium">显卡档位</th>
                    <th className="pb-2.5 font-medium">运行模式</th>
                    <th className="pb-2.5 text-right font-medium">运行时长</th>
                    <th className="pb-2.5 text-right font-medium">消耗计算单元</th>
                    <th className="pb-2.5 pl-4 font-medium">备注</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-nexus-border">
                  {records.map((rec) => (
                    <tr key={rec.id} className="hover:bg-nexus-elevated/40">
                      <td className="py-2.5 font-mono text-[11px] text-nexus-muted">
                        {formatDateTime(rec.created_at)}
                      </td>
                      <td className="py-2.5 font-medium text-nexus-text">
                        {rec.account_alias || rec.account_id || "—"}
                      </td>
                      <td className="py-2.5 font-mono text-nexus-secondary">
                        {rec.gpu_type}
                      </td>
                      <td className="py-2.5">
                        <StatusBadge
                          tone={rec.mode === "simulation" ? "purple" : "success"}
                          label={rec.mode === "simulation" ? "仿真演练" : "真实云端"}
                        />
                      </td>
                      <td className="py-2.5 text-right font-mono num-tabular text-nexus-secondary">
                        {rec.duration_minutes.toFixed(1)} 分钟
                      </td>
                      <td className="py-2.5 text-right font-mono font-semibold text-sky-400 num-tabular">
                        {rec.cu_consumed.toFixed(2)}
                      </td>
                      <td className="py-2.5 pl-4 text-nexus-muted">
                        {rec.note || "—"}
                      </td>
                    </tr>
                  ))}
                  {records.length === 0 && (
                    <tr>
                      <td
                        colSpan={7}
                        className="py-8 text-center text-xs text-nexus-muted"
                      >
                        暂无符合条件的账单明细记录
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ======================== 分区二：系统操作审计日志 ======================== */}
      {activeTab === "audit" && (
        <section className="nexus-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
              <ShieldAlert className="h-4 w-4 text-emerald-400" />
              全系统安全与操作审计日志
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-nexus-muted" />
                <input
                  value={auditActionFilter}
                  onChange={(e) => {
                    setAuditOffset(0);
                    setAuditActionFilter(e.target.value);
                  }}
                  placeholder="按动作过滤（如 auth / pool）"
                  className="nexus-input w-48 py-1.5 pl-8 text-xs"
                />
              </div>
              <input
                value={auditActorFilter}
                onChange={(e) => {
                  setAuditOffset(0);
                  setAuditActorFilter(e.target.value);
                }}
                placeholder="按操作人（如 admin）"
                className="nexus-input w-36 py-1.5 text-xs"
              />
              <button
                type="button"
                onClick={() => void loadAudit()}
                className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${loadingAudit ? "animate-spin" : ""}`}
                />
                刷新
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-xs">
              <thead>
                <tr className="border-b border-nexus-border text-nexus-muted">
                  <th className="pb-2.5 font-medium">时间</th>
                  <th className="pb-2.5 font-medium">操作者</th>
                  <th className="pb-2.5 font-medium">动作标识</th>
                  <th className="pb-2.5 font-medium">目标资源</th>
                  <th className="pb-2.5 font-medium">状态</th>
                  <th className="pb-2.5 font-medium">详细说明</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-nexus-border">
                {auditLogs.map((log) => (
                  <tr key={log.id} className="hover:bg-nexus-elevated/40">
                    <td className="py-2.5 font-mono text-[11px] text-nexus-muted whitespace-nowrap">
                      {formatDateTime(log.created_at)}
                    </td>
                    <td className="py-2.5 font-mono text-nexus-secondary">
                      {log.actor}
                    </td>
                    <td className="py-2.5 font-mono text-sky-400">{log.action}</td>
                    <td className="py-2.5 font-mono text-[11px] text-nexus-muted">
                      {log.resource}
                    </td>
                    <td className="py-2.5">
                      <StatusBadge
                        tone={log.status === "ok" ? "success" : "danger"}
                        label={log.status === "ok" ? "成功" : log.status}
                      />
                    </td>
                    <td className="py-2.5 text-nexus-secondary">{log.detail}</td>
                  </tr>
                ))}
                {auditLogs.length === 0 && (
                  <tr>
                    <td
                      colSpan={6}
                      className="py-8 text-center text-xs text-nexus-muted"
                    >
                      未检索到匹配的审计日志记录
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {/* 分页器 */}
          <div className="flex items-center justify-between border-t border-nexus-border pt-3 text-xs text-nexus-muted">
            <span>
              当前第 {Math.floor(auditOffset / AUDIT_PAGE_SIZE) + 1} 页 · 共{" "}
              {auditTotal} 条记录
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={auditOffset === 0}
                onClick={() =>
                  setAuditOffset((o) => Math.max(0, o - AUDIT_PAGE_SIZE))
                }
                className="nexus-btn-secondary px-2.5 py-1 text-xs"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                上一页
              </button>
              <button
                type="button"
                disabled={auditOffset + AUDIT_PAGE_SIZE >= auditTotal}
                onClick={() => setAuditOffset((o) => o + AUDIT_PAGE_SIZE)}
                className="nexus-btn-secondary px-2.5 py-1 text-xs"
              >
                下一页
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
