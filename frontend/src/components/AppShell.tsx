// 星穹算力台桌面端与移动端自适应工作台主壳层（含顶部常驻状态栏、运行模式切换、隐私打码与侧边导航）
import React, { useState } from "react";
import {
  LayoutDashboard,
  Layers,
  Zap,
  TerminalSquare,
  Cpu,
  Network,
  ReceiptText,
  Settings,
  Search,
  Eye,
  EyeOff,
  Sun,
  Moon,
  LogOut,
  Menu,
  X,
  Coins,
  Server,
  ShieldAlert,
  Sparkles,
  RefreshCw
} from "lucide-react";
import { useApp } from "../context/AppContext";
import { Modal } from "./UiPrimitives";
import type { PageKey, RuntimeMode } from "../types/api";

interface NavItem {
  key: PageKey;
  label: string;
  shortDesc: string;
  icon: React.ReactNode;
}

const NAV_ITEMS: NavItem[] = [
  {
    key: "dashboard",
    label: "总览驾驶舱",
    shortDesc: "余额趋势与游离告警",
    icon: <LayoutDashboard className="h-4 w-4" />
  },
  {
    key: "accounts-pool",
    label: "账号与混合算力池",
    shortDesc: "多号保险库与显卡节点",
    icon: <Layers className="h-4 w-4" />
  },
  {
    key: "racer-guard",
    label: "并发抢卡与成本守卫",
    shortDesc: "聚合竞速与停机熔断",
    icon: <Zap className="h-4 w-4" />
  },
  {
    key: "workbench",
    label: "远程节点工作台",
    shortDesc: "执行台·文件·网页终端",
    icon: <TerminalSquare className="h-4 w-4" />
  },
  {
    key: "recipes-matrix",
    label: "配方广场与显存矩阵",
    shortDesc: "五档防爆与一键部署",
    icon: <Cpu className="h-4 w-4" />
  },
  {
    key: "gateway-playground",
    label: "统一网关与试验场",
    shortDesc: "路由策略·智能体·对话",
    icon: <Network className="h-4 w-4" />
  },
  {
    key: "ledger-audit",
    label: "账单核算与审计日志",
    shortDesc: "消耗账本与操作追踪",
    icon: <ReceiptText className="h-4 w-4" />
  },
  {
    key: "settings",
    label: "系统设置与告警",
    shortDesc: "口令·钩子·脱敏备份",
    icon: <Settings className="h-4 w-4" />
  }
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const {
    activePage,
    setActivePage,
    mode,
    siteTitle,
    totalCuBalance,
    activeNodesCount,
    theme,
    toggleTheme,
    privacyMask,
    togglePrivacyMask,
    setCommandOpen,
    logout,
    switchRuntimeMode,
    refreshGlobal,
    pushToast
  } = useApp();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [modeModalOpen, setModeModalOpen] = useState(false);
  const [switchingMode, setSwitchingMode] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const currentNav =
    NAV_ITEMS.find((n) => n.key === activePage) ?? NAV_ITEMS[0];

  const handleConfirmModeSwitch = async (nextMode: RuntimeMode) => {
    setSwitchingMode(true);
    try {
      await switchRuntimeMode(nextMode);
      setModeModalOpen(false);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "切换运行模式失败");
    } finally {
      setSwitchingMode(false);
    }
  };

  const handleManualRefresh = async () => {
    setRefreshing(true);
    try {
      await refreshGlobal();
      pushToast("info", "全局算力池摘要已刷新");
    } finally {
      setRefreshing(false);
    }
  };

  const renderSidebarContent = (isMobile = false) => (
    <div className="flex h-full flex-col">
      {/* 品牌顶栏 */}
      <div className="flex h-16 items-center justify-between border-b border-nexus-border px-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 to-indigo-600 text-white shadow-sm">
            <Cpu className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <div className="truncate text-sm font-bold tracking-tight text-nexus-text">
              {siteTitle || "星穹算力台"}
            </div>
            <div className="text-[11px] text-nexus-muted">混合算力与智能工作台</div>
          </div>
        </div>
        {isMobile && (
          <button
            type="button"
            onClick={() => setMobileMenuOpen(false)}
            className="rounded-lg p-1.5 text-nexus-muted hover:bg-nexus-elevated hover:text-nexus-text"
            aria-label="关闭侧边栏"
          >
            <X className="h-5 w-5" />
          </button>
        )}
      </div>

      {/* 八大模块导航菜单 */}
      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        <div className="mb-2 px-2 text-[11px] font-medium text-nexus-muted">
          控制台功能模块
        </div>
        {NAV_ITEMS.map((item) => {
          const active = activePage === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => {
                setActivePage(item.key);
                if (isMobile) setMobileMenuOpen(false);
              }}
              className={`group flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition ${
                active
                  ? "bg-gradient-to-r from-sky-500/15 to-indigo-500/10 text-sky-600 dark:text-sky-300 ring-1 ring-sky-500/30"
                  : "text-nexus-secondary hover:bg-nexus-elevated hover:text-nexus-text"
              }`}
            >
              <span
                className={
                  active
                    ? "text-sky-500 dark:text-sky-400"
                    : "text-nexus-muted group-hover:text-nexus-text"
                }
              >
                {item.icon}
              </span>
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm font-medium">{item.label}</div>
                <div className="truncate text-[11px] text-nexus-muted">
                  {item.shortDesc}
                </div>
              </div>
            </button>
          );
        })}
      </nav>

      {/* 底部隐私与模式安全卡片 */}
      <div className="border-t border-nexus-border p-3">
        <div className="rounded-xl border border-nexus-border bg-nexus-elevated/70 p-3 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-medium text-nexus-secondary">运行模式</span>
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                mode === "simulation"
                  ? "bg-indigo-500/15 text-indigo-500 dark:text-indigo-300"
                  : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
              }`}
            >
              {mode === "simulation" ? "仿真演练" : "真实云端"}
            </span>
          </div>
          <p className="mt-1.5 text-[11px] leading-relaxed text-nexus-muted">
            {mode === "simulation"
              ? "当前使用本地高保真仿真驱动，操作不消耗真实云端计算单元。"
              : "已开启真实云端直连，请留意成本守卫与节点二次停费复核。"}
          </p>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-[100dvh] bg-nexus-bg text-nexus-text">
      {/* 桌面端固定左侧导航栏 */}
      <aside className="hidden w-64 shrink-0 border-r border-nexus-border bg-nexus-surface lg:block">
        <div className="sticky top-0 h-[100dvh]">{renderSidebarContent(false)}</div>
      </aside>

      {/* 移动端滑出侧边抽屉 */}
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-50 flex bg-slate-950/65 backdrop-blur-sm lg:hidden"
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileMenuOpen(false);
          }}
        >
          <div className="modal-body-scroll h-full w-72 max-w-[85vw] border-r border-nexus-border bg-nexus-surface shadow-2xl">
            {renderSidebarContent(true)}
          </div>
        </div>
      )}

      {/* 右侧主内容区 */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* 顶部常驻状态栏 */}
        <header className="sticky top-0 z-30 border-b border-nexus-border bg-nexus-surface/85 backdrop-blur-md">
          <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 sm:px-5">
            {/* 左：移动端菜单 + 当前页面标题 + 运行模式一键切换徽章 */}
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                onClick={() => setMobileMenuOpen(true)}
                className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-nexus-border bg-nexus-elevated text-nexus-secondary lg:hidden"
                aria-label="打开导航菜单"
              >
                <Menu className="h-4 w-4" />
              </button>

              <div className="hidden sm:block">
                <div className="text-sm font-semibold text-nexus-text">
                  {currentNav.label}
                </div>
              </div>

              {/* 醒目运行模式徽章（点击一键切换） */}
              <button
                type="button"
                onClick={() => setModeModalOpen(true)}
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition ${
                  mode === "simulation"
                    ? "border-indigo-500/40 bg-indigo-500/12 text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/20"
                    : "border-emerald-500/40 bg-emerald-500/12 text-emerald-600 dark:text-emerald-300 hover:bg-emerald-500/20"
                }`}
                title="点击切换仿真演练模式或真实云端模式"
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    mode === "simulation" ? "bg-indigo-400" : "bg-emerald-400"
                  } animate-pulse-dot`}
                />
                <span>
                  {mode === "simulation" ? "仿真演练模式" : "真实云端模式"}
                </span>
              </button>
            </div>

            {/* 右：实时总余额 + 活跃节点数 + 快捷搜索 + 隐私打码 + 主题切换 + 退出 */}
            <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
              {/* 实时总余额 */}
              <button
                type="button"
                onClick={() => setActivePage("accounts-pool")}
                className="hidden items-center gap-1.5 rounded-lg border border-nexus-border bg-nexus-elevated px-2.5 py-1.5 text-xs hover:border-nexus-border-strong md:inline-flex"
                title="查看多账号计算单元余额详情"
              >
                <Coins className="h-3.5 w-3.5 text-amber-400" />
                <span className="text-nexus-muted">总余额</span>
                <span className="font-mono font-semibold text-nexus-text num-tabular">
                  {totalCuBalance.toFixed(1)}
                </span>
                <span className="text-[11px] text-nexus-muted">计算单元</span>
              </button>

              {/* 活跃节点数 */}
              <button
                type="button"
                onClick={() => setActivePage("accounts-pool")}
                className="hidden items-center gap-1.5 rounded-lg border border-nexus-border bg-nexus-elevated px-2.5 py-1.5 text-xs hover:border-nexus-border-strong md:inline-flex"
                title="查看活跃及热池节点"
              >
                <Server className="h-3.5 w-3.5 text-emerald-400" />
                <span className="text-nexus-muted">活跃节点</span>
                <span className="font-mono font-semibold text-emerald-500 dark:text-emerald-400 num-tabular">
                  {activeNodesCount}
                </span>
              </button>

              {/* 全局快捷搜索按钮 Ctrl+K */}
              <button
                type="button"
                onClick={() => setCommandOpen(true)}
                className="inline-flex h-9 items-center gap-2 rounded-lg border border-nexus-border bg-nexus-elevated px-2.5 text-xs text-nexus-muted hover:border-nexus-border-strong hover:text-nexus-text transition"
                title="全局快捷搜索（快捷键 Ctrl+K）"
              >
                <Search className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">全局检索</span>
                <kbd className="hidden rounded border border-nexus-border bg-nexus-surface px-1.5 py-0.5 font-mono text-[10px] sm:inline">
                  Ctrl+K
                </kbd>
              </button>

              {/* 一键录屏/截图隐私打码开关 */}
              <button
                type="button"
                onClick={togglePrivacyMask}
                className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition ${
                  privacyMask
                    ? "border-amber-500/45 bg-amber-500/15 text-amber-600 dark:text-amber-300"
                    : "border-nexus-border bg-nexus-elevated text-nexus-secondary hover:border-nexus-border-strong"
                }`}
                title="一键开启或关闭录屏/截图隐私脱敏模糊打码"
              >
                {privacyMask ? (
                  <>
                    <EyeOff className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">隐私打码已开</span>
                  </>
                ) : (
                  <>
                    <Eye className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">隐私打码</span>
                  </>
                )}
              </button>

              {/* 刷新全局数据 */}
              <button
                type="button"
                onClick={() => void handleManualRefresh()}
                className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-nexus-border bg-nexus-elevated text-nexus-secondary hover:border-nexus-border-strong hover:text-nexus-text transition"
                title="刷新全局算力与账号摘要"
                aria-label="刷新全局状态"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
                />
              </button>

              {/* 深浅双主题切换 */}
              <button
                type="button"
                onClick={toggleTheme}
                className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-nexus-border bg-nexus-elevated text-nexus-secondary hover:border-nexus-border-strong hover:text-nexus-text transition"
                title={theme === "dark" ? "切换至浅色主题" : "切换至深色主题"}
                aria-label="切换深浅主题"
              >
                {theme === "dark" ? (
                  <Sun className="h-4 w-4 text-amber-400" />
                ) : (
                  <Moon className="h-4 w-4 text-indigo-500" />
                )}
              </button>

              {/* 安全退出登录 */}
              <button
                type="button"
                onClick={() => void logout()}
                className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-nexus-border bg-nexus-elevated text-nexus-secondary hover:border-rose-500/40 hover:text-rose-400 transition"
                title="安全退出登录"
                aria-label="安全退出登录"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          </div>
        </header>

        {/* 页面内容画布 */}
        <main className="nexus-grid-bg flex-1 p-4 sm:p-6">
          <div className="mx-auto w-full max-w-[1440px]">{children}</div>
        </main>
      </div>

      {/* 运行模式切换确认弹窗 */}
      <Modal
        open={modeModalOpen}
        onClose={() => setModeModalOpen(false)}
        title="切换星穹运行模式"
        subtitle="严格区分零消耗仿真演练与真实云端直连，所有接口均透明标注当前模式"
        size="sm"
      >
        <div className="space-y-3">
          <button
            type="button"
            disabled={switchingMode}
            onClick={() => void handleConfirmModeSwitch("simulation")}
            className={`flex w-full items-start gap-3 rounded-xl border p-4 text-left transition ${
              mode === "simulation"
                ? "border-indigo-500 bg-indigo-500/10"
                : "border-nexus-border bg-nexus-elevated/60 hover:border-nexus-border-strong"
            }`}
          >
            <Sparkles className="mt-0.5 h-5 w-5 shrink-0 text-indigo-400" />
            <div>
              <div className="text-sm font-semibold text-nexus-text">
                仿真演练模式（推荐首次体验）
              </div>
              <p className="mt-1 text-xs leading-relaxed text-nexus-muted">
                使用高保真本地仿真驱动与演示算力池，可安全演练多账号竞速抢卡、成本守卫、代码沙箱与网关对话，零真实云端消耗。
              </p>
            </div>
          </button>

          <button
            type="button"
            disabled={switchingMode}
            onClick={() => void handleConfirmModeSwitch("live")}
            className={`flex w-full items-start gap-3 rounded-xl border p-4 text-left transition ${
              mode === "live"
                ? "border-emerald-500 bg-emerald-500/10"
                : "border-nexus-border bg-nexus-elevated/60 hover:border-nexus-border-strong"
            }`}
          >
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" />
            <div>
              <div className="text-sm font-semibold text-nexus-text">
                真实云端模式
              </div>
              <p className="mt-1 text-xs leading-relaxed text-nexus-muted">
                直连谷歌协作笔记本底层异步接口与自有安全外壳显卡服务器，请先确保已在保险库录入有效凭据并配置成本守卫熔断上限。
              </p>
            </div>
          </button>
        </div>
      </Modal>
    </div>
  );
}
