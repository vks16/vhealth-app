import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { STATUS_LABEL, type OrderStatus } from '@shared/lib/orders';
import { Callout, Card, EmptyState, Field, PageHeader, Select, Skeleton } from '@shared/components/ui';
import { OrderTable } from '@/components/OrderTable';
import { Pager } from '@/components/Pager';
import type { OrderRow, Page } from '@/lib/admin';

const LIMIT = 50;
const STATUSES: OrderStatus[] = ['awaiting_approval', 'pending', 'paid', 'payment_failed', 'canceled'];

/**
 * Every order: what was bought, by whom, for how much and whether it was paid. Orders are never
 * deleted. Each paid order's GST invoice is on the Invoices page.
 */
export function PaymentsPage() {
  const [status, setStatus] = useState('');
  const [offset, setOffset] = useState(0);
  const orders = useQuery({
    queryKey: ['platform', 'orders', status, offset],
    queryFn: () => apiFetch<Page<OrderRow>>(`/api/v1/platform/billing/orders?limit=${LIMIT}&offset=${offset}${status ? `&status=${status}` : ''}`),
  });

  return (
    <div>
      <PageHeader title="Payments" description="Every order with its amount and status. A paid order started or renewed a subscription." />
      <div className="mb-4 max-w-xs">
        <Field label="Status">
          <Select value={status} onChange={e => { setStatus(e.target.value); setOffset(0); }}>
            <option value="">All</option>
            {STATUSES.map(s => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}
          </Select>
        </Field>
      </div>
      {orders.isLoading ? <Skeleton className="h-40" /> : orders.error ? (
        <Callout tone="danger">Couldn't load payments. {(orders.error as Error).message}</Callout>
      ) : !orders.data?.items.length ? (
        <Card><EmptyState title="No payments" description={status ? 'No orders with this status.' : 'Orders appear here when organizations check out.'} /></Card>
      ) : (
        <>
          <OrderTable rows={orders.data.items} />
          <Pager total={orders.data.total} offset={offset} limit={LIMIT} onChange={setOffset} />
        </>
      )}
    </div>
  );
}
