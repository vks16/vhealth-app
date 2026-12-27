import { Card } from './Card';

interface StatCardProps {
  label: string;
  value: string | number;
  change?: string;
}

/** A labelled figure (e.g. "API calls: 1,204") with an optional change line under it. */
export function StatCard({ label, value, change }: StatCardProps) {
  return (
    <Card>
      <p className="text-small font-medium text-[var(--muted)]">{label}</p>
      <p className="mt-1 text-figure-sm font-semibold leading-tight tracking-display tabular-nums sm:text-figure">{value}</p>
      {change && <p className="mt-1 text-xs text-[var(--muted)]">{change}</p>}
    </Card>
  );
}
