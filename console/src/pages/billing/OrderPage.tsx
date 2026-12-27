import { useState, type FormEvent, type ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Copy, ExternalLink } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Field, FormError, Input, PageHeader, Skeleton, Textarea, buttonClass } from '@shared/components/ui';
import { STATUS_LABEL, STATUS_TONE, couponTerms, money, type Order, type PayOption } from '@shared/lib/orders';
import { useCurrentOrg } from '@/lib/use-org';
import { BillingDetailsCard } from '@/components/billing/BillingDetailsCard';

const PERIOD: Record<string, string> = { month: 'monthly', quarter: 'quarterly', year: 'yearly' };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-2 text-small">
      <dt className="text-[var(--muted)]">{label}</dt>
      <dd className="text-right tabular-nums">{children}</dd>
    </div>
  );
}

/** One order: what it's for, how to pay it, and where the payment stands. */
export function OrderPage() {
  const orderId = Number(useParams().orderId);
  const { currentOrg } = useCurrentOrg();
  const orgId = currentOrg?.id;
  const queryClient = useQueryClient();
  const key = ['order', orgId, orderId];
  const order = useQuery({
    queryKey: key,
    queryFn: () => apiFetch<Order>(`/api/v1/developer/organizations/${orgId}/billing/orders/${orderId}`),
    enabled: !!orgId,
    // Hosted payments confirm by webhook a moment after the customer comes back.
    refetchInterval: q => (q.state.data?.status === 'pending' ? 5000 : false),
  });

  if (!orgId || order.isLoading) return <Skeleton className="h-64" />;
  if (order.error || !order.data) return <Callout tone="danger">Couldn't load this order. {(order.error as Error | null)?.message}</Callout>;
  const o = order.data;
  const s = o.snapshot;

  return (
    <div>
      <Link to="/billing" className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Billing
      </Link>
      <PageHeader title={`Order #${o.id}`} description={`${s.plan.name}, ${PERIOD[o.interval] ?? o.interval} · ${s.owner.name}`} />
      <div className="mb-6 flex flex-wrap gap-2">
        <Badge variant={STATUS_TONE[o.status]}>{STATUS_LABEL[o.status]}</Badge>
        {o.renews_subscription_id && <Badge variant="info">Renewal</Badge>}
      </div>
      {o.renews_subscription_id && o.status === 'pending' && (
        <p className="mb-6 text-sm text-[var(--muted)]">
          Paying adds one {o.interval} to your plan
          {s.renewal?.period_end ? `, from ${new Date(s.renewal.period_end).toLocaleDateString()}` : ''}.
          {!s.coupon && <> Have a coupon? <Link to="/billing" className="underline">Renew from Billing</Link> and enter it there.</>}
        </p>
      )}

      {o.status === 'awaiting_approval' && (
        <Callout tone="info" className="mb-6" title="We're checking your payment">
          You'll get an email at {s.buyer.email} once it's approved, usually within a working day.
          {o.renews_subscription_id ? ' Your plan stays active meanwhile.' : ' Your plan starts then.'}
          {o.payment.transaction_id && <span className="mt-1 block">You sent: {o.method_label} · {o.payment.transaction_id} · {money(o.payment.amount ?? 0, o.currency)}</span>}
        </Callout>
      )}
      {o.status === 'paid' && (
        <Callout tone="success" className="mb-6" title={`Paid. ${s.plan.name} is active.`}>
          <Link to="/billing" className="underline">See your subscription</Link>
          {o.amount > 0 && ' Your invoice will be on the Billing page in a few minutes.'}
        </Callout>
      )}
      {o.status === 'payment_failed' && (
        <Callout tone="danger" className="mb-6" title="Payment not accepted" action={<Link to="/billing" className={buttonClass({ variant: 'secondary', size: 'sm' })}>Start again</Link>}>
          {o.decision_note && <span className="block whitespace-pre-wrap">{o.decision_note}</span>}
        </Callout>
      )}
      {o.status === 'canceled' && (
        <Callout className="mb-6" title="This order is closed">
          It was replaced by a newer checkout or not paid within three days. <Link to="/billing" className="underline">Choose a plan</Link>
        </Callout>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <Card className="h-fit">
          <h2 className="mb-1 text-base font-semibold">Summary</h2>
          <dl className="divide-y divide-[var(--border)]">
            <Row label={`${s.plan.name}, ${PERIOD[o.interval] ?? o.interval}`}>{money(o.list_amount, o.currency)}</Row>
            {s.coupon && <Row label={`${s.coupon.code} (${couponTerms(s.coupon, o.currency)})`}>−{money(s.discount, o.currency)}</Row>}
            <Row label="Total"><span className="text-base font-semibold">{money(o.amount, o.currency)}</span></Row>
          </dl>
          <p className="mt-2 text-xs text-[var(--muted)]">
            {s.gst ? `Includes GST of ${money(s.gst.gst, o.currency)} (${s.gst.rate_percent}%).` : 'No GST for customers outside India.'}
            {' '}Pays for one {o.interval}.
          </p>
        </Card>

        {o.status === 'pending' && !!o.billing_missing?.length && (
          // Paying is refused until the invoice can be issued; saving brings back the payment options.
          <BillingDetailsCard orgId={orgId} canEdit={currentOrg!.can_manage_billing} title="Billing details for your invoice"
            onSaved={() => queryClient.invalidateQueries({ queryKey: key })} />
        )}
        {o.status === 'pending' && o.pay && !o.billing_missing?.length && (
          <PayCard order={o} onSubmitted={next => {
            queryClient.setQueryData(key, next);
            queryClient.invalidateQueries({ queryKey: ['orders', orgId] });
          }} />
        )}
      </div>
    </div>
  );
}

/**
 * How to pay a pending order. Renders whatever the payment plugins return (server/app/payments):
 * hosted methods get a "Pay" button that opens the provider's page; manual methods show their
 * QR code, values to copy and link, followed by the "I have paid" form.
 */
function PayCard({ order, onSubmitted }: { order: Order; onSubmitted: (o: Order) => void }) {
  const pay = order.pay!;
  const [selected, setSelected] = useState(pay.methods[0]?.key);
  const method: PayOption | undefined = pay.methods.find(m => m.key === selected) ?? pay.methods[0];
  const hosted = useMutation({
    mutationFn: (key: string) => apiFetch<{ url: string }>(
      `/api/v1/developer/organizations/${order.snapshot.owner.id}/billing/orders/${order.id}/pay`,
      { method: 'POST', body: JSON.stringify({ method: key }) },
    ),
    onSuccess: r => window.location.assign(r.url),
  });
  const amount = money(order.amount, order.currency);
  if (!method) {
    return <Callout tone="warning" title="No way to pay right now">Payments for {order.currency.toUpperCase()} are switched off. Contact support and we'll sort it out.</Callout>;
  }

  return (
    <Card>
      <h2 className="mb-3 text-base font-semibold">Pay {amount}</h2>
      {pay.methods.length > 1 && (
        <div role="radiogroup" aria-label="Payment method" className="mb-4 inline-flex flex-wrap rounded-[var(--radius-sm)] border border-[var(--border)] p-0.5">
          {pay.methods.map(m => (
            <button
              key={m.key}
              type="button"
              role="radio"
              aria-checked={m.key === method.key}
              onClick={() => setSelected(m.key)}
              className={`min-h-11 rounded-[calc(var(--radius-sm)-2px)] px-3 text-small sm:min-h-8 ${
                m.key === method.key ? 'bg-[var(--accent-soft)] font-medium text-[var(--accent)]' : 'text-[var(--muted)] hover:text-[var(--fg)]'
              }`}
            >
              {m.label}
            </button>
          ))}
        </div>
      )}

      <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
        {method.qr && (
          <img src={method.qr} alt={`${method.qr_alt ?? `${method.label} QR code`} (${amount})`} width={176} height={176}
            className="h-44 w-44 shrink-0 rounded-[var(--radius-sm)] border border-[var(--border)] bg-white p-1" />
        )}
        <div className="min-w-0 space-y-2 text-small">
          {method.instructions && <p className={method.qr ? '' : 'text-[var(--muted)]'}>{method.instructions}</p>}
          {method.copy?.map(c => (
            <p key={c.label} className="flex flex-wrap items-center gap-2">
              <span className="text-[var(--muted)]">{c.label}:</span>
              <code className="select-all rounded-[var(--radius-sm)] bg-[var(--surface-2)] px-2 py-1">{c.value}</code>
              <CopyButton text={c.value} />
            </p>
          ))}
          {method.kind === 'manual' && <p className="text-[var(--muted)]">Amount: <span className="font-medium text-[var(--fg)]">{amount}</span></p>}
          {method.link && (
            <a href={method.link.url} target={method.link.mobile_only ? undefined : '_blank'} rel="noopener noreferrer"
              className={buttonClass({ variant: method.link.mobile_only ? 'secondary' : 'primary', size: method.link.mobile_only ? 'sm' : 'md',
                className: method.link.mobile_only ? 'sm:hidden' : '' })}>
              {!method.link.mobile_only && <ExternalLink size={16} aria-hidden="true" />} {method.link.label}
            </a>
          )}
          {method.kind === 'hosted' && (
            <>
              <Button onClick={() => hosted.mutate(method.key)} disabled={hosted.isPending}>
                {hosted.isPending ? 'Opening…' : `Pay ${amount}`}
              </Button>
              <FormError>{(hosted.error as Error | null)?.message}</FormError>
            </>
          )}
        </div>
      </div>
      {method.kind === 'manual' && <PaidForm key={method.key} order={order} method={method} onSubmitted={onSubmitted} />}
    </Card>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button size="sm" variant="secondary" onClick={() => { navigator.clipboard?.writeText(text); setCopied(true); }}>
      <Copy size={14} aria-hidden="true" /> {copied ? 'Copied' : 'Copy'}
    </Button>
  );
}

const localNow = () => {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
};

/** "I have paid": the details an admin needs to find the payment. */
function PaidForm({ order, method, onSubmitted }: { order: Order; method: PayOption; onSubmitted: (o: Order) => void }) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const needsFile = order.pay?.proof_upload ?? false;
  const submit = useMutation({
    mutationFn: (form: FormData) => apiFetch<Order>(
      `/api/v1/developer/organizations/${order.snapshot.owner.id}/billing/orders/${order.id}/paid`, { method: 'POST', body: form },
    ),
    onSuccess: onSubmitted,
  });
  const send = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    form.set('method', method.key);
    if (file) form.set('screenshot', file);
    else form.delete('screenshot');
    submit.mutate(form);
  };

  if (!open) {
    return (
      <div className="mt-6 border-t border-[var(--border)] pt-4">
        <Button onClick={() => setOpen(true)}>I have paid</Button>
      </div>
    );
  }
  return (
    <form className="mt-6 grid gap-4 border-t border-[var(--border)] pt-4 sm:grid-cols-2" onSubmit={send}>
      <h3 className="text-small font-semibold sm:col-span-2">Tell us about your payment</h3>
      <Field label={method.reference_label} hint="Shown in your payment app after you pay.">
        <Input name="transaction_id" required minLength={4} maxLength={100} autoComplete="off" />
      </Field>
      <Field label={`Amount paid (${order.currency.toUpperCase()})`}>
        <Input name="amount" required inputMode="decimal" defaultValue={(order.amount / 100).toFixed(2)} />
      </Field>
      <Field label="When you paid">
        <Input name="paid_at" type="datetime-local" required defaultValue={localNow()} />
      </Field>
      <Field label="Name on the paying account (optional)">
        <Input name="payer_name" maxLength={200} />
      </Field>
      <div className="sm:col-span-2">
        <Field label={needsFile ? 'Screenshot of the payment' : 'Screenshot'} hint={needsFile ? 'PNG, JPEG, WebP or PDF, up to 5 MB.' : undefined}>
          {needsFile
            ? <input type="file" accept="image/png,image/jpeg,image/webp,application/pdf" required onChange={e => setFile(e.target.files?.[0] ?? null)}
                className="block w-full text-small file:mr-3 file:min-h-11 file:rounded-[var(--radius-sm)] file:border file:border-[var(--border)] file:bg-[var(--card)] file:px-3 file:text-small sm:file:min-h-9" />
            : <span className="block text-small text-[var(--muted)]">Not needed: the transaction ID is enough.</span>}
        </Field>
      </div>
      <div className="sm:col-span-2">
        <Field label="Note (optional)">
          <Textarea name="note" rows={2} maxLength={1000} />
        </Field>
      </div>
      <div className="sm:col-span-2"><FormError>{(submit.error as Error | null)?.message}</FormError></div>
      <div className="flex flex-wrap justify-end gap-2 sm:col-span-2">
        <Button variant="secondary" onClick={() => setOpen(false)}>Cancel</Button>
        <Button type="submit" disabled={submit.isPending}>{submit.isPending ? 'Sending…' : 'Send payment details'}</Button>
      </div>
    </form>
  );
}
