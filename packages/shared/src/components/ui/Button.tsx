import { forwardRef, type ButtonHTMLAttributes } from 'react';
import { cn } from '@shared/lib/cn';

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger';
type Size = 'sm' | 'md' | 'lg';

const variants: Record<Variant, string> = {
  primary: 'bg-[var(--accent-solid)] text-[var(--on-accent)] shadow-[var(--shadow-sm)] hover:brightness-110',
  secondary: 'bg-[var(--card)] text-[var(--fg)] border border-[var(--border)] shadow-[var(--shadow-sm)] hover:bg-[var(--surface-2)]',
  ghost: 'text-[var(--muted)] hover:text-[var(--fg)] hover:bg-[var(--surface-2)]',
  danger: 'bg-[var(--danger-solid)] text-[var(--on-accent)] shadow-[var(--shadow-sm)] hover:brightness-110',
};

// Phones get 44 px targets (Apple HIG minimum); desktop stays compact.
const sizes: Record<Size, string> = {
  sm: 'h-11 px-3 text-sm sm:h-8 sm:text-small',
  md: 'h-11 px-4 text-sm sm:h-9',
  lg: 'h-11 px-5 text-lead',
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
}

/** Button look for links that navigate (`<a className={buttonClass()}>`); a button inside a link is invalid HTML. */
export function buttonClass({ variant = 'primary', size = 'md', className }: { variant?: Variant; size?: Size; className?: string } = {}) {
  return cn(
    'inline-flex select-none items-center justify-center gap-2 whitespace-nowrap rounded-[var(--radius-sm)] font-medium',
    'transition-[background-color,color,filter,box-shadow] duration-150 ease-out',
    'disabled:pointer-events-none disabled:opacity-50',
    variants[variant],
    sizes[size],
    className,
  );
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = 'primary', size = 'md', type = 'button', ...props }, ref) => (
    <button ref={ref} type={type} className={buttonClass({ variant, size, className })} {...props} />
  ),
);
Button.displayName = 'Button';
