import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '@shared/lib/auth';
import { Callout, Select, Skeleton } from '@shared/components/ui';
import { AppShell, AuthFrame, type ShellNavItem } from '@shared/components/AppShell';
import { VerifyEmailBanner } from './VerifyEmailBanner';
import { useMaintenanceStatus } from '@shared/lib/maintenance';
import { MaintenanceBanner } from '@shared/components/MaintenanceBanner';
import { MaintenancePage } from '@/components/maintenance/MaintenancePage';
import { LayoutDashboard, AppWindow, BarChart3, CreditCard, Settings, LifeBuoy, Sparkles } from 'lucide-react';
import { canUpgrade, useCurrentOrg } from '@/lib/use-org';

const PUBLIC_PATHS = ['/login', '/signup'];

/** Where to go after signing in: a same-origin path from ?next=, else home. */
function safeNext(search: string): string {
  const next = new URLSearchParams(search).get('next');
  return next && next.startsWith('/') && !next.startsWith('//') ? next : '/';
}
/** Platform administration is its own site (admin/); admins reach it from the maintenance banner. */
const ADMIN_URL = import.meta.env.VITE_ADMIN_URL || 'http://localhost:5174';

const NAV: ShellNavItem[] = [
  {
    to: '/', label: 'Organizations', icon: <LayoutDashboard size={18} />,
    activeWhen: p => p === '/' || p.startsWith('/orgs'),
  },
  { to: '/apps', label: 'Apps', icon: <AppWindow size={18} /> },
  { to: '/usage', label: 'Usage', icon: <BarChart3 size={18} /> },
  { to: '/billing', label: 'Billing', icon: <CreditCard size={18} /> },
  { to: '/support', label: 'Support', icon: <LifeBuoy size={18} /> },
  { to: '/settings', label: 'Settings', icon: <Settings size={18} /> },
];

/** "Upgrade" in the menu while the current organization is on the free tier or in a trial. */
const UPGRADE: ShellNavItem = { to: '/billing', label: 'Upgrade', icon: <Sparkles size={18} />, activeWhen: () => false };

/** The signed-in console frame: menu, organization switcher, maintenance banner; sends signed-out visitors to /login. */
export function RootLayout() {
  const { user, loading, logout } = useAuth();
  const location = useLocation();
  const maintenance = useMaintenanceStatus();
  const { orgs, currentOrg, selectOrg } = useCurrentOrg();

  if (loading || maintenance.isLoading) {
    return (
      <div className="flex min-h-[100dvh] items-center justify-center" aria-busy="true">
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }

  // Signed in on /login or /signup: leave for the app (before the maintenance check, so a
  // non-admin who signs in, then signs out, lands on the maintenance page, not the form).
  if (user && PUBLIC_PATHS.includes(location.pathname)) {
    return <Navigate to={safeNext(location.search)} replace />;
  }

  // Maintenance mode: only admins (is_admin) get the console. Signed-out visitors can still
  // open /login so an admin can sign in; everyone else sees the maintenance page.
  const underMaintenance = maintenance.data?.maintenance === true;
  const note = maintenance.data?.note ?? null;
  if (underMaintenance && !user?.is_admin && (user || location.pathname !== '/login')) {
    return <MaintenancePage note={note} signedInAs={user?.email ?? null} onSignOut={logout} />;
  }

  if (!user && !PUBLIC_PATHS.includes(location.pathname)) {
    const here = location.pathname + location.search;
    return <Navigate to={here === '/' ? '/login' : `/login?next=${encodeURIComponent(here)}`} replace />;
  }

  if (!user) {
    return (
      <AuthFrame product="Console">
        {underMaintenance && (
          <Callout tone="info" className="mb-6">Vhealth is under maintenance. Only admins can sign in right now.</Callout>
        )}
        <Outlet />
      </AuthFrame>
    );
  }

  const sidebarSlot = orgs.length > 0 && currentOrg ? (
    <div>
      <span className="mb-1 block px-1 text-xs font-medium text-[var(--muted)]">Organization</span>
      {orgs.length > 1 ? (
        <Select
          aria-label="Current organization"
          value={currentOrg.id}
          onChange={e => selectOrg(Number(e.target.value))}
          className="h-9 text-small"
        >
          {orgs.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
        </Select>
      ) : (
        <p className="truncate rounded-[var(--radius-sm)] bg-[var(--surface-2)] px-2.5 py-1.5 text-small font-medium" title={currentOrg.name}>
          {currentOrg.name}
        </p>
      )}
    </div>
  ) : undefined;

  return (
    <AppShell
      product="Console"
      nav={currentOrg && canUpgrade(currentOrg) ? [...NAV, UPGRADE] : NAV}
      sidebarSlot={sidebarSlot}
      email={user.email}
      onSignOut={logout}
    >
      {underMaintenance && (
        <MaintenanceBanner note={note} action={<a href={ADMIN_URL} className="font-medium underline">Manage</a>} />
      )}
      <VerifyEmailBanner />
      <Outlet />
    </AppShell>
  );
}
