import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import type { ApiClient } from "../api/client";
import type { TokenResponse } from "../api/types";
import { ApiContext } from "../hooks/useApi";
import { browserDeviceId } from "./tokenStore";

export type AuthStatus = "loading" | "anonymous" | "authenticated";

interface AuthValue {
  status: AuthStatus;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export const APP_VERSION = "web-0.10.0";

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside <AuthProvider>.");
  return value;
}

export function AuthProvider({ client, children }: { client: ApiClient; children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>(() => (client.tokens.hasSession ? "loading" : "anonymous"));

  useEffect(() => {
    const unsubscribe = client.onExpired(() => {
      setStatus("anonymous");
    });
    if (client.tokens.hasSession) {
      void client.refreshSession().then((ok) => {
        setStatus(ok ? "authenticated" : "anonymous");
      });
    }
    return unsubscribe;
  }, [client]);

  const login = useCallback(
    async (email: string, password: string) => {
      const response = await client.post<TokenResponse>("/auth/login", {
        anonymous: true,
        body: {
          email,
          password,
          device: { id: browserDeviceId(), platform: "web", name: "Web browser", app_version: APP_VERSION },
        },
      });
      client.tokens.set(response);
      setStatus("authenticated");
    },
    [client],
  );

  const logout = useCallback(async () => {
    try {
      await client.post("/auth/logout");
    } catch {
      /* the local session is cleared either way */
    }
    client.tokens.clear();
    setStatus("anonymous");
  }, [client]);

  const value = useMemo(() => ({ status, login, logout }), [status, login, logout]);
  return (
    <ApiContext.Provider value={client}>
      <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
    </ApiContext.Provider>
  );
}
