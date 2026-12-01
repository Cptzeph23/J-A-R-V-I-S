/** Small accessible bar chart in plain SVG: no chart library, no HTML injection. */

export interface Bar {
  label: string;
  value: number;
  text: string; // formatted value, shown in the tooltip and the table fallback
}

interface BarChartProps {
  title: string;
  bars: Bar[];
  height?: number;
}

export function BarChart({ title, bars, height = 120 }: BarChartProps) {
  const max = Math.max(1, ...bars.map((b) => b.value));
  const width = Math.max(bars.length, 1) * 24;
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={title} preserveAspectRatio="none">
        {bars.map((bar, i) => {
          const h = bar.value <= 0 ? 0 : Math.max(2, (bar.value / max) * (height - 4));
          return (
            <rect key={`${bar.label}-${i}`} x={i * 24 + 4} y={height - h} width={16} height={h} rx={2}>
              <title>{`${bar.label}: ${bar.text}`}</title>
            </rect>
          );
        })}
      </svg>
      <details>
        <summary className="muted small">Data</summary>
        <table className="data">
          <tbody>
            {bars.map((bar, i) => (
              <tr key={`${bar.label}-${i}`}>
                <th scope="row">{bar.label}</th>
                <td>{bar.text}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
