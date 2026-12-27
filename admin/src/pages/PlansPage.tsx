import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import {
  Badge, Button, Callout, Card, Dialog, EmptyState, Field, FormError, Input, PageHeader, ResponsiveTable, Select, Skeleton,
} from '@shared/components/ui';
import { INTERVAL_LABEL, formatMoney, type Interval, type Plan } from '@/lib/plans';

const STATUS_TONE = { active: 'success', inactive: 'default', draft: 'warning' } as const;

function priceSummary(plan: Plan): string {
  const inr = plan.prices?.inr ?? {};
  const parts = (Object.keys(INTERVAL_LABEL) as Interval[])
    .filter(i => inr[i] !== undefined)
    .map(i => `${formatMoney(inr[i]!, 'inr')} ${i === 'month' ? '/mo' : i === 'quarter' ? '/qtr' : '/yr'}`);
  return parts.length ? parts.join(' · ') : '—';
}

/** All plans, developer and personal. */
export function PlansPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const plans = useQuery({ queryKey: ['platform', 'plans'], queryFn: () => apiFetch<Plan[]>('/api/v1/platform/plans') });
  const [creating, setCreating] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const [form, setForm] = useState({ name: '', code: '', audience: 'developer' });

  const create = useMutation({
    mutationFn: () => apiFetch<Plan>('/api/v1/platform/plans', { method: 'POST', body: JSON.stringify(form) }),
    onSuccess: plan => {
      queryClient.invalidateQueries({ queryKey: ['platform', 'plans'] });
      navigate(`/plans/${plan.id}`);
    },
  });
  const publish = useMutation({
    mutationFn: () => apiFetch<{ version: number }>('/api/v1/platform/pricing/publish', { method: 'POST' }),
    onSuccess: () => setPublishOpen(false),
  });

  return (
    <div>
      <PageHeader
        title="Plans"
        description="Prices, limits and features for every plan. Changes to a plan someone uses go into a new version."
        action={
          <>
            <Button variant="secondary" onClick={() => setPublishOpen(true)}>Publish pricing</Button>
            <Button onClick={() => setCreating(true)}><Plus size={16} aria-hidden="true" /> New plan</Button>
          </>
        }
      />

      {publish.isSuccess && (
        <Callout tone="success" className="mb-6">
          Pricing version {publish.data.version} is live. The website rebuilds with it within a few minutes.
        </Callout>
      )}

      {plans.isLoading ? <Skeleton className="h-40" /> : plans.error ? (
        <Callout tone="danger">Couldn't load plans. {(plans.error as Error).message}</Callout>
      ) : !plans.data?.length ? (
        <Card><EmptyState title="No plans yet" description="Create a plan, set its prices and limits, then publish it." action={<Button onClick={() => setCreating(true)}>New plan</Button>} /></Card>
      ) : (
        <ResponsiveTable<Plan>
          caption="Plans"
          rows={plans.data}
          rowKey={p => p.id}
          columns={[
            {
              key: 'name', header: 'Plan', primary: true,
              cell: p => (
                <Link to={`/plans/${p.id}`} className="font-medium text-[var(--accent)] hover:underline">
                  {p.name} <span className="font-normal text-[var(--muted)]">({p.code})</span>
                </Link>
              ),
            },
            { key: 'audience', header: 'For', cell: p => (p.audience === 'developer' ? 'Developers' : 'Personal') },
            {
              key: 'status', header: 'Status',
              cell: p => (
                <span className="inline-flex flex-wrap gap-1">
                  <Badge variant={STATUS_TONE[p.status]}>{p.status}</Badge>
                  {p.visibility === 'private' && <Badge variant="info">private</Badge>}
                </span>
              ),
            },
            { key: 'price', header: 'Price (INR, incl. GST)', cell: priceSummary },
            { key: 'subs', header: 'Subscriptions', align: 'right', cell: p => p.subscriptions },
          ]}
        />
      )}

      <Dialog open={creating} onOpenChange={setCreating} title="New plan" description="You'll set prices, limits and features next.">
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); create.mutate(); }}>
          <Field label="Name">
            <Input
              placeholder="Growth"
              value={form.name}
              onChange={e => setForm(f => ({ ...f, name: e.target.value, code: e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/(^_|_$)/g, '') }))}
              required
            />
          </Field>
          <Field label="Code" hint="Permanent identifier used in links and checkout. Lowercase letters, numbers and underscores.">
            <Input value={form.code} maxLength={32} pattern="[a-z0-9_]+" onChange={e => setForm(f => ({ ...f, code: e.target.value }))} required />
          </Field>
          <Field label="For">
            <Select value={form.audience} onChange={e => setForm(f => ({ ...f, audience: e.target.value }))}>
              <option value="developer">Developers (organizations)</option>
              <option value="personal">Personal (individual users)</option>
            </Select>
          </Field>
          <FormError>{(create.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setCreating(false)}>Cancel</Button>
            <Button type="submit" disabled={create.isPending}>{create.isPending ? 'Creating…' : 'Create plan'}</Button>
          </div>
        </form>
      </Dialog>

      <Dialog
        open={publishOpen}
        onOpenChange={setPublishOpen}
        title="Publish pricing to the website?"
        description="Takes a snapshot of every active, public plan's current version. The website and the console's plan list switch to it. Private plans are never included."
      >
        <FormError>{(publish.error as Error | null)?.message}</FormError>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setPublishOpen(false)}>Cancel</Button>
          <Button onClick={() => publish.mutate()} disabled={publish.isPending}>{publish.isPending ? 'Publishing…' : 'Publish'}</Button>
        </div>
      </Dialog>
    </div>
  );
}
