import { useState } from "react";
import type { FormEvent } from "react";
import type { ApiError } from "../../api/client";
import type { MfaEnrollment, MfaStatus } from "../../api/types";
import { ErrorNotice } from "../../components/Card";
import { asApiError, useApi, useResource } from "../../hooks/useApi";

type Panel = "none" | "disable" | "regenerate";

export function TwoFactor() {
  const api = useApi();
  const status = useResource<MfaStatus>("mfa-status", (signal) => api.get("/auth/mfa", { signal }));
  const [enrollment, setEnrollment] = useState<MfaEnrollment | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [panel, setPanel] = useState<Panel>("none");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  const run = (work: () => Promise<void>): void => {
    setBusy(true);
    setError(null);
    work()
      .catch((e: unknown) => {
        setError(asApiError(e));
      })
      .finally(() => {
        setBusy(false);
      });
  };

  const reset = (): void => {
    setCode("");
    setPassword("");
    setPanel("none");
  };

  const begin = (): void => {
    run(async () => {
      setEnrollment(await api.post<MfaEnrollment>("/auth/mfa/enroll"));
      status.reload();
    });
  };

  const confirm = (event: FormEvent): void => {
    event.preventDefault();
    run(async () => {
      const result = await api.post<{ recovery_codes: string[] }>("/auth/mfa/confirm", { body: { code: code.trim() } });
      setCodes(result.recovery_codes);
      setEnrollment(null);
      reset();
      status.reload();
    });
  };

  const regenerate = (event: FormEvent): void => {
    event.preventDefault();
    run(async () => {
      const result = await api.post<{ recovery_codes: string[] }>("/auth/mfa/recovery-codes", { body: { code: code.trim() } });
      setCodes(result.recovery_codes);
      reset();
      status.reload();
    });
  };

  const disable = (event: FormEvent): void => {
    event.preventDefault();
    run(async () => {
      await api.post("/auth/mfa/disable", { body: { password, code: code.trim() } });
      setCodes(null);
      reset();
      status.reload();
    });
  };

  const current = status.data;
  if (!current) return status.error ? <ErrorNotice error={status.error} onRetry={status.reload} /> : <p role="status">Loading...</p>;

  return (
    <section className="card" aria-label="Two-factor authentication">
      <h2>Two-factor authentication</h2>
      {codes ? (
        <div role="region" aria-label="Recovery codes">
          <p className="notice">Save these recovery codes somewhere safe. Each works once, and they are not shown again.</p>
          <ul className="plain mono">
            {codes.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
          <button type="button" onClick={() => { setCodes(null); }}>I have saved them</button>
        </div>
      ) : null}

      {!current.enabled && !enrollment ? (
        <>
          <p className="muted small">
            Adds a code from an authenticator app to signing in, so a stolen password alone is not enough.
          </p>
          <button type="button" disabled={busy} onClick={begin}>Set up two-factor</button>
        </>
      ) : null}

      {enrollment ? (
        <form onSubmit={confirm} aria-label="Confirm two-factor setup">
          <p className="small">
            In your authenticator app, add an account by entering this key (time-based, 6 digits, 30 seconds):
          </p>
          <p className="mono" aria-label="Setup key">{enrollment.secret}</p>
          <p className="muted small">
            Or open this link on the device that has the app: <a href={enrollment.otpauth_uri}>add to authenticator</a>
          </p>
          <label>
            Code from the app
            <input inputMode="numeric" autoComplete="one-time-code" required value={code} onChange={(e) => { setCode(e.target.value); }} />
          </label>
          <button type="submit" disabled={busy || code.trim() === ""}>Turn on</button>
        </form>
      ) : null}

      {current.enabled ? (
        <>
          <p role="status">
            Two-factor is on. {current.recovery_codes_remaining} recovery code{current.recovery_codes_remaining === 1 ? "" : "s"} left.
          </p>
          {panel === "none" ? (
            <div className="row">
              <button type="button" onClick={() => { setPanel("regenerate"); }}>New recovery codes</button>
              <button type="button" className="danger" onClick={() => { setPanel("disable"); }}>Turn off</button>
            </div>
          ) : null}
          {panel === "regenerate" ? (
            <form onSubmit={regenerate} aria-label="New recovery codes">
              <label>
                Current code
                <input autoComplete="one-time-code" required value={code} onChange={(e) => { setCode(e.target.value); }} />
              </label>
              <button type="submit" disabled={busy || code.trim() === ""}>Replace recovery codes</button>
              <button type="button" onClick={reset}>Cancel</button>
            </form>
          ) : null}
          {panel === "disable" ? (
            <form onSubmit={disable} aria-label="Turn off two-factor">
              <label>
                Password
                <input type="password" autoComplete="current-password" required value={password} onChange={(e) => { setPassword(e.target.value); }} />
              </label>
              <label>
                Current code or a recovery code
                <input autoComplete="one-time-code" required value={code} onChange={(e) => { setCode(e.target.value); }} />
              </label>
              <button type="submit" className="danger" disabled={busy || code.trim() === "" || password === ""}>Turn off two-factor</button>
              <button type="button" onClick={reset}>Cancel</button>
            </form>
          ) : null}
        </>
      ) : null}
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}
