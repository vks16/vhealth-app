import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, FormError, PageHeader, Skeleton } from '@shared/components/ui';
import { dateTime, shortDate } from '@/lib/admin';
import { USER_TONE, type UserRow } from './UsersPage';

/** GET /platform/users/{id}. */
interface UserDetail extends UserRow {
  active_sessions: number;
  mfa_enabled: boolean;
  organizations: { id: number; name: string; role: string }[];
}

/** One account: status, sign-ins, organizations; suspend, reactivate (also a disabled one, on request) or sign out everywhere. */
export function UserPage() {
  const userId = Number(useParams().userId);
  const queryClient = useQueryClient();
  const key = ['platform', 'user', userId];
  const user = useQuery({ queryKey: key, queryFn: () => apiFetch<UserDetail>(`/api/v1/platform/users/${userId}`) });
  const act = useMutation({
    mutationFn: (action: 'suspend' | 'reactivate' | 'revoke-sessions') => apiFetch(`/api/v1/platform/users/${userId}/${action}`, { method: 'POST' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: key });
      queryClient.invalidateQueries({ queryKey: ['platform', 'users'] });
    },
  });

  if (user.isLoading) return <Skeleton className="h-64" />;
  if (user.error || !user.data) return <Callout tone="danger">Couldn't load this user. {(user.error as Error | null)?.message}</Callout>;
  const u = user.data;
  const off = u.status === 'suspended' || u.status === 'disabled';

  return (
    <div>
      <Link to="/users" className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Users
      </Link>
      <PageHeader
        title={u.email}
        description={`#${u.id}${u.full_name ? ` · ${u.full_name}` : ''} · joined ${shortDate(u.created_at)}`}
        action={
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" disabled={act.isPending || !u.active_sessions} onClick={() => act.mutate('revoke-sessions')}>Sign out everywhere</Button>
            <Button variant={off ? 'secondary' : 'danger'} disabled={act.isPending}
              onClick={() => act.mutate(off ? 'reactivate' : 'suspend')}>
              {off ? 'Reactivate' : 'Suspend'}
            </Button>
          </div>
        }
      />
      <div className="mb-6 flex flex-wrap gap-2">
        <Badge variant={USER_TONE[u.status] ?? 'default'}>{u.status}</Badge>
        {u.is_admin && <Badge variant="info">platform admin</Badge>}
        <Badge>{u.email_verified_at ? 'email verified' : 'email not verified'}</Badge>
        <Badge>{u.mfa_enabled ? 'two-step sign-in on' : 'no two-step sign-in'}</Badge>
      </div>
      {u.status === 'disabled' && (
        <div className="mb-4">
          <Callout tone="info">
            This person disabled their account: they can't sign in and their tokens stopped. Their data is kept. Reactivate it only when they ask from this email address; they're emailed when it's back on.
          </Callout>
        </div>
      )}
      <FormError>{(act.error as Error | null)?.message}</FormError>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <h2 className="mb-2 text-base font-semibold">Sign-ins</h2>
          <p className="text-small">Last sign-in {dateTime(u.last_login_at)}</p>
          <p className="text-small text-[var(--muted)]">{u.active_sessions} active session{u.active_sessions === 1 ? '' : 's'}</p>
          <Link to={`/audit?actor=${u.id}`} className="mt-2 inline-block text-small text-[var(--accent)] hover:underline">What they did (audit log)</Link>
        </Card>
        <Card>
          <h2 className="mb-2 text-base font-semibold">Organizations</h2>
          {u.organizations.length ? (
            <ul className="space-y-1 text-small">
              {u.organizations.map(o => (
                <li key={o.id}><Link to={`/organizations/${o.id}`} className="text-[var(--accent)] hover:underline">{o.name}</Link> <span className="text-[var(--muted)]">· {o.role}</span></li>
              ))}
            </ul>
          ) : <p className="text-small text-[var(--muted)]">Not a member of any organization.</p>}
        </Card>
      </div>
    </div>
  );
}
