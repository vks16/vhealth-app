import { Link, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import type { Order } from '@shared/lib/orders';
import { Callout, Skeleton } from '@shared/components/ui';
import { OrderPanel } from '@/components/OrderPanel';

/** An order without a payment ticket (hosted payments, free and admin-added orders): the whole order. */
export function PaymentPage() {
  const orderId = Number(useParams().orderId);
  const queryClient = useQueryClient();
  const key = ['platform', 'order', orderId];
  const order = useQuery({ queryKey: key, queryFn: () => apiFetch<Order>(`/api/v1/platform/billing/orders/${orderId}`) });

  return (
    <div className="max-w-2xl">
      <Link to="/payments" className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Payments
      </Link>
      {order.isLoading ? <Skeleton className="h-64" /> : order.error || !order.data ? (
        <Callout tone="danger">Couldn't load this order. {(order.error as Error | null)?.message}</Callout>
      ) : (
        <OrderPanel order={order.data} ticketId={null} attachmentId={null} onChanged={o => {
          queryClient.setQueryData(key, o);
          queryClient.invalidateQueries({ queryKey: ['platform', 'orders'] });
        }} />
      )}
    </div>
  );
}
