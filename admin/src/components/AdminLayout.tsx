import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { Activity, Building2, CalendarClock, CreditCard, FileText, Inbox, LayoutDashboard, ScrollText, Settings, Tags, TicketPercent, Users } from 'lucide-react';
import { useAuth } from '@shared/lib/auth';
import { useMaintenanceStatus } from '@shared/lib/maintenance';
import { Button, Skeleton, buttonClass } from '@shared/components/ui';
import { AppShell, AuthFrame, type ShellNavItem } from '@shared/components/AppShell';
import { MaintenanceBanner } from '@shared/components/MaintenanceBanner';
import { CONSOLE_URL } from '@/lib/urls';


const NAV: ShellNavItem[] = [
  { to: '/', label: 'Dashboard', icon: <LayoutDashboard size={18} />, end: true },
  { to: '/organizations', label: 'Organizations', icon: <Building2 size={18} /> },
  { to: '/users', label: 'Users', icon: <Users size={18} /> },
  { to: '/subscriptions', label: 'Subscriptions', icon: <CalendarClock size={18} /> },
  { to: '/payments', label: 'Payments', icon: <CreditCard size={18} /> },
  { to: '/invoices', label: 'Invoices', icon: <FileText size={18} /> },
  { to: '/plans', label: 'Plans', icon: <Tags size={18} /> },
  { to: '/coupons', label: 'Coupons', icon: <TicketPercent size={18} /> },
  { to: '/tickets', label: 'Tickets', icon: <Inbox size={18} /> },
  { to: '/audit', label: 'Audit log', icon: <ScrollText size={18} /> },
  { to: '/system', label: 'System', icon: <Activity size={18} /> },
  { to: '/settings', label: 'Settings', icon: <Settings size={18} /> },
];

/** Platform admin site: signed-in users with is_admin only (the API enforces platform roles too). */
export function AdminLayout() {
  const { user, loading, logout } = useAuth();
  const location = useLocation();
  const maintenance = useMaintenanceStatus();
  const onLogin = location.pathname === '/login';

  if (loading) {
    return (
      <div className="flex min-h-[100dvh] items-center justify-center" aria-busy="true">
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }

  if (!user) {
    if (!onLogin) return <Navigate to="/login" replace />;
    return (
      <AuthFrame product="Admin">
        <Outlet />
      </AuthFrame>
    );
  }

  if (onLogin) return <Navigate to="/" replace />;

  if (!user.is_admin) {
    return (
      <AuthFrame product="Admin">
        <h1 className="text-xl font-semibold tracking-heading">Not a platform admin</h1>
        <p className="mt-2 text-sm text-[var(--muted)]">
          <span className="font-medium text-[var(--fg)]">{user.email}</span> can't use platform administration.
          Organizations, apps and billing are in the developer console.
        </p>
        <div className="mt-6 flex flex-col gap-2">
          <a href={CONSOLE_URL} className={buttonClass({ className: 'w-full' })}>Open the developer console</a>
          <Button variant="secondary" className="w-full" onClick={logout}>Sign out</Button>
        </div>
      </AuthFrame>
    );
  }

  return (
    <AppShell product="Admin" nav={NAV} email={user.email} onSignOut={logout}>
      {maintenance.data?.maintenance && <MaintenanceBanner note={maintenance.data.note ?? null} />}
      <Outlet />
    </AppShell>
  );
}
