import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { canUpgrade, useCurrentOrg, type Org } from '@/lib/use-org';
import { clearPendingPlan, readPendingPlan, type PendingPlan } from '@/lib/pending-plan';
import { PageHeader, Card, Badge, Button, Callout, Dialog, Field, FormError, Input, Select, EmptyState, Skeleton, buttonClass } from '@shared/components/ui';
import { Building2, Plus } from 'lucide-react';

const PERIOD: Record<PendingPlan['interval'], string> = { month: 'monthly', quarter: 'quarterly', year: 'yearly' };

/** The plan name for a code, from the published pricing (falls back to the code). */
function usePlanName(code: string | undefined): string {
  const pricing = useQuery({
    queryKey: ['public-pricing'],
    queryFn: () => apiFetch<{ plans: { code: string; name: string }[] }>('/api/v1/public/pricing'),
    enabled: !!code,
  });
  return pricing.data?.plans.find(p => p.code === code)?.name ?? code ?? '';
}

/**
 * Organizations the person belongs to. Each organization has its own plan and pays separately.
 *
 * Also finishes the pricing-page flow: when someone arrived with a plan chosen on the website
 * (lib/pending-plan), creating their first organization (or picking one) starts that checkout and
 * opens the order page.
 */
export function OrgOverviewPage() {
  const { orgs, isLoading, isError, error, refetch, selectOrg } = useCurrentOrg();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<PendingPlan | null>(readPendingPlan);
  const planName = usePlanName(pending?.plan);
  const [showCreate, setShowCreate] = useState(false);
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [country, setCountry] = useState('IN');
  const [gstin, setGstin] = useState('');
  const buyable = orgs.filter(o => o.can_manage_billing);
  const [buyFor, setBuyFor] = useState<number | null>(null);

  // First visit after signing up with a plan chosen: go straight to creating the organization.
  useEffect(() => {
    if (!isLoading && pending && orgs.length === 0) setShowCreate(true);
  }, [isLoading, pending, orgs.length]);

  /** Start the checkout for the chosen plan and open the order (or Billing, for a trial or a refusal). */
  const buy = useMutation({
    mutationFn: (orgId: number) => apiFetch<{ order_id: number | null; status: string }>(
      `/api/v1/developer/organizations/${orgId}/billing/checkout`,
      { method: 'POST', body: JSON.stringify({ org_id: orgId, plan_code: pending!.plan, interval: pending!.interval }) },
    ),
    onSettled: (data, _error, orgId) => {
      clearPendingPlan();
      setPending(null);
      selectOrg(orgId);
      queryClient.invalidateQueries({ queryKey: ['orgs'] });
      navigate(data?.order_id && data.status === 'pending' ? `/billing/orders/${data.order_id}` : '/billing');
    },
  });

  const createMutation = useMutation({
    mutationFn: () => apiFetch<Org>('/api/v1/developer/organizations', {
      method: 'POST',
      body: JSON.stringify({ name, slug, billing_country: country, gstin: country.toUpperCase() === 'IN' && gstin.trim() ? gstin : null }),
    }),
    onSuccess: org => {
      queryClient.invalidateQueries({ queryKey: ['orgs'] });
      setShowCreate(false);
      setName('');
      setSlug('');
      setGstin('');
      if (pending) buy.mutate(org.id);
    },
  });

  if (isLoading) {
    return (
      <div>
        <Skeleton className="h-8 w-48 mb-6" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {[1, 2, 3].map(i => <Skeleton key={i} className="h-32" />)}
        </div>
      </div>
    );
  }

  if (isError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Retry</Button>}>
        Couldn't load organizations. {(error as Error | null)?.message}
      </Callout>
    );
  }

  return (
    <div>
      <PageHeader
        title="Organizations"
        description="Each organization has its own apps, limits and plan, billed separately."
        action={<Button size="sm" onClick={() => setShowCreate(true)}><Plus size={16} className="mr-1.5" /> New org</Button>}
      />

      {pending && orgs.length > 0 && (
        <Callout tone="info" className="mb-6" title={`Continue with ${planName} (${PERIOD[pending.interval]})`}>
          {buyable.length ? (
            <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={e => { e.preventDefault(); buy.mutate(buyFor ?? buyable[0].id); }}>
              <label className="min-w-0">
                <span className="mb-1 block text-small">For which organization?</span>
                <Select value={buyFor ?? buyable[0].id} onChange={e => setBuyFor(Number(e.target.value))}>
                  {buyable.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
                </Select>
              </label>
              <Button type="submit" size="sm" disabled={buy.isPending}>{buy.isPending ? 'Starting…' : 'Continue'}</Button>
              <Button variant="secondary" size="sm" onClick={() => setShowCreate(true)}>New organization</Button>
              <Button variant="secondary" size="sm" onClick={() => { clearPendingPlan(); setPending(null); }}>Not now</Button>
            </form>
          ) : (
            <span className="block">Create an organization to buy it for; you can't manage billing in the ones you belong to.</span>
          )}
        </Callout>
      )}

      {!orgs.length ? (
        <EmptyState
          icon={<Building2 size={40} />}
          title="No organizations yet"
          description="Create an organization to start building with the Vhealth API."
          action={<Button onClick={() => setShowCreate(true)}>Create organization</Button>}
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {orgs.map(org => (
            <Card key={org.id} className="flex flex-col">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <Link to={`/orgs/${org.id}`} onClick={() => selectOrg(org.id)} className="font-semibold hover:text-[var(--accent)] hover:underline">{org.name}</Link>
                  <p className="mt-0.5 text-sm text-[var(--muted)]">{org.slug} · {org.billing_country} · {org.my_role}</p>
                </div>
                <Badge variant={org.status === 'active' ? 'success' : 'warning'}>{org.status}</Badge>
              </div>
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                <Badge variant={org.plan ? 'info' : 'default'}>
                  {org.plan ? `${org.plan.name}${org.plan.status === 'trialing' ? ' trial' : ''}` : 'Free'}
                </Badge>
                {canUpgrade(org) && (
                  <Link to="/billing" onClick={() => selectOrg(org.id)} className={buttonClass({ size: 'sm' })}>Upgrade</Link>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      <Dialog
        open={showCreate}
        onOpenChange={setShowCreate}
        title={pending ? 'Create your organization' : 'Create organization'}
        description={pending ? `Next: pay for ${planName} (${PERIOD[pending.interval]}). The plan belongs to this organization.` : undefined}
      >
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); createMutation.mutate(); }}>
          <Field label="Organization name">
            <Input
              placeholder="Acme Health"
              value={name}
              onChange={e => {
                setName(e.target.value);
                setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/(^-|-$)/g, ''));
              }}
              required
            />
          </Field>
          <Field label="Slug" hint="Used in URLs. Lowercase letters, numbers and dashes.">
            <Input value={slug} onChange={e => setSlug(e.target.value)} required />
          </Field>
          <Field label="Billing country" hint="Two-letter code. IN is billed in INR with GST; everything else in USD.">
            <Input placeholder="IN" maxLength={2} value={country} onChange={e => setCountry(e.target.value.toUpperCase())} required />
          </Field>
          {country.toUpperCase() === 'IN' && (
            <Field label="GSTIN (optional)" hint="Your business's GST number, printed on invoices. You can add it later.">
              <Input value={gstin} onChange={e => setGstin(e.target.value.toUpperCase())} maxLength={15} placeholder="27ABCDE1234F1Z0" autoComplete="off" />
            </Field>
          )}
          <FormError>{(createMutation.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={() => setShowCreate(false)}>Cancel</Button>
            <Button type="submit" disabled={createMutation.isPending || buy.isPending}>
              {createMutation.isPending || buy.isPending ? 'Creating…' : pending ? 'Create and continue' : 'Create'}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
