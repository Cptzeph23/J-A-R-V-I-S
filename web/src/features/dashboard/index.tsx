import { useState } from "react";
import { Link } from "react-router-dom";
import { Card, ErrorNotice, Unavailable } from "../../components/Card";
import { Stat } from "../../components/StatCard";
import { useApi, useResource } from "../../hooks/useApi";
import type { DashboardSummary, RangePreset } from "../../api/types";
import { CallsCard } from "./CallsCard";
import { EmailCard } from "./EmailCard";
import { MessagesCard } from "./MessagesCard";
import { SpendingCard } from "./SpendingCard";

const PRESETS: { id: RangePreset; label: string }[] = [
  { id: "today", label: "Today" },
  { id: "week", label: "This week" },
  { id: "month", label: "This month" },
];

export function DashboardPage() {
  const api = useApi();
  const [preset, setPreset] = useState<RangePreset>("week");
  const summary = useResource<DashboardSummary>(`summary:${preset}`, (signal) =>
    api.get("/dashboard/summary", { query: { range: preset }, signal }),
  );
  const data = summary.data;

  return (
    <main>
      <div className="row between">
        <h1>Dashboard</h1>
        <div role="group" aria-label="Range" className="row">
          {PRESETS.map((p) => (
            <button
              key={p.id}
              type="button"
              className={p.id === preset ? "tab active" : "tab"}
              aria-pressed={p.id === preset}
              onClick={() => { setPreset(p.id); }}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>
      {summary.error ? <ErrorNotice error={summary.error} onRetry={summary.reload} /> : null}
      {summary.loading && !data ? <p role="status">Loading...</p> : null}
      {data ? (
        <div className="grid" aria-busy={summary.loading}>
          <SpendingCard card={data.spending} />
          <CallsCard card={data.calls} />
          <MessagesCard card={data.messages} />
          <EmailCard card={data.email} />
          <Card title="Activity" asOf={data.activity.data_as_of} testId="card-activity">
            {!data.activity.available ? (
              <Unavailable reason={data.activity.reason} />
            ) : (
              <>
                <div className="stats">
                  <Stat label="Pending approvals" value={data.activity.pending_approvals ?? 0} />
                  <Stat label="Unread notifications" value={data.activity.unread_notifications?.total ?? 0} />
                  <Stat label="Active workflows" value={data.activity.active_workflows ?? 0} />
                </div>
                <p className="small">
                  <Link to="/approvals">Approvals</Link> · <Link to="/notifications">Notifications</Link>
                </p>
              </>
            )}
          </Card>
        </div>
      ) : null}
    </main>
  );
}
