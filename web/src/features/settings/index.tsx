import { useState } from "react";
import type { ApiError } from "../../api/client";
import type { AgentSettings, Device, Page, Permission } from "../../api/types";
import { ErrorNotice } from "../../components/Card";
import { formatDateTime } from "../../lib/time";
import { asApiError, useApi, useResource } from "../../hooks/useApi";
import { NotificationPreferences } from "../notifications";
import { TwoFactor } from "./TwoFactor";

const PERMISSIONS: { id: Permission; label: string; write: boolean }[] = [
  { id: "dashboard.read", label: "Read dashboard summaries", write: false },
  { id: "finance.read", label: "Read finance data", write: false },
  { id: "finance.write", label: "Change finance data (each change needs your approval)", write: true },
  { id: "mail.read", label: "Read email metadata", write: false },
  { id: "calendar.read", label: "Read calendar", write: false },
  { id: "calendar.write", label: "Change calendar (each change needs your approval)", write: true },
  { id: "social.read", label: "Read your posts and their engagement", write: false },
  { id: "social.write", label: "Publish public posts to your Page (each post needs your approval)", write: true },
];

export function SettingsPage() {
  return (
    <main>
      <h1>Settings and privacy</h1>
      <TwoFactor />
      <AgentPermissions />
      <NotificationPreferences />
      <Devices />
      <PurgePhoneData />
    </main>
  );
}

function AgentPermissions() {
  const api = useApi();
  const loaded = useResource<AgentSettings>("agent-settings", (signal) => api.get("/agent/settings", { signal }));
  const [edited, setGranted] = useState<Permission[] | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const granted = edited ?? loaded.data?.granted_permissions ?? null;

  if (!granted) return loaded.error ? <ErrorNotice error={loaded.error} onRetry={loaded.reload} /> : <p role="status">Loading...</p>;

  const toggle = (id: Permission, on: boolean): void => {
    setSaved(false);
    setGranted(on ? [...granted, id] : granted.filter((p) => p !== id));
  };
  const save = (): void => {
    setError(null);
    api
      .put<AgentSettings>("/agent/settings", { body: { granted_permissions: granted } })
      .then(() => {
        setSaved(true);
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  return (
    <section className="card" aria-label="What Jarvis may do">
      <h2>What Jarvis may do</h2>
      <p className="muted small">Nothing is allowed until you turn it on. Anything that changes data or sends something still asks you first.</p>
      {PERMISSIONS.map((p) => (
        <label key={p.id} className="block">
          <input type="checkbox" checked={granted.includes(p.id)} onChange={(e) => { toggle(p.id, e.target.checked); }} /> {p.label}
        </label>
      ))}
      {error ? <ErrorNotice error={error} /> : null}
      {saved ? <p className="notice ok" role="status">Saved.</p> : null}
      <button type="button" onClick={save}>Save permissions</button>
    </section>
  );
}

function Devices() {
  const api = useApi();
  const devices = useResource<Page<Device>>("devices", (signal) => api.get("/devices", { signal }));
  const [error, setError] = useState<ApiError | null>(null);

  const revoke = (id: string): void => {
    setError(null);
    api
      .delete(`/devices/${id}`)
      .then(() => {
        devices.reload();
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  return (
    <section className="card" aria-label="Devices">
      <h2>Devices</h2>
      {error ? <ErrorNotice error={error} /> : null}
      {devices.error ? <ErrorNotice error={devices.error} onRetry={devices.reload} /> : null}
      <ul className="plain">
        {(devices.data?.results ?? []).map((d) => (
          <li key={d.id} className="row between">
            <span>
              {d.name} ({d.platform}){d.is_current ? " - this device" : ""}
              <span className="muted small"> last seen {formatDateTime(d.last_seen_at)}</span>
            </span>
            {d.is_current ? null : (
              <button type="button" className="danger" onClick={() => { revoke(d.id); }}>
                Sign out device
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export const PURGE_PHRASE = "DELETE";

function PurgePhoneData() {
  const api = useApi();
  const [phrase, setPhrase] = useState("");
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const purge = (): void => {
    setError(null);
    setResult(null);
    api
      .delete<{ deleted: Record<string, number> }>("/phone/records", { query: { all: true } })
      .then((r) => {
        const total = Object.values(r.deleted).reduce((a, b) => a + b, 0);
        setResult(`Deleted ${total} stored phone records.`);
        setPhrase("");
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  return (
    <section className="card" aria-label="Delete phone data">
      <h2>Delete phone data</h2>
      <p className="muted small">
        Removes every stored call and message record from the server. Transactions already created from SMS are finance data and stay. This cannot be undone.
      </p>
      <label>
        Type {PURGE_PHRASE} to confirm
        <input value={phrase} onChange={(e) => { setPhrase(e.target.value); }} autoComplete="off" />
      </label>
      {error ? <ErrorNotice error={error} /> : null}
      {result ? <p className="notice ok" role="status">{result}</p> : null}
      <button type="button" className="danger" disabled={phrase !== PURGE_PHRASE} onClick={purge}>
        Delete all phone records
      </button>
    </section>
  );
}
