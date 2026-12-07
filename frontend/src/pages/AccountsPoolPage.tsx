// 页面二：多账号保险库与混合算力池（账号加密管理、三步远程开放授权、本地凭据导入、安全外壳显卡机纳管、混合节点热池与二次停费核验）
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Plus,
  KeyRound,
  Snowflake,
  Play,
  Trash2,
  Wifi,
  Shield,
  HardDrive,
  Server,
  Lock,
  Unlock,
  RefreshCw,
  PowerOff,
  TerminalSquare,
  Radar,
  Copy,
  Check,
  Edit3,
  Clock,
  Layers,
  Upload,
  Link2
} from "lucide-react";
import { apiRequest } from "../lib/api";
import { useApp } from "../context/AppContext";
import {
  copyToClipboard,
  formatDurationSeconds,
  formatNum
} from "../lib/format";
import {
  EmptyState,
  MaskedText,
  Modal,
  ProgressBar,
  StatusBadge
} from "../components/UiPrimitives";
import type {
  AccountOut,
  AccountRole,
  AccountsListResponse,
  AccountTier,
  NodeOut,
  NodeReleaseResponse,
  OrphanScanResponse,
  PKCECallbackResponse,
  PKCEStartResponse,
  PoolNodesResponse,
  ProxyTestResponse
} from "../types/api";
import {
  ACCOUNT_STATUS_LABELS,
  NODE_STATUS_LABELS,
  ROLE_LABELS,
  TIER_LABELS
} from "../types/api";

export function AccountsPoolPage() {
  const { mode, openNodeInWorkbench, refreshGlobal, pushToast } = useApp();

  const [activeTab, setActiveTab] = useState<"all" | "accounts" | "nodes">("all");
  const [loading, setLoading] = useState(true);
  const [accounts, setAccounts] = useState<AccountOut[]>([]);
  const [nodes, setNodes] = useState<NodeOut[]>([]);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [tickSec, setTickSec] = useState(0);

  // 接入新账号弹窗状态
  const [addAccountOpen, setAddAccountOpen] = useState(false);
  const [addMode, setAddMode] = useState<"pkce" | "import" | "manual">("pkce");
  const [accForm, setAccForm] = useState({
    alias: "",
    email: "",
    tier: "pro" as AccountTier,
    role: "compute" as AccountRole,
    storage_account_id: "",
    proxy_url: "",
    cu_balance: 100
  });
  const [pkceState, setPkceState] = useState<PKCEStartResponse | null>(null);
  const [pkceCodeInput, setPkceCodeInput] = useState("");
  const [importJsonText, setImportJsonText] = useState(
    '{\n  "type": "authorized_user",\n  "client_id": "DEMO-CLIENT-TEST-ONLY",\n  "refresh_token": "DEMO-REFRESH-TOKEN-TEST-ONLY"\n}'
  );

  // 编辑账号与追加批次弹窗
  const [editingAccount, setEditingAccount] = useState<AccountOut | null>(null);
  const [editForm, setEditForm] = useState({
    alias: "",
    tier: "pro" as AccountTier,
    role: "compute" as AccountRole,
    storage_account_id: "",
    proxy_url: "",
    cu_balance: 0
  });
  const [batchTarget, setBatchTarget] = useState<AccountOut | null>(null);
  const [batchForm, setBatchForm] = useState({
    granted_cu: 100,
    valid_days: 90,
    note: "增购 90 天计算单元包"
  });

  // 纳管自有安全外壳显卡机弹窗
  const [sshModalOpen, setSshModalOpen] = useState(false);
  const [sshForm, setSshForm] = useState({
    name: "",
    ssh_host: "",
    ssh_port: 22,
    ssh_user: "root",
    auth_type: "private_key" as "private_key" | "password",
    credential: "",
    gpu_type: "RTX-4090",
    vram_total_gb: 24,
    disk_total_gb: 500,
    endpoint_url: ""
  });

  // 节点锁定与释放复核回执弹窗
  const [lockTarget, setLockTarget] = useState<NodeOut | null>(null);
  const [lockHolderInput, setLockHolderInput] = useState("manual-job");
  const [lockReasonInput, setLockReasonInput] = useState("交互实验与模型推理独占");
  const [releaseReceipt, setReleaseReceipt] = useState<NodeReleaseResponse | null>(null);
  const [copiedUrl, setCopiedUrl] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [accRes, poolRes] = await Promise.all([
        apiRequest<AccountsListResponse>("/api/accounts"),
        apiRequest<PoolNodesResponse>("/api/pool/nodes")
      ]);
      setAccounts(accRes.items || []);
      setNodes(poolRes.items || []);
      setTickSec(0);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "加载账号与算力池失败");
    } finally {
      setLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    void loadAll();
  }, [loadAll, mode]);

  // 热池保活秒级倒计时递增
  useEffect(() => {
    const timer = window.setInterval(() => {
      setTickSec((s) => s + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  const storageAccounts = useMemo(
    () => accounts.filter((a) => a.role === "storage" || a.role === "hybrid"),
    [accounts]
  );

  const accountAliasMap = useMemo(() => {
    const map = new Map<string, string>();
    accounts.forEach((a) => map.set(a.id, a.alias));
    return map;
  }, [accounts]);

  // ======================== 账号相关动作 ========================
  const resetAddAccount = () => {
    setPkceState(null);
    setPkceCodeInput("");
    setAccForm({
      alias: "",
      email: "",
      tier: "pro",
      role: "compute",
      storage_account_id: "",
      proxy_url: "",
      cu_balance: 100
    });
  };

  const handleStartPkce = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!accForm.alias.trim() || !accForm.email.trim()) {
      pushToast("error", "请填写账号别名与邮箱标识");
      return;
    }
    setBusyKey("pkce-start");
    try {
      const res = await apiRequest<PKCEStartResponse>("/api/accounts/oauth/pkce/start", {
        method: "POST",
        body: {
          alias: accForm.alias.trim(),
          email: accForm.email.trim(),
          tier: accForm.tier,
          role: accForm.role,
          storage_account_id: accForm.storage_account_id || null,
          proxy_url: accForm.proxy_url.trim() || null
        }
      });
      setPkceState(res);
      pushToast("success", "第 1 步完成：已生成三步开放授权验证链接");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "生成授权链接失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleCompletePkce = async () => {
    if (!pkceState || !pkceCodeInput.trim()) {
      pushToast("error", "请粘贴授权码或完整回调链接");
      return;
    }
    setBusyKey("pkce-callback");
    try {
      const res = await apiRequest<PKCECallbackResponse>(
        "/api/accounts/oauth/pkce/callback",
        {
          method: "POST",
          body: {
            session_id: pkceState.session_id,
            state: pkceState.state,
            code: pkceCodeInput.trim()
          }
        }
      );
      pushToast("success", res.message || "开放授权换证成功，凭据已加密入库");
      setAddAccountOpen(false);
      resetAddAccount();
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "开放授权换证失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleImportCredentials = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!accForm.alias.trim() || !accForm.email.trim()) {
      pushToast("error", "请填写账号别名与邮箱标识");
      return;
    }
    let parsedCreds: Record<string, unknown>;
    try {
      parsedCreds = JSON.parse(importJsonText);
    } catch {
      pushToast("error", "本地凭据内容不是合法的 JSON 格式");
      return;
    }
    setBusyKey("acc-import");
    try {
      await apiRequest("/api/accounts/import", {
        method: "POST",
        body: {
          alias: accForm.alias.trim(),
          email: accForm.email.trim(),
          tier: accForm.tier,
          role: accForm.role,
          storage_account_id: accForm.storage_account_id || null,
          proxy_url: accForm.proxy_url.trim() || null,
          cu_balance: Number(accForm.cu_balance) || 0,
          credentials_json: parsedCreds
        }
      });
      pushToast("success", "本地凭据已加密隔离写入安全保险库");
      setAddAccountOpen(false);
      resetAddAccount();
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "凭据导入失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateManualAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!accForm.alias.trim() || !accForm.email.trim()) {
      pushToast("error", "请填写账号别名与邮箱标识");
      return;
    }
    setBusyKey("acc-create");
    try {
      await apiRequest<AccountOut>("/api/accounts", {
        method: "POST",
        body: {
          alias: accForm.alias.trim(),
          email: accForm.email.trim(),
          tier: accForm.tier,
          role: accForm.role,
          storage_account_id: accForm.storage_account_id || null,
          proxy_url: accForm.proxy_url.trim() || null,
          cu_balance: Number(accForm.cu_balance) || 0
        }
      });
      pushToast("success", `账号「${accForm.alias}」已接入保险库`);
      setAddAccountOpen(false);
      resetAddAccount();
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "新增账号失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleToggleFreeze = async (acc: AccountOut) => {
    const action = acc.status === "frozen" ? "unfreeze" : "freeze";
    setBusyKey(`${action}-${acc.id}`);
    try {
      await apiRequest<AccountOut>(`/api/accounts/${acc.id}/${action}`, {
        method: "POST"
      });
      pushToast(
        "success",
        action === "freeze"
          ? `账号「${acc.alias}」已冻结，所有接口探测与抢卡调用均已阻断`
          : `账号「${acc.alias}」已恢复解冻`
      );
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "切换冻结状态失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleProxyTest = async (acc: AccountOut) => {
    setBusyKey(`proxy-${acc.id}`);
    try {
      const res = await apiRequest<ProxyTestResponse>(
        `/api/accounts/${acc.id}/proxy/test`,
        { method: "POST" }
      );
      pushToast(
        res.ok ? "success" : "error",
        `${acc.alias}：${res.message}${res.latency_ms ? `（延迟 ${res.latency_ms} 毫秒）` : ""}`
      );
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "代理自检失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleDeleteAccount = async (acc: AccountOut) => {
    setBusyKey(`del-acc-${acc.id}`);
    try {
      await apiRequest(`/api/accounts/${acc.id}`, { method: "DELETE" });
      pushToast("success", `账号「${acc.alias}」及独立加密凭据已安全清除`);
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "删除账号失败");
    } finally {
      setBusyKey(null);
    }
  };

  const openEditAccount = (acc: AccountOut) => {
    setEditingAccount(acc);
    setEditForm({
      alias: acc.alias,
      tier: acc.tier,
      role: acc.role,
      storage_account_id: acc.storage_account_id || "",
      proxy_url: "",
      cu_balance: acc.cu_balance
    });
  };

  const handleSaveEditAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingAccount) return;
    setBusyKey("edit-acc");
    try {
      const payload: Record<string, unknown> = {
        alias: editForm.alias.trim(),
        tier: editForm.tier,
        role: editForm.role,
        storage_account_id: editForm.storage_account_id || null,
        cu_balance: Number(editForm.cu_balance)
      };
      if (editForm.proxy_url.trim()) {
        payload.proxy_url = editForm.proxy_url.trim();
      }
      await apiRequest<AccountOut>(`/api/accounts/${editingAccount.id}`, {
        method: "PATCH",
        body: payload
      });
      pushToast("success", "账号配置与存算分离关系已更新");
      setEditingAccount(null);
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "更新账号失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleAddBatch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!batchTarget) return;
    setBusyKey("add-batch");
    try {
      await apiRequest<AccountOut>(`/api/accounts/${batchTarget.id}/batches`, {
        method: "POST",
        body: {
          granted_cu: Number(batchForm.granted_cu),
          valid_days: Number(batchForm.valid_days),
          note: batchForm.note.trim() || "新增算力包"
        }
      });
      pushToast("success", `已为「${batchTarget.alias}」入账 ${batchForm.granted_cu} 计算单元`);
      setBatchTarget(null);
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "追加算力批次失败");
    } finally {
      setBusyKey(null);
    }
  };

  // ======================== 混合节点动作 ========================
  const handleCreateSshNode = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sshForm.name.trim() || !sshForm.ssh_host.trim() || !sshForm.credential.trim()) {
      pushToast("error", "请完整填写节点名称、主机地址与加密凭据");
      return;
    }
    setBusyKey("create-ssh");
    try {
      await apiRequest<NodeOut>("/api/pool/ssh-nodes", {
        method: "POST",
        body: {
          ...sshForm,
          name: sshForm.name.trim(),
          ssh_host: sshForm.ssh_host.trim(),
          ssh_user: sshForm.ssh_user.trim() || "root",
          ssh_port: Number(sshForm.ssh_port) || 22,
          vram_total_gb: Number(sshForm.vram_total_gb) || 24,
          disk_total_gb: Number(sshForm.disk_total_gb) || 500,
          endpoint_url: sshForm.endpoint_url.trim() || null
        }
      });
      pushToast("success", `自有安全外壳显卡机「${sshForm.name}」已加密纳管`);
      setSshModalOpen(false);
      setSshForm({
        name: "",
        ssh_host: "",
        ssh_port: 22,
        ssh_user: "root",
        auth_type: "private_key",
        credential: "",
        gpu_type: "RTX-4090",
        vram_total_gb: 24,
        disk_total_gb: 500,
        endpoint_url: ""
      });
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "纳管安全外壳节点失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleNodeAction = async (
    node: NodeOut,
    action: "probe" | "start" | "unlock" | "delete"
  ) => {
    setBusyKey(`${action}-${node.id}`);
    try {
      if (action === "probe") {
        const res = await apiRequest<{ message: string; latency_ms?: number }>(
          `/api/pool/nodes/${node.id}/probe`,
          { method: "POST" }
        );
        pushToast(
          "success",
          `${node.name}：${res.message}${res.latency_ms ? `（${res.latency_ms} 毫秒）` : ""}`
        );
      } else if (action === "start") {
        const res = await apiRequest<{ message: string }>(
          `/api/pool/nodes/${node.id}/start`,
          { method: "POST" }
        );
        pushToast("success", `${node.name}：${res.message}`);
      } else if (action === "unlock") {
        await apiRequest(`/api/pool/nodes/${node.id}/unlock`, {
          method: "POST",
          body: { holder: node.lock_holder, force: true }
        });
        pushToast("success", `${node.name} 独占锁已解除`);
      } else if (action === "delete") {
        await apiRequest(`/api/pool/nodes/${node.id}`, { method: "DELETE" });
        pushToast("success", `节点「${node.name}」已从混合算力池移除`);
      }
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "节点操作失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleLockNode = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!lockTarget) return;
    setBusyKey(`lock-${lockTarget.id}`);
    try {
      await apiRequest(`/api/pool/nodes/${lockTarget.id}/lock`, {
        method: "POST",
        body: {
          holder: lockHolderInput.trim() || "manual-job",
          reason: lockReasonInput.trim() || "任务独占"
        }
      });
      pushToast("success", `已为「${lockTarget.name}」加挂独占锁（防止多任务撞卡）`);
      setLockTarget(null);
      await loadAll();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "申请独占锁失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleReleaseNode = async (node: NodeOut) => {
    setBusyKey(`release-${node.id}`);
    try {
      const res = await apiRequest<NodeReleaseResponse>(
        `/api/pool/nodes/${node.id}/release`,
        {
          method: "POST",
          body: { force: true, reason: "算力池管理页安全释放" }
        }
      );
      setReleaseReceipt(res);
      pushToast("success", res.message);
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "释放节点失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleScanOrphans = async () => {
    setBusyKey("scan-orphans");
    try {
      const res = await apiRequest<OrphanScanResponse>("/api/pool/scan-orphans", {
        method: "POST"
      });
      pushToast(
        "info",
        `${res.message}（巡检 ${res.scanned_accounts} 个账号，发现 ${res.orphans_found.length} 个游离实例）`
      );
      await Promise.all([loadAll(), refreshGlobal()]);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "扫描游离实例失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handleUploadCredFile = async (file: File | undefined) => {
    if (!file) return;
    const text = await file.text();
    setImportJsonText(text);
    pushToast("info", `已载入本地文件「${file.name}」，请核对并确认导入`);
  };

  return (
    <div className="space-y-6">
      {/* 顶部标题与全局动作栏 */}
      <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-nexus-text">
            多账号保险库与混合算力池
          </h2>
          <p className="mt-1 text-xs text-nexus-muted">
            独立加密托管多账号凭据与独立出口代理，统一纳管云端协作笔记本实例与自有安全外壳显卡机。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-nexus-border bg-nexus-surface p-0.5 text-xs">
            {(
              [
                ["all", "全部视图"],
                ["accounts", `账号库 (${accounts.length})`],
                ["nodes", `算力节点 (${nodes.length})`]
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                type="button"
                onClick={() => setActiveTab(k)}
                className={`rounded-md px-2.5 py-1.5 font-medium transition ${
                  activeTab === k
                    ? "bg-sky-500/15 text-sky-500 dark:text-sky-300"
                    : "text-nexus-muted hover:text-nexus-text"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => {
              resetAddAccount();
              setAddAccountOpen(true);
            }}
            className="nexus-btn-primary"
          >
            <Plus className="h-4 w-4" />
            接入新账号
          </button>

          <button
            type="button"
            onClick={() => setSshModalOpen(true)}
            className="nexus-btn-secondary"
          >
            <Server className="h-4 w-4 text-emerald-400" />
            纳管安全外壳显卡机
          </button>

          <button
            type="button"
            disabled={busyKey !== null}
            onClick={() => void handleScanOrphans()}
            className="nexus-btn-secondary"
          >
            <Radar
              className={`h-4 w-4 text-amber-400 ${
                busyKey === "scan-orphans" ? "animate-spin" : ""
              }`}
            />
            扫描游离实例
          </button>
        </div>
      </div>

      {/* ======================== 分区 A：多账号安全保险库 ======================== */}
      {(activeTab === "all" || activeTab === "accounts") && (
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
              <KeyRound className="h-4 w-4 text-sky-400" />
              多账号无头安全保险库
              <span className="rounded-full bg-nexus-elevated px-2 py-0.5 text-xs font-normal text-nexus-muted">
                共 {accounts.length} 个账号
              </span>
            </div>
            <button
              type="button"
              onClick={() => void loadAll()}
              className="text-xs text-nexus-muted hover:text-nexus-text inline-flex items-center gap-1"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              刷新列表
            </button>
          </div>

          {accounts.length === 0 ? (
            <EmptyState
              icon={<KeyRound className="h-5 w-5" />}
              title="保险库中暂无账号"
              description="通过三步远程开放授权或本地凭据导入接入谷歌协作笔记本账号，支持独立代理隔离与存算分离。"
              action={
                <button
                  type="button"
                  onClick={() => setAddAccountOpen(true)}
                  className="nexus-btn-primary"
                >
                  立即接入首个账号
                </button>
              }
            />
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {accounts.map((acc) => {
                const statusTone =
                  acc.status === "active"
                    ? "success"
                    : acc.status === "frozen"
                    ? "info"
                    : acc.status === "cooldown"
                    ? "warning"
                    : "danger";
                const storageName = acc.storage_account_id
                  ? accountAliasMap.get(acc.storage_account_id) ||
                    acc.storage_account_id
                  : null;

                return (
                  <div
                    key={acc.id}
                    className={`nexus-card flex flex-col justify-between p-5 ${
                      acc.status === "frozen" ? "opacity-80" : ""
                    }`}
                  >
                    <div className="space-y-3.5">
                      {/* 卡片抬头 */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <h3 className="truncate text-sm font-semibold text-nexus-text">
                              {acc.alias}
                            </h3>
                          </div>
                          <div className="mt-1 text-xs text-nexus-muted">
                            <MaskedText value={acc.email} kind="email" />
                          </div>
                        </div>
                        <StatusBadge
                          tone={statusTone}
                          label={ACCOUNT_STATUS_LABELS[acc.status]}
                          pulse={acc.status === "active"}
                        />
                      </div>

                      {/* 档位、角色与存算分离标签 */}
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                        <span className="rounded-md border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-medium text-sky-600 dark:text-sky-300">
                          {TIER_LABELS[acc.tier]}
                        </span>
                        <span className="rounded-md border border-nexus-border bg-nexus-elevated px-2 py-0.5 text-nexus-secondary">
                          {ROLE_LABELS[acc.role]}
                        </span>
                        {storageName && (
                          <span className="inline-flex items-center gap-1 rounded-md border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-indigo-600 dark:text-indigo-300">
                            <HardDrive className="h-3 w-3" />
                            存算分离 → {storageName}
                          </span>
                        )}
                        <span className="inline-flex items-center gap-1 rounded-md border border-nexus-border bg-nexus-elevated px-2 py-0.5 text-nexus-muted">
                          <Shield className="h-3 w-3 text-emerald-400" />
                          {acc.has_credentials ? "已加密入库" : "未录凭据"}
                        </span>
                      </div>

                      {/* 计算单元余额与续航进度 */}
                      <div className="rounded-xl border border-nexus-border bg-nexus-elevated/55 p-3 space-y-2">
                        <div className="flex items-baseline justify-between">
                          <span className="text-xs text-nexus-muted">剩余计算单元</span>
                          <span className="font-mono text-lg font-bold text-nexus-text num-tabular">
                            {acc.cu_balance.toFixed(1)}
                            <span className="ml-1 text-[11px] font-normal text-nexus-muted">
                              / {acc.cu_total_granted.toFixed(0)}
                            </span>
                          </span>
                        </div>
                        <ProgressBar
                          value={acc.cu_balance}
                          max={Math.max(acc.cu_total_granted, acc.cu_balance, 1)}
                          tone="sky"
                        />
                        <div className="flex items-center justify-between text-[11px] text-nexus-muted">
                          <span>
                            燃烧 {acc.burn_rate_per_hour.toFixed(2)} 单位/时
                          </span>
                          <span>
                            续航{" "}
                            {acc.estimated_hours_remaining !== null
                              ? `${acc.estimated_hours_remaining.toFixed(1)} 时`
                              : "充足"}
                          </span>
                        </div>
                      </div>

                      {/* 独立出口代理通道 */}
                      <div className="flex items-center justify-between gap-2 rounded-lg border border-nexus-border bg-nexus-surface px-3 py-2 text-xs">
                        <div className="min-w-0 truncate">
                          <span className="text-nexus-muted">出口代理：</span>
                          {acc.has_proxy ? (
                            <MaskedText
                              value={acc.proxy_url_masked}
                              kind="proxy"
                              className="font-mono text-[11px]"
                            />
                          ) : (
                            <span className="text-nexus-muted">直连默认出口</span>
                          )}
                        </div>
                        <button
                          type="button"
                          disabled={busyKey !== null}
                          onClick={() => void handleProxyTest(acc)}
                          className="shrink-0 inline-flex items-center gap-1 rounded-md border border-nexus-border bg-nexus-elevated px-2 py-1 text-[11px] text-nexus-secondary hover:border-sky-500/40 hover:text-sky-400 transition"
                        >
                          <Wifi className="h-3 w-3" />
                          自检
                        </button>
                      </div>

                      {/* 90 天先进先出批次摘要 */}
                      {acc.cu_batches && acc.cu_batches.length > 0 && (
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between text-[11px] text-nexus-muted">
                            <span>90 天先进先出批次（{acc.cu_batches.length}）</span>
                            <button
                              type="button"
                              onClick={() => setBatchTarget(acc)}
                              className="text-sky-400 hover:underline"
                            >
                              + 追加批次
                            </button>
                          </div>
                          {acc.cu_batches.slice(0, 2).map((b) => (
                            <div
                              key={b.id}
                              className="flex items-center justify-between rounded-md bg-nexus-elevated/50 px-2.5 py-1 text-[11px]"
                            >
                              <span className="truncate text-nexus-secondary">
                                {b.note || "算力批次"} · 余{" "}
                                <strong className="font-mono">{b.remaining_cu.toFixed(1)}</strong>
                              </span>
                              <span
                                className={`shrink-0 font-mono ${
                                  b.days_left <= 14
                                    ? "font-semibold text-amber-500 dark:text-amber-300"
                                    : "text-nexus-muted"
                                }`}
                              >
                                剩 {b.days_left} 天
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    {/* 底部操作条 */}
                    <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-nexus-border pt-3.5">
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={busyKey !== null}
                          onClick={() => void handleToggleFreeze(acc)}
                          className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                            acc.status === "frozen"
                              ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-500 hover:bg-emerald-500/20"
                              : "border-sky-500/35 bg-sky-500/10 text-sky-500 hover:bg-sky-500/20"
                          }`}
                        >
                          {acc.status === "frozen" ? (
                            <>
                              <Play className="h-3.5 w-3.5" />
                              解冻
                            </>
                          ) : (
                            <>
                              <Snowflake className="h-3.5 w-3.5" />
                              冻结
                            </>
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={() => openEditAccount(acc)}
                          className="inline-flex items-center gap-1 rounded-lg border border-nexus-border bg-nexus-elevated px-2.5 py-1.5 text-xs text-nexus-secondary hover:text-nexus-text"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                          编辑
                        </button>
                        {(!acc.cu_batches || acc.cu_batches.length === 0) && (
                          <button
                            type="button"
                            onClick={() => setBatchTarget(acc)}
                            className="inline-flex items-center gap-1 rounded-lg border border-nexus-border bg-nexus-elevated px-2.5 py-1.5 text-xs text-nexus-secondary hover:text-nexus-text"
                          >
                            + 算力包
                          </button>
                        )}
                      </div>

                      <button
                        type="button"
                        disabled={busyKey !== null}
                        onClick={() => void handleDeleteAccount(acc)}
                        className="inline-flex items-center gap-1 rounded-lg p-1.5 text-xs text-nexus-muted hover:bg-rose-500/15 hover:text-rose-400 transition"
                        title="安全清除该账号与加密凭据"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* ======================== 分区 B：混合算力池节点 ======================== */}
      {(activeTab === "all" || activeTab === "nodes") && (
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-nexus-text">
              <Layers className="h-4 w-4 text-emerald-400" />
              混合算力节点实时池（协作笔记本 + 自有安全外壳显卡机）
              <span className="rounded-full bg-nexus-elevated px-2 py-0.5 text-xs font-normal text-nexus-muted">
                共 {nodes.length} 台
              </span>
            </div>
          </div>

          {nodes.length === 0 ? (
            <EmptyState
              icon={<Server className="h-5 w-5" />}
              title="混合算力池暂无节点"
              description="你可以点击右上角「纳管安全外壳显卡机」接入自有显卡服务器，或前往并发抢卡台抢占云端显卡。"
            />
          ) : (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {nodes.map((node) => {
                const statusTone =
                  node.status === "running"
                    ? "success"
                    : node.status === "warm"
                    ? "info"
                    : node.status === "orphan" || node.status === "error"
                    ? "danger"
                    : "neutral";
                const liveWarmTtl = Math.max(0, node.warm_ttl_seconds - tickSec);

                return (
                  <div key={node.id} className="nexus-card p-5 space-y-4">
                    {/* 顶部名称、来源与状态 */}
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-sm font-semibold text-nexus-text">
                            {node.name}
                          </h3>
                          <span
                            className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                              node.source_type === "colab"
                                ? "bg-sky-500/12 text-sky-600 dark:text-sky-300"
                                : "bg-emerald-500/12 text-emerald-600 dark:text-emerald-300"
                            }`}
                          >
                            {node.source_type === "colab"
                              ? "谷歌协作笔记本"
                              : "自有安全外壳机"}
                          </span>
                          <span className="rounded-md bg-nexus-elevated px-2 py-0.5 font-mono text-[11px] text-nexus-secondary">
                            {node.gpu_type}
                          </span>
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-nexus-muted">
                          {node.source_type === "colab" ? (
                            <span>
                              所属账号：{node.account_alias || node.account_id || "独立游离"}
                            </span>
                          ) : (
                            <span>
                              主机：
                              <MaskedText
                                value={`${node.ssh_user || "root"}@${node.ssh_host || "未配置"}:${node.ssh_port}`}
                                kind="host"
                                className="font-mono text-[11px]"
                              />
                            </span>
                          )}
                          <span>
                            费率：
                            <strong className="font-mono text-nexus-secondary">
                              {node.cu_per_hour.toFixed(2)}
                            </strong>{" "}
                            计算单元/时
                          </span>
                        </div>
                      </div>
                      <StatusBadge
                        tone={statusTone}
                        label={NODE_STATUS_LABELS[node.status]}
                        pulse={node.status === "running" || node.status === "warm"}
                      />
                    </div>

                    {/* 显存 / 磁盘 / 负载 三维遥测 */}
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                      <ProgressBar
                        label="显卡显存"
                        value={node.vram_used_gb}
                        max={node.vram_total_gb}
                        rightText={`${node.vram_used_gb.toFixed(1)}/${node.vram_total_gb} GB`}
                      />
                      <ProgressBar
                        label="节点磁盘"
                        value={node.disk_used_gb}
                        max={node.disk_total_gb}
                        rightText={`${node.disk_used_gb.toFixed(0)}/${node.disk_total_gb} GB`}
                        tone="emerald"
                      />
                      <ProgressBar
                        label="核心负载"
                        value={node.gpu_util_percent}
                        max={100}
                        rightText={`${node.gpu_util_percent.toFixed(0)}%`}
                        tone="amber"
                      />
                    </div>

                    {/* 持有锁、热池倒计时与停费复核状态 */}
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-nexus-border bg-nexus-elevated/55 px-3 py-2 text-xs">
                      <div className="flex flex-wrap items-center gap-3">
                        <span className="inline-flex items-center gap-1 text-nexus-secondary">
                          {node.lock_holder ? (
                            <>
                              <Lock className="h-3.5 w-3.5 text-indigo-400" />
                              独占锁：<strong>{node.lock_holder}</strong>
                            </>
                          ) : (
                            <>
                              <Unlock className="h-3.5 w-3.5 text-nexus-muted" />
                              未加锁（可抢占）
                            </>
                          )}
                        </span>

                        {node.status === "warm" && (
                          <span className="inline-flex items-center gap-1 font-mono text-sky-400 num-tabular">
                            <Clock className="h-3.5 w-3.5" />
                            热池保活倒计时 {formatDurationSeconds(liveWarmTtl)}
                          </span>
                        )}

                        {node.status === "stopped" && node.verified_stopped && (
                          <span className="inline-flex items-center gap-1 text-emerald-500 dark:text-emerald-400">
                            <Check className="h-3.5 w-3.5" />
                            已通过二次停费核验
                          </span>
                        )}
                      </div>

                      <span className="font-mono text-[11px] text-nexus-muted num-tabular">
                        闲置 {formatDurationSeconds(node.idle_seconds)}
                      </span>
                    </div>

                    {/* 节点控制操作栏 */}
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-nexus-border pt-3">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => openNodeInWorkbench(node.id)}
                          className="nexus-btn-primary px-3 py-1.5 text-xs"
                        >
                          <TerminalSquare className="h-3.5 w-3.5" />
                          进入工作台
                        </button>
                        <button
                          type="button"
                          disabled={busyKey !== null}
                          onClick={() => void handleNodeAction(node, "probe")}
                          className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
                        >
                          <RefreshCw
                            className={`h-3.5 w-3.5 ${
                              busyKey === `probe-${node.id}` ? "animate-spin" : ""
                            }`}
                          />
                          探活
                        </button>
                        {node.lock_holder ? (
                          <button
                            type="button"
                            disabled={busyKey !== null}
                            onClick={() => void handleNodeAction(node, "unlock")}
                            className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
                          >
                            <Unlock className="h-3.5 w-3.5" />
                            解锁
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setLockTarget(node)}
                            className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
                          >
                            <Lock className="h-3.5 w-3.5" />
                            加锁
                          </button>
                        )}
                        {node.status !== "running" && (
                          <button
                            type="button"
                            disabled={busyKey !== null}
                            onClick={() => void handleNodeAction(node, "start")}
                            className="nexus-btn-secondary px-2.5 py-1.5 text-xs text-emerald-500"
                          >
                            <Play className="h-3.5 w-3.5" />
                            启动
                          </button>
                        )}
                      </div>

                      <div className="flex items-center gap-1.5">
                        {node.status !== "stopped" && (
                          <button
                            type="button"
                            disabled={busyKey !== null}
                            onClick={() => void handleReleaseNode(node)}
                            className="nexus-btn-danger px-2.5 py-1.5 text-xs"
                          >
                            <PowerOff className="h-3.5 w-3.5" />
                            释放并复核停费
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={busyKey !== null}
                          onClick={() => void handleNodeAction(node, "delete")}
                          className="rounded-lg p-1.5 text-nexus-muted hover:bg-rose-500/15 hover:text-rose-400 transition"
                          title="从算力池移除节点"
                        >
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* ======================== 弹窗：接入新账号（三步 PKCE / 本地导入 / 手动登记） ======================== */}
      <Modal
        open={addAccountOpen}
        onClose={() => setAddAccountOpen(false)}
        title="接入谷歌协作笔记本账号"
        subtitle="全部凭据使用本地加密密钥隔离保存，绝不回传明文至浏览器"
        size="lg"
      >
        {/* 接入方式切换条 */}
        <div className="mb-4 grid grid-cols-3 gap-2 rounded-xl border border-nexus-border bg-nexus-elevated/60 p-1 text-xs">
          <button
            type="button"
            onClick={() => setAddMode("pkce")}
            className={`rounded-lg py-2 font-medium transition ${
              addMode === "pkce"
                ? "bg-nexus-surface text-sky-400 shadow-sm"
                : "text-nexus-muted hover:text-nexus-text"
            }`}
          >
            三步远程开放授权
          </button>
          <button
            type="button"
            onClick={() => setAddMode("import")}
            className={`rounded-lg py-2 font-medium transition ${
              addMode === "import"
                ? "bg-nexus-surface text-sky-400 shadow-sm"
                : "text-nexus-muted hover:text-nexus-text"
            }`}
          >
            本地凭据文件导入
          </button>
          <button
            type="button"
            onClick={() => setAddMode("manual")}
            className={`rounded-lg py-2 font-medium transition ${
              addMode === "manual"
                ? "bg-nexus-surface text-sky-400 shadow-sm"
                : "text-nexus-muted hover:text-nexus-text"
            }`}
          >
            快速登记账号
          </button>
        </div>

        {/* 通用基本信息表单字段 */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">账号别名</label>
            <input
              value={accForm.alias}
              onChange={(e) => setAccForm({ ...accForm, alias: e.target.value })}
              placeholder="例如：主力算力号（日区代理）"
              className="nexus-input"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">账号邮箱标识</label>
            <input
              value={accForm.email}
              onChange={(e) => setAccForm({ ...accForm, email: e.target.value })}
              placeholder="例如：account-01@example.invalid"
              className="nexus-input"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">订阅档位</label>
            <select
              value={accForm.tier}
              onChange={(e) =>
                setAccForm({ ...accForm, tier: e.target.value as AccountTier })
              }
              className="nexus-select"
            >
              <option value="free">免费版</option>
              <option value="pro">专业版</option>
              <option value="pro_plus">专业加强版</option>
              <option value="enterprise">超级企业版</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">存算分离角色</label>
            <select
              value={accForm.role}
              onChange={(e) =>
                setAccForm({ ...accForm, role: e.target.value as AccountRole })
              }
              className="nexus-select"
            >
              <option value="compute">纯算力号（计算隔离）</option>
              <option value="storage">纯存储号（挂载云端硬盘）</option>
              <option value="hybrid">存算一体号</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              绑定独立存储账号（可选，实现存算分离）
            </label>
            <select
              value={accForm.storage_account_id}
              onChange={(e) =>
                setAccForm({ ...accForm, storage_account_id: e.target.value })
              }
              className="nexus-select"
            >
              <option value="">不绑定独立存储号</option>
              {storageAccounts.map((sa) => (
                <option key={sa.id} value={sa.id}>
                  {sa.alias}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              独立出口代理地址（可选，支持代理隔离）
            </label>
            <input
              value={accForm.proxy_url}
              onChange={(e) => setAccForm({ ...accForm, proxy_url: e.target.value })}
              placeholder="http://user:pass@proxy.example.invalid:8080"
              className="nexus-input font-mono text-xs"
            />
          </div>
        </div>

        {/* 模式一：三步远程开放授权 */}
        {addMode === "pkce" && (
          <div className="mt-4 space-y-4 border-t border-nexus-border pt-4">
            <div className="flex items-center justify-between">
              <div className="text-xs font-medium text-nexus-text">
                步骤 1：生成一次性挑战码与开放授权链接
              </div>
              <button
                type="button"
                disabled={busyKey !== null}
                onClick={(e) => void handleStartPkce(e)}
                className="nexus-btn-primary text-xs"
              >
                <Link2 className="h-3.5 w-3.5" />
                {pkceState ? "重新生成授权链接" : "生成授权链接"}
              </button>
            </div>

            {pkceState && (
              <div className="space-y-3 rounded-xl border border-sky-500/30 bg-sky-500/10 p-4 text-xs">
                <div className="text-sky-700 dark:text-sky-200 leading-relaxed">
                  {pkceState.instructions}
                </div>
                <div className="rounded-lg border border-nexus-border bg-nexus-surface p-2.5 font-mono text-[11px] break-all text-nexus-secondary">
                  {pkceState.auth_url}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      await copyToClipboard(pkceState.auth_url);
                      setCopiedUrl(true);
                      window.setTimeout(() => setCopiedUrl(false), 1800);
                      pushToast("success", "授权链接已复制至剪贴板");
                    }}
                    className="nexus-btn-secondary text-xs"
                  >
                    {copiedUrl ? (
                      <Check className="h-3.5 w-3.5 text-emerald-400" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                    复制授权链接
                  </button>
                  {pkceState.mode === "simulation" && (
                    <button
                      type="button"
                      onClick={() =>
                        setPkceCodeInput("DEMO-PKCE-AUTH-CODE-SIMULATION")
                      }
                      className="nexus-btn-secondary text-xs text-indigo-400"
                    >
                      填入仿真演示授权码
                    </button>
                  )}
                </div>

                <div className="space-y-2 border-t border-sky-500/20 pt-3">
                  <label className="block text-xs font-medium text-nexus-text">
                    步骤 3：回填浏览器回调地址或授权码完成换证入库
                  </label>
                  <input
                    value={pkceCodeInput}
                    onChange={(e) => setPkceCodeInput(e.target.value)}
                    placeholder="粘贴完整回调网址或 code 参数值..."
                    className="nexus-input font-mono text-xs"
                  />
                  <div className="flex justify-end">
                    <button
                      type="button"
                      disabled={busyKey !== null}
                      onClick={() => void handleCompletePkce()}
                      className="nexus-btn-primary text-xs"
                    >
                      校验并完成加密入库
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {/* 模式二：本地凭据文件导入 */}
        {addMode === "import" && (
          <form
            onSubmit={handleImportCredentials}
            className="mt-4 space-y-3 border-t border-nexus-border pt-4"
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">
                  初始计算单元余额
                </label>
                <input
                  type="number"
                  step="0.1"
                  value={accForm.cu_balance}
                  onChange={(e) =>
                    setAccForm({ ...accForm, cu_balance: Number(e.target.value) })
                  }
                  className="nexus-input font-mono"
                />
              </div>
              <div className="flex items-end">
                <label className="nexus-btn-secondary w-full cursor-pointer text-xs">
                  <Upload className="h-3.5 w-3.5" />
                  从本地选择凭据 JSON 文件
                  <input
                    type="file"
                    accept=".json,application/json"
                    className="hidden"
                    onChange={(e) => void handleUploadCredFile(e.target.files?.[0])}
                  />
                </label>
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                本地开放授权凭据 JSON 内容
              </label>
              <textarea
                rows={5}
                value={importJsonText}
                onChange={(e) => setImportJsonText(e.target.value)}
                className="nexus-input font-mono text-xs"
              />
            </div>
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={busyKey !== null}
                className="nexus-btn-primary"
              >
                加密导入保险库
              </button>
            </div>
          </form>
        )}

        {/* 模式三：快速手动登记 */}
        {addMode === "manual" && (
          <form
            onSubmit={handleCreateManualAccount}
            className="mt-4 space-y-3 border-t border-nexus-border pt-4"
          >
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                初始计算单元余额
              </label>
              <input
                type="number"
                step="0.1"
                value={accForm.cu_balance}
                onChange={(e) =>
                  setAccForm({ ...accForm, cu_balance: Number(e.target.value) })
                }
                className="nexus-input font-mono"
              />
            </div>
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={busyKey !== null}
                className="nexus-btn-primary"
              >
                确认登记账号
              </button>
            </div>
          </form>
        )}
      </Modal>

      {/* ======================== 弹窗：编辑账号配置 ======================== */}
      <Modal
        open={Boolean(editingAccount)}
        onClose={() => setEditingAccount(null)}
        title={`编辑账号 · ${editingAccount?.alias || ""}`}
        size="md"
      >
        <form onSubmit={handleSaveEditAccount} className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">账号别名</label>
              <input
                value={editForm.alias}
                onChange={(e) => setEditForm({ ...editForm, alias: e.target.value })}
                className="nexus-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">剩余计算单元</label>
              <input
                type="number"
                step="0.1"
                value={editForm.cu_balance}
                onChange={(e) =>
                  setEditForm({ ...editForm, cu_balance: Number(e.target.value) })
                }
                className="nexus-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">订阅档位</label>
              <select
                value={editForm.tier}
                onChange={(e) =>
                  setEditForm({ ...editForm, tier: e.target.value as AccountTier })
                }
                className="nexus-select"
              >
                <option value="free">免费版</option>
                <option value="pro">专业版</option>
                <option value="pro_plus">专业加强版</option>
                <option value="enterprise">超级企业版</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">存算分离角色</label>
              <select
                value={editForm.role}
                onChange={(e) =>
                  setEditForm({ ...editForm, role: e.target.value as AccountRole })
                }
                className="nexus-select"
              >
                <option value="compute">纯算力号</option>
                <option value="storage">纯存储号</option>
                <option value="hybrid">存算一体号</option>
              </select>
            </div>
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              绑定独立存储账号
            </label>
            <select
              value={editForm.storage_account_id}
              onChange={(e) =>
                setEditForm({ ...editForm, storage_account_id: e.target.value })
              }
              className="nexus-select"
            >
              <option value="">不绑定</option>
              {storageAccounts
                .filter((sa) => sa.id !== editingAccount?.id)
                .map((sa) => (
                  <option key={sa.id} value={sa.id}>
                    {sa.alias}
                  </option>
                ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              更新独立出口代理（留空则保持原代理不变）
            </label>
            <input
              value={editForm.proxy_url}
              onChange={(e) => setEditForm({ ...editForm, proxy_url: e.target.value })}
              placeholder="http://user:pass@proxy.example.invalid:8080"
              className="nexus-input font-mono text-xs"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setEditingAccount(null)}
              className="nexus-btn-secondary"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busyKey !== null}
              className="nexus-btn-primary"
            >
              保存修改
            </button>
          </div>
        </form>
      </Modal>

      {/* ======================== 弹窗：追加 90 天计算单元批次 ======================== */}
      <Modal
        open={Boolean(batchTarget)}
        onClose={() => setBatchTarget(null)}
        title={`追加 90 天算力批次 · ${batchTarget?.alias || ""}`}
        subtitle="新批次将按先进先出（FIFO）顺序参与到期倒计时与扣费核算"
        size="sm"
      >
        <form onSubmit={handleAddBatch} className="space-y-3">
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              新增计算单元数量
            </label>
            <input
              type="number"
              step="1"
              min="1"
              value={batchForm.granted_cu}
              onChange={(e) =>
                setBatchForm({ ...batchForm, granted_cu: Number(e.target.value) })
              }
              className="nexus-input font-mono"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              有效周期（天，默认 90 天）
            </label>
            <input
              type="number"
              min="1"
              max="365"
              value={batchForm.valid_days}
              onChange={(e) =>
                setBatchForm({ ...batchForm, valid_days: Number(e.target.value) })
              }
              className="nexus-input font-mono"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">批次备注</label>
            <input
              value={batchForm.note}
              onChange={(e) => setBatchForm({ ...batchForm, note: e.target.value })}
              className="nexus-input"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setBatchTarget(null)}
              className="nexus-btn-secondary"
            >
              取消
            </button>
            <button type="submit" disabled={busyKey !== null} className="nexus-btn-primary">
              确认入账
            </button>
          </div>
        </form>
      </Modal>

      {/* ======================== 弹窗：纳管自有安全外壳显卡机 ======================== */}
      <Modal
        open={sshModalOpen}
        onClose={() => setSshModalOpen(false)}
        title="纳管自有安全外壳显卡服务器"
        subtitle="将机房/云主机显卡机并入星穹混合算力池，统一参与大模型网关路由与工作台管理"
        size="md"
      >
        <form onSubmit={handleCreateSshNode} className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">节点名称</label>
              <input
                value={sshForm.name}
                onChange={(e) => setSshForm({ ...sshForm, name: e.target.value })}
                placeholder="例如：实验室双卡 4090"
                className="nexus-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">显卡型号</label>
              <input
                value={sshForm.gpu_type}
                onChange={(e) => setSshForm({ ...sshForm, gpu_type: e.target.value })}
                className="nexus-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">安全外壳主机地址</label>
              <input
                value={sshForm.ssh_host}
                onChange={(e) => setSshForm({ ...sshForm, ssh_host: e.target.value })}
                placeholder="198.51.100.10"
                className="nexus-input font-mono"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">端口</label>
                <input
                  type="number"
                  value={sshForm.ssh_port}
                  onChange={(e) =>
                    setSshForm({ ...sshForm, ssh_port: Number(e.target.value) })
                  }
                  className="nexus-input font-mono"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs text-nexus-secondary">登录用户</label>
                <input
                  value={sshForm.ssh_user}
                  onChange={(e) => setSshForm({ ...sshForm, ssh_user: e.target.value })}
                  className="nexus-input font-mono"
                />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">总显存（GB）</label>
              <input
                type="number"
                value={sshForm.vram_total_gb}
                onChange={(e) =>
                  setSshForm({ ...sshForm, vram_total_gb: Number(e.target.value) })
                }
                className="nexus-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">磁盘容量（GB）</label>
              <input
                type="number"
                value={sshForm.disk_total_gb}
                onChange={(e) =>
                  setSshForm({ ...sshForm, disk_total_gb: Number(e.target.value) })
                }
                className="nexus-input font-mono"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">认证方式</label>
              <select
                value={sshForm.auth_type}
                onChange={(e) =>
                  setSshForm({
                    ...sshForm,
                    auth_type: e.target.value as "private_key" | "password"
                  })
                }
                className="nexus-select"
              >
                <option value="private_key">安全外壳私钥</option>
                <option value="password">账户登录密码</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-nexus-secondary">
                本地推理服务端点（可选）
              </label>
              <input
                value={sshForm.endpoint_url}
                onChange={(e) =>
                  setSshForm({ ...sshForm, endpoint_url: e.target.value })
                }
                placeholder="http://198.51.100.10:8000"
                className="nexus-input font-mono text-xs"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">
              {sshForm.auth_type === "private_key"
                ? "安全外壳私钥内容（入库即加密，永不回传）"
                : "登录密码（入库即加密，永不回传）"}
            </label>
            <textarea
              rows={3}
              value={sshForm.credential}
              onChange={(e) => setSshForm({ ...sshForm, credential: e.target.value })}
              placeholder="粘贴私钥内容或占位演示凭据，如 DEMO-SSH-KEY-TEST-ONLY"
              className="nexus-input font-mono text-xs"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setSshModalOpen(false)}
              className="nexus-btn-secondary"
            >
              取消
            </button>
            <button type="submit" disabled={busyKey !== null} className="nexus-btn-primary">
              加密纳管节点
            </button>
          </div>
        </form>
      </Modal>

      {/* ======================== 弹窗：申请节点独占锁 ======================== */}
      <Modal
        open={Boolean(lockTarget)}
        onClose={() => setLockTarget(null)}
        title={`申请独占锁 · ${lockTarget?.name || ""}`}
        subtitle="加锁后其他抢卡任务或网关部署将自动避让，防止显存撞车"
        size="sm"
      >
        <form onSubmit={handleLockNode} className="space-y-3">
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">持有者标识</label>
            <input
              value={lockHolderInput}
              onChange={(e) => setLockHolderInput(e.target.value)}
              className="nexus-input font-mono"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-nexus-secondary">占用原因</label>
            <input
              value={lockReasonInput}
              onChange={(e) => setLockReasonInput(e.target.value)}
              className="nexus-input"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setLockTarget(null)}
              className="nexus-btn-secondary"
            >
              取消
            </button>
            <button type="submit" disabled={busyKey !== null} className="nexus-btn-primary">
              确认加锁
            </button>
          </div>
        </form>
      </Modal>

      {/* ======================== 弹窗：释放二次停费核验回执 ======================== */}
      <Modal
        open={Boolean(releaseReceipt)}
        onClose={() => setReleaseReceipt(null)}
        title="节点释放与二次停费核验回执"
        size="sm"
        footer={
          <button
            type="button"
            onClick={() => setReleaseReceipt(null)}
            className="nexus-btn-primary"
          >
            我已确认
          </button>
        }
      >
        {releaseReceipt && (
          <div className="space-y-3 text-xs">
            <div className="rounded-xl border border-emerald-500/35 bg-emerald-500/10 p-3.5 text-emerald-700 dark:text-emerald-200">
              {releaseReceipt.message}
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <div className="rounded-lg bg-nexus-elevated p-3">
                <div className="text-nexus-muted">停费复核次数</div>
                <div className="mt-1 font-mono text-base font-semibold text-nexus-text">
                  {releaseReceipt.verification_checks} 次确认
                </div>
              </div>
              <div className="rounded-lg bg-nexus-elevated p-3">
                <div className="text-nexus-muted">本次结算消耗</div>
                <div className="mt-1 font-mono text-base font-semibold text-sky-400">
                  {formatNum(releaseReceipt.settled_cu, 2)} 计算单元
                </div>
              </div>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-nexus-border px-3 py-2">
              <span className="text-nexus-muted">防幽灵计费状态</span>
              <StatusBadge
                tone={releaseReceipt.billing_verified_stopped ? "success" : "warning"}
                label={
                  releaseReceipt.billing_verified_stopped
                    ? "已核验完全停费"
                    : "需人工复查"
                }
              />
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
