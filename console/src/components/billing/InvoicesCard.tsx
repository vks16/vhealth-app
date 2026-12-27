import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { apiDownload, apiFetch } from '@shared/lib/api';
import { Badge, Button, Card, FormError } from '@shared/components/ui';
import { money } from '@shared/lib/orders';

/** GET .../billing/invoices (server/app/services/invoice_service.py `invoice_row`). */
interface InvoiceRow {
  id: number;
  /** "VH/26-27/00001"; null while the invoice is being prepared. */
  number: string | null;
  status: 'queued' | 'issued';
  order_id: number;
  currency: string;
  total: number;
  issued_at: string | null;
  paid_at: string | null;
  plan: string;
  interval: string;
  /** Refunds or corrections against this invoice. */
  credit_notes: { id: number; number: string; total: number; currency: string; reason: string; issued_at: string | null }[];
}

/**
 * The organization's invoices with a download button each, and any credit notes under them.
 * A paid order's invoice is issued within minutes; until then it shows as being prepared. PDFs are generated
 * on each download.
 */
export function InvoicesCard({ orgId }: { orgId: number }) {
  const base = `/api/v1/developer/organizations/${orgId}/billing/invoices`;
  const invoices = useQuery({
    queryKey: ['invoices', orgId],
    queryFn: () => apiFetch<InvoiceRow[]>(base),
    refetchInterval: q => (q.state.data?.some(i => i.status === 'queued') ? 30_000 : false),
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const download = async (path: string, number: string) => {
    setBusy(number);
    setError(null);
    try {
      await apiDownload(path, `${number.replaceAll('/', '-')}.pdf`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Download failed');
    } finally {
      setBusy(null);
    }
  };
  if (!invoices.data?.length) return null;

  return (
    <Card className="mt-8">
      <h2 className="mb-3 text-base font-semibold">Invoices</h2>
      <ul className="divide-y divide-[var(--border)]">
        {invoices.data.map(inv => (
          <li key={inv.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-small">
            <div className="min-w-0">
              <p className="font-medium">{inv.number ?? `Order #${inv.order_id}`}</p>
              <p className="text-[var(--muted)]">
                {inv.plan}, {inv.interval}ly · {money(inv.total, inv.currency)}
                {inv.paid_at && ` · paid ${new Date(inv.paid_at).toLocaleDateString()}`}
              </p>
            </div>
            {inv.status === 'issued' ? (
              <Button size="sm" variant="secondary" onClick={() => download(`${base}/${inv.id}/pdf`, inv.number!)} disabled={busy === inv.number}>
                <Download size={14} aria-hidden="true" /> {busy === inv.number ? 'Preparing…' : 'Download invoice'}
              </Button>
            ) : (
              <Badge variant="info">Being prepared</Badge>
            )}
            {inv.credit_notes.map(n => (
              <div key={n.id} className="flex w-full flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--border)] pl-3">
                <p className="min-w-0 text-[var(--muted)]">Credit note {n.number} · {money(n.total, n.currency)} · {n.reason}</p>
                <Button size="sm" variant="secondary" disabled={busy === n.number}
                  onClick={() => download(`/api/v1/developer/organizations/${orgId}/billing/credit-notes/${n.id}/pdf`, n.number)}>
                  <Download size={14} aria-hidden="true" /> {busy === n.number ? 'Preparing…' : 'Download credit note'}
                </Button>
              </div>
            ))}
          </li>
        ))}
      </ul>
      <FormError>{error}</FormError>
    </Card>
  );
}
