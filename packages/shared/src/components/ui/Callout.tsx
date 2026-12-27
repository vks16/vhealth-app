import type { ReactNode } from 'react';
import { cn } from '@shared/lib/cn';
import { toneClass, type Tone } from './Badge';

interface CalloutProps {
  tone?: Tone;
  title?: ReactNode;
  children?: ReactNode;
  /** Actions shown on the right (wrap below on phones). */
  action?: ReactNode;
  className?: string;
}

/** Block message: banners (maintenance, verify email) and inline notices. */
export function Callout({ tone = 'info', title, children, action, className }: CalloutProps) {
  return (
    <div
      role="status"
      className={cn(
        'flex flex-col gap-3 rounded-[var(--radius-md)] border px-4 py-3 text-sm sm:flex-row sm:items-center sm:justify-between',
        toneClass[tone],
        className,
      )}
    >
      <div className="min-w-0">
        {title && <p className="font-medium">{title}</p>}
        {children && <div className={cn(title && 'mt-0.5')}>{children}</div>}
      </div>
      {action && <div className="flex shrink-0 flex-wrap items-center gap-3">{action}</div>}
    </div>
  );
}
