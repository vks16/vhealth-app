import * as DialogPrimitive from '@radix-ui/react-dialog';
import { NavLink, useLocation } from 'react-router-dom';
import { LogOut, Menu, X } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { cn } from '@shared/lib/cn';
import logo from '@shared/assets/logo.svg';
import { ThemeToggle } from './ThemeToggle';

export interface ShellNavItem {
  to: string;
  label: string;
  icon: ReactNode;
  /** Match the path exactly (for the index route). */
  end?: boolean;
  /** Custom active rule, e.g. Organizations on "/" and "/orgs/:id". */
  activeWhen?: (pathname: string) => boolean;
}

interface AppShellProps {
  /** "Console" or "Admin", shown after the Vhealth name. */
  product: string;
  nav: ShellNavItem[];
  /** Optional content rendered above the navigation links in both sidebar and mobile drawer (e.g. org switcher). */
  sidebarSlot?: ReactNode;
  email: string;
  onSignOut: () => void;
  children: ReactNode;
}

function Brand({ product }: { product: string }) {
  return (
    <span className="flex items-center gap-2.5">
      <img src={logo} alt="" width={28} height={28} className="h-7 w-7 rounded-[7px]" />
      <span className="text-lead font-semibold tracking-heading">
        Vhealth <span className="font-normal text-[var(--muted)]">{product}</span>
      </span>
    </span>
  );
}

function NavList({ nav, onNavigate }: { nav: ShellNavItem[]; onNavigate?: () => void }) {
  const { pathname } = useLocation();
  return (
    <nav aria-label="Main" className="flex-1 overflow-y-auto px-3 py-2">
      <ul className="space-y-0.5">
        {nav.map(item => (
          <li key={item.to}>
            <NavLink
              to={item.to}
              end={item.end}
              onClick={onNavigate}
              className={({ isActive }) => cn(
                'flex h-11 items-center gap-3 rounded-[var(--radius-sm)] px-3 text-sm transition-colors duration-150 lg:h-9',
                (item.activeWhen ? item.activeWhen(pathname) : isActive)
                  ? 'bg-[var(--accent-soft)] font-medium text-[var(--accent)]'
                  : 'text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--fg)]',
              )}
            >
              <span aria-hidden="true" className="flex shrink-0">{item.icon}</span>
              {item.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

function AccountFooter({ email, onSignOut }: { email: string; onSignOut: () => void }) {
  return (
    <div className="flex items-center gap-1 border-t border-[var(--border)] px-3 py-3">
      <span className="min-w-0 flex-1 truncate px-2 text-small text-[var(--muted)]" title={email}>{email}</span>
      <ThemeToggle />
      <button
        type="button"
        onClick={onSignOut}
        aria-label="Sign out"
        title="Sign out"
        className="flex h-11 w-11 items-center justify-center rounded-[var(--radius-sm)] text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--fg)] lg:h-9 lg:w-9"
      >
        <LogOut size={16} />
      </button>
    </div>
  );
}

/**
 * Frame for signed-in pages: fixed 240 px sidebar from 1024 px; below that a
 * top bar whose menu button opens the same navigation in a drawer.
 */
export function AppShell({ product, nav, sidebarSlot, email, onSignOut, children }: AppShellProps) {
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();

  // Close the drawer when the page changes (links, back/forward); tapping the current page closes it via onNavigate.
  useEffect(() => setOpen(false), [pathname]);

  return (
    <div className="min-h-[100dvh] bg-[var(--bg)]">
      <aside className="hidden border-r border-[var(--border)] bg-[var(--card)] lg:fixed lg:inset-y-0 lg:left-0 lg:flex lg:w-60 lg:flex-col">
        <div className="flex h-14 items-center px-5"><Brand product={product} /></div>
        {sidebarSlot && <div className="border-b border-[var(--border)] px-3 pb-3">{sidebarSlot}</div>}
        <NavList nav={nav} />
        <AccountFooter email={email} onSignOut={onSignOut} />
      </aside>

      <DialogPrimitive.Root open={open} onOpenChange={setOpen}>
        <header className="sticky top-0 z-40 flex h-14 items-center gap-1 border-b border-[var(--border)] bg-[var(--card)]/90 px-2 backdrop-blur lg:hidden">
          <DialogPrimitive.Trigger
            aria-label="Open navigation"
            className="flex h-11 w-11 items-center justify-center rounded-[var(--radius-sm)] text-[var(--fg)] hover:bg-[var(--surface-2)]"
          >
            <Menu size={20} />
          </DialogPrimitive.Trigger>
          <Brand product={product} />
        </header>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="vh-fade-in fixed inset-0 z-50 bg-[var(--overlay)] lg:hidden" />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            className="vh-drawer-in fixed inset-y-0 left-0 z-50 flex w-[280px] max-w-[85vw] flex-col bg-[var(--card)] shadow-[var(--shadow-lg)] lg:hidden"
          >
            <DialogPrimitive.Title className="sr-only">Navigation</DialogPrimitive.Title>
            <div className="flex h-14 items-center justify-between pl-5 pr-2">
              <Brand product={product} />
              <DialogPrimitive.Close
                aria-label="Close navigation"
                className="flex h-11 w-11 items-center justify-center rounded-[var(--radius-sm)] text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--fg)]"
              >
                <X size={20} />
              </DialogPrimitive.Close>
            </div>
            {sidebarSlot && <div className="border-b border-[var(--border)] px-3 pb-3">{sidebarSlot}</div>}
            <NavList nav={nav} onNavigate={() => setOpen(false)} />
            <AccountFooter email={email} onSignOut={onSignOut} />
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>

      <main className="lg:pl-60">
        <div className="max-w-[1200px] px-4 py-6 sm:px-6 lg:px-8 lg:py-8">{children}</div>
      </main>
    </div>
  );
}

/** Centred frame for signed-out pages (sign-in, sign-up, invites, "not an admin"). */
export function AuthFrame({ product, children }: { product: string; children: ReactNode }) {
  return (
    <div className="flex min-h-[100dvh] flex-col items-center justify-center bg-[var(--bg)] px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex justify-center"><Brand product={product} /></div>
        <main className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 shadow-[var(--shadow-sm)] sm:p-8">
          {children}
        </main>
      </div>
    </div>
  );
}
