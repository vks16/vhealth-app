import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { Badge, Callout, Card, EmptyState, Field, PageHeader, ResponsiveTable, Select, Skeleton, StatCard } from '@shared/components/ui';
import { Pager } from '@/components/Pager';
import { dateTime, type Page } from '@/lib/admin';

/** GET /platform/system/health. */
interface Health { database: string; pending_emails: number; failed_emails: number; failed_webhooks: number; last_email_error: string | null }
/** A row of GET /platform/system/emails. */
interface EmailRow { id: number; to_email: string; template: string; subject: string; status: string; error: string | null; created_at: string | null }
/** A row of GET /platform/system/webhooks. */
interface WebhookRow { id: number; provider: string; event_id: string; event_type: string; status: string; processed_at: string | null; created_at: string | null }

const LIMIT = 25;
const EMAIL_TONE: Record<string, 'success' | 'warning' | 'danger' | 'default'> = { sent: 'success', queued: 'warning', failed: 'danger' };

/** System health, the outgoing email log and payment webhook deliveries. */
export function SystemPage() {
  const [emailStatus, setEmailStatus] = useState('');
  const [emailOffset, setEmailOffset] = useState(0);
  const [hookOffset, setHookOffset] = useState(0);
  const health = useQuery({ queryKey: ['platform', 'health'], queryFn: () => apiFetch<Health>('/api/v1/platform/system/health') });
  const emails = useQuery({
    queryKey: ['platform', 'emails', emailStatus, emailOffset],
    queryFn: () => apiFetch<Page<EmailRow>>(`/api/v1/platform/system/emails?limit=${LIMIT}&offset=${emailOffset}${emailStatus ? `&status=${emailStatus}` : ''}`),
  });
  const hooks = useQuery({
    queryKey: ['platform', 'webhooks', hookOffset],
    queryFn: () => apiFetch<Page<WebhookRow>>(`/api/v1/platform/system/webhooks?limit=${LIMIT}&offset=${hookOffset}`),
  });
  const h = health.data;

  return (
    <div>
      <PageHeader title="System" description="Database, email delivery and payment webhooks." />
      {health.isLoading ? <Skeleton className="h-24" /> : health.error || !h ? (
        <Callout tone="danger">Couldn't load system health. {(health.error as Error | null)?.message}</Callout>
      ) : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
            <StatCard label="Database" value={h.database === 'ok' ? 'OK' : 'Error'} />
            <StatCard label="Emails queued" value={h.pending_emails.toLocaleString()} />
            <StatCard label="Emails failed" value={h.failed_emails.toLocaleString()} />
            <StatCard label="Webhooks failed" value={h.failed_webhooks.toLocaleString()} />
          </div>
          {h.failed_emails > 0 && h.last_email_error && (
            <div className="mb-4"><Callout tone="warning">Last email error: <code className="break-all">{h.last_email_error}</code>. Check the SMTP_* settings.</Callout></div>
          )}
        </>
      )}

      <div className="mb-3 mt-8 flex flex-wrap items-end justify-between gap-3">
        <h2 className="text-base font-semibold">Emails</h2>
        <div className="w-44">
          <Field label="Status">
            <Select value={emailStatus} onChange={e => { setEmailStatus(e.target.value); setEmailOffset(0); }}>
              <option value="">All</option>
              <option value="queued">Queued</option>
              <option value="sent">Sent</option>
              <option value="failed">Failed</option>
            </Select>
          </Field>
        </div>
      </div>
      {emails.isLoading ? <Skeleton className="h-32" /> : emails.error ? (
        <Callout tone="danger">Couldn't load emails. {(emails.error as Error).message}</Callout>
      ) : !emails.data?.items.length ? (
        <Card><EmptyState title="No emails" description="Nothing matches." /></Card>
      ) : (
        <>
          <ResponsiveTable<EmailRow>
            caption="Emails"
            rows={emails.data.items}
            rowKey={e => e.id}
            columns={[
              { key: 'subject', header: 'Subject', primary: true, cell: e => <span className="break-words">{e.subject}</span> },
              { key: 'to', header: 'To', cell: e => e.to_email },
              { key: 'template', header: 'Kind', cell: e => <code className="text-small">{e.template}</code> },
              { key: 'status', header: 'Status', cell: e => <span title={e.error ?? undefined}><Badge variant={EMAIL_TONE[e.status] ?? 'default'}>{e.status}</Badge></span> },
              { key: 'when', header: 'Queued', cell: e => dateTime(e.created_at) },
            ]}
          />
          <Pager total={emails.data.total} offset={emailOffset} limit={LIMIT} onChange={setEmailOffset} />
        </>
      )}

      <h2 className="mb-3 mt-8 text-base font-semibold">Payment webhooks</h2>
      {hooks.isLoading ? <Skeleton className="h-24" /> : hooks.error ? (
        <Callout tone="danger">Couldn't load webhooks. {(hooks.error as Error).message}</Callout>
      ) : !hooks.data?.items.length ? (
        <Card><EmptyState title="No webhook deliveries" description="Hosted payment methods (e.g. Razorpay) report payments here." /></Card>
      ) : (
        <>
          <ResponsiveTable<WebhookRow>
            caption="Payment webhooks"
            rows={hooks.data.items}
            rowKey={w => w.id}
            columns={[
              { key: 'type', header: 'Event', primary: true, cell: w => <code className="text-small">{w.event_type}</code> },
              { key: 'provider', header: 'Provider', cell: w => w.provider },
              { key: 'status', header: 'Status', cell: w => <Badge variant={w.status === 'processed' ? 'success' : w.status === 'failed' ? 'danger' : 'default'}>{w.status}</Badge> },
              { key: 'when', header: 'Received', cell: w => dateTime(w.created_at) },
            ]}
          />
          <Pager total={hooks.data.total} offset={hookOffset} limit={LIMIT} onChange={setHookOffset} />
        </>
      )}
    </div>
  );
}
