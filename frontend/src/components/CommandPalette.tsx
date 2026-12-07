// 全局快捷搜索命令面板（Ctrl+K / Cmd+K）
import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Search,
  LayoutDashboard,
  Layers,
  Zap,
  TerminalSquare,
  Cpu,
  Network,
  ReceiptText,
  Settings,
  EyeOff,
  Sun,
  Moon,
  Server,
  KeyRound,
  ArrowRight
} from "lucide-react";
import { useApp } from "../context/AppContext";
import type { PageKey } from "../types/api";

interface CommandEntry {
  id: string;
  group: string;
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  run: () => void;
}

export function CommandPalette() {
  const {
    commandOpen,
    setCommandOpen,
    setActivePage,
    openNodeInWorkbench,
    accounts,
    nodes,
    theme,
    toggleTheme,
    privacyMask,
    togglePrivacyMask,
    mode,
    switchRuntimeMode,
    pushToast
  } = useApp();

  const [query, setQuery] = useState("");
  const [selectedIdx, setSelectedIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (commandOpen) {
      setQuery("");
      setSelectedIdx(0);
      window.setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [commandOpen]);

  const allItems = useMemo<CommandEntry[]>(() => {
    const go = (page: PageKey) => {
      setActivePage(page);
      setCommandOpen(false);
    };

    const navItems: CommandEntry[] = [
      {
        id: "nav-dashboard",
        group: "核心页面",
        title: "总览驾驶舱",
        subtitle: "聚合余额、燃烧速率、90 天过期预警与算力趋势",
        icon: <LayoutDashboard className="h-4 w-4 text-sky-400" />,
        run: () => go("dashboard")
      },
      {
        id: "nav-accounts-pool",
        group: "核心页面",
        title: "多账号保险库与混合算力池",
        subtitle: "账号加密管理、三步开放授权、安全外壳显卡机与热池释放",
        icon: <Layers className="h-4 w-4 text-indigo-400" />,
        run: () => go("accounts-pool")
      },
      {
        id: "nav-racer-guard",
        group: "核心页面",
        title: "并发抢卡与成本守卫台",
        subtitle: "多账号聚合竞速、实时日志流与自动停机熔断规则",
        icon: <Zap className="h-4 w-4 text-amber-400" />,
        run: () => go("racer-guard")
      },
      {
        id: "nav-workbench",
        group: "核心页面",
        title: "远程节点工作台",
        subtitle: "代码执行台、远程文件管理器、网页交互终端与安全外壳导出",
        icon: <TerminalSquare className="h-4 w-4 text-emerald-400" />,
        run: () => go("workbench")
      },
      {
        id: "nav-recipes-matrix",
        group: "核心页面",
        title: "配方广场与显存评估矩阵",
        subtitle: "五档显卡显存防爆核算、预置一键部署与工作流导入",
        icon: <Cpu className="h-4 w-4 text-violet-400" />,
        run: () => go("recipes-matrix")
      },
      {
        id: "nav-gateway",
        group: "核心页面",
        title: "统一接口网关与试验场",
        subtitle: "5 种智能路由策略、接口密钥、智能体协议与流式对话试验场",
        icon: <Network className="h-4 w-4 text-cyan-400" />,
        run: () => go("gateway-playground")
      },
      {
        id: "nav-ledger",
        group: "核心页面",
        title: "账单核算与审计日志",
        subtitle: "多维度算力消耗账本、表格账单导出与全系统安全审计",
        icon: <ReceiptText className="h-4 w-4 text-teal-400" />,
        run: () => go("ledger-audit")
      },
      {
        id: "nav-settings",
        group: "核心页面",
        title: "系统设置与告警",
        subtitle: "管理员口令修改、运行模式切换、通知钩子测试与脱敏备份",
        icon: <Settings className="h-4 w-4 text-slate-400" />,
        run: () => go("settings")
      }
    ];

    const quickActions: CommandEntry[] = [
      {
        id: "act-privacy",
        group: "快捷操作",
        title: privacyMask ? "关闭录屏隐私打码" : "开启录屏隐私打码",
        subtitle: "一键模糊脱敏邮箱、密钥、代理通道与主机地址",
        icon: <EyeOff className="h-4 w-4 text-amber-400" />,
        run: () => {
          togglePrivacyMask();
          setCommandOpen(false);
        }
      },
      {
        id: "act-theme",
        group: "快捷操作",
        title: theme === "dark" ? "切换至浅色瓷白主题" : "切换至深色星穹主题",
        subtitle: "即时切换工作台配色体系",
        icon:
          theme === "dark" ? (
            <Sun className="h-4 w-4 text-amber-400" />
          ) : (
            <Moon className="h-4 w-4 text-indigo-400" />
          ),
        run: () => {
          toggleTheme();
          setCommandOpen(false);
        }
      },
      {
        id: "act-mode",
        group: "快捷操作",
        title:
          mode === "simulation"
            ? "切换至真实云端运行模式"
            : "切换至仿真演练运行模式",
        subtitle: "全局调整驱动模式（仿真演练零消耗 / 真实云端直连）",
        icon: <Zap className="h-4 w-4 text-rose-400" />,
        run: () => {
          const target = mode === "simulation" ? "live" : "simulation";
          setCommandOpen(false);
          void switchRuntimeMode(target).catch((err) => {
            pushToast("error", err instanceof Error ? err.message : "切换模式失败");
          });
        }
      }
    ];

    const nodeItems: CommandEntry[] = nodes.map((n) => ({
      id: `node-${n.id}`,
      group: "直达算力节点工作台",
      title: `${n.name}（${n.gpu_type}）`,
      subtitle: `显存 ${n.vram_used_gb.toFixed(1)}/${n.vram_total_gb} GB · 点击进入远程节点工作台`,
      icon: <Server className="h-4 w-4 text-emerald-400" />,
      run: () => {
        openNodeInWorkbench(n.id);
        setCommandOpen(false);
      }
    }));

    const accountItems: CommandEntry[] = accounts.map((acc) => ({
      id: `acc-${acc.id}`,
      group: "多账号保险库",
      title: acc.alias,
      subtitle: `剩余 ${acc.cu_balance.toFixed(1)} 计算单元 · 状态 ${acc.status}`,
      icon: <KeyRound className="h-4 w-4 text-sky-400" />,
      run: () => go("accounts-pool")
    }));

    return [...navItems, ...quickActions, ...nodeItems, ...accountItems];
  }, [
    accounts,
    mode,
    nodes,
    openNodeInWorkbench,
    privacyMask,
    pushToast,
    setActivePage,
    setCommandOpen,
    switchRuntimeMode,
    theme,
    togglePrivacyMask,
    toggleTheme
  ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return allItems.slice(0, 14);
    return allItems.filter(
      (item) =>
        item.title.toLowerCase().includes(q) ||
        item.subtitle.toLowerCase().includes(q) ||
        item.group.toLowerCase().includes(q)
    );
  }, [allItems, query]);

  useEffect(() => {
    setSelectedIdx(0);
  }, [query]);

  if (!commandOpen) return null;

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIdx((i) => Math.min(filtered.length - 1, i + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIdx((i) => Math.max(0, i - 1));
    } else if (e.key === "Enter" && filtered[selectedIdx]) {
      e.preventDefault();
      filtered[selectedIdx].run();
    }
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-start justify-center bg-slate-950/70 px-4 pt-[12vh] backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) setCommandOpen(false);
      }}
    >
      <div className="w-full max-w-2xl overflow-hidden rounded-2xl border border-nexus-border-strong bg-nexus-surface shadow-2xl">
        <div className="flex items-center gap-3 border-b border-nexus-border px-4 py-3.5">
          <Search className="h-4 w-4 text-nexus-muted" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="搜索功能页面、算力节点、账号别名或快捷操作..."
            className="w-full bg-transparent text-sm text-nexus-text placeholder:text-nexus-muted focus:outline-none"
          />
          <kbd className="rounded border border-nexus-border bg-nexus-elevated px-1.5 py-0.5 font-mono text-[10px] text-nexus-muted">
            ESC
          </kbd>
        </div>

        <div className="modal-body-scroll max-h-[56vh] overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-xs text-nexus-muted">
              没有找到匹配的页面、节点或操作
            </div>
          ) : (
            filtered.map((item, idx) => {
              const active = idx === selectedIdx;
              return (
                <button
                  key={item.id}
                  type="button"
                  onMouseEnter={() => setSelectedIdx(idx)}
                  onClick={item.run}
                  className={`flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left transition ${
                    active
                      ? "bg-sky-500/15 text-nexus-text"
                      : "text-nexus-secondary hover:bg-nexus-elevated"
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-nexus-border bg-nexus-elevated">
                      {item.icon}
                    </div>
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-nexus-text">
                        {item.title}
                      </div>
                      <div className="truncate text-xs text-nexus-muted">
                        {item.group} · {item.subtitle}
                      </div>
                    </div>
                  </div>
                  <ArrowRight className="h-4 w-4 shrink-0 text-nexus-muted" />
                </button>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-nexus-border bg-nexus-elevated/60 px-4 py-2 text-[11px] text-nexus-muted">
          <span>方向键选择 · 回车直达</span>
          <span>星穹算力台全局检索</span>
        </div>
      </div>
    </div>
  );
}
