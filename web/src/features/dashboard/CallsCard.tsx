import { BarChart } from "../../components/Chart";
import { Card, Unavailable } from "../../components/Card";
import { Stat } from "../../components/StatCard";
import { formatDate, formatDuration } from "../../lib/time";
import type { CallsCard as Data } from "../../api/types";

export function CallsCard({ card }: { card: Data }) {
  const hasFigures = card.available && card.received !== undefined;
  return (
    <Card title="Calls" asOf={card.data_as_of} testId="card-calls">
      {!hasFigures ? (
        <Unavailable reason={card.reason} />
      ) : (
        <>
          <div className="stats">
            <Stat label="Received" value={card.received ?? 0} />
            <Stat label="Missed" value={card.missed ?? 0} />
            <Stat label="Outgoing" value={card.outgoing ?? 0} />
            <Stat label="Rejected" value={card.rejected ?? 0} />
          </div>
          <p className="muted small">Talk time {formatDuration(card.total_duration_seconds ?? 0)}</p>
          {card.by_day && card.by_day.length > 1 ? (
            <BarChart
              title="Calls by day"
              bars={card.by_day.map((d) => {
                const total = d.received + d.missed + d.outgoing + d.rejected;
                return { label: formatDate(d.date), value: total, text: `${total} calls` };
              })}
            />
          ) : null}
        </>
      )}
    </Card>
  );
}
