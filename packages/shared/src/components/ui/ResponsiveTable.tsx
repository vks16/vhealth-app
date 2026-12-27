import type { ReactNode } from 'react';
import { cn } from '@shared/lib/cn';

export interface Column<T> {
  key: string;
  header: string;
  cell: (row: T) => ReactNode;
  /** Right-align (numbers, money); also sets tabular figures. */
  align?: 'left' | 'right';
  /** The value shown as the card's title on phones. */
  primary?: boolean;
}

interface ResponsiveTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
  caption?: string;
}

/** A real table from 640 px; on phones each row is a card of label/value pairs. */
export function ResponsiveTable<T>({ columns, rows, rowKey, caption }: ResponsiveTableProps<T>) {
  const primary = columns.find(c => c.primary) ?? columns[0];
  const rest = columns.filter(c => c !== primary);
  const alignClass = (c: Column<T>) => (c.align === 'right' ? 'text-right tabular-nums' : 'text-left');

  return (
    <>
      <div className="hidden overflow-x-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] sm:block">
        <table className="w-full text-small">
          {caption && <caption className="sr-only">{caption}</caption>}
          <thead>
            <tr className="border-b border-[var(--border)] text-xs text-[var(--muted)]">
              {columns.map(c => (
                <th key={c.key} scope="col" className={cn('px-4 py-2.5 font-medium', alignClass(c))}>{c.header}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(row => (
              <tr key={rowKey(row)} className="border-b border-[var(--border)] last:border-0 hover:bg-[var(--surface-2)]">
                {columns.map(c => (
                  <td key={c.key} className={cn('px-4 py-2.5 align-top', alignClass(c))}>{c.cell(row)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="divide-y divide-[var(--border)] rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] sm:hidden" aria-label={caption}>
        {rows.map(row => (
          <li key={rowKey(row)} className="px-4 py-3">
            <div className="text-sm font-medium">{primary.cell(row)}</div>
            <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-small">
              {rest.map(c => (
                <div key={c.key} className="contents">
                  <dt className="text-[var(--muted)]">{c.header}</dt>
                  <dd className={cn('min-w-0 break-words', c.align === 'right' && 'tabular-nums')}>{c.cell(row)}</dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ul>
    </>
  );
}
