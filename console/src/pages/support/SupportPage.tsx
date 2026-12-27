import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { TICKET_TONE } from '@shared/lib/tickets';
import { useCurrentOrg } from '@/lib/use-org';
import { PageHeader, Card, Badge, Button, Callout, Dialog, Field, FormError, Input, Select, Textarea, EmptyState, Skeleton } from '@shared/components/ui';
import { LifeBuoy, Plus } from 'lucide-react';

/** A row of GET /developer/organizations/{id}/support/tickets. */
interface TicketRow {
  id: number;
  public_id: string;
  subject: string;
  status: string;
  priority: string;
  category: string;
  level: 'organization' | 'platform';
  app_name: string | null;
  created_at: string;
}

type View = 'team' | 'users';

/**
 * Support for the current organization, in two lists: the team's own tickets to VHealth
 * (open new ones here), and tickets from the people using the organization's apps, which the team answers.
 */
export function SupportPage() {
  const { currentOrg, isLoading: orgLoading, isError: orgError, error: orgErrorObj, refetch: refetchOrgs } = useCurrentOrg();
  const queryClient = useQueryClient();
  const orgId = currentOrg?.id;
  const [params, setParams] = useSearchParams();
  const view: View = params.get('view') === 'users' ? 'users' : 'team';
  const [showCreate, setShowCreate] = useState(false);
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [category, setCategory] = useState('general');

  const tickets = useQuery({
    queryKey: ['tickets', orgId, view],
    queryFn: () => apiFetch<TicketRow[]>(`/api/v1/developer/organizations/${orgId}/support/tickets${view === 'users' ? '?from_users=true' : ''}`),
    enabled: !!orgId,
  });

  const createMutation = useMutation({
    mutationFn: () =>
      apiFetch(`/api/v1/developer/organizations/${orgId}/support/tickets`, {
        method: 'POST',
        body: JSON.stringify({ subject, body, category }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tickets', orgId] });
      setShowCreate(false);
      setSubject('');
      setBody('');
    },
  });

  if (orgLoading) return <Skeleton className="h-40" />;
  if (orgError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetchOrgs()}>Retry</Button>}>
        Couldn't load organizations. {(orgErrorObj as Error | null)?.message}
      </Callout>
    );
  }
  if (!currentOrg) {
    return <EmptyState icon={<LifeBuoy size={40} />} title="No organization selected" description="Create an organization first." />;
  }

  const tab = (v: View, label: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={view === v}
      onClick={() => setParams(v === 'users' ? { view: 'users' } : {}, { replace: true })}
      className={`min-h-11 rounded-[var(--radius-sm)] px-3 text-small font-medium sm:min-h-9 ${view === v ? 'bg-[var(--card)] shadow-sm' : 'text-[var(--muted)] hover:text-[var(--fg)]'}`}
    >
      {label}
    </button>
  );

  return (
    <div>
      <PageHeader
        title="Support"
        description={currentOrg.name}
        action={view === 'team' && <Button size="sm" onClick={() => setShowCreate(true)}><Plus size={16} className="mr-1.5" /> New ticket</Button>}
      />
      <div role="tablist" aria-label="Tickets" className="mb-4 inline-flex gap-1 rounded-[var(--radius-md)] bg-[var(--surface-2)] p-1">
        {tab('team', 'Your tickets to VHealth')}
        {tab('users', 'From your app users')}
      </div>
      {view === 'users' && (
        <p className="mb-4 text-small text-[var(--muted)]">
          People using your apps write to you from their account page or from inside your app. Answer them here, or escalate to VHealth when the problem is on our side.
        </p>
      )}

      {tickets.isLoading ? (
        <div className="space-y-3">{[1, 2, 3].map(i => <Skeleton key={i} className="h-20" />)}</div>
      ) : tickets.error ? (
        <Callout tone="danger">Couldn't load tickets. {(tickets.error as Error).message}</Callout>
      ) : !tickets.data?.length ? (
        view === 'team' ? (
          <EmptyState
            icon={<LifeBuoy size={40} />}
            title="No support tickets"
            description="Open a ticket if you need help from VHealth."
            action={<Button onClick={() => setShowCreate(true)}>Create ticket</Button>}
          />
        ) : (
          <EmptyState icon={<LifeBuoy size={40} />} title="No tickets from your users" description="When someone using your apps asks for help, it shows up here." />
        )
      ) : (
        <ul className="space-y-3" aria-label={view === 'users' ? 'Tickets from your app users' : 'Your tickets'}>
          {tickets.data.map(t => (
            <li key={t.id}>
              <Link to={`/support/${t.id}?org=${orgId}`} className="block rounded-[var(--radius-md)] focus-visible:outline-2">
                <Card className="transition-colors hover:border-[var(--accent)]">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h2 className="break-words font-medium">{t.subject}</h2>
                      <p className="mt-1 text-xs text-[var(--muted)]">
                        {t.public_id}{t.app_name ? ` · ${t.app_name}` : ` · ${t.category}`} · {new Date(t.created_at).toLocaleDateString()}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {view === 'users' && t.level === 'platform' && <Badge variant="info">Escalated to VHealth</Badge>}
                      {t.priority === 'high' || t.priority === 'urgent' ? <Badge variant="warning">{t.priority}</Badge> : null}
                      <Badge variant={TICKET_TONE[t.status] ?? 'default'}>{t.status}</Badge>
                    </div>
                  </div>
                </Card>
              </Link>
            </li>
          ))}
        </ul>
      )}

      <Dialog open={showCreate} onOpenChange={setShowCreate} title="Create support ticket">
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); createMutation.mutate(); }}>
          <Field label="Subject">
            <Input value={subject} onChange={e => setSubject(e.target.value)} required maxLength={300} />
          </Field>
          <Field label="Category">
            <Select value={category} onChange={e => setCategory(e.target.value)}>
              <option value="general">General</option>
              <option value="billing">Billing</option>
              <option value="technical">Technical</option>
              <option value="security">Security</option>
            </Select>
          </Field>
          <Field label="Details">
            <Textarea rows={4} placeholder="What happened, and what did you expect?" value={body} onChange={e => setBody(e.target.value)} required />
          </Field>
          <FormError>{(createMutation.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={() => setShowCreate(false)}>Cancel</Button>
            <Button type="submit" disabled={createMutation.isPending}>
              {createMutation.isPending ? 'Submitting…' : 'Submit'}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
