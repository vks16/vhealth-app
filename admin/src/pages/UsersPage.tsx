import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { Badge, Callout, Card, EmptyState, Field, Input, PageHeader, ResponsiveTable, Select, Skeleton } from '@shared/components/ui';
import { Pager } from '@/components/Pager';
import { shortDate, useDebounced, type Page } from '@/lib/admin';

/** A user as GET /platform/users returns them. */
export interface UserRow {
  id: number;
  email: string;
  full_name: string | null;
  is_admin: boolean;
  status: string;
  email_verified_at: string | null;
  last_login_at: string | null;
  created_at: string | null;
}

/** Badge colour for an account status. */
export const USER_TONE: Record<string, 'success' | 'warning' | 'default'> = { active: 'success', suspended: 'warning', disabled: 'default' };
const LIMIT = 50;

/** Every account, searchable by email or name. People disable their accounts, never delete them; reactivate on request. */
export function UsersPage() {
  const [text, setText] = useState('');
  const [status, setStatus] = useState('');
  const [offset, setOffset] = useState(0);
  const q = useDebounced(text.trim());
  const users = useQuery({
    queryKey: ['platform', 'users', q, status, offset],
    queryFn: () => apiFetch<Page<UserRow>>(`/api/v1/platform/users?limit=${LIMIT}&offset=${offset}&q=${encodeURIComponent(q)}${status ? `&status=${status}` : ''}`),
  });

  return (
    <div>
      <PageHeader title="Users" description="Everyone with an account: developers, their teams and end users of their apps." />
      <div className="mb-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
        <Field label="Search">
          <Input type="search" value={text} onChange={e => { setText(e.target.value); setOffset(0); }} placeholder="Email or name" />
        </Field>
        <Field label="Status">
          <Select value={status} onChange={e => { setStatus(e.target.value); setOffset(0); }}>
            <option value="">All</option>
            <option value="active">Active</option>
            <option value="suspended">Suspended</option>
            <option value="disabled">Disabled by the person</option>
          </Select>
        </Field>
      </div>
      {users.isLoading ? <Skeleton className="h-40" /> : users.error ? (
        <Callout tone="danger">Couldn't load users. {(users.error as Error).message}</Callout>
      ) : !users.data?.items.length ? (
        <Card><EmptyState title="No users" description="Nothing matches." /></Card>
      ) : (
        <>
          <ResponsiveTable<UserRow>
            caption="Users"
            rows={users.data.items}
            rowKey={u => u.id}
            columns={[
              { key: 'email', header: 'Email', primary: true, cell: u => <Link to={`/users/${u.id}`} className="font-medium text-[var(--accent)] hover:underline">{u.email}</Link> },
              { key: 'name', header: 'Name', cell: u => u.full_name ?? '—' },
              { key: 'status', header: 'Status', cell: u => <span className="flex flex-wrap gap-1"><Badge variant={USER_TONE[u.status] ?? 'default'}>{u.status}</Badge>{u.is_admin && <Badge variant="info">admin</Badge>}</span> },
              { key: 'verified', header: 'Email verified', cell: u => (u.email_verified_at ? 'Yes' : 'No') },
              { key: 'seen', header: 'Last sign-in', cell: u => shortDate(u.last_login_at) },
            ]}
          />
          <Pager total={users.data.total} offset={offset} limit={LIMIT} onChange={setOffset} />
        </>
      )}
    </div>
  );
}
