import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, Field, FormError, Input, PageHeader, ResponsiveTable, Skeleton } from '@shared/components/ui';
import { OrderTable } from '@/components/OrderTable';
import { formatMoney, type Currency } from '@/lib/plans';
import { shortDate, type OrderRow } from '@/lib/admin';
import { AddSubscriptionForm } from './SubscriptionsPage';
import { USER_TONE } from './UsersPage';

/** GET /platform/organizations/{id}. */
interface OrgDetail {
  id: number;
  name: string;
  slug: string;
  billing_country: string | null;
  gstin: string | null;
  status: string;
  created_at: string | null;
  deleted_at: string | null;
  members: { user_id: number; email: string; role: string; account_status: string }[];
  subscription: {
    plan_name: string | null; plan_version: number | null; status: string; currency: string; interval: string;
    unit_amount: number; trial_ends_at: string | null; current_period_end: string | null;
  } | null;
  apps: { id: number; name: string; status: string }[];
  orders: OrderRow[];
  open_tickets: number;
  /** Host of the organization's own database (never the URL), or null for platform storage. */
  own_database: string | null;
  /** Whether its plan includes an own database. */
  own_database_allowed: boolean;
}

/**
 * One organization: plan, members, apps and payments; suspend or reactivate it; add a subscription; hand it to a
 * new owner (e.g. its only owner disabled their account); delete it, which archives it.
 */
export function OrganizationPage() {
  const orgId = Number(useParams().orgId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const key = ['platform', 'org', orgId];
  const org = useQuery({ queryKey: key, queryFn: () => apiFetch<OrgDetail>(`/api/v1/platform/organizations/${orgId}`) });
  const [dialog, setDialog] = useState<null | 'subscription' | 'owner' | 'delete' | 'database' | 'platform'>(null);
  const [ownerEmail, setOwnerEmail] = useState('');
  const [dbUrl, setDbUrl] = useState('');
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: key });
    queryClient.invalidateQueries({ queryKey: ['platform', 'orgs'] });
  };
  const toggle = useMutation({
    mutationFn: (action: 'suspend' | 'reactivate') => apiFetch(`/api/v1/platform/organizations/${orgId}/${action}`, { method: 'POST' }),
    onSuccess: refresh,
  });
  const assign = useMutation({
    mutationFn: () => apiFetch<OrgDetail>(`/api/v1/platform/organizations/${orgId}/owner`, { method: 'POST', body: JSON.stringify({ email: ownerEmail.trim() }) }),
    onSuccess: data => { queryClient.setQueryData(key, data); refresh(); setDialog(null); setOwnerEmail(''); },
  });
  const database = useMutation({
    mutationFn: (url: string | null) => apiFetch<OrgDetail>(`/api/v1/platform/organizations/${orgId}/database`,
      url ? { method: 'PUT', body: JSON.stringify({ url }) } : { method: 'DELETE' }),
    onSuccess: data => { queryClient.setQueryData(key, data); setDialog(null); setDbUrl(''); },
  });
  const remove = useMutation({
    mutationFn: () => apiFetch(`/api/v1/platform/organizations/${orgId}`, { method: 'DELETE' }),
    onSuccess: () => { refresh(); setDialog(null); navigate('/organizations'); },
  });

  if (org.isLoading) return <Skeleton className="h-64" />;
  if (org.error || !org.data) return <Callout tone="danger">Couldn't load this organization. {(org.error as Error | null)?.message}</Callout>;
  const o = org.data;
  const sub = o.subscription;
  const suspended = o.status === 'suspended';
  const deleted = !!o.deleted_at;

  return (
    <div>
      <Link to="/organizations" className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Organizations
      </Link>
      <PageHeader
        title={o.name}
        description={`#${o.id} · ${o.slug} · created ${shortDate(o.created_at)}`}
        action={!deleted && (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => setDialog('subscription')}>Add subscription</Button>
            <Button variant="secondary" onClick={() => setDialog('owner')}>Assign owner</Button>
            <Button variant="secondary" disabled={toggle.isPending}
              onClick={() => toggle.mutate(suspended ? 'reactivate' : 'suspend')}>
              {suspended ? 'Reactivate' : 'Suspend'}
            </Button>
            <Button variant="danger" onClick={() => setDialog('delete')}>Delete</Button>
          </div>
        )}
      />
      <div className="mb-6 flex flex-wrap gap-2">
        <Badge variant={deleted ? 'default' : suspended ? 'warning' : 'success'}>{o.status}</Badge>
        <Badge>{o.billing_country === 'IN' ? 'Billed in INR' : `Billed in USD · ${o.billing_country ?? 'country not set'}`}</Badge>
        {o.gstin && <Badge>GSTIN {o.gstin}</Badge>}
        {o.open_tickets > 0 && <Badge variant="info">{o.open_tickets} open ticket{o.open_tickets > 1 ? 's' : ''}</Badge>}
      </div>
      {suspended && <div className="mb-4"><Callout tone="warning">Suspended: its members and apps are blocked. Billing and support still work.</Callout></div>}
      {deleted && <div className="mb-4"><Callout tone="info">Deleted {shortDate(o.deleted_at)}. Kept for its payments: nobody can open it, its apps are off and its plan ended.</Callout></div>}
      {!deleted && !o.members.some(m => m.role === 'owner' && m.account_status === 'active') && (
        <div className="mb-4"><Callout tone="warning">No active owner. Assign one, or delete the organization if nobody needs it.</Callout></div>
      )}
      <FormError>{(toggle.error as Error | null)?.message}</FormError>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <h2 className="mb-2 text-base font-semibold">Plan</h2>
          {sub ? (
            <p className="text-small">
              <span className="font-medium">{sub.plan_name}{sub.plan_version ? ` v${sub.plan_version}` : ''}</span>
              {' · '}{formatMoney(sub.unit_amount, sub.currency as Currency)} / {sub.interval}
              {' · '}<Badge variant={sub.status === 'active' ? 'success' : 'info'}>{sub.status}</Badge>
              <span className="block text-[var(--muted)]">
                {sub.status === 'trialing' ? `Trial ends ${shortDate(sub.trial_ends_at)}` : `Paid until ${shortDate(sub.current_period_end)}`}
              </span>
            </p>
          ) : <p className="text-small text-[var(--muted)]">Free plan.</p>}
        </Card>
        <Card>
          <h2 className="mb-2 text-base font-semibold">Health data</h2>
          {o.own_database ? (
            <p className="text-small">Own database at <span className="font-medium">{o.own_database}</span>. Data written through its apps lives there.</p>
          ) : (
            <p className="text-small text-[var(--muted)]">
              On Vhealth's database.{!o.own_database_allowed && ' Its plan doesn\'t include an own database (Scale or Enterprise).'}
            </p>
          )}
          {!deleted && (o.own_database ? (
            <Button variant="secondary" size="sm" className="mt-3" onClick={() => setDialog('platform')}>Switch back to Vhealth's database</Button>
          ) : o.own_database_allowed && (
            <Button variant="secondary" size="sm" className="mt-3" onClick={() => setDialog('database')}>Set up own database</Button>
          ))}
        </Card>
        <Card>
          <h2 className="mb-2 text-base font-semibold">Apps</h2>
          {o.apps.length ? (
            <ul className="space-y-1 text-small">
              {o.apps.map(a => <li key={a.id}>{a.name} {a.status !== 'active' && <Badge>{a.status}</Badge>}</li>)}
            </ul>
          ) : <p className="text-small text-[var(--muted)]">No apps yet.</p>}
        </Card>
      </div>

      <h2 className="mb-3 mt-8 text-base font-semibold">Members</h2>
      {!o.members.length ? <Card><p className="text-small text-[var(--muted)]">No active members.</p></Card> : <ResponsiveTable
        caption="Members"
        rows={o.members}
        rowKey={m => m.user_id}
        columns={[
          { key: 'email', header: 'Person', primary: true, cell: m => <Link to={`/users/${m.user_id}`} className="text-[var(--accent)] hover:underline">{m.email}</Link> },
          { key: 'role', header: 'Role', cell: m => m.role },
          { key: 'account', header: 'Account', cell: m => <Badge variant={USER_TONE[m.account_status] ?? 'default'}>{m.account_status}</Badge> },
        ]}
      />}

      <div className="mb-3 mt-8 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">Payments</h2>
        <Link to={`/audit?org=${o.id}`} className="text-small text-[var(--accent)] hover:underline">Audit log for this organization</Link>
      </div>
      {o.orders.length ? <OrderTable rows={o.orders} withOwner={false} /> : <Card><p className="text-small text-[var(--muted)]">No orders yet.</p></Card>}

      <Dialog open={dialog === 'subscription'} onOpenChange={v => setDialog(v ? 'subscription' : null)} title="Add subscription" className="max-w-[560px]">
        <AddSubscriptionForm initialOrg={{ id: o.id, name: o.name, billing_country: o.billing_country }} onDone={() => setDialog(null)} />
      </Dialog>

      <Dialog open={dialog === 'owner'} onOpenChange={v => setDialog(v ? 'owner' : null)} title={`Assign an owner to ${o.name}`}
        description="They need an active account. They become the owner (joining if needed), current owners become admins, and they're emailed.">
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); assign.mutate(); }}>
          <Field label="Their account email">
            <Input type="email" value={ownerEmail} onChange={e => setOwnerEmail(e.target.value)} required autoComplete="off" />
          </Field>
          <FormError>{(assign.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={() => setDialog(null)}>Cancel</Button>
            <Button type="submit" disabled={assign.isPending}>{assign.isPending ? 'Assigning…' : 'Assign owner'}</Button>
          </div>
        </form>
      </Dialog>

      <Dialog open={dialog === 'database'} onOpenChange={v => setDialog(v ? 'database' : null)} title={`Own database for ${o.name}`}
        description="Health data written through its apps will be stored there; sign-in stays on Vhealth. Data already stored isn't copied, so set this up before the apps have users.">
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); database.mutate(dbUrl.trim()); }}>
          <Field label="Database URL" hint="Postgres or MySQL on a public address, e.g. postgresql+psycopg://user:password@host:5432/dbname. We connect, create the tables and store it encrypted.">
            <Input type="password" value={dbUrl} onChange={e => setDbUrl(e.target.value)} required autoComplete="off" spellCheck={false} />
          </Field>
          <FormError>{(database.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={() => setDialog(null)}>Cancel</Button>
            <Button type="submit" disabled={database.isPending}>{database.isPending ? 'Connecting…' : 'Connect and save'}</Button>
          </div>
        </form>
      </Dialog>

      <Dialog open={dialog === 'platform'} onOpenChange={v => setDialog(v ? 'platform' : null)} title="Switch back to Vhealth's database?"
        description="New data from its apps will be stored on Vhealth again. What's in their database stays there and isn't copied back, so the apps won't see it.">
        <FormError>{(database.error as Error | null)?.message}</FormError>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setDialog(null)}>Cancel</Button>
          <Button variant="danger" onClick={() => database.mutate(null)} disabled={database.isPending}>Switch back</Button>
        </div>
      </Dialog>

      <Dialog open={dialog === 'delete'} onOpenChange={v => setDialog(v ? 'delete' : null)} title={`Delete ${o.name}?`}
        description="It leaves every member's list, its apps stop working, its plan ends now and unpaid orders are canceled. Payments and tickets are kept for the books. This can't be undone here.">
        <FormError>{(remove.error as Error | null)?.message}</FormError>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setDialog(null)}>Cancel</Button>
          <Button variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>{remove.isPending ? 'Deleting…' : 'Delete organization'}</Button>
        </div>
      </Dialog>
    </div>
  );
}
