import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Field, FormError, PageHeader, Skeleton, Textarea } from '@shared/components/ui';
import type { Order } from '@shared/lib/orders';
import { TICKET_TONE, authorLabel, type Ticket } from '@shared/lib/tickets';
import { OrderPanel } from '@/components/OrderPanel';

/** A ticket as the admin API returns it: every message, plus attachments and any payment's order. */
interface AdminTicket extends Ticket {
  order: Order | null;
  attachments: { id: number; filename: string; content_type: string | null }[];
}

/** One ticket: the conversation, a reply box and, for payments, the order with approve and reject. */
export function TicketPage() {
  const ticketId = Number(useParams().ticketId);
  const queryClient = useQueryClient();
  const key = ['platform', 'ticket', ticketId];
  const ticket = useQuery({ queryKey: key, queryFn: () => apiFetch<AdminTicket>(`/api/v1/platform/support/tickets/${ticketId}`) });
  const [reply, setReply] = useState('');
  const [internal, setInternal] = useState(false);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: key });
    queryClient.invalidateQueries({ queryKey: ['platform', 'tickets'] });
  };
  const send = useMutation({
    mutationFn: () => apiFetch(`/api/v1/platform/support/tickets/${ticketId}/reply`, {
      method: 'POST', body: JSON.stringify({ body: reply, is_internal_note: internal }),
    }),
    onSuccess: () => { setReply(''); refresh(); },
  });
  const setStatus = useMutation({
    mutationFn: (status: string) => apiFetch(`/api/v1/platform/support/tickets/${ticketId}/status`, {
      method: 'POST', body: JSON.stringify({ status }),
    }),
    onSuccess: refresh,
  });

  if (ticket.isLoading) return <Skeleton className="h-64" />;
  if (ticket.error || !ticket.data) return <Callout tone="danger">Couldn't load this ticket. {(ticket.error as Error | null)?.message}</Callout>;
  const t = ticket.data;
  const proof = t.attachments.find(a => a.filename.includes('payment')) ?? t.attachments[0];

  return (
    <div>
      <Link to="/tickets" className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Tickets
      </Link>
      <PageHeader
        title={t.subject}
        description={`${t.public_id} · from ${t.requester_email ?? 'unknown'}${t.from_end_user ? ` using ${t.app_name}` : ''}${t.org_name ? ` · ${t.org_name}` : ''}`}
        action={t.status === 'open' || t.status === 'pending'
          ? <Button variant="secondary" onClick={() => setStatus.mutate('resolved')} disabled={setStatus.isPending}>Mark resolved</Button>
          : <Button variant="secondary" onClick={() => setStatus.mutate('open')} disabled={setStatus.isPending}>Reopen</Button>}
      />
      <div className="mb-6 flex flex-wrap gap-2">
        <Badge variant={TICKET_TONE[t.status] ?? 'default'}>{t.status}</Badge>
        <Badge>{t.category}</Badge>
        {t.priority === 'high' && <Badge variant="warning">high priority</Badge>}
        {t.from_end_user && (t.level === 'platform'
          ? <Badge variant="info">Escalated by {t.org_name}</Badge>
          : <Badge>{t.org_name} answers this one</Badge>)}
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]">
        {t.order && (
          <div className="lg:order-2">
            <OrderPanel
              order={t.order}
              ticketId={t.id}
              attachmentId={proof?.id ?? null}
              onChanged={o => { queryClient.setQueryData<AdminTicket>(key, prev => (prev ? { ...prev, order: o } : prev)); refresh(); }}
            />
          </div>
        )}

        <div className="min-w-0 space-y-4 lg:order-1">
          <ol className="space-y-3" aria-label="Messages">
            {t.messages.map(m => (
              <li key={m.id}>
                <Card className={m.is_internal_note ? 'border-dashed bg-[var(--surface-2)]' : m.author_type === 'agent' ? 'border-[var(--accent)]' : ''}>
                  <p className="mb-2 text-xs text-[var(--muted)]">
                    {authorLabel(t, m)}{m.author_type === 'agent' && m.author_email ? ` · ${m.author_email}` : ''} · {m.created_at ? new Date(m.created_at).toLocaleString() : ''}
                    {m.is_internal_note && ' · internal note'}
                  </p>
                  <p className="whitespace-pre-wrap break-words text-small">{m.body_text}</p>
                </Card>
              </li>
            ))}
          </ol>

          <Card>
            <form className="space-y-3" onSubmit={e => { e.preventDefault(); send.mutate(); }}>
              <Field label={internal ? 'Internal note (only VHealth staff see it)' : 'Reply to the customer (emailed to them)'}>
                <Textarea rows={4} value={reply} onChange={e => setReply(e.target.value)} required />
              </Field>
              <label className="flex min-h-11 items-center gap-2 text-small sm:min-h-0">
                <input type="checkbox" checked={internal} onChange={e => setInternal(e.target.checked)} /> Internal note
              </label>
              <FormError>{(send.error as Error | null)?.message ?? (setStatus.error as Error | null)?.message}</FormError>
              <div className="flex justify-end">
                <Button type="submit" disabled={send.isPending || !reply.trim()}>{send.isPending ? 'Sending…' : internal ? 'Add note' : 'Send reply'}</Button>
              </div>
            </form>
          </Card>
        </div>
      </div>
    </div>
  );
}
