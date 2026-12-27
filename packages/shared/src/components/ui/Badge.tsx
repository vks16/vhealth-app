import type { HTMLAttributes } from 'react';
import { cn } from '@shared/lib/cn';

export type Tone = 'default' | 'success' | 'warning' | 'danger' | 'info';

/** Tone classes from the theme tokens; shared by Badge and Callout. */
export const toneClass: Record<Tone, string> = {
  default: 'bg-[var(--surface-2)] text-[var(--muted)] border-[var(--border)]',
  success: 'bg-[var(--success-bg)] text-[var(--success-fg)] border-[var(--success-border)]',
  warning: 'bg-[var(--warning-bg)] text-[var(--warning-fg)] border-[var(--warning-border)]',
  danger: 'bg-[var(--danger-bg)] text-[var(--danger-fg)] border-[var(--danger-border)]',
  info: 'bg-[var(--info-bg)] text-[var(--info-fg)] border-[var(--info-border)]',
};

interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  variant?: Tone;
}

/** A status word with a tone. The word carries the meaning; colour only reinforces it. */
export function Badge({ className, variant = 'default', ...props }: BadgeProps) {
  return (
    <span
      className={cn('inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium', toneClass[variant], className)}
      {...props}
    />
  );
}
