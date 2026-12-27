import type { HTMLAttributes } from 'react';
import { cn } from '@shared/lib/cn';

/** A bordered panel; the basic container for page sections. */
export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        'rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] p-4 shadow-[var(--shadow-sm)] sm:p-5',
        className,
      )}
      {...props}
    />
  );
}
