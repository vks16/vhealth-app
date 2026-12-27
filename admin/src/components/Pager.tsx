import { Button } from '@shared/components/ui';

/** "1–50 of 230" with Previous and Next, for list APIs paged by limit and offset. */
export function Pager({ total, offset, limit, onChange }: { total: number; offset: number; limit: number; onChange: (offset: number) => void }) {
  if (total <= limit) return null;
  return (
    <nav aria-label="Pages" className="mt-4 flex flex-wrap items-center justify-between gap-2 text-small text-[var(--muted)]">
      <span className="tabular-nums">{offset + 1}–{Math.min(offset + limit, total)} of {total}</span>
      <span className="flex gap-2">
        <Button variant="secondary" size="sm" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Previous</Button>
        <Button variant="secondary" size="sm" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next</Button>
      </span>
    </nav>
  );
}
