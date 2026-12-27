import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { TICKET_TONE, authorLabel, type Ticket } from '@shared/lib/tickets';
import { useCurrentOrg } from '@/lib/use-org';
import { Badge, Button, Callout, Card, Dialog, Field, FormError, PageHeader, Skeleton, Textarea } from '@shared/components/ui';

const ANSWERING_ROLES = ['owner', 'admin', 'developer'];

/**
 * One support ticket. An end user's ticket: reply to them, keep internal notes, resolve it or
 * escalate it to VHealth. The team's own ticket: the conversation with VHealth support and a reply box.
 * `?org=` (used in emailed links) picks the organization; otherwise the current one.
 */
export function SupportTicketPage() {
  const ticketId = Number(useParams().ticketId);
  const [params] = useSearchParams();
  const { orgs, currentOrg } = useCurrentOrg();
  const orgId = Number(params.get('org')) || currentOrg?.id;
  const org = orgs.find(o => o.id === orgId);
  const queryClient = useQueryClient();
  const key = ['ticket', orgId, ticketId];
  const base = `/api/v1/developer/organizations/${orgId}/support/tickets/${ticketId}`;
  const ticket = useQuery({ queryKey: key, queryFn: () => apiFetch<Ticket>(base), enabled: !!orgId });
  const [reply, setReply] = useState('');
  const [internal, setInternal] = useState(false);
  const [escalating, setEscalating] = useState(false);
  const [note, setNote] = useState('');

  const done = (t: Ticket) => {
    queryClient.setQueryData(key, t);
    queryClient.invalidateQueries({ queryKey: ['tickets', orgId] });
  };
  const send = useMutation({
    mutationFn: () => apiFetch<Ticket>(`${base}/reply`, { method: 'POST', body: JSON.stringify({ body: reply, is_internal_note: internal }) }),
    onSuccess: t => { setReply(''); setInternal(false); done(t); },
  });
  const setStatus = useMutation({
    mutationFn: (status: string) => apiFetch<Ticket>(`${base}/status`, { method: 'POST', body: JSON.stringify({ status }) }),
    onSuccess: done,
  });
  const escalate = useMutation({
    mutationFn: () => apiFetch<Ticket>(`${base}/escalate`, { method: 'POST', body: JSON.stringify({ note }) }),
    onSuccess: t => { setEscalating(false); setNote(''); done(t); },
  });

  if (!orgId || ticket.isLoading) return <Skeleton className="h-64" />;
  if (ticket.error || !ticket.data) return <Callout tone="danger">Couldn't load this ticket. {(ticket.error as Error | null)?.message}</Callout>;
  const t = ticket.data;
  const answering = !t.from_end_user || ANSWERING_ROLES.includes(org?.my_role ?? '');
  const ours = t.from_end_user && t.level === 'organization' && answering;
  const closed = t.status === 'resolved' || t.status === 'closed';

  return (
    <div>
      <Link to={`/support${t.from_end_user ? '?view=users' : ''}`} className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Support
      </Link>
      <PageHeader
        title={t.subject}
        description={t.from_end_user ? `${t.public_id} · from ${t.requester_email} using ${t.app_name}` : `${t.public_id} · to VHealth support`}
        action={ours && (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => setStatus.mutate(closed ? 'open' : 'resolved')} disabled={setStatus.isPending}>
              {closed ? 'Reopen' : 'Mark resolved'}
            </Button>
            <Button variant="secondary" onClick={() => setEscalating(true)}>Escalate to VHealth</Button>
          </div>
        )}
      />
      <div className="mb-6 flex flex-wrap gap-2">
        <Badge variant={TICKET_TONE[t.status] ?? 'default'}>{t.status}</Badge>
        {t.from_end_user && (t.level === 'platform'
          ? <Badge variant="info">Escalated to VHealth</Badge>
          : <Badge>Your team answers</Badge>)}
      </div>
      {t.from_end_user && t.level === 'platform' && (
        <div className="mb-4">
          <Callout tone="info">VHealth support handles this ticket now. You can still reply; they see your internal notes.</Callout>
        </div>
      )}

      <div className="max-w-3xl space-y-4">
        <ol className="space-y-3" aria-label="Messages">
          {t.messages.map(m => (
            <li key={m.id}>
              <Card className={m.is_internal_note ? 'border-dashed bg-[var(--surface-2)]' : m.author_type !== 'customer' ? 'border-[var(--accent)]' : ''}>
                <p className="mb-2 text-xs text-[var(--muted)]">
                  {authorLabel(t, m)} · {m.created_at ? new Date(m.created_at).toLocaleString() : ''}
                  {m.is_internal_note && ' · internal note'}
                </p>
                <p className="whitespace-pre-wrap break-words text-small">{m.body_text}</p>
              </Card>
            </li>
          ))}
        </ol>

        {answering ? (
          <Card>
            <form className="space-y-3" onSubmit={e => { e.preventDefault(); send.mutate(); }}>
              <Field label={internal ? 'Internal note (your team and VHealth support see it)' : t.from_end_user ? `Reply to ${t.requester_email}` : 'Reply to VHealth support'}>
                <Textarea rows={4} value={reply} onChange={e => setReply(e.target.value)} required maxLength={20000} />
              </Field>
              {t.from_end_user && (
                <label className="flex min-h-11 items-center gap-2 text-small sm:min-h-0">
                  <input type="checkbox" checked={internal} onChange={e => setInternal(e.target.checked)} /> Internal note
                </label>
              )}
              <FormError>{(send.error as Error | null)?.message ?? (setStatus.error as Error | null)?.message}</FormError>
              <div className="flex justify-end">
                <Button type="submit" disabled={send.isPending || !reply.trim()}>{send.isPending ? 'Sending…' : internal ? 'Add note' : 'Send reply'}</Button>
              </div>
            </form>
          </Card>
        ) : (
          <p className="text-small text-[var(--muted)]">Owners, admins and developers answer your users' tickets.</p>
        )}
      </div>

      <Dialog open={escalating} onOpenChange={setEscalating} title="Escalate to VHealth">
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); escalate.mutate(); }}>
          <p className="text-small text-[var(--muted)]">
            VHealth support takes over when the problem is on our side. The person who wrote keeps getting replies by email.
          </p>
          <Field label="Note for VHealth support" hint="What you found so far. Only VHealth support and your team see it.">
            <Textarea rows={4} value={note} onChange={e => setNote(e.target.value)} maxLength={5000} />
          </Field>
          <FormError>{(escalate.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setEscalating(false)}>Cancel</Button>
            <Button type="submit" disabled={escalate.isPending}>{escalate.isPending ? 'Escalating…' : 'Escalate'}</Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
