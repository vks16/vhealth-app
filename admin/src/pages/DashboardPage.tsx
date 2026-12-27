import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { Badge, Card, EmptyState, PageHeader, ResponsiveTable, Skeleton, StatCard } from '@shared/components/ui';
import { MaintenanceCard } from '@/components/MaintenanceCard';

interface Paged { total: number }
interface Health {
  database: string; pending_emails: number; failed_emails: number; failed_webhooks: number;
  last_email_error?: string | null;
}
interface AuditEntry {
  id: number; actor_type: string; actor_id: number | null; action: string;
  target_type: string | null; target_id: string | number | null; org_id: number | null; created_at: string | null;
}

/** Platform-wide numbers from the /api/v1/platform APIs (platform roles only). */
export function DashboardPage() {
  const count = (path: string) => () => apiFetch<Paged>(path).then(r => r.total);
  const orgs = useQuery({ queryKey: ['platform', 'orgs'], queryFn: count('/api/v1/platform/organizations?limit=1') });
  const users = useQuery({ queryKey: ['platform', 'users'], queryFn: count('/api/v1/platform/users?limit=1') });
  const active = useQuery({ queryKey: ['platform', 'subs-active'], queryFn: count('/api/v1/platform/billing/subscriptions?status=active&limit=1') });
  const trialing = useQuery({ queryKey: ['platform', 'subs-trialing'], queryFn: count('/api/v1/platform/billing/subscriptions?status=trialing&limit=1') });
  const toApprove = useQuery({ queryKey: ['platform', 'orders-to-approve'], queryFn: count('/api/v1/platform/billing/orders?status=awaiting_approval&limit=1') });
  const tickets = useQuery({
    queryKey: ['platform', 'open-tickets'],
    queryFn: () => apiFetch<unknown[]>('/api/v1/platform/support/tickets?status=open&limit=200').then(r => r.length),
  });
  const health = useQuery({ queryKey: ['platform', 'health'], queryFn: () => apiFetch<Health>('/api/v1/platform/system/health') });
  const audit = useQuery({
    queryKey: ['platform', 'audit'],
    queryFn: () => apiFetch<{ items: AuditEntry[] }>('/api/v1/platform/system/audit?limit=10').then(r => r.items),
  });

  // A query the caller's platform role can't read (403) shows "—" instead of a number.
  const value = (q: { data?: number; isLoading: boolean; error: unknown }) =>
    q.isLoading ? '…' : q.error ? '—' : (q.data ?? 0).toLocaleString();

  const h = health.data;
  const problems = h ? [
    h.database !== 'ok' && 'Database check failed',
    h.failed_emails > 0 && `${h.failed_emails} email(s) failed to send (check SMTP settings)`,
    h.failed_webhooks > 0 && `${h.failed_webhooks} billing webhook(s) failed`,
  ].filter(Boolean) as string[] : [];

  return (
    <div>
      <PageHeader title="Dashboard" description="Organizations, users, billing and system health" />

      <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-3 sm:gap-4 xl:grid-cols-6">
        <StatCard label="Organizations" value={value(orgs)} />
        <StatCard label="Users" value={value(users)} />
        <StatCard label="Active subscriptions" value={value(active)} />
        <StatCard label="Trials" value={value(trialing)} />
        <StatCard label="Payments to approve" value={value(toApprove)} />
        <StatCard label="Open tickets" value={value(tickets)} />
      </div>

      <MaintenanceCard />

      <Card className="mb-6">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold">System</h2>
          {h && (problems.length === 0
            ? <Badge variant="success">All checks passing</Badge>
            : <Badge variant="danger">{problems.length} problem{problems.length > 1 ? 's' : ''}</Badge>)}
        </div>
        {health.isLoading ? <Skeleton className="h-10" /> : health.error ? (
          <p className="text-sm text-[var(--muted)]">Not available for your role.</p>
        ) : (
          <div className="space-y-1 text-sm">
            {problems.length > 0 && <p className="text-[var(--danger-fg)]">{problems.join(' · ')}</p>}
            <p className="text-[var(--muted)] tabular-nums">
              Database {h?.database} · {h?.pending_emails} queued email(s) · {h?.failed_emails} failed · {h?.failed_webhooks} failed webhook(s)
            </p>
            {h?.failed_emails ? h.last_email_error && (
              <p className="break-words text-xs text-[var(--muted)]">
                Last email error: <code>{h.last_email_error}</code>
              </p>
            ) : null}
          </div>
        )}
      </Card>

      <h2 className="mb-3 text-base font-semibold">Recent activity</h2>
      {audit.isLoading ? <Skeleton className="h-24" /> : audit.error ? (
        <Card><p className="text-sm text-[var(--muted)]">Not available for your role.</p></Card>
      ) : !audit.data?.length ? (
        <Card><EmptyState title="No audit events yet" description="Admin and developer actions appear here as they happen." /></Card>
      ) : (
        <ResponsiveTable<AuditEntry>
          caption="Recent audit events"
          rows={audit.data}
          rowKey={e => e.id}
          columns={[
            { key: 'action', header: 'Action', primary: true, cell: e => <code className="text-small">{e.action}</code> },
            { key: 'when', header: 'When', cell: e => (e.created_at ? new Date(e.created_at).toLocaleString() : '—') },
            { key: 'actor', header: 'Actor', cell: e => `${e.actor_type}${e.actor_id ? ` #${e.actor_id}` : ''}` },
            { key: 'target', header: 'Target', cell: e => (e.target_type ? `${e.target_type} ${e.target_id ?? ''}` : '—') },
          ]}
        />
      )}
    </div>
  );
}
