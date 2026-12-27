import { Link } from 'react-router-dom';
import { Badge, ResponsiveTable } from '@shared/components/ui';
import { STATUS_LABEL, STATUS_TONE } from '@shared/lib/orders';
import { formatMoney } from '@/lib/plans';
import { orderLink, shortDate, type OrderRow } from '@/lib/admin';

/** Orders (payments) in a table; each opens its payment ticket or order page. `withOwner` adds the organization column. */
export function OrderTable({ rows, withOwner = true }: { rows: OrderRow[]; withOwner?: boolean }) {
  return (
    <ResponsiveTable<OrderRow>
      caption="Payments"
      rows={rows}
      rowKey={o => o.id}
      columns={[
        {
          key: 'order', header: 'Order', primary: true,
          cell: o => (
            <Link to={orderLink(o)} className="font-medium text-[var(--accent)] hover:underline">
              #{o.id} {o.plan_name} <span className="font-normal text-[var(--muted)]">{o.interval}ly{o.renews_subscription_id ? ' · renewal' : ''}</span>
            </Link>
          ),
        },
        ...(withOwner ? [{
          key: 'owner', header: 'Organization',
          cell: (o: OrderRow) => (o.owner_type === 'organization'
            ? <Link to={`/organizations/${o.owner_id}`} className="hover:underline">{o.owner_name}</Link>
            : o.owner_name ?? '—'),
        }] : []),
        { key: 'amount', header: 'Amount', align: 'right', cell: o => formatMoney(o.amount, o.currency) },
        { key: 'method', header: 'Method', cell: o => `${o.method_label}${o.coupon ? ` · ${o.coupon}` : ''}` },
        { key: 'status', header: 'Status', cell: o => <Badge variant={STATUS_TONE[o.status]}>{STATUS_LABEL[o.status]}</Badge> },
        { key: 'date', header: 'Created', cell: o => shortDate(o.created_at) },
      ]}
    />
  );
}
