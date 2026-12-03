import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import type { ApiClient } from "../api/client";
import type { MfaChallenge, TokenResponse } from "../api/types";
import { ApiContext } from "../hooks/useApi";
import { browserDeviceId } from "./tokenStore";

export type AuthStatus = "loading" | "anonymous" | "authenticated";

interface AuthValue {
  status: AuthStatus;
  /** Resolves to a challenge when the account has two-factor on, or to null once signed in. */
  login: (email: string, password: string) => Promise<MfaChallenge | null>;
  /** Second step of a two-factor login: an authenticator code or a recovery code. */
  verifyMfa: (mfaToken: string, code: string) => Promise<void>;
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
    async (email: string, password: string): Promise<MfaChallenge | null> => {
      const response = await client.post<TokenResponse | MfaChallenge>("/auth/login", {
        anonymous: true,
        body: {
          email,
          password,
          device: { id: browserDeviceId(), platform: "web", name: "Web browser", app_version: APP_VERSION },
        },
      });
      if ("mfa_required" in response) return response;
      client.tokens.set(response);
      setStatus("authenticated");
      return null;
    },
    [client],
  );

  const verifyMfa = useCallback(
    async (mfaToken: string, code: string) => {
      const response = await client.post<TokenResponse>("/auth/mfa/verify", {
        anonymous: true,
        body: { mfa_token: mfaToken, code },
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

  const value = useMemo(() => ({ status, login, verifyMfa, logout }), [status, login, verifyMfa, logout]);
  return (
    <ApiContext.Provider value={client}>
      <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
    </ApiContext.Provider>
  );
}
