import { Card, Unavailable } from "../../components/Card";
import { Stat } from "../../components/StatCard";
import type { EmailCard as Data } from "../../api/types";

export function EmailCard({ card }: { card: Data }) {
  const hasFigures = card.available && card.unread !== undefined;
  return (
    <Card title="Email" asOf={card.data_as_of} testId="card-email">
      {!hasFigures ? (
        <Unavailable reason={card.reason} />
      ) : (
        <>
          {card.degraded ? <p className="notice warn">The mail connection needs attention; these figures may be old.</p> : null}
          <div className="stats">
            <Stat label="Unread" value={card.unread ?? 0} />
            <Stat label="Important unread" value={card.important_unread ?? 0} />
            <Stat label="Needs reply" value={card.needs_reply ?? 0} />
          </div>
          {card.account ? <p className="muted small">{card.account}</p> : null}
          {card.scope_note ? <p className="muted small">{card.scope_note}</p> : null}
        </>
      )}
    </Card>
  );
}
