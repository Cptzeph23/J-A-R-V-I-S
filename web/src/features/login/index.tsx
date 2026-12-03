import { useState } from "react";
import type { FormEvent } from "react";
import type { MfaChallenge } from "../../api/types";
import { asApiError } from "../../hooks/useApi";
import { useAuth } from "../../auth/AuthProvider";
import { ErrorNotice } from "../../components/Card";

export function LoginPage() {
  const { login, verifyMfa } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState<MfaChallenge | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<ReturnType<typeof asApiError> | null>(null);
  const [busy, setBusy] = useState(false);

  const fail = (e: unknown): void => {
    setError(asApiError(e));
    setBusy(false);
  };

  const submitPassword = (event: FormEvent): void => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    login(email.trim(), password).then((next) => {
      if (next) {
        // The password is not needed again; drop it so it does not linger in component state.
        setPassword("");
        setChallenge(next);
        setBusy(false);
      }
    }, fail);
  };

  const submitCode = (event: FormEvent): void => {
    event.preventDefault();
    if (!challenge) return;
    setBusy(true);
    setError(null);
    verifyMfa(challenge.mfa_token, code.trim()).catch((e: unknown) => {
      fail(e);
      if (asApiError(e).status === 401 && new Date(challenge.mfa_expires_at).getTime() <= Date.now()) {
        setChallenge(null); // the challenge ran out: start again from the password
      }
    });
  };

  const startOver = (): void => {
    setChallenge(null);
    setCode("");
    setError(null);
    setBusy(false);
  };

  if (challenge) {
    return (
      <main className="login">
        <h1>J.A.R.V.I.S</h1>
        <form onSubmit={submitCode} aria-label="Two-factor code">
          <p className="muted small">Enter the 6-digit code from your authenticator app, or one of your recovery codes.</p>
          <label>
            Code
            <input
              inputMode="text"
              autoComplete="one-time-code"
              autoFocus
              required
              value={code}
              onChange={(e) => { setCode(e.target.value); }}
            />
          </label>
          {error ? <ErrorNotice error={error} /> : null}
          <button type="submit" disabled={busy || code.trim() === ""}>
            {busy ? "Checking..." : "Verify"}
          </button>
          <button type="button" className="link" onClick={startOver}>
            Use a different account
          </button>
        </form>
      </main>
    );
  }

  return (
    <main className="login">
      <h1>J.A.R.V.I.S</h1>
      <form onSubmit={submitPassword} aria-label="Sign in">
        <label>
          Email
          <input type="email" autoComplete="username" required value={email} onChange={(e) => { setEmail(e.target.value); }} />
        </label>
        <label>
          Password
          <input type="password" autoComplete="current-password" required value={password} onChange={(e) => { setPassword(e.target.value); }} />
        </label>
        {error ? <ErrorNotice error={error} /> : null}
        <button type="submit" disabled={busy}>
          {busy ? "Signing in..." : "Sign in"}
        </button>
      </form>
    </main>
  );
}
