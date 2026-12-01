import type { ReactNode } from "react";
import { formatDateTime } from "../lib/time";

interface CardProps {
  title: string;
  children: ReactNode;
  asOf?: string | null;
  testId?: string;
}

export function Card({ title, children, asOf, testId }: CardProps) {
  return (
    <section className="card" aria-label={title} data-testid={testId}>
      <header className="card-head">
        <h2>{title}</h2>
        {asOf ? <span className="muted small">as of {formatDateTime(asOf)}</span> : null}
      </header>
      {children}
    </section>
  );
}

const REASONS: Record<string, string> = {
  collection_not_enabled: "Phone data collection is not turned on. Enable it in the Android app.",
  no_data_received_yet: "Collection is on, but this device has not uploaded anything yet.",
  no_transactions_recorded: "No transactions are recorded yet. Import statements or enable M-PESA SMS parsing.",
  mail_not_connected: "Email is not connected. Connect Google under Integrations.",
  reconnect_needed: "The email connection needs to be re-authorised under Integrations.",
  first_sync_pending: "Email is connected; the first sync has not finished yet.",
};

/** A card that has nothing to show says why; it never shows zeros in place of missing data. */
export function Unavailable({ reason }: { reason: string | null }) {
  const text = reason ? (REASONS[reason] ?? reason.replaceAll("_", " ")) : "Not available.";
  return (
    <p className="muted" role="status">
      {text}
    </p>
  );
}

export function ErrorNotice({ error, onRetry }: { error: { message: string; requestId?: string | null }; onRetry?: () => void }) {
  return (
    <div className="notice error" role="alert">
      <span>{error.message}</span>
      {error.requestId ? <span className="muted small"> (ref {error.requestId})</span> : null}
      {onRetry ? (
        <button type="button" className="link" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}
