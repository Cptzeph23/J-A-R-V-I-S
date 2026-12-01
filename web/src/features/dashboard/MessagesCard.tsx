import { BarChart } from "../../components/Chart";
import { Card, Unavailable } from "../../components/Card";
import { Stat } from "../../components/StatCard";
import { formatDate } from "../../lib/time";
import type { MessagesCard as Data } from "../../api/types";

export function MessagesCard({ card }: { card: Data }) {
  const hasFigures = card.available && card.sent !== undefined;
  return (
    <Card title="Messages" asOf={card.data_as_of} testId="card-messages">
      {!hasFigures ? (
        <Unavailable reason={card.reason} />
      ) : (
        <>
          <div className="stats">
            <Stat label="Sent" value={card.sent ?? 0} />
            <Stat label="Received" value={card.received ?? 0} />
          </div>
          {card.by_day && card.by_day.length > 1 ? (
            <BarChart
              title="Messages by day"
              bars={card.by_day.map((d) => ({ label: formatDate(d.date), value: d.sent + d.received, text: `${d.sent + d.received} messages` }))}
            />
          ) : null}
        </>
      )}
    </Card>
  );
}
