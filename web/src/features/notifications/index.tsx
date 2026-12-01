import { useState } from "react";
import type { FormEvent } from "react";
import type { ApiError } from "../../api/client";
import type { CategoryPreference, Notification, Page, Preferences, Priority } from "../../api/types";
import { ErrorNotice } from "../../components/Card";
import { formatDateTime } from "../../lib/time";
import { asApiError, useApi, useResource } from "../../hooks/useApi";

export function NotificationsPage() {
  const api = useApi();
  const list = useResource<Page<Notification>>("notifications", (signal) =>
    api.get("/notifications", { query: { limit: 50 }, signal }),
  );
  const [error, setError] = useState<ApiError | null>(null);

  const ack = (id: string): void => {
    setError(null);
    api
      .post(`/notifications/${id}/ack`)
      .then(() => {
        list.reload();
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  const rows = list.data?.results ?? [];
  return (
    <main>
      <h1>Notifications</h1>
      {error ? <ErrorNotice error={error} /> : null}
      {list.error ? <ErrorNotice error={list.error} onRetry={list.reload} /> : null}
      {list.data && rows.length === 0 ? <p className="muted">No notifications.</p> : null}
      <ul className="plain">
        {rows.map((n) => (
          <li key={n.id} className={`card ${n.read_at ? "read" : "unread"}`}>
            <div className="row between">
              <strong>{n.title}</strong>
              <span className={`badge ${n.priority}`}>{n.priority}</span>
            </div>
            <p>{n.body}</p>
            <p className="muted small">
              {n.category} · {formatDateTime(n.created_at)}
              {n.group_count > 1 ? ` · ${n.group_count} similar` : ""}
            </p>
            {n.read_at ? null : (
              <button type="button" className="secondary" onClick={() => { ack(n.id); }}>
                Mark as read
              </button>
            )}
          </li>
        ))}
      </ul>
    </main>
  );
}

const PRIORITIES: Priority[] = ["low", "normal", "high", "critical"];
const CATEGORY_LABEL: Record<string, string> = {
  mail: "Email",
  calendar: "Calendar",
  approvals: "Approvals",
  system: "System",
};

export function NotificationPreferences() {
  const api = useApi();
  const loaded = useResource<Preferences>("notification-preferences", (signal) =>
    api.get("/notification-preferences", { signal }),
  );
  const [edits, setDraft] = useState<Preferences | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const draft = edits ?? loaded.data;

  if (!draft) {
    return loaded.error ? <ErrorNotice error={loaded.error} onRetry={loaded.reload} /> : <p role="status">Loading...</p>;
  }

  const setCategory = (category: string, change: Partial<CategoryPreference>): void => {
    setSaved(false);
    setDraft({
      ...draft,
      preferences: (draft.preferences ?? []).map((p) => (p.category === category ? { ...p, ...change } : p)),
    });
  };

  const quiet = draft.quiet_hours ?? { start: null, end: null, critical_overrides_quiet: true, timezone: "" };
  const setQuiet = (change: Partial<typeof quiet>): void => {
    setSaved(false);
    setDraft({ ...draft, quiet_hours: { ...quiet, ...change } });
  };

  const submit = (event: FormEvent): void => {
    event.preventDefault();
    setError(null);
    api
      .put<Preferences>("/notification-preferences", {
        body: {
          preferences: (draft.preferences ?? []).map((p) => ({ category: p.category, enabled: p.enabled, min_priority: p.min_priority })),
          quiet_hours: { start: quiet.start || null, end: quiet.end || null, critical_overrides_quiet: quiet.critical_overrides_quiet },
        },
      })
      .then(() => {
        setSaved(true);
        loaded.reload();
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  return (
    <form onSubmit={submit} aria-label="Notification preferences" className="card">
      <h2>Notification preferences</h2>
      {(draft.preferences ?? []).map((p) => (
        <div key={p.category} className="row between">
          <label>
            <input type="checkbox" checked={p.enabled} onChange={(e) => { setCategory(p.category, { enabled: e.target.checked }); }} />{" "}
            {CATEGORY_LABEL[p.category] ?? p.category}
          </label>
          <label>
            Minimum priority
            <select value={p.min_priority} onChange={(e) => { setCategory(p.category, { min_priority: e.target.value as Priority }); }}>
              {PRIORITIES.map((level) => (
                <option key={level} value={level}>
                  {level}
                </option>
              ))}
            </select>
          </label>
        </div>
      ))}
      <fieldset>
        <legend>Quiet hours{quiet.timezone ? ` (${quiet.timezone})` : ""}</legend>
        <label>
          From
          <input type="time" value={quiet.start?.slice(0, 5) ?? ""} onChange={(e) => { setQuiet({ start: e.target.value || null }); }} />
        </label>
        <label>
          To
          <input type="time" value={quiet.end?.slice(0, 5) ?? ""} onChange={(e) => { setQuiet({ end: e.target.value || null }); }} />
        </label>
        <label>
          <input type="checkbox" checked={quiet.critical_overrides_quiet} onChange={(e) => { setQuiet({ critical_overrides_quiet: e.target.checked }); }} /> Critical notifications may break quiet hours
        </label>
      </fieldset>
      {error ? <ErrorNotice error={error} /> : null}
      {saved ? <p className="notice ok" role="status">Saved.</p> : null}
      <button type="submit">Save preferences</button>
    </form>
  );
}
