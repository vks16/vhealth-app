import { forwardRef, type InputHTMLAttributes, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react';
import { cn } from '@shared/lib/cn';

/** Shared look for text inputs, selects and textareas: 16 px text on phones avoids iOS zoom. */
export const controlClass = cn(
  'w-full rounded-[var(--radius-sm)] border border-[var(--control-border)] bg-[var(--card)] px-3 text-base text-[var(--fg)] sm:text-sm',
  'placeholder:text-[var(--muted)] transition-[border-color,box-shadow] duration-150 ease-out',
  'focus:border-[var(--accent)] focus:outline-none focus:ring-3 focus:ring-[var(--accent-soft)]',
  'disabled:cursor-not-allowed disabled:opacity-50',
);

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => <input ref={ref} className={cn(controlClass, 'h-11 sm:h-10', className)} {...props} />,
);
Input.displayName = 'Input';

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, ...props }, ref) => <select ref={ref} className={cn(controlClass, 'h-11 pr-8 sm:h-10', className)} {...props} />,
);
Select.displayName = 'Select';

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...props }, ref) => <textarea ref={ref} className={cn(controlClass, 'min-h-20 py-2', className)} {...props} />,
);
Textarea.displayName = 'Textarea';
