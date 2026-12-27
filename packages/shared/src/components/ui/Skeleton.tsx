import type { HTMLAttributes } from 'react';
import { cn } from '@shared/lib/cn';

/** A pulsing placeholder shown while data loads; size it with className. */
export function Skeleton({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('animate-pulse rounded-[var(--radius-sm)] bg-[var(--surface-2)]', className)} {...props} />;
}
