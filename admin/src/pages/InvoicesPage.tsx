import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Play } from 'lucide-react';
import { apiDownload, apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, EmptyState, Field, FormError, Input, PageHeader, ResponsiveTable, Skeleton, StatCard } from '@shared/components/ui';
import { Pager } from '@/components/Pager';
import { shortDate } from '@/lib/admin';
import { formatMoney, type Currency } from '@/lib/plans';

/** One row of GET /api/v1/platform/billing/invoices (invoice_service.invoice_row with admin=True). */
interface InvoiceRow {
  id: number;
  number: string | null;
  status: 'queued' | 'issued';
  order_id: number | null;
  owner: string | null;
  buyer: string | null;
  /** intra (CGST + SGST), inter (IGST) or export (LUT, IGST 0%). */
  supply: 'intra' | 'inter' | 'export' | null;
  currency: Currency;
  total: number;
  tax: number;
  issued_at: string | null;
  paid_at: string | null;
  /** Why the last attempt to issue it failed; cleared once issued. */
  last_error: string | null;
  attempted_at: string | null;
  /** Queued for 25 days or more: Rule 47 allows 30 days from the payment. */
  late: boolean;
  /** Total of its credit notes so far (minor units). */
  credited: number;
}

/** One row of GET /api/v1/platform/billing/credit-notes (credit_note_service.note_row). */
interface CreditNoteRow {
  id: number;
  number: string;
  invoice_id: number;
  invoice_number: string | null;
  buyer: string | null;
  currency: Currency;
  total: number;
  tax: number;
  reason: string;
  issued_at: string | null;
}

type Tab = 'queued' | 'issued' | 'credit-notes';
const TABS: { key: Tab; label: string }[] = [{ key: 'queued', label: 'Queue' }, { key: 'issued', label: 'Issued' }, { key: 'credit-notes', label: 'Credit notes' }];
/** Last month in the browser's time zone, "2026-11": the usual GSTR-1 month. */
const lastMonth = () => { const d = new Date(); d.setDate(0); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`; };

interface InvoicePage {
  items: InvoiceRow[];
  total: number;
  counts: { queued: number; failing: number; issued: number };
  /** Seller details still missing; the queue waits for them. */
  missing: string[];
}

/** POST .../invoices/run-queue. */
interface RunResult {
  issued: number;
  failed: { id: number; order_id: number; error: string }[];
  missing: string[];
}

const LIMIT = 50;
const SUPPLY: Record<string, string> = { intra: 'CGST + SGST', inter: 'IGST', export: 'Export (LUT)' };

/**
 * GST invoices: the queue of paid orders waiting for an invoice, the issued invoices
 * (each can get a credit note), the credit notes, and the monthly GSTR-1 CSV. The worker issues queued
 * invoices automatically; one that fails keeps its error here, and "Run now" retries the whole queue.
 */
export function InvoicesPage() {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>('queued');
  const [offset, setOffset] = useState(0);
  const [crediting, setCrediting] = useState<InvoiceRow | null>(null);
  const [month, setMonth] = useState(lastMonth);
  // The counts and the "billing details missing" callout come with the invoice list, so it loads on every tab.
  const invoices = useQuery({
    queryKey: ['platform', 'invoices', tab === 'credit-notes' ? 'issued' : tab, tab === 'credit-notes' ? 0 : offset],
    queryFn: () => apiFetch<InvoicePage>(`/api/v1/platform/billing/invoices?status=${tab === 'credit-notes' ? 'issued' : tab}&limit=${LIMIT}&offset=${tab === 'credit-notes' ? 0 : offset}`),
  });
  const notes = useQuery({
    queryKey: ['platform', 'credit-notes', offset],
    queryFn: () => apiFetch<{ items: CreditNoteRow[]; total: number }>(`/api/v1/platform/billing/credit-notes?limit=${LIMIT}&offset=${offset}`),
    enabled: tab === 'credit-notes',
  });
  const run = useMutation({
    mutationFn: () => apiFetch<RunResult>('/api/v1/platform/billing/invoices/run-queue', { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['platform', 'invoices'] }),
  });
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const download = (path: string, filename: string) => {
    setDownloadError(null);
    apiDownload(path, filename).catch(e => setDownloadError(e instanceof Error ? e.message : 'Download failed'));
  };
  const pdfName = (number: string) => `${number.replaceAll('/', '-')}.pdf`;
  const data = invoices.data;

  return (
    <div>
      <PageHeader title="Invoices" description="Every paid order gets a GST invoice. The worker issues them within a minute; anything stuck stays in the queue with its reason." />
      {data && data.missing.length > 0 && (
        <Callout tone="warning" className="mb-4" title="The queue is waiting for your billing details"
          action={<Link to="/settings" className="text-small underline">Open settings</Link>}>
          {data.missing.join(', ')}
        </Callout>
      )}
      {data && (
        <div className="mb-4 grid gap-4 sm:grid-cols-3">
          <StatCard label="Queued" value={String(data.counts.queued)} />
          <StatCard label="Failing" value={String(data.counts.failing)} />
          <StatCard label="Issued" value={String(data.counts.issued)} />
        </div>
      )}

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div role="tablist" aria-label="Invoices" className="inline-flex rounded-[var(--radius-sm)] border border-[var(--border)] p-0.5">
          {TABS.map(t => (
            <button key={t.key} type="button" role="tab" aria-selected={t.key === tab} onClick={() => { setTab(t.key); setOffset(0); }}
              className={`min-h-11 rounded-[calc(var(--radius-sm)-2px)] px-3 text-small sm:min-h-8 ${
                t.key === tab ? 'bg-[var(--accent-soft)] font-medium text-[var(--accent)]' : 'text-[var(--muted)] hover:text-[var(--fg)]'}`}>
              {t.label}
            </button>
          ))}
        </div>
        <Button onClick={() => run.mutate()} disabled={run.isPending}>
          <Play size={16} aria-hidden="true" /> {run.isPending ? 'Issuing…' : 'Run now'}
        </Button>
      </div>

      <FormError>{(run.error as Error | null)?.message}</FormError>
      {run.data && (
        <Callout tone={run.data.failed.length || run.data.missing.length ? 'warning' : 'success'} className="mb-4"
          title={run.data.missing.length ? 'Nothing issued: billing details are incomplete'
            : `Issued ${run.data.issued} invoice${run.data.issued === 1 ? '' : 's'}${run.data.failed.length ? `, ${run.data.failed.length} failed` : ''}`}>
          {run.data.failed.length > 0 && (
            <ul className="list-disc pl-5">
              {run.data.failed.map(f => <li key={f.id}>Order #{f.order_id}: {f.error}</li>)}
            </ul>
          )}
        </Callout>
      )}
      <FormError>{downloadError}</FormError>

      {tab === 'credit-notes' ? (
        notes.isLoading ? <Skeleton className="h-40" /> : notes.error ? (
          <Callout tone="danger">Couldn't load credit notes. {(notes.error as Error).message}</Callout>
        ) : !notes.data?.items.length ? (
          <Card><EmptyState title="No credit notes" description="Issue one from the Issued tab when you refund or correct an invoice." /></Card>
        ) : (
          <>
            <ResponsiveTable<CreditNoteRow>
              caption="Credit notes"
              rows={notes.data.items}
              rowKey={n => n.id}
              columns={[
                { key: 'number', header: 'Number', primary: true, cell: n => <span className="font-medium">{n.number}</span> },
                { key: 'invoice', header: 'Against', cell: n => n.invoice_number ?? '—' },
                { key: 'buyer', header: 'Bill to', cell: n => n.buyer ?? '—' },
                { key: 'reason', header: 'Reason', cell: n => n.reason },
                { key: 'amount', header: 'Credited', align: 'right', cell: n => formatMoney(n.total, n.currency) },
                { key: 'issued', header: 'Issued', cell: n => shortDate(n.issued_at) },
                {
                  key: 'pdf', header: 'PDF',
                  cell: n => <Button size="sm" variant="secondary" onClick={() => download(`/api/v1/platform/billing/credit-notes/${n.id}/pdf`, pdfName(n.number))}>
                    <Download size={14} aria-hidden="true" /> Download</Button>,
                },
              ]}
            />
            <Pager total={notes.data.total} offset={offset} limit={LIMIT} onChange={setOffset} />
          </>
        )
      ) : invoices.isLoading ? <Skeleton className="h-40" /> : invoices.error ? (
        <Callout tone="danger">Couldn't load invoices. {(invoices.error as Error).message}</Callout>
      ) : !data?.items.length ? (
        <Card><EmptyState title={tab === 'queued' ? 'The queue is empty' : 'No invoices yet'}
          description={tab === 'queued' ? 'Every paid order has its invoice.' : 'Invoices appear here once paid orders are issued.'} /></Card>
      ) : (
        <>
          <ResponsiveTable<InvoiceRow>
            caption={tab === 'queued' ? 'Queued invoices' : 'Issued invoices'}
            rows={data.items}
            rowKey={i => i.id}
            columns={tab === 'queued' ? [
              {
                key: 'order', header: 'Order', primary: true,
                cell: i => <Link to={`/payments/${i.order_id}`} className="font-medium text-[var(--accent)] hover:underline">#{i.order_id} {i.owner}</Link>,
              },
              { key: 'amount', header: 'Amount', align: 'right', cell: i => formatMoney(i.total, i.currency) },
              {
                key: 'paid', header: 'Paid',
                cell: i => <>{shortDate(i.paid_at)} {i.late && <Badge variant="danger">25+ days</Badge>}</>,
              },
              {
                key: 'error', header: 'Last attempt',
                cell: i => i.last_error
                  ? <span className="text-[var(--danger-fg)]">{i.last_error}</span>
                  : <span className="text-[var(--muted)]">{i.attempted_at ? shortDate(i.attempted_at) : 'Not tried yet'}</span>,
              },
            ] : [
              { key: 'number', header: 'Number', primary: true, cell: i => <span className="font-medium">{i.number}</span> },
              { key: 'buyer', header: 'Bill to', cell: i => i.buyer ?? i.owner ?? '—' },
              { key: 'supply', header: 'Tax', cell: i => (i.supply ? SUPPLY[i.supply] : '—') },
              {
                key: 'amount', header: 'Total', align: 'right',
                cell: i => <>{formatMoney(i.total, i.currency)}{i.credited > 0 && <span className="block text-xs text-[var(--muted)]">{formatMoney(i.credited, i.currency)} credited</span>}</>,
              },
              { key: 'issued', header: 'Issued', cell: i => shortDate(i.issued_at) },
              {
                key: 'pdf', header: 'Actions',
                cell: i => (
                  <div className="flex flex-wrap gap-2">
                    <Button size="sm" variant="secondary" onClick={() => download(`/api/v1/platform/billing/invoices/${i.id}/pdf`, pdfName(i.number!))}>
                      <Download size={14} aria-hidden="true" /> Download
                    </Button>
                    {i.credited < i.total && <Button size="sm" variant="secondary" onClick={() => setCrediting(i)}>Credit note</Button>}
                  </div>
                ),
              },
            ]}
          />
          <Pager total={data.total} offset={offset} limit={LIMIT} onChange={setOffset} />
        </>
      )}

      <Card className="mt-8">
        <h2 className="text-base font-semibold">GSTR-1 export</h2>
        <p className="mb-3 mt-1 text-small text-[var(--muted)]">
          Every invoice and credit note issued in a month (India time), one row each with its GSTR-1 section (B2B, B2CL, B2CS, EXP, CDNR, CDNUR). Export rows stay in USD.
        </p>
        <form className="flex flex-wrap items-end gap-3" onSubmit={e => { e.preventDefault(); download(`/api/v1/platform/billing/gstr1.csv?month=${month}`, `gstr1-${month}.csv`); }}>
          <div className="w-44"><Field label="Month"><Input type="month" value={month} required onChange={e => setMonth(e.target.value)} /></Field></div>
          <Button type="submit" variant="secondary"><Download size={16} aria-hidden="true" /> Download CSV</Button>
        </form>
      </Card>

      {crediting && <CreditNoteDialog invoice={crediting} onClose={() => setCrediting(null)} onIssued={() => {
        setCrediting(null);
        queryClient.invalidateQueries({ queryKey: ['platform', 'invoices'] });
        queryClient.invalidateQueries({ queryKey: ['platform', 'credit-notes'] });
      }} />}
    </div>
  );
}

/** Issue a credit note against an invoice: amount (tax included, at most what's left) and the reason printed on it. */
function CreditNoteDialog({ invoice, onClose, onIssued }: { invoice: InvoiceRow; onClose: () => void; onIssued: () => void }) {
  const left = invoice.total - invoice.credited;
  const [amount, setAmount] = useState((left / 100).toFixed(2));
  const [reason, setReason] = useState('');
  const issue = useMutation({
    mutationFn: () => apiFetch<CreditNoteRow>(`/api/v1/platform/billing/invoices/${invoice.id}/credit-notes`, {
      method: 'POST', body: JSON.stringify({ amount: Math.round(Number(amount) * 100), reason }),
    }),
    onSuccess: onIssued,
  });
  return (
    <Dialog open onOpenChange={open => { if (!open && !issue.isPending) onClose(); }} title={`Credit note for ${invoice.number}`}
      description={`Records a refund or correction. Up to ${formatMoney(left, invoice.currency)} is left; GST is credited in proportion. Refund the money itself through the payment method.`}>
      <form className="space-y-4" onSubmit={e => { e.preventDefault(); issue.mutate(); }}>
        <Field label={`Amount (${invoice.currency.toUpperCase()}, tax included)`}>
          <Input inputMode="decimal" required value={amount} onChange={e => setAmount(e.target.value)} />
        </Field>
        <Field label="Reason" hint="Printed on the credit note, e.g. “Refund: plan canceled”.">
          <Input required minLength={3} maxLength={300} value={reason} onChange={e => setReason(e.target.value)} />
        </Field>
        <FormError>{(issue.error as Error | null)?.message}</FormError>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose} disabled={issue.isPending}>Cancel</Button>
          <Button type="submit" disabled={issue.isPending}>{issue.isPending ? 'Issuing…' : 'Issue credit note'}</Button>
        </div>
      </form>
    </Dialog>
  );
}
