// 页面八：系统设置与告警（管理员口令修改、运行模式切换、自定义多渠道通知钩子测试、脱敏配置导出与恢复）
import React, { useCallback, useEffect, useState } from "react";
import {
  Settings,
  Lock,
  BellRing,
  Plus,
  Trash2,
  Send,
  Download,
  Upload,
  ShieldCheck,
  CheckCircle2
} from "lucide-react";
import { apiRequest } from "../lib/api";
import { useApp } from "../context/AppContext";
import { downloadJsonFile } from "../lib/format";
import { MaskedText, StatusBadge } from "../components/UiPrimitives";
import type {
  RuntimeMode,
  SystemSettingsResponse,
  WebhookChannel,
  WebhookTestResponse
} from "../types/api";
import { WEBHOOK_CHANNEL_LABELS, WEBHOOK_EVENT_LABELS } from "../types/api";

interface EditableWebhook {
  id?: string;
  name: string;
  channel: WebhookChannel;
  url: string;
  enabled: boolean;
  events: string[];
  secret?: string;
  has_secret?: boolean;
  secret_masked?: string | null;
}

const ALL_WEBHOOK_EVENTS = [
  "low_balance",
  "auto_shutdown",
  "orphan_detected",
  "racer_won"
];

export function SettingsPage() {
  const {
    refreshGlobal,
    refreshAuth,
    setPrivacyMask,
    pushToast
  } = useApp();

  const [siteTitle, setSiteTitle] = useState("星穹算力台");
  const [runtimeMode, setRuntimeMode] = useState<RuntimeMode>("simulation");
  const [privacyDefault, setPrivacyDefault] = useState(false);
  const [proxyMasked, setProxyMasked] = useState<string | null>(null);
  const [newDefaultProxy, setNewDefaultProxy] = useState("");
  const [webhooks, setWebhooks] = useState<EditableWebhook[]>([]);
  const [savingSettings, setSavingSettings] = useState(false);

  // 修改管理员口令表单
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [savingPassword, setSavingPassword] = useState(false);

  // 测试告警回执
  const [testingHookIdx, setTestingHookIdx] = useState<number | null>(null);
  const [lastWebhookReceipt, setLastWebhookReceipt] =
    useState<WebhookTestResponse | null>(null);

  // 备份导出与恢复
  const [backupJsonInput, setBackupJsonInput] = useState("");
  const [restoringBackup, setRestoringBackup] = useState(false);

  const loadSettings = useCallback(async () => {
    try {
      const res = await apiRequest<SystemSettingsResponse>("/api/system/settings");
      setSiteTitle(res.site_title || "星穹算力台");
      setRuntimeMode(res.mode);
      setPrivacyDefault(Boolean(res.privacy_mask_default));
      setProxyMasked(res.default_proxy_masked || null);
      setWebhooks(
        (res.webhooks || []).map((wh) => ({
          id: wh.id,
          name: wh.name,
          channel: wh.channel,
          url: wh.url,
          enabled: wh.enabled,
          events: wh.events || ALL_WEBHOOK_EVENTS,
          has_secret: wh.has_secret,
          secret_masked: wh.secret_masked,
          secret: ""
        }))
      );
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "加载系统设置失败");
    }
  }, [pushToast]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingSettings(true);
    try {
      const payload: Record<string, unknown> = {
        mode: runtimeMode,
        privacy_mask_default: privacyDefault,
        site_title: siteTitle.trim() || "星穹算力台",
        webhooks: webhooks
          .filter((w) => w.name.trim() && w.url.trim())
          .map((w) => ({
            id: w.id,
            name: w.name.trim(),
            channel: w.channel,
            url: w.url.trim(),
            enabled: w.enabled,
            events: w.events,
            secret: w.secret?.trim() ? w.secret.trim() : null
          }))
      };
      if (newDefaultProxy.trim()) {
        payload.default_proxy = newDefaultProxy.trim();
      }

      const updated = await apiRequest<SystemSettingsResponse>(
        "/api/system/settings",
        {
          method: "PUT",
          body: payload
        }
      );
      setProxyMasked(updated.default_proxy_masked || null);
      setNewDefaultProxy("");
      setPrivacyMask(updated.privacy_mask_default);
      await Promise.all([loadSettings(), refreshGlobal(), refreshAuth()]);
      pushToast("success", "系统全局设置与通知钩子已保存生效");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "保存系统设置失败");
    } finally {
      setSavingSettings(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!oldPassword || !newPassword) {
      pushToast("error", "请完整输入原口令与新口令");
      return;
    }
    if (newPassword.length < 8) {
      pushToast("error", "新管理员口令长度至少需要 8 位");
      return;
    }
    if (newPassword !== confirmPassword) {
      pushToast("error", "两次输入的新口令不一致");
      return;
    }
    setSavingPassword(true);
    try {
      const res = await apiRequest<{ message: string }>("/api/auth/password", {
        method: "POST",
        body: {
          old_password: oldPassword,
          new_password: newPassword
        }
      });
      setOldPassword("");
      setNewPassword("");
      setConfirmPassword("");
      await refreshAuth();
      pushToast("success", res.message || "管理员口令已更新");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "修改口令失败");
    } finally {
      setSavingPassword(false);
    }
  };

  const addEmptyWebhook = () => {
    setWebhooks((prev) => [
      ...prev,
      {
        name: `成本告警通道 ${prev.length + 1}`,
        channel: "webhook",
        url: "https://hooks.example.invalid/colab-nexus",
        enabled: true,
        events: ["low_balance", "auto_shutdown", "orphan_detected"],
        secret: ""
      }
    ]);
  };

  const handleTestWebhook = async (idx: number) => {
    const target = webhooks[idx];
    if (!target || !target.url.trim()) {
      pushToast("error", "请先填写有效的通知钩子目标地址");
      return;
    }
    setTestingHookIdx(idx);
    try {
      const res = await apiRequest<WebhookTestResponse>(
        "/api/system/webhooks/test",
        {
          method: "POST",
          body: {
            webhook_id: target.id || null,
            channel: target.channel,
            url: target.url.trim(),
            secret: target.secret?.trim() || null,
            title: "星穹算力台连通测试告警",
            message: `这是一条发往「${target.name}」的连通性与签名自检测试通知。`
          }
        }
      );
      setLastWebhookReceipt(res);
      pushToast(res.ok ? "success" : "error", res.message);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "发送测试告警失败");
    } finally {
      setTestingHookIdx(null);
    }
  };

  const handleExportBackup = async () => {
    try {
      const snapshot = await apiRequest<Record<string, unknown>>(
        "/api/system/backup/export"
      );
      downloadJsonFile(
        snapshot,
        `星穹算力台脱敏配置快照_${new Date().toISOString().slice(0, 10)}.json`
      );
      pushToast(
        "success",
        "脱敏配置快照已导出下载（严格剔除所有明文令牌、密钥与私钥）"
      );
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "导出配置快照失败");
    }
  };

  const handleImportBackup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!backupJsonInput.trim()) {
      pushToast("error", "请先粘贴或选择脱敏配置快照 JSON");
      return;
    }
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(backupJsonInput);
    } catch {
      pushToast("error", "快照内容不是合法的 JSON 格式");
      return;
    }
    setRestoringBackup(true);
    try {
      const res = await apiRequest<{
        ok: boolean;
        restored_sections: string[];
        message: string;
      }>("/api/system/backup/import", {
        method: "POST",
        body: parsed
      });
      pushToast(
        "success",
        `${res.message}（恢复分节：${res.restored_sections.join("、")}）`
      );
      setBackupJsonInput("");
      await Promise.all([loadSettings(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "恢复配置快照失败");
    } finally {
      setRestoringBackup(false);
    }
  };

  const handleReadBackupFile = async (file: File | undefined) => {
    if (!file) return;
    const text = await file.text();
    setBackupJsonInput(text);
    pushToast("info", `已读取快照文件「${file.name}」，点击「校验并恢复」生效`);
  };

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-bold tracking-tight text-nexus-text">
          系统设置、安全口令与告警通知
        </h2>
        <p className="mt-1 text-xs text-nexus-muted">
          管理全局运行模式、默认录屏隐私打码、管理员安全口令、多渠道告警钩子及脱敏配置快照迁移。
        </p>
      </div>

      {/* ======================== 分区一：全局运行模式与基础设置 ======================== */}
      <form onSubmit={handleSaveSettings} className="space-y-6">
        <section className="nexus-card p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
              <Settings className="h-4 w-4 text-sky-400" />
              全局运行模式与控制台偏好
            </div>
            <button
              type="submit"
              disabled={savingSettings}
              className="nexus-btn-primary text-xs"
            >
              {savingSettings ? "正在保存..." : "保存全部系统设置"}
            </button>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                控制台显示名称
              </label>
              <input
                value={siteTitle}
                onChange={(e) => setSiteTitle(e.target.value)}
                className="nexus-input"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                系统运行模式
              </label>
              <select
                value={runtimeMode}
                onChange={(e) => setRuntimeMode(e.target.value as RuntimeMode)}
                className="nexus-select"
              >
                <option value="simulation">
                  仿真演练模式（零真实云端消耗，适合演示与全链路测试）
                </option>
                <option value="live">
                  真实云端模式（直连谷歌协作笔记本底层与自有安全外壳显卡机）
                </option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                全局默认出口代理（留空保持不变）
              </label>
              <input
                value={newDefaultProxy}
                onChange={(e) => setNewDefaultProxy(e.target.value)}
                placeholder="http://user:pass@proxy.example.invalid:8080"
                className="nexus-input font-mono text-xs"
              />
              {proxyMasked && (
                <div className="mt-1 text-[11px] text-nexus-muted">
                  当前已配置：
                  <MaskedText
                    value={proxyMasked}
                    kind="proxy"
                    className="font-mono"
                  />
                </div>
              )}
            </div>

            <div className="flex items-center rounded-xl border border-nexus-border bg-nexus-elevated/55 px-4 py-3">
              <label className="flex cursor-pointer items-center gap-3 text-xs text-nexus-text">
                <input
                  type="checkbox"
                  checked={privacyDefault}
                  onChange={(e) => setPrivacyDefault(e.target.checked)}
                  className="h-4 w-4 accent-amber-500"
                />
                <div>
                  <div className="font-medium">登录时默认开启录屏/截图隐私打码</div>
                  <div className="text-[11px] text-nexus-muted">
                    适合直播、教学或共享屏幕场景，自动脱敏邮箱、密钥、代理与主机地址
                  </div>
                </div>
              </label>
            </div>
          </div>
        </section>

        {/* ======================== 分区二：自定义多渠道通知钩子与测试告警 ======================== */}
        <section className="nexus-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
              <BellRing className="h-4 w-4 text-amber-400" />
              自定义通知钩子与一键测试告警
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={addEmptyWebhook}
                className="nexus-btn-secondary text-xs"
              >
                <Plus className="h-3.5 w-3.5" />
                新增通知钩子
              </button>
              <button
                type="submit"
                disabled={savingSettings}
                className="nexus-btn-primary text-xs"
              >
                保存钩子配置
              </button>
            </div>
          </div>

          {lastWebhookReceipt && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-700 dark:text-emerald-200">
              <span className="inline-flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                {lastWebhookReceipt.message}
                {lastWebhookReceipt.status_code
                  ? `（响应码 ${lastWebhookReceipt.status_code}）`
                  : ""}
              </span>
              {lastWebhookReceipt.signature_header && (
                <span className="font-mono text-[11px] opacity-80">
                  验签头：{lastWebhookReceipt.signature_header.slice(0, 28)}…
                </span>
              )}
            </div>
          )}

          {webhooks.length === 0 ? (
            <div className="rounded-xl border border-dashed border-nexus-border py-8 text-center text-xs text-nexus-muted">
              尚未配置外部通知钩子，点击右上角「新增通知钩子」支持通用回调、电报机器人、企业微信与钉钉群告警。
            </div>
          ) : (
            <div className="space-y-3">
              {webhooks.map((wh, idx) => (
                <div
                  key={wh.id || `new-${idx}`}
                  className="rounded-xl border border-nexus-border bg-nexus-elevated/45 p-4 space-y-3"
                >
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
                    <div className="md:col-span-3">
                      <label className="mb-1 block text-[11px] text-nexus-muted">
                        钩子名称
                      </label>
                      <input
                        value={wh.name}
                        onChange={(e) => {
                          const copy = [...webhooks];
                          copy[idx] = { ...wh, name: e.target.value };
                          setWebhooks(copy);
                        }}
                        className="nexus-input text-xs"
                      />
                    </div>
                    <div className="md:col-span-2">
                      <label className="mb-1 block text-[11px] text-nexus-muted">
                        推送渠道
                      </label>
                      <select
                        value={wh.channel}
                        onChange={(e) => {
                          const copy = [...webhooks];
                          copy[idx] = {
                            ...wh,
                            channel: e.target.value as WebhookChannel
                          };
                          setWebhooks(copy);
                        }}
                        className="nexus-select text-xs"
                      >
                        {Object.entries(WEBHOOK_CHANNEL_LABELS).map(([k, lbl]) => (
                          <option key={k} value={k}>
                            {lbl}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="md:col-span-4">
                      <label className="mb-1 block text-[11px] text-nexus-muted">
                        回调目标地址
                      </label>
                      <input
                        value={wh.url}
                        onChange={(e) => {
                          const copy = [...webhooks];
                          copy[idx] = { ...wh, url: e.target.value };
                          setWebhooks(copy);
                        }}
                        className="nexus-input font-mono text-xs"
                      />
                    </div>
                    <div className="md:col-span-3">
                      <label className="mb-1 block text-[11px] text-nexus-muted">
                        签名密钥（{wh.has_secret ? "已加密保存，留空不改" : "可选"}）
                      </label>
                      <input
                        type="password"
                        value={wh.secret || ""}
                        onChange={(e) => {
                          const copy = [...webhooks];
                          copy[idx] = { ...wh, secret: e.target.value };
                          setWebhooks(copy);
                        }}
                        placeholder={wh.secret_masked || "输入签名密钥"}
                        className="nexus-input font-mono text-xs"
                      />
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                    <div className="flex flex-wrap items-center gap-3 text-xs">
                      <label className="inline-flex items-center gap-1.5 font-medium text-nexus-text">
                        <input
                          type="checkbox"
                          checked={wh.enabled}
                          onChange={(e) => {
                            const copy = [...webhooks];
                            copy[idx] = { ...wh, enabled: e.target.checked };
                            setWebhooks(copy);
                          }}
                          className="accent-emerald-500"
                        />
                        启用
                      </label>
                      {ALL_WEBHOOK_EVENTS.map((ev) => (
                        <label
                          key={ev}
                          className="inline-flex items-center gap-1 text-[11px] text-nexus-secondary"
                        >
                          <input
                            type="checkbox"
                            checked={wh.events.includes(ev)}
                            onChange={() => {
                              const copy = [...webhooks];
                              const nextEvents = wh.events.includes(ev)
                                ? wh.events.filter((x) => x !== ev)
                                : [...wh.events, ev];
                              copy[idx] = { ...wh, events: nextEvents };
                              setWebhooks(copy);
                            }}
                            className="accent-sky-500"
                          />
                          {WEBHOOK_EVENT_LABELS[ev]}
                        </label>
                      ))}
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={testingHookIdx !== null}
                        onClick={() => void handleTestWebhook(idx)}
                        className="nexus-btn-secondary px-2.5 py-1.5 text-xs text-sky-400"
                      >
                        <Send className="h-3.5 w-3.5" />
                        {testingHookIdx === idx ? "发送中..." : "发送测试告警"}
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setWebhooks((prev) => prev.filter((_, i) => i !== idx))
                        }
                        className="rounded-lg p-1.5 text-nexus-muted hover:bg-rose-500/15 hover:text-rose-400"
                        title="移除此钩子"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </form>

      {/* ======================== 分区三：管理员口令修改 + 脱敏配置迁移 ======================== */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* 修改管理员口令 */}
        <form onSubmit={handleChangePassword} className="nexus-card p-5 space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
            <Lock className="h-4 w-4 text-rose-400" />
            修改管理员登录口令
          </div>
          <div className="space-y-3">
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                当前管理员口令
              </label>
              <input
                type="password"
                value={oldPassword}
                onChange={(e) => setOldPassword(e.target.value)}
                placeholder="输入当前正在使用的管理员口令"
                className="nexus-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                新管理员口令（至少 8 位）
              </label>
              <input
                type="password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="建议包含大小写字母与数字"
                className="nexus-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                确认新口令
              </label>
              <input
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="再次输入新管理员口令"
                className="nexus-input"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={savingPassword}
            className="nexus-btn-primary"
          >
            {savingPassword ? "正在更新口令哈希..." : "更新管理员口令"}
          </button>
        </form>

        {/* 脱敏配置备份导出与恢复 */}
        <form onSubmit={handleImportBackup} className="nexus-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
              <ShieldCheck className="h-4 w-4 text-emerald-400" />
              脱敏配置快照导出与恢复
            </div>
            <StatusBadge tone="success" label="零明文凭据外泄" />
          </div>

          <p className="text-xs leading-relaxed text-nexus-muted">
            一键导出全局设置、成本守卫规则、网关路由策略与自定义配方快照；所有开放授权令牌、网关密钥与安全外壳私钥均已自动剥离。
          </p>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleExportBackup()}
              className="nexus-btn-primary text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              一键导出脱敏配置 JSON
            </button>
            <label className="nexus-btn-secondary cursor-pointer text-xs">
              <Upload className="h-3.5 w-3.5" />
              选择本地快照文件
              <input
                type="file"
                accept=".json,application/json"
                className="hidden"
                onChange={(e) => void handleReadBackupFile(e.target.files?.[0])}
              />
            </label>
          </div>

          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              粘贴脱敏配置快照 JSON 校验并恢复
            </label>
            <textarea
              rows={4}
              value={backupJsonInput}
              onChange={(e) => setBackupJsonInput(e.target.value)}
              placeholder='{"redacted": true, "settings": {...}}'
              className="nexus-input font-mono text-xs"
            />
          </div>

          <button
            type="submit"
            disabled={restoringBackup || !backupJsonInput.trim()}
            className="nexus-btn-secondary"
          >
            {restoringBackup ? "正在校验恢复..." : "校验并恢复脱敏快照"}
          </button>
        </form>
      </div>
    </div>
  );
}
