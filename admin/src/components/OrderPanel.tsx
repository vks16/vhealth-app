import { useState, type ReactNode } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ExternalLink } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, Field, FormError, Textarea } from '@shared/components/ui';
import { STATUS_LABEL, STATUS_TONE, couponTerms, money, type Order } from '@shared/lib/orders';

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[8.5rem_1fr] gap-3 py-1.5 text-small">
      <dt className="text-[var(--muted)]">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  );
}

const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : '—');

/** Everything needed to decide on a payment: what was bought, the price, the coupon, and the proof. */
export function OrderPanel({ order, ticketId, attachmentId, onChanged }: {
  order: Order; ticketId: number | null; attachmentId: number | null; onChanged: (o: Order) => void;
}) {
  const [dialog, setDialog] = useState<null | 'approve' | 'reject'>(null);
  const [text, setText] = useState('');
  const s = order.snapshot;
  const p = order.payment;
  const cur = order.currency;
  const mismatch = p.amount !== undefined && p.amount !== order.amount;
  const open = order.status === 'pending' || order.status === 'awaiting_approval';

  const decide = useMutation({
    mutationFn: (kind: 'approve' | 'reject') => apiFetch<Order>(`/api/v1/platform/billing/orders/${order.id}/${kind}`, {
      method: 'POST', body: JSON.stringify(kind === 'approve' ? { note: text } : { message: text }),
    }),
    onSuccess: o => { setDialog(null); setText(''); onChanged(o); },
  });
  const screenshot = useMutation({
    mutationFn: () => apiFetch<{ url: string }>(`/api/v1/platform/support/tickets/${ticketId}/attachments/${attachmentId}`),
    onSuccess: r => window.open(r.url, '_blank', 'noopener'),
  });

  return (
    <Card>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold">Order #{order.id}</h2>
        <span className="flex gap-2">
          {order.renews_subscription_id && <Badge variant="info">Renewal</Badge>}
          <Badge variant={STATUS_TONE[order.status]}>{STATUS_LABEL[order.status]}</Badge>
        </span>
      </div>

      <dl className="divide-y divide-[var(--border)]">
        <Row label="Plan">{s.plan.name} <span className="text-[var(--muted)]">v{s.plan.version} · {s.plan.code}</span>, {order.interval}ly</Row>
        <Row label={s.owner.type === 'organization' ? 'Organization' : 'Account'}>
          {s.owner.name} <span className="text-[var(--muted)]">#{s.owner.id} · country {s.owner.billing_country ?? 'not set'}</span>
        </Row>
        <Row label="Buyer">{s.buyer.email}</Row>
        <Row label="List price">{money(order.list_amount, cur)}</Row>
        {s.coupon && (
          <Row label="Coupon">
            <span className="font-medium">{s.coupon.code}</span> · {couponTerms(s.coupon, cur)} · −{money(s.discount, cur)}
          </Row>
        )}
        <Row label="Total">
          <span className="font-semibold tabular-nums">{money(order.amount, cur)}</span>
          {s.gst && <span className="block text-xs text-[var(--muted)]">incl. GST {money(s.gst.gst, cur)} on {money(s.gst.base, cur)} ({s.gst.rate_percent}%)</span>}
        </Row>
        <Row label="Ordered">{when(order.created_at)}</Row>
      </dl>

      {(p.transaction_id || p.payment_id) && (
        <>
          <h3 className="mb-1 mt-4 text-small font-semibold">Payment</h3>
          <dl className="divide-y divide-[var(--border)]">
            <Row label="Method">{order.method ? order.method_label : '—'}</Row>
            {p.transaction_id && <Row label="Transaction ID"><code className="select-all">{p.transaction_id}</code></Row>}
            {p.payment_id && <Row label="Provider payment"><code className="select-all">{p.payment_id}</code></Row>}
            {p.amount !== undefined && (
              <Row label="Amount paid">
                <span className="tabular-nums">{money(p.amount, cur)}</span>
                {mismatch && <Badge variant="danger" className="ml-2">doesn't match the total</Badge>}
              </Row>
            )}
            {p.paid_at && <Row label="Paid at">{p.paid_at.replace('T', ' ')} <span className="text-[var(--muted)]">(their local time)</span></Row>}
            {p.payer_name && <Row label="Payer">{p.payer_name}</Row>}
            {p.note && <Row label="Note">{p.note}</Row>}
            <Row label="Screenshot">
              {attachmentId ? (
                <Button size="sm" variant="secondary" onClick={() => screenshot.mutate()} disabled={screenshot.isPending}>
                  <ExternalLink size={14} aria-hidden="true" /> {screenshot.isPending ? 'Opening…' : 'View screenshot'}
                </Button>
              ) : order.has_screenshot ? 'Uploaded' : 'None'}
            </Row>
          </dl>
          <FormError>{(screenshot.error as Error | null)?.message}</FormError>
        </>
      )}

      {open ? (
        <div className="mt-4 flex flex-wrap gap-2">
          <Button onClick={() => setDialog('approve')}>Approve payment</Button>
          <Button variant="secondary" onClick={() => setDialog('reject')}>Reject</Button>
        </div>
      ) : order.decided_at && (
        <Callout tone={order.status === 'paid' ? 'success' : 'danger'} className="mt-4">
          {order.status === 'paid' ? 'Approved' : 'Rejected'} by {order.decided_by ?? 'an admin'} on {when(order.decided_at)}.
          {order.decision_note && <span className="mt-1 block whitespace-pre-wrap">{order.decision_note}</span>}
        </Callout>
      )}

      <Dialog
        open={dialog === 'approve'}
        onOpenChange={o => !o && setDialog(null)}
        title={`Approve ${money(order.amount, cur)}?`}
        description={`${s.plan.name} starts now for one ${order.interval}. ${s.buyer.email} gets an email and the ticket is resolved.`}
      >
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); decide.mutate('approve'); }}>
          <Field label="Note to the customer (optional)">
            <Textarea rows={2} value={text} onChange={e => setText(e.target.value)} maxLength={2000} />
          </Field>
          <FormError>{(decide.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setDialog(null)}>Cancel</Button>
            <Button type="submit" disabled={decide.isPending}>{decide.isPending ? 'Approving…' : 'Approve'}</Button>
          </div>
        </form>
      </Dialog>
      <Dialog
        open={dialog === 'reject'}
        onOpenChange={o => !o && setDialog(null)}
        title="Reject this payment?"
        description={`The order is marked "payment not accepted", any coupon use is given back, and ${s.buyer.email} is emailed your message.`}
      >
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); decide.mutate('reject'); }}>
          <Field label="Message to the customer" hint="Say what was wrong and what to do next.">
            <Textarea rows={4} value={text} onChange={e => setText(e.target.value)} minLength={3} maxLength={2000} required
              placeholder="We couldn't find a payment with that UTR. Please check the transaction ID and try again." />
          </Field>
          <FormError>{(decide.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setDialog(null)}>Cancel</Button>
            <Button type="submit" variant="danger" disabled={decide.isPending}>{decide.isPending ? 'Sending…' : 'Reject and email'}</Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}
