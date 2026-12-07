// 星穹算力台通用精密界面基础组件集合
import React, { useEffect } from "react";
import { CheckCircle2, AlertCircle, Info, X } from "lucide-react";
import { useApp } from "../context/AppContext";
import { maskSensitiveValue } from "../lib/format";

// 隐私打码敏感文本容器：开启录屏隐私保护时自动模糊并替换掩码
export function MaskedText({
  value,
  kind = "key",
  className = ""
}: {
  value: string | null | undefined;
  kind?: "email" | "host" | "key" | "proxy";
  className?: string;
}) {
  const { privacyMask } = useApp();
  if (!value) {
    return <span className={`text-nexus-muted ${className}`}>—</span>;
  }
  if (privacyMask) {
    return (
      <span
        className={`inline-block rounded bg-nexus-elevated px-1.5 py-0.5 font-mono text-xs text-nexus-muted privacy-masked ${className}`}
        title="隐私打码保护中"
      >
        {maskSensitiveValue(value, kind)}
      </span>
    );
  }
  return <span className={className}>{value}</span>;
}

// 状态胶囊徽章
export function StatusBadge({
  tone = "neutral",
  label,
  pulse = false
}: {
  tone?: "success" | "warning" | "danger" | "info" | "purple" | "neutral";
  label: string;
  pulse?: boolean;
}) {
  const styles: Record<string, string> = {
    success:
      "border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
    warning:
      "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    danger: "border-rose-500/30 bg-rose-500/10 text-rose-600 dark:text-rose-300",
    info: "border-sky-500/30 bg-sky-500/10 text-sky-600 dark:text-sky-300",
    purple:
      "border-indigo-500/30 bg-indigo-500/10 text-indigo-600 dark:text-indigo-300",
    neutral:
      "border-nexus-border bg-nexus-elevated text-nexus-secondary"
  };

  const dotStyles: Record<string, string> = {
    success: "bg-emerald-500",
    warning: "bg-amber-500",
    danger: "bg-rose-500",
    info: "bg-sky-500",
    purple: "bg-indigo-500",
    neutral: "bg-slate-400"
  };

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${styles[tone]}`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${dotStyles[tone]} ${
          pulse ? "animate-pulse-dot" : ""
        }`}
      />
      {label}
    </span>
  );
}

// 资源占用精密进度条
export function ProgressBar({
  value,
  max,
  label,
  rightText,
  tone = "auto"
}: {
  value: number;
  max: number;
  label?: string;
  rightText?: string;
  tone?: "auto" | "sky" | "emerald" | "amber" | "rose";
}) {
  const safeMax = max > 0 ? max : 1;
  const pct = Math.min(100, Math.max(0, (value / safeMax) * 100));

  let barColor = "from-sky-500 to-indigo-500";
  if (tone === "emerald") barColor = "from-emerald-500 to-teal-400";
  else if (tone === "amber") barColor = "from-amber-500 to-orange-400";
  else if (tone === "rose") barColor = "from-rose-500 to-red-500";
  else if (tone === "auto") {
    if (pct >= 88) barColor = "from-rose-500 to-red-500";
    else if (pct >= 70) barColor = "from-amber-500 to-orange-400";
    else barColor = "from-sky-500 to-indigo-500";
  }

  return (
    <div className="space-y-1">
      {(label || rightText) && (
        <div className="flex items-center justify-between text-xs">
          <span className="text-nexus-muted">{label}</span>
          <span className="font-mono text-nexus-secondary num-tabular">
            {rightText}
          </span>
        </div>
      )}
      <div className="h-2 w-full overflow-hidden rounded-full bg-nexus-elevated">
        <div
          className={`h-full rounded-full bg-gradient-to-r ${barColor} transition-all duration-300`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

// 通用高质感模态弹窗（支持 Esc 关闭与防滚动穿透）
export function Modal({
  open,
  title,
  subtitle,
  onClose,
  size = "md",
  children,
  footer
}: {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  size?: "sm" | "md" | "lg" | "xl";
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const widthMap = {
    sm: "max-w-md",
    md: "max-w-xl",
    lg: "max-w-3xl",
    xl: "max-w-5xl"
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className={`flex max-h-[90dvh] w-full flex-col overflow-hidden rounded-2xl border border-nexus-border-strong bg-nexus-surface shadow-2xl ${widthMap[size]}`}
      >
        <div className="flex items-start justify-between gap-4 border-b border-nexus-border px-5 py-4">
          <div>
            <h3 className="text-base font-semibold text-nexus-text">{title}</h3>
            {subtitle && (
              <p className="mt-0.5 text-xs text-nexus-muted">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-nexus-muted hover:bg-nexus-elevated hover:text-nexus-text transition"
            aria-label="关闭弹窗"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="modal-body-scroll flex-1 overflow-y-auto px-5 py-4">
          {children}
        </div>

        {footer && (
          <div className="flex items-center justify-end gap-2 border-t border-nexus-border bg-nexus-elevated/50 px-5 py-3.5">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

// 空状态展示卡片
export function EmptyState({
  icon,
  title,
  description,
  action
}: {
  icon: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-nexus-border-strong bg-nexus-elevated/35 px-6 py-10 text-center">
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-nexus-elevated text-nexus-muted">
        {icon}
      </div>
      <h4 className="text-sm font-medium text-nexus-text">{title}</h4>
      <p className="mt-1 max-w-md text-xs text-nexus-muted">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

// 全局右上角吐司消息容器
export function ToastContainer() {
  const { toasts, dismissToast } = useApp();
  if (toasts.length === 0) return null;

  return (
    <div className="pointer-events-none fixed right-4 top-4 z-[70] flex w-full max-w-sm flex-col gap-2">
      {toasts.map((item) => {
        const icon =
          item.type === "success" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
          ) : item.type === "error" ? (
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
          ) : (
            <Info className="h-4 w-4 shrink-0 text-sky-400" />
          );

        const borderTone =
          item.type === "success"
            ? "border-emerald-500/40"
            : item.type === "error"
            ? "border-rose-500/40"
            : "border-sky-500/40";

        return (
          <div
            key={item.id}
            className={`pointer-events-auto flex items-start gap-2.5 rounded-xl border ${borderTone} bg-nexus-surface/95 px-3.5 py-3 text-sm text-nexus-text shadow-xl backdrop-blur-md`}
          >
            <div className="mt-0.5">{icon}</div>
            <div className="flex-1 text-xs leading-relaxed">{item.message}</div>
            <button
              type="button"
              onClick={() => dismissToast(item.id)}
              className="rounded p-0.5 text-nexus-muted hover:text-nexus-text"
              aria-label="关闭提示"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
