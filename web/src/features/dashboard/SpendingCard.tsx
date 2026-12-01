import { BarChart } from "../../components/Chart";
import { Card, Unavailable } from "../../components/Card";
import { Stat } from "../../components/StatCard";
import { formatDate } from "../../lib/time";
import { formatMoney } from "../../lib/money";
import type { SpendingCard as Data } from "../../api/types";

export function SpendingCard({ card }: { card: Data }) {
  return (
    <Card title="Spending" asOf={card.data_as_of} testId="card-spending">
      {!card.available || !card.total ? (
        <Unavailable reason={card.reason} />
      ) : (
        <>
          <Stat label="Total spent" value={formatMoney(card.total)} hint={`${card.included_count ?? 0} transactions`} />
          {card.by_day && card.by_day.length > 1 ? (
            <BarChart
              title="Spending by day"
              bars={card.by_day.map((d) => ({ label: formatDate(d.date), value: d.total.amount_minor, text: formatMoney(d.total) }))}
            />
          ) : null}
          {card.by_category && card.by_category.length > 0 ? (
            <table className="data" aria-label="Spending by category">
              <tbody>
                {card.by_category.slice(0, 5).map((c) => (
                  <tr key={c.category_id ?? "none"}>
                    <th scope="row">{c.category}</th>
                    <td>{formatMoney(c.total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          {card.by_merchant && card.by_merchant.length > 0 ? (
            <details>
              <summary className="small">Top merchants</summary>
              <table className="data" aria-label="Spending by merchant">
                <tbody>
                  {card.by_merchant.slice(0, 5).map((m) => (
                    <tr key={m.merchant}>
                      <th scope="row">{m.merchant}</th>
                      <td>{formatMoney(m.total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          ) : null}
          {card.excluded && card.excluded.count > 0 ? (
            <p className="muted small">{card.excluded.count} transactions are excluded by your accounting policy.</p>
          ) : null}
          {card.unverified_included ? (
            <p className="muted small">{card.unverified_included} included transactions are not verified yet.</p>
          ) : null}
        </>
      )}
    </Card>
  );
}
