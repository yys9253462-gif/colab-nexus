// 星穹算力台根组件（登录态分流、八大核心页面路由分发、全局快捷键面板与吐司系统）
import React from "react";
import { Cpu } from "lucide-react";
import { AppProvider, useApp } from "./context/AppContext";
import { LoginView } from "./components/LoginView";
import { AppShell } from "./components/AppShell";
import { CommandPalette } from "./components/CommandPalette";
import { ToastContainer } from "./components/UiPrimitives";
import { DashboardPage } from "./pages/DashboardPage";
import { AccountsPoolPage } from "./pages/AccountsPoolPage";
import { RacerGuardPage } from "./pages/RacerGuardPage";
import { WorkbenchPage } from "./pages/WorkbenchPage";
import { RecipesMatrixPage } from "./pages/RecipesMatrixPage";
import { GatewayPlaygroundPage } from "./pages/GatewayPlaygroundPage";
import { LedgerAuditPage } from "./pages/LedgerAuditPage";
import { SettingsPage } from "./pages/SettingsPage";

function WorkspaceRouter() {
  const { authLoading, authenticated, activePage } = useApp();

  if (authLoading) {
    return (
      <div className="flex min-h-[100dvh] flex-col items-center justify-center bg-nexus-bg text-nexus-muted">
        <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-sky-500/30 bg-sky-500/10 text-sky-400">
          <Cpu className="h-6 w-6 animate-pulse" />
        </div>
        <div className="mt-3 text-xs">正在连接星穹算力台并核验会话态...</div>
      </div>
    );
  }

  if (!authenticated) {
    return <LoginView />;
  }

  const renderPage = () => {
    switch (activePage) {
      case "dashboard":
        return <DashboardPage />;
      case "accounts-pool":
        return <AccountsPoolPage />;
      case "racer-guard":
        return <RacerGuardPage />;
      case "workbench":
        return <WorkbenchPage />;
      case "recipes-matrix":
        return <RecipesMatrixPage />;
      case "gateway-playground":
        return <GatewayPlaygroundPage />;
      case "ledger-audit":
        return <LedgerAuditPage />;
      case "settings":
        return <SettingsPage />;
      default:
        return <DashboardPage />;
    }
  };

  return (
    <AppShell>
      {renderPage()}
      <CommandPalette />
    </AppShell>
  );
}

export default function App() {
  return (
    <AppProvider>
      <WorkspaceRouter />
      <ToastContainer />
    </AppProvider>
  );
}
