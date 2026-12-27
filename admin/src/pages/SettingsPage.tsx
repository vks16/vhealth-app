import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Pencil } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Field, FormError, Input, PageHeader, Skeleton } from '@shared/components/ui';
import { BillingDetailsCard } from '../components/BillingDetailsCard';

/** One settings field a payment plugin declares (server/app/payments/base.py SettingField). */
interface MethodField {
  name: string;
  label: string;
  hint: string;
  placeholder: string;
  required: boolean;
  value: string;
}

/** A payment plugin as GET /platform/billing/payment-methods describes it. */
interface PaymentMethod {
  key: string;
  label: string;
  kind: 'manual' | 'hosted';
  currencies: string[];
  /** Listed in PAYMENT_PROVIDERS in the server's .env. */
  enabled: boolean;
  /** Configured enough to offer to customers. */
  ready: boolean;
  env_note: string;
  fields: MethodField[];
}

interface PaymentMethods {
  providers: PaymentMethod[];
  proof_uploads: boolean;
}

const KEY = ['platform', 'payment-methods'];

/**
 * Platform settings: the billing details printed on invoices and payment methods.
 * Every installed payment plugin gets a card drawn from what it declares, so a new
 * plugin appears here without changes to this page.
 */
export function SettingsPage() {
  const methods = useQuery({ queryKey: KEY, queryFn: () => apiFetch<PaymentMethods>('/api/v1/platform/billing/payment-methods') });

  if (methods.isLoading) return <Skeleton className="h-64" />;
  if (methods.error || !methods.data) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => methods.refetch()}>Retry</Button>}>
        Couldn't load settings. {(methods.error as Error | null)?.message}
      </Callout>
    );
  }

  return (
    <div>
      <PageHeader
        title="Settings"
        description="What invoices print, and how customers pay. Which payment methods are switched on comes from PAYMENT_PROVIDERS in the server's .env; their details are set here."
      />
      <div className="space-y-6">
        <BillingDetailsCard />
        {methods.data.providers.map(p => <MethodCard key={p.key} method={p} />)}
        <Card>
          <h2 className="mb-1 text-base font-semibold">Payment screenshots</h2>
          <p className="flex flex-wrap items-center gap-2 text-small">
            <Badge variant={methods.data.proof_uploads ? 'success' : 'default'}>{methods.data.proof_uploads ? 'on' : 'off'}</Badge>
            {methods.data.proof_uploads
              ? '"I have paid" asks for a screenshot, stored privately in R2/S3.'
              : '"I have paid" asks for the transaction ID, amount and time only. Set OBJECT_STORAGE_* in .env to collect screenshots.'}
          </p>
        </Card>
      </div>
    </div>
  );
}

/** One payment method: current settings in read-only view with a top-right pencil toggle to edit them. */
function MethodCard({ method }: { method: PaymentMethod }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(method.fields.map(f => [f.name, f.value])));
  const save = useMutation({
    mutationFn: () => apiFetch<PaymentMethods>(`/api/v1/platform/billing/payment-methods/${method.key}`, {
      method: 'PUT', body: JSON.stringify({ values }),
    }),
    onSuccess: data => {
      queryClient.setQueryData(KEY, data);
      setEditing(false);
      setSaved(true);
    },
  });
  const startEdit = () => {
    setValues(Object.fromEntries(method.fields.map(f => [f.name, f.value])));
    save.reset();
    setSaved(false);
    setEditing(true);
  };
  const cancelEdit = () => {
    setEditing(false);
    save.reset();
  };
  const status = !method.enabled ? 'off in .env' : method.ready ? 'offered to customers' : 'needs setting up';

  return (
    <Card>
      <div className="mb-1 flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold">{method.label}</h2>
          <Badge variant={method.enabled && method.ready ? 'success' : method.enabled ? 'warning' : 'default'}>{status}</Badge>
          {saved && !editing && <span role="status" className="text-small text-[var(--success-fg)]">Saved</span>}
        </div>
        {method.fields.length > 0 && !editing && (
          <Button variant="ghost" size="sm" onClick={startEdit} aria-label={`Edit ${method.label}`} title={`Edit ${method.label}`}>
            <Pencil size={15} aria-hidden="true" />
          </Button>
        )}
      </div>
      <p className="mb-4 text-small text-[var(--muted)]">
        {method.kind === 'manual' ? 'Customers pay you directly, then send the details with "I have paid"; you approve in Tickets.' : 'Customers pay on the provider\'s page; it confirms automatically.'}
        {' '}For {method.currencies.map(c => c.toUpperCase()).join(', ')} orders.
        {method.env_note && <span className="mt-1 block">{method.env_note}</span>}
      </p>
      {method.fields.length > 0 && (
        editing ? (
          <form className="grid gap-4 sm:grid-cols-2" onSubmit={e => { e.preventDefault(); save.mutate(); }}>
            {method.fields.map(f => (
              <Field key={f.name} label={f.label} hint={f.hint || undefined}>
                <Input value={values[f.name] ?? ''} placeholder={f.placeholder || undefined} autoComplete="off"
                  onChange={e => setValues(v => ({ ...v, [f.name]: e.target.value }))} />
              </Field>
            ))}
            <div className="sm:col-span-2"><FormError>{(save.error as Error | null)?.message}</FormError></div>
            <div className="sm:col-span-2 flex flex-wrap items-center gap-3">
              <Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : `Save ${method.label}`}</Button>
              <Button variant="secondary" onClick={cancelEdit} disabled={save.isPending}>Cancel</Button>
            </div>
          </form>
        ) : (
          <dl className="grid gap-4 sm:grid-cols-2">
            {method.fields.map(f => (
              <div key={f.name} className="min-w-0">
                <dt className="text-xs font-medium text-[var(--muted)]">{f.label}</dt>
                <dd className="mt-1 break-words text-small font-medium">
                  {f.value || <span className="font-normal text-[var(--muted)]">Not set</span>}
                </dd>
              </div>
            ))}
          </dl>
        )
      )}
    </Card>
  );
}
