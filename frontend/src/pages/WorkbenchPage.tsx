// 页面四：远程节点工作台（代码执行台、远程文件管理器、交互式网页终端 + 安全外壳配置一键复制）
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Play,
  FolderOpen,
  FileCode2,
  TerminalSquare,
  Upload,
  Download,
  FolderPlus,
  FilePlus2,
  Save,
  Trash2,
  RefreshCw,
  Copy,
  Check,
  KeyRound,
  ChevronRight,
  Send,
  PlugZap,
  Clock
} from "lucide-react";
import {
  apiDownloadFile,
  apiRequest,
  buildWebSocketUrl
} from "../lib/api";
import { useApp } from "../context/AppContext";
import {
  copyToClipboard,
  formatBytes,
  formatShortTime
} from "../lib/format";
import {
  EmptyState,
  Modal,
  StatusBadge
} from "../components/UiPrimitives";
import type {
  NodeOut,
  PoolNodesResponse,
  RemoteFileItem,
  SshConfigResponse,
  WorkbenchExecOut
} from "../types/api";
import { NODE_STATUS_LABELS } from "../types/api";

const CODE_TEMPLATES: Array<{
  title: string;
  language: "python" | "bash";
  code: string;
}> = [
  {
    title: "探测显卡与算力环境",
    language: "python",
    code: `# 检查当前远程节点的运行时与显卡环境信息
import os, platform, datetime
print("当前主机架构:", platform.platform())
print("当前时间:", datetime.datetime.now().isoformat())
print("工作目录:", os.getcwd())
`
  },
  {
    title: "显存与磁盘健康快检",
    language: "bash",
    code: `# 一键检查显卡、内存与磁盘水位
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
df -h /
`
  },
  {
    title: "写入测试产物文件",
    language: "python",
    code: `# 在远端工作目录生成一份实验日志摘要
summary = {"status": "ok", "note": "星穹远程执行台验证输出"}
print("任务执行结果:", summary)
`
  }
];

const QUICK_TERMINAL_CMDS = [
  "nvidia-smi",
  "df -h",
  "ls -la",
  "pwd",
  "ps aux",
  "help"
];

export function WorkbenchPage() {
  const { mode, workbenchNodeId, pushToast } = useApp();

  const [nodes, setNodes] = useState<NodeOut[]>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string>("");
  const [activeTab, setActiveTab] = useState<"exec" | "files" | "terminal">("exec");

  // 代码执行台状态
  const [language, setLanguage] = useState<"python" | "bash">("python");
  const [code, setCode] = useState(CODE_TEMPLATES[0].code);
  const [runningCode, setRunningCode] = useState(false);
  const [execResult, setExecResult] = useState<WorkbenchExecOut | null>(null);
  const [execHistory, setExecHistory] = useState<WorkbenchExecOut[]>([]);

  // 远程文件管理器状态
  const [currentPath, setCurrentPath] = useState("");
  const [files, setFiles] = useState<RemoteFileItem[]>([]);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [editingFilePath, setEditingFilePath] = useState<string | null>(null);
  const [editingFileContent, setEditingFileContent] = useState("");
  const [savingFile, setSavingFile] = useState(false);
  const [mkdirOpen, setMkdirOpen] = useState(false);
  const [newDirName, setNewDirName] = useState("");
  const [newFileOpen, setNewFileOpen] = useState(false);
  const [newFileName, setNewFileName] = useState("");

  // 交互式网页终端 WebSocket 状态
  const [wsConnected, setWsConnected] = useState(false);
  const [termLines, setTermLines] = useState<string[]>([]);
  const [termInput, setTermInput] = useState("");
  const [termHistory, setTermHistory] = useState<string[]>([]);
  const [termHistoryIdx, setTermHistoryIdx] = useState(-1);
  const [wsReconnectTick, setWsReconnectTick] = useState(0);
  const wsRef = useRef<WebSocket | null>(null);
  const termScrollRef = useRef<HTMLDivElement>(null);

  // 安全外壳配置弹窗
  const [sshModalOpen, setSshModalOpen] = useState(false);
  const [sshConfig, setSshConfig] = useState<SshConfigResponse | null>(null);
  const [copiedField, setCopiedField] = useState<string | null>(null);

  // 加载算力池节点列表
  const loadNodes = useCallback(async () => {
    try {
      const res = await apiRequest<PoolNodesResponse>("/api/pool/nodes");
      const items = res.items || [];
      setNodes(items);
      setSelectedNodeId((prev) => {
        if (workbenchNodeId && items.some((n) => n.id === workbenchNodeId)) {
          return workbenchNodeId;
        }
        if (prev && items.some((n) => n.id === prev)) return prev;
        return items[0]?.id || "";
      });
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "加载算力节点失败");
    }
  }, [pushToast, workbenchNodeId]);

  useEffect(() => {
    void loadNodes();
  }, [loadNodes, mode]);

  useEffect(() => {
    if (workbenchNodeId && nodes.some((n) => n.id === workbenchNodeId)) {
      setSelectedNodeId(workbenchNodeId);
    }
  }, [workbenchNodeId, nodes]);

  const currentNode = nodes.find((n) => n.id === selectedNodeId) ?? null;

  // 加载执行历史
  const loadExecHistory = useCallback(async (nodeId: string) => {
    if (!nodeId) return;
    try {
      const res = await apiRequest<{ items: WorkbenchExecOut[] }>(
        `/api/workbench/${nodeId}/exec/history`
      );
      setExecHistory(res.items || []);
    } catch {
      setExecHistory([]);
    }
  }, []);

  // 加载远端目录列表
  const loadFiles = useCallback(
    async (nodeId: string, path: string) => {
      if (!nodeId) return;
      setLoadingFiles(true);
      try {
        const res = await apiRequest<{ path: string; items: RemoteFileItem[] }>(
          `/api/workbench/${nodeId}/files?path=${encodeURIComponent(path)}`
        );
        setCurrentPath(res.path || "");
        setFiles(res.items || []);
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : "读取远端目录失败");
      } finally {
        setLoadingFiles(false);
      }
    },
    [pushToast]
  );

  useEffect(() => {
    if (!selectedNodeId) return;
    setEditingFilePath(null);
    setExecResult(null);
    void loadExecHistory(selectedNodeId);
    void loadFiles(selectedNodeId, "");
  }, [selectedNodeId, loadExecHistory, loadFiles]);

  // WebSocket 终端生命周期管理（仅当切换到终端页且节点存在时建立连接）
  useEffect(() => {
    if (activeTab !== "terminal" || !selectedNodeId) {
      wsRef.current?.close();
      wsRef.current = null;
      setWsConnected(false);
      return;
    }

    const wsUrl = buildWebSocketUrl(`/api/workbench/${selectedNodeId}/terminal`);
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    setTermLines((prev) => [
      ...prev.slice(-120),
      `>>> 正在连接节点 [${selectedNodeId}] 交互式网页终端...`
    ]);

    ws.onopen = () => {
      setWsConnected(true);
      setTermLines((prev) => [...prev, ">>> 终端双向通道已就绪，可输入命令或点击上方快捷指令。"]);
    };

    ws.onmessage = (evt) => {
      const text = typeof evt.data === "string" ? evt.data : String(evt.data);
      const chunks = text.replace(/\r\n/g, "\n").split("\n");
      setTermLines((prev) => [...prev, ...chunks].slice(-300));
    };

    ws.onerror = () => {
      setWsConnected(false);
      setTermLines((prev) => [...prev, ">>> [连接异常] 网页终端通信中断，可点击重连。"]);
    };

    ws.onclose = () => {
      setWsConnected(false);
    };

    return () => {
      ws.close();
      if (wsRef.current === ws) {
        wsRef.current = null;
      }
    };
  }, [activeTab, selectedNodeId, wsReconnectTick]);

  useEffect(() => {
    if (termScrollRef.current) {
      termScrollRef.current.scrollTop = termScrollRef.current.scrollHeight;
    }
  }, [termLines]);

  // ======================== 代码执行台逻辑 ========================
  const handleRunCode = async () => {
    if (!selectedNodeId || !code.trim()) return;
    setRunningCode(true);
    try {
      const res = await apiRequest<WorkbenchExecOut>(
        `/api/workbench/${selectedNodeId}/exec`,
        {
          method: "POST",
          body: {
            language,
            code,
            timeout_seconds: 30
          }
        }
      );
      setExecResult(res);
      pushToast(
        res.exit_code === 0 ? "success" : "error",
        res.exit_code === 0
          ? `代码执行成功（耗时 ${res.duration_ms} 毫秒）`
          : `代码执行返回非零退出码 ${res.exit_code}`
      );
      await loadExecHistory(selectedNodeId);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "代码执行失败");
    } finally {
      setRunningCode(false);
    }
  };

  // ======================== 文件管理器逻辑 ========================
  const handleOpenFile = async (item: RemoteFileItem) => {
    if (!selectedNodeId) return;
    if (item.is_dir) {
      await loadFiles(selectedNodeId, item.path);
      return;
    }
    try {
      const res = await apiRequest<{ path: string; content: string }>(
        `/api/workbench/${selectedNodeId}/files/content?path=${encodeURIComponent(
          item.path
        )}&download=false`
      );
      setEditingFilePath(res.path);
      setEditingFileContent(res.content ?? "");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "读取文件内容失败");
    }
  };

  const handleSaveFile = async () => {
    if (!selectedNodeId || !editingFilePath) return;
    setSavingFile(true);
    try {
      await apiRequest(`/api/workbench/${selectedNodeId}/files/content`, {
        method: "PUT",
        body: {
          path: editingFilePath,
          content: editingFileContent
        }
      });
      pushToast("success", `文件「${editingFilePath}」已保存`);
      await loadFiles(selectedNodeId, currentPath);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "保存文件失败");
    } finally {
      setSavingFile(false);
    }
  };

  const handleUploadFile = async (file: File | undefined) => {
    if (!file || !selectedNodeId) return;
    const formData = new FormData();
    formData.append("file", file);
    if (currentPath) {
      formData.append("dir_path", currentPath);
    }
    try {
      await apiRequest(`/api/workbench/${selectedNodeId}/files/upload`, {
        method: "POST",
        body: formData
      });
      pushToast("success", `文件「${file.name}」上传成功`);
      await loadFiles(selectedNodeId, currentPath);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "上传文件失败");
    }
  };

  const handleCreateDir = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedNodeId || !newDirName.trim()) return;
    const target = currentPath
      ? `${currentPath.replace(/\/+$/, "")}/${newDirName.trim()}`
      : newDirName.trim();
    try {
      await apiRequest(`/api/workbench/${selectedNodeId}/files/mkdir`, {
        method: "POST",
        body: { path: target }
      });
      pushToast("success", `目录「${target}」已创建`);
      setMkdirOpen(false);
      setNewDirName("");
      await loadFiles(selectedNodeId, currentPath);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "创建目录失败");
    }
  };

  const handleCreateNewFile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedNodeId || !newFileName.trim()) return;
    const target = currentPath
      ? `${currentPath.replace(/\/+$/, "")}/${newFileName.trim()}`
      : newFileName.trim();
    try {
      await apiRequest(`/api/workbench/${selectedNodeId}/files/content`, {
        method: "PUT",
        body: { path: target, content: "# 新建远端脚本文件\n" }
      });
      setNewFileOpen(false);
      setNewFileName("");
      setEditingFilePath(target);
      setEditingFileContent("# 新建远端脚本文件\n");
      pushToast("success", `文件「${target}」已创建并打开编辑`);
      await loadFiles(selectedNodeId, currentPath);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "新建文件失败");
    }
  };

  const handleDeleteFile = async (item: RemoteFileItem) => {
    if (!selectedNodeId) return;
    try {
      await apiRequest(
        `/api/workbench/${selectedNodeId}/files?path=${encodeURIComponent(
          item.path
        )}`,
        { method: "DELETE" }
      );
      if (editingFilePath === item.path) {
        setEditingFilePath(null);
        setEditingFileContent("");
      }
      pushToast("success", `已删除「${item.name}」`);
      await loadFiles(selectedNodeId, currentPath);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "删除失败");
    }
  };

  const handleDownloadFile = async (item: RemoteFileItem) => {
    if (!selectedNodeId || item.is_dir) return;
    try {
      await apiDownloadFile(
        `/api/workbench/${selectedNodeId}/files/content?path=${encodeURIComponent(
          item.path
        )}&download=true`,
        item.name
      );
      pushToast("success", `已开始下载「${item.name}」`);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "下载文件失败");
    }
  };

  // ======================== 网页终端命令发送 ========================
  const sendTerminalCommand = (cmd: string) => {
    const trimmed = cmd.trim();
    if (!trimmed) return;
    if (trimmed === "clear" || trimmed === "cls") {
      setTermLines([]);
      setTermInput("");
      return;
    }
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      pushToast("error", "网页终端尚未连接，请先点击重连");
      return;
    }
    setTermLines((prev) => [...prev, `$ ${trimmed}`]);
    wsRef.current.send(JSON.stringify({ type: "input", data: trimmed }));
    setTermHistory((prev) => [trimmed, ...prev.slice(0, 40)]);
    setTermHistoryIdx(-1);
    setTermInput("");
  };

  const handleOpenSshConfig = async () => {
    if (!selectedNodeId) return;
    try {
      const res = await apiRequest<SshConfigResponse>(
        `/api/workbench/${selectedNodeId}/ssh-config`
      );
      setSshConfig(res);
      setSshModalOpen(true);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "导出安全外壳配置失败");
    }
  };

  const copyTextWithBadge = async (key: string, text: string) => {
    await copyToClipboard(text);
    setCopiedField(key);
    window.setTimeout(() => setCopiedField(null), 1600);
    pushToast("success", "已复制至剪贴板");
  };

  const breadcrumbs = currentPath
    ? currentPath.split("/").filter(Boolean)
    : [];

  return (
    <div className="space-y-5">
      {/* 顶部节点选择器与安全外壳配置导出 */}
      <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-nexus-text">
            远程节点三合一工作台
          </h2>
          <p className="mt-1 text-xs text-nexus-muted">
            直连算力池任意显卡节点，一站式完成远程代码执行、文件编辑传输、交互式网页终端与安全外壳配置导出。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedNodeId}
            onChange={(e) => setSelectedNodeId(e.target.value)}
            className="nexus-select w-64 font-medium"
            aria-label="选择目标远程节点"
          >
            {nodes.length === 0 && <option value="">暂无可用节点</option>}
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name} · {n.gpu_type}（{NODE_STATUS_LABELS[n.status]}）
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={!selectedNodeId}
            onClick={() => void handleOpenSshConfig()}
            className="nexus-btn-secondary"
          >
            <KeyRound className="h-4 w-4 text-sky-400" />
            安全外壳配置一键复制
          </button>
        </div>
      </div>

      {/* 当前节点遥测条 + 三合一模块切换 */}
      {!currentNode ? (
        <EmptyState
          icon={<TerminalSquare className="h-6 w-6" />}
          title="尚未选中算力节点"
          description="请先在「账号与混合算力池」或「并发抢卡台」拉起至少一个算力节点。"
        />
      ) : (
        <>
          <div className="nexus-card flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <StatusBadge
                tone={currentNode.status === "running" ? "success" : "info"}
                label={NODE_STATUS_LABELS[currentNode.status]}
                pulse={currentNode.status === "running"}
              />
              <span className="font-semibold text-nexus-text">
                {currentNode.name}
              </span>
              <span className="font-mono text-nexus-secondary">
                {currentNode.gpu_type} · 显存 {currentNode.vram_used_gb.toFixed(1)}/
                {currentNode.vram_total_gb} GB
              </span>
              <span className="font-mono text-nexus-muted">
                磁盘 {currentNode.disk_used_gb.toFixed(0)}/
                {currentNode.disk_total_gb} GB
              </span>
            </div>

            <div className="inline-flex rounded-xl border border-nexus-border bg-nexus-elevated p-1 text-xs">
              {(
                [
                  ["exec", "代码执行台", <FileCode2 key="i1" className="h-3.5 w-3.5" />],
                  ["files", "远程文件管理器", <FolderOpen key="i2" className="h-3.5 w-3.5" />],
                  ["terminal", "交互式网页终端", <TerminalSquare key="i3" className="h-3.5 w-3.5" />]
                ] as const
              ).map(([tabKey, label, icon]) => (
                <button
                  key={tabKey}
                  type="button"
                  onClick={() => setActiveTab(tabKey)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
                    activeTab === tabKey
                      ? "bg-nexus-surface text-sky-500 dark:text-sky-300 shadow-sm"
                      : "text-nexus-muted hover:text-nexus-text"
                  }`}
                >
                  {icon}
                  {label}
                </button>
              ))}
            </div>
          </div>

          {/* ======================== 模块 1：代码执行台 ======================== */}
          {activeTab === "exec" && (
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
              <div className="nexus-card flex flex-col p-5 space-y-3 xl:col-span-8">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <select
                      value={language}
                      onChange={(e) =>
                        setLanguage(e.target.value as "python" | "bash")
                      }
                      className="nexus-select w-32 py-1.5 text-xs font-mono"
                    >
                      <option value="python">Python 脚本</option>
                      <option value="bash">Bash 命令</option>
                    </select>
                    <div className="flex flex-wrap gap-1.5">
                      {CODE_TEMPLATES.map((tpl) => (
                        <button
                          key={tpl.title}
                          type="button"
                          onClick={() => {
                            setLanguage(tpl.language);
                            setCode(tpl.code);
                          }}
                          className="rounded-md border border-nexus-border bg-nexus-elevated px-2.5 py-1 text-[11px] text-nexus-secondary hover:border-sky-500/40 hover:text-nexus-text transition"
                        >
                          {tpl.title}
                        </button>
                      ))}
                    </div>
                  </div>

                  <button
                    type="button"
                    disabled={runningCode}
                    onClick={() => void handleRunCode()}
                    className="nexus-btn-primary text-xs"
                  >
                    <Play className="h-3.5 w-3.5" />
                    {runningCode ? "远端执行中..." : "运行代码 (Ctrl+Enter)"}
                  </button>
                </div>

                <textarea
                  rows={10}
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  onKeyDown={(e) => {
                    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                      e.preventDefault();
                      void handleRunCode();
                    }
                  }}
                  spellCheck={false}
                  className="w-full rounded-xl border border-nexus-border bg-[#070b12] p-4 font-mono text-xs leading-relaxed text-sky-100 focus:border-sky-500 focus:outline-none"
                />

                {/* 实时回显输出框 */}
                <div className="rounded-xl border border-nexus-border bg-[#090d16] p-4 font-mono text-xs">
                  <div className="mb-2 flex items-center justify-between text-[11px] text-slate-400">
                    <span>执行输出控制台</span>
                    {execResult && (
                      <span className="flex items-center gap-3">
                        <span
                          className={
                            execResult.exit_code === 0
                              ? "text-emerald-400"
                              : "text-rose-400"
                          }
                        >
                          退出码：{execResult.exit_code}
                        </span>
                        <span>耗时：{execResult.duration_ms} 毫秒</span>
                      </span>
                    )}
                  </div>
                  {!execResult ? (
                    <div className="text-slate-500">
                      点击上方「运行代码」后，远端标准输出与错误流将在此实时回显。
                    </div>
                  ) : (
                    <div className="space-y-2 whitespace-pre-wrap break-words">
                      {execResult.stdout && (
                        <div className="text-emerald-300">{execResult.stdout}</div>
                      )}
                      {execResult.stderr && (
                        <div className="text-rose-400">{execResult.stderr}</div>
                      )}
                      {!execResult.stdout && !execResult.stderr && (
                        <div className="text-slate-500">（无标准输出）</div>
                      )}
                    </div>
                  )}
                </div>
              </div>

              {/* 右侧执行历史 */}
              <div className="nexus-card p-5 space-y-3 xl:col-span-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-nexus-text">
                    执行历史回溯（{execHistory.length}）
                  </h3>
                  <button
                    type="button"
                    onClick={() => void loadExecHistory(selectedNodeId)}
                    className="text-xs text-nexus-muted hover:text-nexus-text"
                  >
                    刷新
                  </button>
                </div>

                <div className="max-h-[460px] space-y-2 overflow-y-auto pr-1">
                  {execHistory.length === 0 ? (
                    <div className="py-8 text-center text-xs text-nexus-muted">
                      该节点暂无历史执行记录
                    </div>
                  ) : (
                    execHistory.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => {
                          setLanguage(
                            item.language === "bash" ? "bash" : "python"
                          );
                          setCode(item.code);
                          setExecResult(item);
                        }}
                        className="w-full rounded-xl border border-nexus-border bg-nexus-elevated/55 p-3 text-left text-xs hover:border-sky-500/40 transition"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono text-[11px] uppercase text-sky-400">
                            {item.language}
                          </span>
                          <span
                            className={`font-mono text-[11px] ${
                              item.exit_code === 0
                                ? "text-emerald-400"
                                : "text-rose-400"
                            }`}
                          >
                            码 {item.exit_code} · {item.duration_ms}ms
                          </span>
                        </div>
                        <div className="mt-1.5 line-clamp-2 font-mono text-[11px] text-nexus-secondary">
                          {item.code}
                        </div>
                        <div className="mt-1.5 flex items-center gap-1 text-[10px] text-nexus-muted">
                          <Clock className="h-3 w-3" />
                          {formatShortTime(item.created_at)}
                        </div>
                      </button>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}

          {/* ======================== 模块 2：远程文件管理器 ======================== */}
          {activeTab === "files" && (
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
              {/* 左侧目录树与文件列表 */}
              <div className="nexus-card p-5 space-y-3 xl:col-span-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1 text-xs">
                    <button
                      type="button"
                      onClick={() => void loadFiles(selectedNodeId, "")}
                      className="rounded px-1.5 py-0.5 font-medium text-sky-400 hover:bg-nexus-elevated"
                    >
                      工作根目录
                    </button>
                    {breadcrumbs.map((seg, idx) => {
                      const target = breadcrumbs.slice(0, idx + 1).join("/");
                      return (
                        <React.Fragment key={target}>
                          <ChevronRight className="h-3.5 w-3.5 text-nexus-muted" />
                          <button
                            type="button"
                            onClick={() => void loadFiles(selectedNodeId, target)}
                            className="rounded px-1.5 py-0.5 text-nexus-secondary hover:bg-nexus-elevated hover:text-nexus-text"
                          >
                            {seg}
                          </button>
                        </React.Fragment>
                      );
                    })}
                  </div>

                  <button
                    type="button"
                    onClick={() => void loadFiles(selectedNodeId, currentPath)}
                    className="rounded p-1 text-nexus-muted hover:text-nexus-text"
                    title="刷新目录"
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 ${loadingFiles ? "animate-spin" : ""}`}
                    />
                  </button>
                </div>

                {/* 文件操作工具栏 */}
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setNewFileOpen(true)}
                    className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
                  >
                    <FilePlus2 className="h-3.5 w-3.5 text-sky-400" />
                    新建文件
                  </button>
                  <button
                    type="button"
                    onClick={() => setMkdirOpen(true)}
                    className="nexus-btn-secondary px-2.5 py-1.5 text-xs"
                  >
                    <FolderPlus className="h-3.5 w-3.5 text-amber-400" />
                    新建目录
                  </button>
                  <label className="nexus-btn-secondary cursor-pointer px-2.5 py-1.5 text-xs">
                    <Upload className="h-3.5 w-3.5 text-emerald-400" />
                    上传文件
                    <input
                      type="file"
                      className="hidden"
                      onChange={(e) => {
                        void handleUploadFile(e.target.files?.[0]);
                        e.target.value = "";
                      }}
                    />
                  </label>
                </div>

                {/* 目录列表 */}
                <div className="divide-y divide-nexus-border rounded-xl border border-nexus-border overflow-hidden">
                  {files.length === 0 ? (
                    <div className="py-10 text-center text-xs text-nexus-muted">
                      当前目录为空，可新建文件或上传本地文件
                    </div>
                  ) : (
                    files.map((item) => {
                      const isSelected = editingFilePath === item.path;
                      return (
                        <div
                          key={item.path}
                          className={`flex items-center justify-between gap-2 px-3 py-2.5 text-xs transition ${
                            isSelected
                              ? "bg-sky-500/15"
                              : "hover:bg-nexus-elevated/60"
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => void handleOpenFile(item)}
                            className="flex min-w-0 flex-1 items-center gap-2 text-left"
                          >
                            {item.is_dir ? (
                              <FolderOpen className="h-4 w-4 shrink-0 text-amber-400" />
                            ) : (
                              <FileCode2 className="h-4 w-4 shrink-0 text-sky-400" />
                            )}
                            <div className="min-w-0">
                              <div className="truncate font-medium text-nexus-text">
                                {item.name}
                              </div>
                              <div className="text-[10px] text-nexus-muted">
                                {item.is_dir ? "目录" : formatBytes(item.size)} ·{" "}
                                {formatShortTime(item.updated_at)}
                              </div>
                            </div>
                          </button>
                          <div className="flex shrink-0 items-center gap-1">
                            {!item.is_dir && (
                              <button
                                type="button"
                                onClick={() => void handleDownloadFile(item)}
                                className="rounded p-1.5 text-nexus-muted hover:bg-nexus-surface hover:text-sky-400"
                                title="下载文件"
                              >
                                <Download className="h-3.5 w-3.5" />
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => void handleDeleteFile(item)}
                              className="rounded p-1.5 text-nexus-muted hover:bg-rose-500/15 hover:text-rose-400"
                              title="删除"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>

              {/* 右侧在线代码编辑器 */}
              <div className="nexus-card flex flex-col p-5 space-y-3 xl:col-span-7">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold text-nexus-text">
                      {editingFilePath
                        ? `正在编辑：${editingFilePath}`
                        : "在线文件预览与编辑器"}
                    </div>
                    <p className="text-xs text-nexus-muted">
                      内置路径穿越安全防线，所有读写严格限定在节点隔离工作区内
                    </p>
                  </div>
                  {editingFilePath && (
                    <button
                      type="button"
                      disabled={savingFile}
                      onClick={() => void handleSaveFile()}
                      className="nexus-btn-primary text-xs"
                    >
                      <Save className="h-3.5 w-3.5" />
                      {savingFile ? "保存中..." : "保存文件"}
                    </button>
                  )}
                </div>

                {editingFilePath ? (
                  <textarea
                    rows={18}
                    value={editingFileContent}
                    onChange={(e) => setEditingFileContent(e.target.value)}
                    spellCheck={false}
                    className="flex-1 rounded-xl border border-nexus-border bg-[#070b12] p-4 font-mono text-xs leading-relaxed text-slate-100 focus:border-sky-500 focus:outline-none"
                  />
                ) : (
                  <EmptyState
                    icon={<FileCode2 className="h-6 w-6" />}
                    title="从左侧点击文件开始在线编辑"
                    description="支持实时编辑训练脚本、配置文件与日志文本，保存即刻写入远端工作区。"
                  />
                )}
              </div>
            </div>
          )}

          {/* ======================== 模块 3：交互式网页终端 ======================== */}
          {activeTab === "terminal" && (
            <div className="nexus-card overflow-hidden">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-nexus-border px-4 py-3">
                <div className="flex items-center gap-2">
                  <PlugZap
                    className={`h-4 w-4 ${
                      wsConnected ? "text-emerald-400" : "text-amber-400"
                    }`}
                  />
                  <span className="text-sm font-semibold text-nexus-text">
                    交互式网页终端 · {currentNode.name}
                  </span>
                  <StatusBadge
                    tone={wsConnected ? "success" : "warning"}
                    label={wsConnected ? "双向套接字在线" : "未连接"}
                    pulse={wsConnected}
                  />
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {QUICK_TERMINAL_CMDS.map((cmd) => (
                    <button
                      key={cmd}
                      type="button"
                      onClick={() => sendTerminalCommand(cmd)}
                      className="rounded-md border border-nexus-border bg-nexus-elevated px-2 py-1 font-mono text-[11px] text-nexus-secondary hover:border-sky-500/40 hover:text-sky-400 transition"
                    >
                      {cmd}
                    </button>
                  ))}
                  <button
                    type="button"
                    onClick={() => setWsReconnectTick((n) => n + 1)}
                    className="nexus-btn-secondary px-2.5 py-1 text-xs"
                  >
                    重连
                  </button>
                  <button
                    type="button"
                    onClick={() => setTermLines([])}
                    className="nexus-btn-secondary px-2.5 py-1 text-xs"
                  >
                    清屏
                  </button>
                </div>
              </div>

              <div
                ref={termScrollRef}
                className="h-[380px] overflow-y-auto bg-[#06090f] p-4 font-mono text-xs leading-relaxed text-emerald-300"
              >
                {termLines.map((line, i) => (
                  <div
                    key={i}
                    className={`whitespace-pre-wrap break-all ${
                      line.startsWith("$ ")
                        ? "text-sky-300 font-semibold"
                        : line.startsWith(">>>")
                        ? "text-slate-400"
                        : "text-emerald-200"
                    }`}
                  >
                    {line || " "}
                  </div>
                ))}
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  sendTerminalCommand(termInput);
                }}
                className="flex items-center gap-2 border-t border-slate-800 bg-[#0a0f18] px-4 py-3"
              >
                <span className="font-mono text-xs font-bold text-sky-400">
                  nexus@{currentNode.id.slice(0, 12)}:~$
                </span>
                <input
                  value={termInput}
                  onChange={(e) => setTermInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "ArrowUp" && termHistory.length > 0) {
                      e.preventDefault();
                      const next = Math.min(
                        termHistory.length - 1,
                        termHistoryIdx + 1
                      );
                      setTermHistoryIdx(next);
                      setTermInput(termHistory[next]);
                    } else if (e.key === "ArrowDown") {
                      e.preventDefault();
                      const next = termHistoryIdx - 1;
                      if (next < 0) {
                        setTermHistoryIdx(-1);
                        setTermInput("");
                      } else {
                        setTermHistoryIdx(next);
                        setTermInput(termHistory[next]);
                      }
                    }
                  }}
                  placeholder="输入运维指令后按回车发送（支持上下方向键翻查历史命令）..."
                  className="flex-1 bg-transparent font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none"
                />
                <button
                  type="submit"
                  className="nexus-btn-primary px-3 py-1.5 text-xs"
                >
                  <Send className="h-3.5 w-3.5" />
                  发送
                </button>
              </form>
            </div>
          )}
        </>
      )}

      {/* 弹窗：新建目录 */}
      <Modal
        open={mkdirOpen}
        onClose={() => setMkdirOpen(false)}
        title="新建远端目录"
        size="sm"
      >
        <form onSubmit={handleCreateDir} className="space-y-3">
          <input
            value={newDirName}
            onChange={(e) => setNewDirName(e.target.value)}
            placeholder="例如：experiments"
            className="nexus-input font-mono"
            autoFocus
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setMkdirOpen(false)}
              className="nexus-btn-secondary"
            >
              取消
            </button>
            <button type="submit" className="nexus-btn-primary">
              创建目录
            </button>
          </div>
        </form>
      </Modal>

      {/* 弹窗：新建文件 */}
      <Modal
        open={newFileOpen}
        onClose={() => setNewFileOpen(false)}
        title="新建远端文本文件"
        size="sm"
      >
        <form onSubmit={handleCreateNewFile} className="space-y-3">
          <input
            value={newFileName}
            onChange={(e) => setNewFileName(e.target.value)}
            placeholder="例如：train_eval.py"
            className="nexus-input font-mono"
            autoFocus
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setNewFileOpen(false)}
              className="nexus-btn-secondary"
            >
              取消
            </button>
            <button type="submit" className="nexus-btn-primary">
              创建并编辑
            </button>
          </div>
        </form>
      </Modal>

      {/* 弹窗：安全外壳配置一键复制 */}
      <Modal
        open={sshModalOpen}
        onClose={() => setSshModalOpen(false)}
        title="安全外壳配置与编辑器远程直连"
        subtitle="可直接追加至本机 ~/.ssh/config，或在本地代码编辑器中一键远程挂载"
        size="md"
      >
        {sshConfig && (
          <div className="space-y-4 text-xs">
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="font-medium text-nexus-secondary">
                  配置文件片段（~/.ssh/config）
                </span>
                <button
                  type="button"
                  onClick={() =>
                    void copyTextWithBadge("ssh_config", sshConfig.ssh_config)
                  }
                  className="inline-flex items-center gap-1 text-sky-400 hover:underline"
                >
                  {copiedField === "ssh_config" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-400" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                  一键复制片段
                </button>
              </div>
              <pre className="overflow-x-auto rounded-xl border border-nexus-border bg-[#070b12] p-3.5 font-mono text-[11px] text-sky-200">
                {sshConfig.ssh_config}
              </pre>
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="font-medium text-nexus-secondary">终端连接命令</span>
                <button
                  type="button"
                  onClick={() =>
                    void copyTextWithBadge("cmd", sshConfig.connect_command)
                  }
                  className="inline-flex items-center gap-1 text-sky-400 hover:underline"
                >
                  {copiedField === "cmd" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-400" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                  复制命令
                </button>
              </div>
              <div className="rounded-lg border border-nexus-border bg-nexus-elevated px-3 py-2 font-mono text-[11px] text-nexus-text">
                {sshConfig.connect_command}
              </div>
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="font-medium text-nexus-secondary">
                  编辑器远程直连地址
                </span>
                <button
                  type="button"
                  onClick={() =>
                    void copyTextWithBadge("uri", sshConfig.vscode_remote_uri)
                  }
                  className="inline-flex items-center gap-1 text-sky-400 hover:underline"
                >
                  {copiedField === "uri" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-400" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                  复制地址
                </button>
              </div>
              <div className="break-all rounded-lg border border-nexus-border bg-nexus-elevated px-3 py-2 font-mono text-[11px] text-nexus-secondary">
                {sshConfig.vscode_remote_uri}
              </div>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
