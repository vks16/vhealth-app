import type { ReactNode } from 'react';

interface FieldProps {
  label: string;
  /** Short help under the control. */
  hint?: ReactNode;
  children: ReactNode;
}

/** A visible label wrapping its control (implicit association, no ids needed); placeholders are examples, never labels. */
export function Field({ label, hint, children }: FieldProps) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-small font-medium">{label}</span>
      {children}
      {hint && <span className="mt-1.5 block text-xs text-[var(--muted)]">{hint}</span>}
    </label>
  );
}

/** A form-level error in words, announced to screen readers. */
export function FormError({ children }: { children: ReactNode }) {
  if (!children) return null;
  return <p role="alert" className="text-sm text-[var(--danger-fg)]">{children}</p>;
}
