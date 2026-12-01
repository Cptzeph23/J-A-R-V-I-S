import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import type { ApiError } from "../../api/client";
import type { Integration, IntegrationKind, Page } from "../../api/types";
import { ErrorNotice } from "../../components/Card";
import { formatDateTime } from "../../lib/time";
import { asApiError, useApi, useResource } from "../../hooks/useApi";

const KINDS: { kind: IntegrationKind; label: string }[] = [
  { kind: "mail", label: "Gmail (read only)" },
  { kind: "calendar", label: "Google Calendar" },
];

const STATUS_TEXT: Record<string, string> = {
  connected: "Connected",
  degraded: "Connected, with problems",
  reauth_required: "Needs to be re-authorised",
  revoked: "Disconnected",
  error: "Error",
};

/** Only follow an authorization URL that really points at Google over https. */
export function isTrustedAuthUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && url.hostname === "accounts.google.com";
  } catch {
    return false;
  }
}

export function IntegrationsPage({ redirect = (url: string) => { window.location.assign(url); } }: { redirect?: (url: string) => void }) {
  const api = useApi();
  const [params] = useSearchParams();
  const integrations = useResource<Page<Integration>>("integrations", (signal) =>
    api.get("/integrations", { signal }),
  );
  const [error, setError] = useState<ApiError | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const returned = params.get("status");

  const run = (action: Promise<unknown>, message?: string): void => {
    setError(null);
    setNote(null);
    action
      .then(() => {
        if (message) setNote(message);
        integrations.reload();
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  const connect = (kind: IntegrationKind): void => {
    setError(null);
    api
      .post<{ authorization_url: string }>("/integrations/connect", { body: { provider: "google", kind } })
      .then((r) => {
        if (!isTrustedAuthUrl(r.authorization_url)) {
          setError(asApiError(new Error("The server returned an unexpected sign-in address, so it was not opened.")));
          return;
        }
        redirect(r.authorization_url);
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  const rows = integrations.data?.results ?? [];
  return (
    <main>
      <h1>Integrations</h1>
      {returned === "connected" ? <p className="notice ok" role="status">Account connected.</p> : null}
      {returned && returned !== "connected" ? <p className="notice error" role="alert">The connection was not completed ({returned.replaceAll("_", " ")}).</p> : null}
      {note ? <p className="notice ok" role="status">{note}</p> : null}
      {error ? <ErrorNotice error={error} /> : null}
      {integrations.error ? <ErrorNotice error={integrations.error} onRetry={integrations.reload} /> : null}
      <ul className="plain">
        {KINDS.map(({ kind, label }) => {
          const existing = rows.find((i) => i.kind === kind && i.status !== "revoked");
          return (
            <li key={kind} className="card" aria-label={label}>
              <h2>{label}</h2>
              {existing ? (
                <>
                  <p>
                    {STATUS_TEXT[existing.status] ?? existing.status}
                    {existing.external_account_id ? ` as ${existing.external_account_id}` : ""}
                  </p>
                  <p className="muted small">Last synced {formatDateTime(existing.last_synced_at)}</p>
                  {existing.last_error ? <p className="notice warn small">{existing.last_error}</p> : null}
                  <div className="row">
                    {existing.status === "reauth_required" ? (
                      <button type="button" onClick={() => { connect(kind); }}>Reconnect</button>
                    ) : null}
                    <button type="button" className="secondary" onClick={() => { run(api.post(`/integrations/${existing.id}/sync`), "Sync started."); }}>
                      Sync now
                    </button>
                    <button type="button" className="danger" onClick={() => { run(api.delete(`/integrations/${existing.id}`), "Disconnected."); }}>
                      Disconnect
                    </button>
                  </div>
                </>
              ) : (
                <button type="button" onClick={() => { connect(kind); }}>
                  Connect
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </main>
  );
}
