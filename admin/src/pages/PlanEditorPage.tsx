import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Copy } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import {
  Badge, Button, Callout, Card, Dialog, Field, FormError, Input, PageHeader, Select, Skeleton, Textarea,
} from '@shared/components/ui';
import {
  INTERVAL_LABEL, formatMoney, fromMinor, gstSplit, toMinor,
  type Currency, type Interval, type Plan, type PlanCatalog, type PlanVersion,
} from '@/lib/plans';
import { CONSOLE_URL } from '@/lib/urls';

const MB = 1024 * 1024;
const STATUS_TONE = { active: 'success', inactive: 'default', draft: 'warning' } as const;

/** One plan: settings, versions, and the editor for the selected version. */
export function PlanEditorPage() {
  const planId = Number(useParams().planId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const key = ['platform', 'plan', planId];
  const plan = useQuery({ queryKey: key, queryFn: () => apiFetch<Plan>(`/api/v1/platform/plans/${planId}`) });
  const catalog = useQuery({ queryKey: ['platform', 'plan-catalog'], queryFn: () => apiFetch<PlanCatalog>('/api/v1/platform/plan-catalog') });
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [confirm, setConfirm] = useState<null | 'delete' | 'stop'>(null);

  const setPlan = (p: Plan) => {
    queryClient.setQueryData(key, p);
    queryClient.invalidateQueries({ queryKey: ['platform', 'plans'] });
  };
  const patch = useMutation({
    mutationFn: (body: object) => apiFetch<Plan>(`/api/v1/platform/plans/${planId}`, { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: p => { setPlan(p); setConfirm(null); },
  });
  const copy = useMutation({
    mutationFn: () => apiFetch<Plan>(`/api/v1/platform/plans/${planId}/versions/copy`, { method: 'POST' }),
    onSuccess: p => { setPlan(p); setSelectedId(p.versions?.[0]?.id ?? null); },
  });
  const remove = useMutation({
    mutationFn: () => apiFetch(`/api/v1/platform/plans/${planId}`, { method: 'DELETE' }),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['platform', 'plans'] }); navigate('/plans'); },
  });

  if (plan.isLoading || catalog.isLoading) return <Skeleton className="h-64" />;
  if (plan.error || !plan.data || !catalog.data) {
    return <Callout tone="danger">Couldn't load this plan. {(plan.error as Error | null)?.message}</Callout>;
  }
  const p = plan.data;
  const versions = p.versions ?? [];
  const version = versions.find(v => v.id === selectedId) ?? versions[0];

  return (
    <div>
      <Link to="/plans" className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Plans
      </Link>
      <PageHeader
        title={p.name}
        description={`${p.code} · ${p.audience === 'developer' ? 'for developers' : 'personal plan'} · ${p.subscriptions} subscription${p.subscriptions === 1 ? '' : 's'}`}
        action={
          <>
            {p.status === 'active' && <Button variant="secondary" onClick={() => setConfirm('stop')}>Stop selling</Button>}
            {p.status === 'inactive' && <Button variant="secondary" onClick={() => patch.mutate({ status: 'active' })} disabled={patch.isPending}>Start selling</Button>}
            {p.subscriptions === 0 && <Button variant="danger" onClick={() => setConfirm('delete')}>Delete plan</Button>}
          </>
        }
      />
      <div className="mb-6 flex flex-wrap gap-2">
        <Badge variant={STATUS_TONE[p.status]}>{p.status === 'draft' ? 'draft: publish a version to sell it' : p.status}</Badge>
        <Badge variant={p.visibility === 'private' ? 'info' : 'default'}>{p.visibility}</Badge>
      </div>
      <FormError>{(patch.error as Error | null)?.message}</FormError>

      <PlanSettings plan={p} onSaved={setPlan} />

      <Card className="mb-6">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold">Versions</h2>
          <Button variant="secondary" size="sm" onClick={() => copy.mutate()} disabled={copy.isPending}>
            {copy.isPending ? 'Creating…' : 'New version'}
          </Button>
        </div>
        <ul className="flex flex-wrap gap-2" aria-label="Plan versions">
          {versions.map(v => (
            <li key={v.id}>
              <button
                type="button"
                onClick={() => setSelectedId(v.id)}
                aria-pressed={v.id === version?.id}
                className={`min-h-11 rounded-[var(--radius-sm)] border px-3 text-small sm:min-h-8 ${
                  v.id === version?.id ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]' : 'border-[var(--border)] hover:bg-[var(--surface-2)]'
                }`}
              >
                v{v.version} · {v.current ? 'live' : v.status}{v.subscriptions ? ` · ${v.subscriptions} sub${v.subscriptions === 1 ? '' : 's'}` : ''}
              </button>
            </li>
          ))}
        </ul>
        <FormError>{(copy.error as Error | null)?.message}</FormError>
      </Card>

      {version && (
        <VersionEditor
          key={version.id}
          planId={p.id}
          version={version}
          catalog={catalog.data}
          onSaved={setPlan}
          onNewVersion={() => copy.mutate()}
        />
      )}

      <Dialog
        open={confirm === 'stop'}
        onOpenChange={o => !o && setConfirm(null)}
        title={`Stop selling ${p.name}?`}
        description="New customers can't choose it any more. Existing subscribers keep it, and you can start selling again later."
      >
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button onClick={() => patch.mutate({ status: 'inactive' })} disabled={patch.isPending}>Stop selling</Button>
        </div>
      </Dialog>
      <Dialog
        open={confirm === 'delete'}
        onOpenChange={o => !o && setConfirm(null)}
        title={`Delete ${p.name}?`}
        description="Removes the plan and all its versions. Only possible because nobody has ever subscribed to it."
      >
        <FormError>{(remove.error as Error | null)?.message}</FormError>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>Delete plan</Button>
        </div>
      </Dialog>
    </div>
  );
}

function PlanSettings({ plan, onSaved }: { plan: Plan; onSaved: (p: Plan) => void }) {
  const [name, setName] = useState(plan.name);
  const [visibility, setVisibility] = useState(plan.visibility);
  const [emails, setEmails] = useState(plan.allowed_emails.join('\n'));
  const [copied, setCopied] = useState(false);
  useEffect(() => { setName(plan.name); setVisibility(plan.visibility); setEmails(plan.allowed_emails.join('\n')); }, [plan]);

  const save = useMutation({
    mutationFn: () => apiFetch<Plan>(`/api/v1/platform/plans/${plan.id}`, {
      method: 'PATCH',
      body: JSON.stringify({ name, visibility, allowed_emails: emails.split(/[\s,]+/).filter(Boolean) }),
    }),
    onSuccess: onSaved,
  });
  const link = `${CONSOLE_URL}/billing?plan=${plan.code}`;

  return (
    <Card className="mb-6">
      <h2 className="mb-4 text-base font-semibold">Settings</h2>
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={e => { e.preventDefault(); save.mutate(); }}>
        <Field label="Name"><Input value={name} onChange={e => setName(e.target.value)} required /></Field>
        <Field label="Who can buy it" hint={visibility === 'private' ? 'Hidden from the pricing page; only the people listed can subscribe.' : 'Listed on the pricing page once you publish pricing.'}>
          <Select value={visibility} onChange={e => setVisibility(e.target.value as Plan['visibility'])}>
            <option value="public">Everyone (public)</option>
            <option value="private">Only listed people (private)</option>
          </Select>
        </Field>
        {visibility === 'private' && (
          <div className="sm:col-span-2 space-y-3">
            <Field label="Allowed email addresses" hint="One per line. They see the plan when they open the link below, signed in with that address.">
              <Textarea rows={3} value={emails} onChange={e => setEmails(e.target.value)} placeholder="cto@customer.com" />
            </Field>
            <div className="flex flex-wrap items-center gap-2 text-small">
              <code className="min-w-0 break-all rounded-[var(--radius-sm)] bg-[var(--surface-2)] px-2 py-1">{link}</code>
              <Button size="sm" variant="secondary" onClick={() => { navigator.clipboard?.writeText(link); setCopied(true); }}>
                <Copy size={14} aria-hidden="true" /> {copied ? 'Copied' : 'Copy link'}
              </Button>
            </div>
          </div>
        )}
        <div className="sm:col-span-2 flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save settings'}</Button>
          {save.isSuccess && <span role="status" className="text-small text-[var(--success-fg)]">Saved</span>}
        </div>
        <div className="sm:col-span-2"><FormError>{(save.error as Error | null)?.message}</FormError></div>
      </form>
    </Card>
  );
}

type PriceText = Record<Currency, Record<Interval, string>>;
type LimitText = Record<string, { value: string; unlimited: boolean }>;

function VersionEditor({ planId, version, catalog, onSaved, onNewVersion }: {
  planId: number; version: PlanVersion; catalog: PlanCatalog; onSaved: (p: Plan) => void; onNewVersion: () => void;
}) {
  const queryClient = useQueryClient();
  const readOnly = version.locked;
  const [trial, setTrial] = useState(String(version.trial_days));
  const [prices, setPrices] = useState<PriceText>(() => {
    const out = {} as PriceText;
    for (const c of catalog.currencies) {
      out[c] = {} as Record<Interval, string>;
      for (const i of catalog.intervals) out[c][i] = fromMinor(version.prices[c]?.[i]);
    }
    return out;
  });
  const [limits, setLimits] = useState<LimitText>(() => Object.fromEntries(catalog.limits.map(l => {
    const has = l.key in version.limits;
    const raw = has ? version.limits[l.key] : l.default;
    const shown = raw === null ? '' : l.key === 'storage_bytes' ? String(Math.round(raw / MB)) : String(raw);
    return [l.key, { value: shown, unlimited: raw === null }];
  })));
  const [features, setFeatures] = useState<Record<string, boolean>>(() => Object.fromEntries(catalog.features.map(f => [f.key, !!version.features[f.key]])));
  const [formError, setFormError] = useState('');

  const payload = useMemo(() => {
    const grid: Record<string, Record<string, number | null>> = {};
    for (const c of catalog.currencies) {
      grid[c] = {};
      for (const i of catalog.intervals) {
        const minor = toMinor(prices[c][i]);
        if (Number.isNaN(minor)) return { error: `${c.toUpperCase()} ${INTERVAL_LABEL[i].toLowerCase()} price isn't a valid amount` };
        grid[c][i] = minor;
      }
    }
    const lim: Record<string, number | null> = {};
    for (const l of catalog.limits) {
      const entry = limits[l.key];
      if (entry.unlimited) { lim[l.key] = null; continue; }
      if (!/^\d+$/.test(entry.value.trim())) return { error: `${l.label}: enter a whole number or choose unlimited` };
      lim[l.key] = Number(entry.value) * (l.key === 'storage_bytes' ? MB : 1);
    }
    if (!/^\d+$/.test(trial.trim())) return { error: 'Trial days must be a whole number' };
    return { body: { limits: lim, features, trial_days: Number(trial), prices: grid } };
  }, [catalog, prices, limits, features, trial]);

  const save = useMutation({
    mutationFn: async (publish: boolean) => {
      if ('error' in payload) throw new Error(payload.error);
      let plan = await apiFetch<Plan>(`/api/v1/platform/plans/versions/${version.id}`, { method: 'PUT', body: JSON.stringify(payload.body) });
      if (publish) {
        await apiFetch(`/api/v1/platform/plans/versions/${version.id}/publish`, { method: 'POST' });
        plan = await apiFetch<Plan>(`/api/v1/platform/plans/${planId}`);
      }
      return plan;
    },
    onMutate: () => setFormError(''),
    onSuccess: onSaved,
    onError: e => setFormError((e as Error).message),
  });
  const removeDraft = useMutation({
    mutationFn: () => apiFetch(`/api/v1/platform/plans/versions/${version.id}`, { method: 'DELETE' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['platform', 'plan', planId] }),
  });

  const rate = catalog.gst_rate_percent;
  return (
    <Card>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">Version {version.version}</h2>
        <Badge variant={version.current ? 'success' : version.status === 'draft' ? 'warning' : 'default'}>
          {version.current ? 'live' : version.status}
        </Badge>
      </div>

      {readOnly && (
        <Callout tone="info" className="mb-5" action={<Button size="sm" onClick={onNewVersion}>Create version {version.version + 1}</Button>}>
          Version {version.version} is used by {version.subscriptions} subscription{version.subscriptions === 1 ? '' : 's'}, so it can't change.
          A new version copies it; existing customers stay on this one.
        </Callout>
      )}

      <fieldset disabled={readOnly} className="space-y-6">
        <section>
          <h3 className="mb-1 text-sm font-semibold">Prices</h3>
          <p className="mb-3 text-small text-[var(--muted)]">
            Leave an interval blank to not sell it; 0 means free. INR is what the customer pays, including {rate}% GST. USD is charged without GST (export under LUT).
          </p>
          <div className="grid grid-cols-[auto_1fr_1fr] items-start gap-x-3 gap-y-3">
            <span />
            <span className="text-small font-medium">INR (₹, incl. GST)</span>
            <span className="text-small font-medium">USD ($)</span>
            {catalog.intervals.map(i => {
              const inr = toMinor(prices.inr[i]);
              const split = inr !== null && !Number.isNaN(inr) ? gstSplit(inr, rate) : null;
              return (
                <div key={i} className="contents">
                  <span className="pt-2.5 text-sm">{INTERVAL_LABEL[i]}</span>
                  <div>
                    <Input inputMode="decimal" aria-label={`INR ${INTERVAL_LABEL[i].toLowerCase()} price`} value={prices.inr[i]}
                           onChange={e => setPrices(pr => ({ ...pr, inr: { ...pr.inr, [i]: e.target.value } }))} placeholder="Not sold" />
                    {split && inr! > 0 && (
                      <span className="mt-1 block text-xs text-[var(--muted)] tabular-nums">
                        {formatMoney(split.base, 'inr')} + GST {formatMoney(split.gst, 'inr')}
                      </span>
                    )}
                  </div>
                  <Input inputMode="decimal" aria-label={`USD ${INTERVAL_LABEL[i].toLowerCase()} price`} value={prices.usd[i]}
                         onChange={e => setPrices(pr => ({ ...pr, usd: { ...pr.usd, [i]: e.target.value } }))} placeholder="Not sold" />
                </div>
              );
            })}
          </div>
        </section>

        <section>
          <h3 className="mb-3 text-sm font-semibold">Limits</h3>
          <div className="grid gap-4 sm:grid-cols-2">
            {catalog.limits.map(l => (
              <div key={l.key}>
                <Field label={l.key === 'storage_bytes' ? `${l.label} (MB)` : l.label}>
                  <Input inputMode="numeric" value={limits[l.key].unlimited ? '' : limits[l.key].value} disabled={readOnly || limits[l.key].unlimited}
                         placeholder={limits[l.key].unlimited ? 'Unlimited' : ''}
                         onChange={e => setLimits(ls => ({ ...ls, [l.key]: { ...ls[l.key], value: e.target.value } }))} />
                </Field>
                <label className="mt-1.5 flex min-h-11 items-center gap-2 text-small sm:min-h-0">
                  <input type="checkbox" checked={limits[l.key].unlimited}
                         onChange={e => setLimits(ls => ({ ...ls, [l.key]: { ...ls[l.key], unlimited: e.target.checked } }))} />
                  Unlimited
                </label>
              </div>
            ))}
          </div>
        </section>

        <section>
          <h3 className="mb-3 text-sm font-semibold">Features</h3>
          <div className="space-y-1">
            {catalog.features.map(f => (
              <label key={f.key} className="flex min-h-11 items-center gap-2 text-sm sm:min-h-8">
                <input type="checkbox" checked={features[f.key]} onChange={e => setFeatures(fs => ({ ...fs, [f.key]: e.target.checked }))} />
                {f.label}
              </label>
            ))}
          </div>
        </section>

        <section className="max-w-xs">
          <Field label="Free trial (days)" hint="0 for no trial. A trial needs no payment; it ends unless the customer pays.">
            <Input inputMode="numeric" value={trial} onChange={e => setTrial(e.target.value)} />
          </Field>
        </section>
      </fieldset>

      {!readOnly && (
        <div className="mt-6 space-y-3">
          <FormError>{formError || (removeDraft.error as Error | null)?.message}</FormError>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="secondary" onClick={() => save.mutate(false)} disabled={save.isPending}>Save</Button>
            {version.status === 'draft' && (
              <Button onClick={() => save.mutate(true)} disabled={save.isPending}>{save.isPending ? 'Publishing…' : 'Save and publish'}</Button>
            )}
            {version.status === 'draft' && !version.current && (
              <Button variant="ghost" onClick={() => removeDraft.mutate()} disabled={removeDraft.isPending}>Delete draft</Button>
            )}
            {save.isSuccess && <span role="status" className="text-small text-[var(--success-fg)]">Saved</span>}
          </div>
          {version.current && (
            <p className="text-small text-[var(--muted)]">This is the live version and nobody uses it yet, so changes apply right away. Publish pricing to update the website.</p>
          )}
        </div>
      )}
    </Card>
  );
}
