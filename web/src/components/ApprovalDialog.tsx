import { useEffect, useState } from "react";
import type { Approval } from "../api/types";
import { formatCountdown, secondsUntil } from "../lib/time";

interface Props {
  approval: Approval;
  busy: boolean;
  onDecide: (decision: "approve" | "reject") => void;
}

/**
 * Shows exactly what will run and where it goes. Approving echoes the payload hash back to the
 * server, so an approval can only be used for the payload that was shown here.
 */
export function ApprovalPanel({ approval, busy, onDecide }: Props) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, []);
  const left = secondsUntil(approval.expires_at, now);
  const expired = left === 0 || approval.state !== "pending";

  return (
    <article className="approval" aria-label={`Approval for ${approval.tool_name}`} data-testid="approval">
      <h3>Approval needed: {approval.tool_name.replaceAll("_", " ")}</h3>
      {approval.tainted ? (
        <p className="notice warn" role="alert">
          This action was influenced by content from outside (an email or an invite). Check it carefully before approving.
        </p>
      ) : null}
      <dl>
        <dt>Destination</dt>
        <dd>{approval.destination_summary || "none"}</dd>
        <dt>Details</dt>
        <dd>
          <pre className="payload">{JSON.stringify(approval.action_payload, null, 2)}</pre>
        </dd>
        <dt>Fingerprint</dt>
        <dd className="mono small" title="SHA-256 of the exact action shown above">
          {approval.payload_sha256.slice(0, 16)}
        </dd>
      </dl>
      <p className="muted small" aria-live="off">
        {expired ? "Expired or already decided." : `Expires in ${formatCountdown(left)}`}
      </p>
      <div className="row">
        <button type="button" disabled={busy || expired} onClick={() => { onDecide("approve"); }}>
          Approve
        </button>
        <button type="button" className="secondary" disabled={busy || expired} onClick={() => { onDecide("reject"); }}>
          Reject
        </button>
      </div>
    </article>
  );
}

export function decisionBody(approval: Approval, decision: "approve" | "reject") {
  return decision === "approve"
    ? { decision, payload_sha256: approval.payload_sha256, confirmation: "tap" as const }
    : { decision, confirmation: "tap" as const };
}
