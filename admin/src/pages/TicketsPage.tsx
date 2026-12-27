import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { Badge, Callout, Card, EmptyState, Field, PageHeader, ResponsiveTable, Select, Skeleton } from '@shared/components/ui';
import { STATUS_LABEL, STATUS_TONE, type OrderStatus } from '@shared/lib/orders';
import { TICKET_TONE } from '@shared/lib/tickets';

export interface TicketRow {
  id: number;
  public_id: string;
  subject: string;
  status: string;
  priority: string;
  category: string;
  requester_email: string | null;
  order_id: number | null;
  order_status: OrderStatus | null;
  level: 'organization' | 'platform';
  from_end_user: boolean;
  escalated: boolean;
  created_at: string | null;
}

type Show = 'open' | 'payments' | 'all' | 'organizations';

/**
 * VHealth's support inbox: developers' tickets, payments waiting for approval and end users'
 * tickets organizations escalated. "Answered by organizations" shows end users' tickets
 * organizations still handle, read-only oversight.
 */
export function TicketsPage() {
  const [show, setShow] = useState<Show>('open');
  const tickets = useQuery({
    queryKey: ['platform', 'tickets', show],
    queryFn: () => apiFetch<TicketRow[]>(`/api/v1/platform/support/tickets?limit=200${show === 'open' ? '&status=open' : ''}${show === 'organizations' ? '&level=organization' : ''}`),
  });
  const rows = (tickets.data ?? []).filter(t => show !== 'payments' || t.order_status === 'awaiting_approval');

  return (
    <div>
      <PageHeader title="Tickets" description="Developers' questions, payments to check and end users' tickets organizations escalated. A payment ticket shows the whole order." />
      <div className="mb-4 max-w-xs">
        <Field label="Show">
          <Select value={show} onChange={e => setShow(e.target.value as Show)}>
            <option value="open">Open tickets</option>
            <option value="payments">Payments to approve</option>
            <option value="all">All tickets</option>
            <option value="organizations">Answered by organizations</option>
          </Select>
        </Field>
      </div>

      {tickets.isLoading ? <Skeleton className="h-40" /> : tickets.error ? (
        <Callout tone="danger">Couldn't load tickets. {(tickets.error as Error).message}</Callout>
      ) : !rows.length ? (
        <Card><EmptyState title="Nothing here" description={show === 'payments' ? 'No payments are waiting for approval.' : 'No tickets to show.'} /></Card>
      ) : (
        <ResponsiveTable<TicketRow>
          caption="Tickets"
          rows={rows}
          rowKey={t => t.id}
          columns={[
            {
              key: 'subject', header: 'Ticket', primary: true,
              cell: t => (
                <Link to={`/tickets/${t.id}`} className="font-medium text-[var(--accent)] hover:underline">
                  {t.subject} <span className="font-normal text-[var(--muted)]">{t.public_id}</span>
                  {t.escalated && <> <Badge variant="info">escalated</Badge></>}
                </Link>
              ),
            },
            { key: 'from', header: 'From', cell: t => t.requester_email ?? '—' },
            { key: 'status', header: 'Status', cell: t => <Badge variant={TICKET_TONE[t.status] ?? 'default'}>{t.status}</Badge> },
            {
              key: 'order', header: 'Payment',
              cell: t => (t.order_status ? <Badge variant={STATUS_TONE[t.order_status]}>{STATUS_LABEL[t.order_status]}</Badge> : '—'),
            },
            { key: 'created', header: 'Opened', cell: t => (t.created_at ? new Date(t.created_at).toLocaleDateString() : '—') },
          ]}
        />
      )}
    </div>
  );
}
