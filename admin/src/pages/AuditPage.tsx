import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { Button, Callout, Card, EmptyState, Field, Input, PageHeader, ResponsiveTable, Skeleton } from '@shared/components/ui';
import { Pager } from '@/components/Pager';
import { dateTime, type Page } from '@/lib/admin';

/** A row of GET /platform/system/audit. */
interface AuditRow {
  id: number;
  actor_type: string;
  actor_id: number | null;
  actor_email: string | null;
  action: string;
  target_type: string | null;
  target_id: string | number | null;
  org_id: number | null;
  ip: string | null;
  created_at: string | null;
}

const LIMIT = 50;

/**
 * The audit log: who changed what, newest first. Filter by action, organization (`?org=`) or
 * person (`?actor=`); organization and user pages link here with their filter.
 */
export function AuditPage() {
  const [params, setParams] = useSearchParams();
  const org = params.get('org') ?? '';
  const actor = params.get('actor') ?? '';
  const [action, setAction] = useState(params.get('action') ?? '');
  const [offset, setOffset] = useState(0);
  const filters = new URLSearchParams({ limit: String(LIMIT), offset: String(offset) });
  if (params.get('action')) filters.set('action', params.get('action')!);
  if (org) filters.set('org_id', org);
  if (actor) filters.set('actor_id', actor);
  const audit = useQuery({
    queryKey: ['platform', 'audit-log', filters.toString()],
    queryFn: () => apiFetch<Page<AuditRow>>(`/api/v1/platform/system/audit?${filters}`),
  });
  const apply = (next: Record<string, string>) => {
    const p = new URLSearchParams(params);
    Object.entries(next).forEach(([k, v]) => (v ? p.set(k, v) : p.delete(k)));
    setParams(p, { replace: true });
    setOffset(0);
  };

  return (
    <div>
      <PageHeader title="Audit log" description="Admin, billing and developer actions. Entries hold ids and roles, never email addresses or secrets." />
      <form className="mb-4 flex flex-wrap items-end gap-3" onSubmit={e => { e.preventDefault(); apply({ action: action.trim() }); }}>
        <div className="w-full sm:w-72">
          <Field label="Action" hint="Exact name, e.g. order_approved">
            <Input value={action} onChange={e => setAction(e.target.value)} placeholder="All actions" />
          </Field>
        </div>
        <Button type="submit" variant="secondary">Filter</Button>
        {(org || actor || params.get('action')) && (
          <Button type="button" variant="ghost" onClick={() => { setAction(''); apply({ action: '', org: '', actor: '' }); }}>
            Clear{org ? ` organization #${org}` : ''}{actor ? ` person #${actor}` : ''}
          </Button>
        )}
      </form>
      {audit.isLoading ? <Skeleton className="h-40" /> : audit.error ? (
        <Callout tone="danger">Couldn't load the audit log. {(audit.error as Error).message}</Callout>
      ) : !audit.data?.items.length ? (
        <Card><EmptyState title="No entries" description="Nothing matches these filters." /></Card>
      ) : (
        <>
          <ResponsiveTable<AuditRow>
            caption="Audit log"
            rows={audit.data.items}
            rowKey={e => e.id}
            columns={[
              { key: 'action', header: 'Action', primary: true, cell: e => <code className="text-small">{e.action}</code> },
              { key: 'when', header: 'When', cell: e => dateTime(e.created_at) },
              {
                key: 'actor', header: 'By',
                cell: e => (e.actor_type === 'user' && e.actor_id
                  ? <Link to={`/users/${e.actor_id}`} className="hover:underline">{e.actor_email ?? `user #${e.actor_id}`}</Link>
                  : `${e.actor_type}${e.actor_id ? ` #${e.actor_id}` : ''}`),
              },
              { key: 'target', header: 'Target', cell: e => (e.target_type ? `${e.target_type} #${e.target_id ?? ''}` : '—') },
              { key: 'org', header: 'Organization', cell: e => (e.org_id ? <Link to={`/organizations/${e.org_id}`} className="hover:underline">#{e.org_id}</Link> : '—') },
            ]}
          />
          <Pager total={audit.data.total} offset={offset} limit={LIMIT} onChange={setOffset} />
        </>
      )}
    </div>
  );
}
