import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Field, FormError, Input, Select, Skeleton } from '@shared/components/ui';

/** GET/PUT .../billing/details (server/app/services/customer_billing_service.py `view`). */
interface CustomerBilling {
  /** The organization's billing country: IN needs an Indian address and state; anywhere else a country name. */
  country: string;
  details: Record<string, string>;
  labels: Record<string, string>;
  states: { code: string; name: string }[];
  /** What must be filled in before paying; empty when complete. */
  missing: string[];
}

const INDIA_FIELDS = ['name', 'line1', 'line2', 'city', 'postal_code', 'state_code', 'gstin'];
const ABROAD_FIELDS = ['name', 'line1', 'line2', 'city', 'postal_code', 'region', 'country_name'];
const OPTIONAL = new Set(['line2', 'gstin', 'region']);
const HINTS: Record<string, string> = {
  name: 'Your company’s legal name, or your own name.',
  gstin: 'Optional. Add it to claim input tax credit; it must be registered in the state above.',
  state_code: 'Decides the GST on your invoice (CGST + SGST or IGST).',
};

/** The country's English name for a two-letter code (falls back to the code). */
const countryName = (code: string) => {
  try {
    return new Intl.DisplayNames(['en'], { type: 'region' }).of(code) ?? code;
  } catch {
    return code;
  }
};

/**
 * The organization's name and address printed on its invoices. Required before paying, so the
 * order page shows this card in place of the payment options until it's complete.
 */
export function BillingDetailsCard({ orgId, canEdit, onSaved, title = 'Billing details' }: {
  orgId: number;
  /** Owner, admin or billing member; others see the details read-only. */
  canEdit: boolean;
  onSaved?: () => void;
  title?: string;
}) {
  const queryClient = useQueryClient();
  const url = `/api/v1/developer/organizations/${orgId}/billing/details`;
  const key = ['billing-details', orgId];
  const query = useQuery({ queryKey: key, queryFn: () => apiFetch<CustomerBilling>(url) });
  // Unsaved edits; null shows what's saved.
  const [edits, setEdits] = useState<Record<string, string> | null>(null);
  const save = useMutation({
    mutationFn: (values: Record<string, string>) => apiFetch<CustomerBilling>(url, { method: 'PUT', body: JSON.stringify(values) }),
    onSuccess: data => { queryClient.setQueryData(key, data); setEdits(null); onSaved?.(); },
  });

  if (query.isLoading) return <Card><Skeleton className="h-48" /></Card>;
  if (query.error || !query.data) return <Callout tone="danger">Couldn't load billing details. {(query.error as Error | null)?.message}</Callout>;

  const data = query.data;
  const india = data.country === 'IN';
  const saved: Record<string, string> = { ...data.details, country_name: data.details.country_name || (india ? '' : countryName(data.country)) };
  const values = edits ?? saved;
  const fieldErrors = (save.error instanceof ApiError ? save.error.details.fields : undefined) as Record<string, string> | undefined;
  const set = (k: string, v: string) => setEdits({ ...values, [k]: v });

  return (
    <Card>
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">{title}</h2>
        <Badge variant={data.missing.length ? 'warning' : 'success'}>{data.missing.length ? 'incomplete' : 'complete'}</Badge>
      </div>
      <p className="mb-4 text-small text-[var(--muted)]">
        Printed on your invoices. {india ? 'Billed in India with GST.' : `Billed in ${countryName(data.country)} in US dollars, without Indian GST.`}
        {' '}Change the billing country in Settings.
      </p>
      {data.missing.length > 0 && (
        <Callout tone="warning" title="Needed before you can pay" className="mb-4">
          <ul className="list-disc pl-5">{data.missing.map(m => <li key={m}>{m}</li>)}</ul>
        </Callout>
      )}
      <form onSubmit={e => { e.preventDefault(); save.mutate(values); }}>
        <fieldset disabled={!canEdit} className="grid gap-4 sm:grid-cols-2">
          {(india ? INDIA_FIELDS : ABROAD_FIELDS).map(k => {
            const label = data.labels[k] + (OPTIONAL.has(k) || (!india && k === 'postal_code') ? ' (optional)' : '');
            const hint = fieldErrors?.[k] ? <span className="text-[var(--danger-fg)]">{fieldErrors[k]}</span> : HINTS[k];
            return (
              <Field key={k} label={label} hint={hint}>
                {k === 'state_code' ? (
                  <Select value={values[k] ?? ''} onChange={e => set(k, e.target.value)}>
                    <option value="">Choose a state</option>
                    {data.states.map(s => <option key={s.code} value={s.code}>{s.name}</option>)}
                  </Select>
                ) : (
                  <Input value={values[k] ?? ''} onChange={e => set(k, e.target.value)} maxLength={k === 'gstin' ? 15 : 120}
                    autoComplete={{ name: 'organization', line1: 'address-line1', line2: 'address-line2', city: 'address-level2',
                      postal_code: 'postal-code', region: 'address-level1', country_name: 'country-name' }[k] ?? 'off'} />
                )}
              </Field>
            );
          })}
        </fieldset>
        {canEdit ? (
          <>
            <div className="mt-3"><FormError>{(save.error as Error | null)?.message}</FormError></div>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save billing details'}</Button>
              {edits && <Button variant="secondary" onClick={() => { setEdits(null); save.reset(); }}>Discard changes</Button>}
              {save.isSuccess && !edits && <span role="status" className="text-small text-[var(--success-fg)]">Saved</span>}
            </div>
          </>
        ) : (
          <p className="mt-3 text-small text-[var(--muted)]">The owner, admins and billing members can change these.</p>
        )}
      </form>
    </Card>
  );
}
