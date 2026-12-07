// 星穹算力台管理员登录鉴权页
import React, { useState } from "react";
import {
  ShieldCheck,
  Lock,
  Eye,
  EyeOff,
  Sparkles,
  Sun,
  Moon,
  ArrowRight,
  Cpu
} from "lucide-react";
import { useApp } from "../context/AppContext";

export function LoginView() {
  const { authStatus, loginWithPassword, theme, toggleTheme, mode } = useApp();
  const [password, setPassword] = useState("");
  const [showPwd, setShowPwd] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password.trim()) {
      setErrorMsg("请输入管理员口令");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      await loginWithPassword(password);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "登录失败，请检查口令");
    } finally {
      setSubmitting(false);
    }
  };

  // 从后端引导文案提取默认演示口令，仅在后端声明仍使用默认口令时辅助填入
  const fillDefaultDemoPassword = () => {
    const hint = authStatus?.hint || "";
    const match = /（([^）]+)）/.exec(hint);
    setPassword(match ? match[1] : "nexus-admin-2026");
    setErrorMsg(null);
  };

  return (
    <div className="relative flex min-h-[100dvh] flex-col items-center justify-center overflow-hidden bg-nexus-bg nexus-grid-bg px-4 py-10">
      {/* 顶部星穹微光背景装饰（纯矢量零外链） */}
      <div className="pointer-events-none absolute -top-40 left-1/2 h-[420px] w-[720px] -translate-x-1/2 rounded-full bg-gradient-to-r from-sky-500/20 via-indigo-500/15 to-cyan-400/15 blur-3xl" />

      <button
        type="button"
        onClick={toggleTheme}
        className="absolute right-5 top-5 inline-flex items-center gap-1.5 rounded-lg border border-nexus-border bg-nexus-surface/80 px-3 py-1.5 text-xs text-nexus-secondary backdrop-blur hover:border-nexus-border-strong hover:text-nexus-text transition"
      >
        {theme === "dark" ? (
          <>
            <Sun className="h-3.5 w-3.5 text-amber-400" />
            浅色主题
          </>
        ) : (
          <>
            <Moon className="h-3.5 w-3.5 text-indigo-500" />
            深色主题
          </>
        )}
      </button>

      <div className="relative z-10 w-full max-w-md">
        {/* 品牌徽标 */}
        <div className="mb-7 text-center">
          <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl border border-sky-500/35 bg-gradient-to-br from-sky-500/20 to-indigo-600/25 shadow-glow">
            <Cpu className="h-7 w-7 text-sky-400" />
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-nexus-text">
            星穹算力台
          </h1>
          <p className="mt-1.5 text-xs text-nexus-muted">
            多账号混合显卡算力池 · 并发抢卡守卫 · 统一模型网关工作台
          </p>
          <div className="mt-3 inline-flex items-center gap-1.5 rounded-full border border-nexus-border bg-nexus-surface px-3 py-1 text-xs">
            <span
              className={`h-2 w-2 rounded-full ${
                mode === "simulation" ? "bg-indigo-400" : "bg-emerald-400"
              } animate-pulse-dot`}
            />
            <span className="text-nexus-secondary">
              当前模式：
              {mode === "simulation" ? "仿真演练模式（零云端消耗）" : "真实云端模式"}
            </span>
          </div>
        </div>

        {/* 登录表单主卡 */}
        <div className="nexus-card p-6 sm:p-7">
          <div className="mb-5 flex items-center gap-2 text-sm font-semibold text-nexus-text">
            <ShieldCheck className="h-4 w-4 text-sky-400" />
            管理员会话鉴权
          </div>

          {authStatus?.hint && (
            <div className="mb-5 rounded-xl border border-sky-500/25 bg-sky-500/10 p-3.5 text-xs leading-relaxed text-sky-700 dark:text-sky-200">
              <div className="flex items-start gap-2">
                <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
                <div className="flex-1">
                  <div>{authStatus.hint}</div>
                  {authStatus.using_default_password && (
                    <button
                      type="button"
                      onClick={fillDefaultDemoPassword}
                      className="mt-2 inline-flex items-center gap-1 rounded-md border border-sky-400/40 bg-sky-500/15 px-2.5 py-1 text-[11px] font-medium text-sky-600 dark:text-sky-200 hover:bg-sky-500/25 transition"
                    >
                      一键填入默认初始口令
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-nexus-secondary">
                管理员账号
              </label>
              <input
                type="text"
                value={authStatus?.username || "admin"}
                readOnly
                className="nexus-input cursor-not-allowed opacity-75 font-mono"
              />
            </div>

            <div>
              <label
                htmlFor="nexus-admin-password"
                className="mb-1.5 block text-xs font-medium text-nexus-secondary"
              >
                管理员口令
              </label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-nexus-muted" />
                <input
                  id="nexus-admin-password"
                  type={showPwd ? "text" : "password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="请输入管理员口令"
                  autoComplete="current-password"
                  className="nexus-input pl-9 pr-10"
                />
                <button
                  type="button"
                  onClick={() => setShowPwd((v) => !v)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-nexus-muted hover:text-nexus-text"
                  aria-label={showPwd ? "隐藏口令" : "显示口令"}
                >
                  {showPwd ? (
                    <EyeOff className="h-4 w-4" />
                  ) : (
                    <Eye className="h-4 w-4" />
                  )}
                </button>
              </div>
            </div>

            {errorMsg && (
              <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-500 dark:text-rose-300">
                {errorMsg}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="nexus-btn-primary w-full py-2.5 text-sm"
            >
              {submitting ? "正在校验会话令牌..." : "进入星穹控制台"}
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>

          <div className="mt-5 border-t border-nexus-border pt-4 text-[11px] leading-relaxed text-nexus-muted">
            安全声明：全部账号开放授权凭据与安全外壳私钥均采用本地独立加密隔离存储，绝不以明文形式下发至浏览器。
          </div>
        </div>
      </div>
    </div>
  );
}
