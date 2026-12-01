interface StatProps {
  label: string;
  value: string | number;
  hint?: string;
}

export function Stat({ label, value, hint }: StatProps) {
  return (
    <div className="stat">
      <div className="stat-value" data-testid={`stat-${label.toLowerCase().replaceAll(" ", "-")}`}>
        {value}
      </div>
      <div className="stat-label">{label}</div>
      {hint ? <div className="muted small">{hint}</div> : null}
    </div>
  );
}
