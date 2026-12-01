import { useState } from "react";
import type { Approval, Page } from "../../api/types";
import { ApprovalPanel, decisionBody } from "../../components/ApprovalDialog";
import { ErrorNotice } from "../../components/Card";
import { formatDateTime } from "../../lib/time";
import { asApiError, useApi, useResource } from "../../hooks/useApi";
import type { ApiError } from "../../api/client";

export function ApprovalsPage() {
  const api = useApi();
  const pending = useResource<Page<Approval>>("approvals:pending", (signal) =>
    api.get("/agent/approvals", { query: { state: "pending", limit: 50 }, signal }),
  );
  const history = useResource<Page<Approval>>("approvals:history", (signal) =>
    api.get("/agent/approvals", { query: { limit: 20 }, signal }),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const decide = (approval: Approval, decision: "approve" | "reject"): void => {
    setBusy(true);
    setError(null);
    api
      .post(`/agent/approvals/${approval.id}/decision`, { body: decisionBody(approval, decision) })
      .catch((e: unknown) => {
        setError(asApiError(e));
      })
      .finally(() => {
        setBusy(false);
        pending.reload();
        history.reload();
      });
  };

  const waiting = pending.data?.results ?? [];
  const decided = (history.data?.results ?? []).filter((a) => a.state !== "pending");

  return (
    <main>
      <h1>Approvals</h1>
      {error ? <ErrorNotice error={error} /> : null}
      {pending.error ? <ErrorNotice error={pending.error} onRetry={pending.reload} /> : null}
      {pending.loading && !pending.data ? <p role="status">Loading...</p> : null}
      {pending.data && waiting.length === 0 ? <p className="muted">Nothing is waiting for your approval.</p> : null}
      {waiting.map((a) => (
        <ApprovalPanel key={a.id} approval={a} busy={busy} onDecide={(d) => { decide(a, d); }} />
      ))}
      <h2>Recent decisions</h2>
      {decided.length === 0 ? (
        <p className="muted">No decisions yet.</p>
      ) : (
        <table className="data" aria-label="Recent decisions">
          <tbody>
            {decided.map((a) => (
              <tr key={a.id}>
                <th scope="row">{a.tool_name.replaceAll("_", " ")}</th>
                <td>{a.state}</td>
                <td>{formatDateTime(a.decided_at ?? a.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}
