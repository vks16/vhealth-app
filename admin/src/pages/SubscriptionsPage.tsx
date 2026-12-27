import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, EmptyState, Field, FormError, Input, PageHeader, ResponsiveTable, Select, Skeleton, Textarea } from '@shared/components/ui';
import { INTERVAL_LABEL, formatMoney, toMinor, type Currency, type Interval, type Plan } from '@/lib/plans';

/** A row of GET /platform/billing/subscriptions. */
interface SubscriptionRow {
  id: number;
  owner_type: string;
  owner_id: number;
  owner_name: string;
  status: string;
  plan_code: string | null;
  plan_name: string | null;
  plan_version: number | null;
  currency: string;
  interval: string;
  unit_amount: number;
  trial_ends_at: string | null;
  current_period_end: string | null;
}

/** An organization from GET /platform/organizations. */
export interface OrgOption {
  id: number;
  name: string;
  billing_country: string | null;
}

const TONE: Record<string, 'success' | 'info' | 'warning' | 'default'> = { active: 'success', trialing: 'info', past_due: 'warning' };
const date = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata' }) : '—');

/** Every subscription, newest first, and "Add subscription" to put any organization on a plan. */
export function SubscriptionsPage() {
  const [adding, setAdding] = useState(false);
  const subs = useQuery({
    queryKey: ['platform', 'subscriptions'],
    queryFn: () => apiFetch<{ items: SubscriptionRow[]; total: number }>('/api/v1/platform/billing/subscriptions?limit=200'),
  });

  return (
    <div>
      <PageHeader
        title="Subscriptions"
        description="Who is on which plan and until when. Unpaid plans move to Free at the end of their period."
        action={<Button onClick={() => setAdding(true)}><Plus size={16} aria-hidden="true" /> Add subscription</Button>}
      />
      {subs.isLoading ? <Skeleton className="h-40" /> : subs.error ? (
        <Callout tone="danger">Couldn't load subscriptions. {(subs.error as Error).message}</Callout>
      ) : !subs.data?.items.length ? (
        <Card><EmptyState title="No subscriptions yet" description="They appear here when an organization starts a trial or pays for a plan." /></Card>
      ) : (
        <ResponsiveTable<SubscriptionRow>
          caption="Subscriptions"
          rows={subs.data.items}
          rowKey={s => s.id}
          columns={[
            { key: 'owner', header: 'Organization', primary: true, cell: s => <span className="font-medium">{s.owner_name}</span> },
            { key: 'plan', header: 'Plan', cell: s => `${s.plan_name ?? s.plan_code ?? '—'}${s.plan_version ? ` v${s.plan_version}` : ''}` },
            { key: 'price', header: 'Price', cell: s => `${formatMoney(s.unit_amount, s.currency as Currency)} / ${s.interval}` },
            { key: 'status', header: 'Status', cell: s => <Badge variant={TONE[s.status] ?? 'default'}>{s.status}</Badge> },
            { key: 'until', header: 'Until', cell: s => (s.status === 'trialing' ? `Trial to ${date(s.trial_ends_at)}` : date(s.current_period_end)) },
          ]}
        />
      )}
      <Dialog open={adding} onOpenChange={setAdding} title="Add subscription" className="max-w-[560px]">
        <AddSubscriptionForm onDone={() => setAdding(false)} />
      </Dialog>
    </div>
  );
}

/**
 * Put an organization on a plan for one period at today's price. The same plan as its active
 * subscription adds a period; any other plan replaces what it has from now. Recorded as a paid order.
 * `initialOrg` starts with that organization chosen (from its page).
 */
export function AddSubscriptionForm({ onDone, initialOrg = null }: { onDone: () => void; initialOrg?: OrgOption | null }) {
  const queryClient = useQueryClient();
  const [org, setOrg] = useState<OrgOption | null>(initialOrg);
  const [planCode, setPlanCode] = useState('');
  const [interval, setPeriod] = useState<Interval>('month');
  const [received, setReceived] = useState('0');
  const [note, setNote] = useState('');
  const plans = useQuery({ queryKey: ['platform', 'plans'], queryFn: () => apiFetch<Plan[]>('/api/v1/platform/plans') });
  const choices = (plans.data ?? []).filter(p => p.audience === 'developer' && p.current_version_id);
  const plan = choices.find(p => p.code === planCode);
  const currency: Currency = org?.billing_country === 'IN' ? 'inr' : 'usd';
  const offered = (['month', 'quarter', 'year'] as Interval[]).filter(i => plan?.prices?.[currency]?.[i] !== undefined);
  const amount = toMinor(received);
  const add = useMutation({
    mutationFn: () => apiFetch('/api/v1/platform/billing/subscriptions', {
      method: 'POST',
      body: JSON.stringify({ org_id: org!.id, plan_code: planCode, interval, amount_received: amount ?? 0, note }),
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['platform', 'subscriptions'] });
      queryClient.invalidateQueries({ queryKey: ['platform', 'org'] });
      onDone();
    },
  });
  useEffect(() => {
    if (offered.length && !offered.includes(interval)) setPeriod(offered[0]);
  }, [offered, interval]);

  const invalid = !org || !plan || !offered.includes(interval) || amount === null || Number.isNaN(amount);
  return (
    <form className="space-y-4" onSubmit={e => { e.preventDefault(); if (!invalid) add.mutate(); }}>
      <OrgPicker value={org} onChange={setOrg} />
      <Field label="Plan">
        <Select value={planCode} onChange={e => setPlanCode(e.target.value)} required>
          <option value="">Choose a plan</option>
          {choices.map(p => <option key={p.code} value={p.code}>{p.name}{p.status !== 'active' ? ` (${p.status})` : ''}{p.visibility === 'private' ? ' (private)' : ''}</option>)}
        </Select>
      </Field>
      {plan && org && (offered.length ? (
        <Field label="Period" hint={`List price ${formatMoney(plan.prices?.[currency]?.[interval] ?? 0, currency)}${currency === 'inr' ? ', GST included' : ''}.`}>
          <Select value={interval} onChange={e => setPeriod(e.target.value as Interval)}>
            {offered.map(i => <option key={i} value={i}>{INTERVAL_LABEL[i]}</option>)}
          </Select>
        </Field>
      ) : <Callout tone="warning">{plan.name} has no {currency.toUpperCase()} price, so it can't be given to {org.name}.</Callout>)}
      <Field label={`Amount received (${currency.toUpperCase()})`} hint="What the customer paid you outside the platform. 0 = free.">
        <Input value={received} onChange={e => setReceived(e.target.value)} inputMode="decimal" />
      </Field>
      <Field label="Note to the customer" hint="Optional; included in the email to the organization's billing members.">
        <Textarea value={note} onChange={e => setNote(e.target.value)} maxLength={2000} rows={3} />
      </Field>
      {add.error && <FormError>{(add.error as Error).message}</FormError>}
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onDone}>Cancel</Button>
        <Button type="submit" disabled={invalid || add.isPending}>{add.isPending ? 'Adding…' : 'Add subscription'}</Button>
      </div>
    </form>
  );
}

/** Search organizations by name and pick one (GET /platform/organizations?q=, debounced). */
function OrgPicker({ value, onChange }: { value: OrgOption | null; onChange: (org: OrgOption | null) => void }) {
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');
  useEffect(() => {
    const t = setTimeout(() => setQuery(text.trim()), 250);
    return () => clearTimeout(t);
  }, [text]);
  const results = useQuery({
    queryKey: ['platform', 'org-search', query],
    queryFn: () => apiFetch<{ items: OrgOption[] }>(`/api/v1/platform/organizations?limit=8&q=${encodeURIComponent(query)}`).then(r => r.items),
    enabled: query.length >= 2 && !value,
  });

  if (value) {
    return (
      <Field label="Organization">
        <div className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] px-3 py-2 text-small">
          <span>{value.name} <span className="text-[var(--muted)]">· billed in {value.billing_country === 'IN' ? 'INR' : 'USD'}</span></span>
          <Button type="button" variant="secondary" size="sm" onClick={() => onChange(null)}>Change</Button>
        </div>
      </Field>
    );
  }
  return (
    <div>
      <Field label="Organization">
        <Input type="search" value={text} onChange={e => setText(e.target.value)} placeholder="Search by name" autoComplete="off" />
      </Field>
      {query.length >= 2 && (
        <ul role="listbox" aria-label="Matching organizations" className="mt-1 max-h-56 overflow-y-auto rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--card)]">
          {results.isLoading && <li className="px-3 py-2 text-small text-[var(--muted)]">Searching…</li>}
          {!results.isLoading && !results.data?.length && <li className="px-3 py-2 text-small text-[var(--muted)]">No organizations match</li>}
          {results.data?.map(o => (
            <li key={o.id} role="option" aria-selected={false}>
              <button type="button" onClick={() => onChange(o)} className="block min-h-11 w-full px-3 text-left text-small hover:bg-[var(--surface-2)] sm:min-h-9">
                {o.name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
