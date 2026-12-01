import { useEffect } from "react";
import { NavLink, Navigate, Outlet, Route, Routes } from "react-router-dom";
import type { Approval, Page } from "./api/types";
import { useAuth } from "./auth/AuthProvider";
import { useApi, useResource } from "./hooks/useApi";
import { ApprovalsPage } from "./features/approvals";
import { ChatPage } from "./features/chat";
import { DashboardPage } from "./features/dashboard";
import { IntegrationsPage } from "./features/integrations";
import { LoginPage } from "./features/login";
import { NotificationsPage } from "./features/notifications";
import { SettingsPage } from "./features/settings";
import { SocialPage } from "./features/social";

const BADGE_REFRESH_MS = 30_000;

function Shell() {
  const { logout } = useAuth();
  const api = useApi();
  const pending = useResource<Page<Approval>>("nav:pending", (signal) =>
    api.get("/agent/approvals", { query: { state: "pending", limit: 50 }, signal }),
  );
  const reload = pending.reload;
  useEffect(() => {
    const timer = setInterval(reload, BADGE_REFRESH_MS);
    return () => {
      clearInterval(timer);
    };
  }, [reload]);
  const count = pending.data?.results.length ?? 0;

  return (
    <>
      <nav aria-label="Main">
        <strong className="brand">J.A.R.V.I.S</strong>
        <NavLink to="/">Dashboard</NavLink>
        <NavLink to="/chat">Chat</NavLink>
        <NavLink to="/approvals">
          Approvals
          {count > 0 ? (
            <span className="badge high" aria-label={`${count} pending`}>
              {count}
            </span>
          ) : null}
        </NavLink>
        <NavLink to="/notifications">Notifications</NavLink>
        <NavLink to="/social">Social</NavLink>
        <NavLink to="/integrations">Integrations</NavLink>
        <NavLink to="/settings">Settings</NavLink>
        <button type="button" className="link" onClick={() => { void logout(); }}>
          Sign out
        </button>
      </nav>
      <Outlet />
    </>
  );
}

export function AppRoutes() {
  const { status } = useAuth();
  if (status === "loading") return <p role="status" className="center">Loading...</p>;
  if (status === "anonymous") {
    return (
      <Routes>
        <Route path="*" element={<LoginPage />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<DashboardPage />} />
        <Route path="chat" element={<ChatPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="notifications" element={<NotificationsPage />} />
        <Route path="social" element={<SocialPage />} />
        <Route path="integrations" element={<IntegrationsPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
