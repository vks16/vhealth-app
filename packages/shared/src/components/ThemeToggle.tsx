import { useEffect, useState } from 'react';
import { Moon, Sun } from 'lucide-react';

/** Light/dark switch; the choice is stored as `vh-theme` (public/theme-init.js applies it before paint). */
export function ThemeToggle() {
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem('vh-theme') || 'system'; } catch { return 'system'; }
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem('vh-theme', theme); } catch { /* noop */ }
  }, [theme]);

  return (
    <button
      type="button"
      onClick={() => setTheme(t => t === 'dark' ? 'light' : 'dark')}
      aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
      title="Toggle theme"
      className="flex h-11 w-11 items-center justify-center rounded-[var(--radius-sm)] text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--fg)] lg:h-9 lg:w-9"
    >
      {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
    </button>
  );
}
