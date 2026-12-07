// 星穹算力台全局上下文（鉴权状态、主题切换、隐私打码、全局算力摘要、吐司通知与跨页导航）
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState
} from "react";
import {
  apiRequest,
  getStoredToken,
  setStoredToken,
  setUnauthorizedHandler
} from "../lib/api";
import type {
  AccountOut,
  AccountsListResponse,
  AuthStatusResponse,
  NodeOut,
  PageKey,
  PoolNodesResponse,
  RuntimeMode,
  SystemSettingsResponse
} from "../types/api";

export interface ToastItem {
  id: string;
  type: "success" | "error" | "info";
  message: string;
}

interface AppContextValue {
  // 鉴权状态
  authLoading: boolean;
  authenticated: boolean;
  authStatus: AuthStatusResponse | null;
  loginWithPassword: (password: string) => Promise<void>;
  logout: () => Promise<void>;
  refreshAuth: () => Promise<void>;

  // 主题与隐私打码
  theme: "dark" | "light";
  toggleTheme: () => void;
  privacyMask: boolean;
  setPrivacyMask: (v: boolean) => void;
  togglePrivacyMask: () => void;

  // 全局运行态摘要
  mode: RuntimeMode;
  siteTitle: string;
  accounts: AccountOut[];
  nodes: NodeOut[];
  totalCuBalance: number;
  activeNodesCount: number;
  refreshGlobal: () => Promise<void>;
  switchRuntimeMode: (nextMode: RuntimeMode) => Promise<void>;

  // 页面路由与工作台直达
  activePage: PageKey;
  setActivePage: (page: PageKey) => void;
  workbenchNodeId: string | null;
  openNodeInWorkbench: (nodeId: string) => void;

  // 全局搜索快捷键面板
  commandOpen: boolean;
  setCommandOpen: (v: boolean) => void;

  // 吐司提示
  toasts: ToastItem[];
  pushToast: (type: ToastItem["type"], message: string) => void;
  dismissToast: (id: string) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

const THEME_STORAGE_KEY = "colab_nexus_theme";
const PRIVACY_STORAGE_KEY = "colab_nexus_privacy_mask";

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [authLoading, setAuthLoading] = useState(true);
  const [authenticated, setAuthenticated] = useState(false);
  const [authStatus, setAuthStatus] = useState<AuthStatusResponse | null>(null);

  const [theme, setTheme] = useState<"dark" | "light">(() => {
    try {
      const saved = localStorage.getItem(THEME_STORAGE_KEY);
      if (saved === "light" || saved === "dark") return saved;
    } catch {
      // 忽略
    }
    return "dark";
  });

  const [privacyMask, setPrivacyMaskState] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem(PRIVACY_STORAGE_KEY);
      if (saved === "1") return true;
      if (saved === "0") return false;
    } catch {
      // 忽略
    }
    return false;
  });

  const [mode, setMode] = useState<RuntimeMode>("simulation");
  const [siteTitle, setSiteTitle] = useState("星穹算力台");
  const [accounts, setAccounts] = useState<AccountOut[]>([]);
  const [nodes, setNodes] = useState<NodeOut[]>([]);
  const [totalCuBalance, setTotalCuBalance] = useState(0);
  const [activeNodesCount, setActiveNodesCount] = useState(0);

  const [activePage, setActivePage] = useState<PageKey>("dashboard");
  const [workbenchNodeId, setWorkbenchNodeId] = useState<string | null>(null);
  const [commandOpen, setCommandOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const privacySyncedRef = useRef(false);

  const pushToast = useCallback((type: ToastItem["type"], message: string) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [...prev.slice(-4), { id, type, message }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 3800);
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  // 同步深色/浅色主题至 html 根节点
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "dark") {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // 忽略
    }
  }, [theme]);

  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  }, []);

  const setPrivacyMask = useCallback((v: boolean) => {
    setPrivacyMaskState(v);
    try {
      localStorage.setItem(PRIVACY_STORAGE_KEY, v ? "1" : "0");
    } catch {
      // 忽略
    }
  }, []);

  const togglePrivacyMask = useCallback(() => {
    setPrivacyMask(!privacyMask);
  }, [privacyMask, setPrivacyMask]);

  // 刷新全局顶栏摘要（账号、节点、设置）
  const refreshGlobal = useCallback(async () => {
    if (!getStoredToken()) return;
    const [accRes, nodeRes, setRes] = await Promise.allSettled([
      apiRequest<AccountsListResponse>("/api/accounts"),
      apiRequest<PoolNodesResponse>("/api/pool/nodes"),
      apiRequest<SystemSettingsResponse>("/api/system/settings")
    ]);

    if (accRes.status === "fulfilled") {
      setAccounts(accRes.value.items || []);
      setTotalCuBalance(accRes.value.summary?.total_cu_balance ?? 0);
      if (accRes.value.mode) setMode(accRes.value.mode);
    }
    if (nodeRes.status === "fulfilled") {
      const items = nodeRes.value.items || [];
      setNodes(items);
      const activeCount = items.filter(
        (n) => n.status === "running" || n.status === "warm"
      ).length;
      setActiveNodesCount(activeCount);
      if (nodeRes.value.mode) setMode(nodeRes.value.mode);
    }
    if (setRes.status === "fulfilled") {
      if (setRes.value.mode) setMode(setRes.value.mode);
      if (setRes.value.site_title) setSiteTitle(setRes.value.site_title);
    }
  }, []);

  // 查询当前会话认证状态
  const refreshAuth = useCallback(async () => {
    try {
      const statusData = await apiRequest<AuthStatusResponse>("/api/auth/status");
      setAuthStatus(statusData);
      setMode(statusData.mode);
      setAuthenticated(Boolean(statusData.authenticated));

      // 若本地从未手工切换过隐私打码，则遵循服务端默认设置
      if (!privacySyncedRef.current) {
        privacySyncedRef.current = true;
        try {
          if (localStorage.getItem(PRIVACY_STORAGE_KEY) === null) {
            setPrivacyMaskState(Boolean(statusData.privacy_mask_default));
          }
        } catch {
          // 忽略
        }
      }
    } catch (err) {
      setAuthenticated(false);
      pushToast("error", err instanceof Error ? err.message : "检查服务状态失败");
    } finally {
      setAuthLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setAuthenticated(false);
      pushToast("error", "会话令牌已过期或被注销，请重新登录");
    });
    void refreshAuth();
    return () => setUnauthorizedHandler(null);
  }, [refreshAuth, pushToast]);

  // 登录后拉取全局摘要并定时刷新
  useEffect(() => {
    if (!authenticated) return;
    void refreshGlobal();
    const timer = window.setInterval(() => {
      void refreshGlobal();
    }, 20000);
    return () => window.clearInterval(timer);
  }, [authenticated, refreshGlobal]);

  // 全局 Ctrl+K / Cmd+K 快捷搜索
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (authenticated) {
          setCommandOpen((prev) => !prev);
        }
      }
      if (event.key === "Escape") {
        setCommandOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [authenticated]);

  const loginWithPassword = useCallback(
    async (password: string) => {
      const res = await apiRequest<{
        token: string;
        mode: RuntimeMode;
        using_default_password: boolean;
      }>("/api/auth/login", {
        method: "POST",
        body: { password },
        skipAuth: true
      });
      setStoredToken(res.token);
      setMode(res.mode);
      setAuthenticated(true);
      await refreshAuth();
      await refreshGlobal();
      pushToast("success", "欢迎回到星穹算力台，会话已就绪");
    },
    [refreshAuth, refreshGlobal, pushToast]
  );

  const logout = useCallback(async () => {
    try {
      await apiRequest("/api/auth/logout", { method: "POST" });
    } catch {
      // 即使后端注销失败也清除本地令牌
    } finally {
      setStoredToken(null);
      setAuthenticated(false);
      setAccounts([]);
      setNodes([]);
      pushToast("info", "已安全退出管理员会话");
      await refreshAuth();
    }
  }, [refreshAuth, pushToast]);

  const switchRuntimeMode = useCallback(
    async (nextMode: RuntimeMode) => {
      await apiRequest<SystemSettingsResponse>("/api/system/settings", {
        method: "PUT",
        body: { mode: nextMode }
      });
      setMode(nextMode);
      await refreshGlobal();
      pushToast(
        "success",
        nextMode === "simulation"
          ? "已切换至仿真演练模式（零真实云端消耗）"
          : "已切换至真实云端模式（所有操作将直连真实远端节点）"
      );
    },
    [refreshGlobal, pushToast]
  );

  const openNodeInWorkbench = useCallback((nodeId: string) => {
    setWorkbenchNodeId(nodeId);
    setActivePage("workbench");
  }, []);

  const value = useMemo<AppContextValue>(
    () => ({
      authLoading,
      authenticated,
      authStatus,
      loginWithPassword,
      logout,
      refreshAuth,
      theme,
      toggleTheme,
      privacyMask,
      setPrivacyMask,
      togglePrivacyMask,
      mode,
      siteTitle,
      accounts,
      nodes,
      totalCuBalance,
      activeNodesCount,
      refreshGlobal,
      switchRuntimeMode,
      activePage,
      setActivePage,
      workbenchNodeId,
      openNodeInWorkbench,
      commandOpen,
      setCommandOpen,
      toasts,
      pushToast,
      dismissToast
    }),
    [
      authLoading,
      authenticated,
      authStatus,
      loginWithPassword,
      logout,
      refreshAuth,
      theme,
      toggleTheme,
      privacyMask,
      setPrivacyMask,
      togglePrivacyMask,
      mode,
      siteTitle,
      accounts,
      nodes,
      totalCuBalance,
      activeNodesCount,
      refreshGlobal,
      switchRuntimeMode,
      activePage,
      workbenchNodeId,
      openNodeInWorkbench,
      commandOpen,
      toasts,
      pushToast,
      dismissToast
    ]
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) {
    throw new Error("useApp 必须在 AppProvider 内部调用");
  }
  return ctx;
}
