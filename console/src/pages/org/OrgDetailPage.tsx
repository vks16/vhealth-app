import { useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { useAuth } from '@shared/lib/auth';
import { useCurrentOrg, type Org } from '@/lib/use-org';
import { PageHeader, Card, Badge, Button, Callout, StatCard, Skeleton, Dialog, Field, FormError, Input, Select, EmptyState, buttonClass } from '@shared/components/ui';
import { ArrowLeft, Users, AppWindow, Plus, Copy, Check } from 'lucide-react';
import { CreateAppDialog } from '@/components/apps/CreateAppDialog';
import { ClientSecretDialog, type RevealedSecret } from '@/components/apps/ClientSecretDialog';

interface PendingInvite { id: number; email: string; role: string; expires_at: string }
interface Member { user_id: number; email: string | null; full_name: string | null; role: string; joined_at: string }

/** Roles the API accepts for invites (owner is never invited). */
const INVITE_ROLES = [
  { value: 'developer', label: 'Developer: manage apps' },
  { value: 'admin', label: 'Admin: manage apps, team and settings' },
  { value: 'billing', label: 'Billing: manage billing' },
  { value: 'viewer', label: 'Viewer: read-only' },
] as const;
interface App { id: number; name: string; client_id: string; status: string; scopes: string[]; redirect_uris: string[] }

type Tab = 'overview' | 'apps' | 'team' | 'branding';

/** One organization: overview, apps, team (members, roles, invites) and branding for its sign-in pages. */
export function OrgDetailPage() {
  const { orgId } = useParams();
  const id = Number(orgId);
  const validId = Number.isFinite(id) && id > 0;
  const [tab, setTab] = useState<Tab>('overview');
  const queryClient = useQueryClient();
  const { selectOrg } = useCurrentOrg();

  const { data: org, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['org', id],
    queryFn: () => apiFetch<Org>(`/api/v1/developer/organizations/${id}`),
    enabled: validId,
  });

  useEffect(() => {
    if (org) selectOrg(org.id);
  }, [org, selectOrg]);

  const membersQuery = useQuery({
    queryKey: ['members', id],
    queryFn: () => apiFetch<Member[]>(`/api/v1/developer/organizations/${id}/members`),
    enabled: validId && !!org,
  });
  const members = membersQuery.data ?? [];

  const appsQuery = useQuery({
    queryKey: ['apps', id],
    queryFn: () => apiFetch<App[]>(`/api/v1/developer/organizations/${id}/apps`),
    enabled: validId && !!org,
  });
  const apps = appsQuery.data ?? [];

  if (isLoading) return <Skeleton className="h-64" />;
  if (isError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Retry</Button>}>
        Couldn't load organization. {(error as Error | null)?.message}
      </Callout>
    );
  }
  if (!org) return <EmptyState title="Organization not found" />;

  const tabs: { key: Tab; label: string }[] = [
    { key: 'overview', label: 'Overview' },
    { key: 'apps', label: `Apps (${apps.length})` },
    { key: 'team', label: `Team (${members.length})` },
    { key: 'branding', label: 'Branding' },
  ];

  return (
    <div>
      <Link to="/" className="inline-flex items-center gap-1 text-sm text-[var(--muted)] hover:text-[var(--fg)] mb-4">
        <ArrowLeft size={14} aria-hidden="true" /> Organizations
      </Link>
      <PageHeader
        title={org.name}
        description={`${org.slug} · ${org.billing_country}`}
        action={<Badge variant={org.status === 'active' ? 'success' : 'warning'}>{org.status}</Badge>}
      />

      <div className="mb-6 flex gap-1 overflow-x-auto border-b border-[var(--border)]">
        {tabs.map(t => (
          <button
            key={t.key}
            type="button"
            onClick={() => setTab(t.key)}
            className={`shrink-0 px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
              tab === t.key
                ? 'border-[var(--accent)] text-[var(--accent)]'
                : 'border-transparent text-[var(--muted)] hover:text-[var(--fg)]'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'overview' && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard label="Apps" value={apps.length} />
          <StatCard label="Team members" value={members.length} />
          <StatCard label="Status" value={org.status} />
          <StatCard label="App users' health data" value={org.own_database ? 'Your own database' : "Vhealth's database"} />
        </div>
      )}
      {tab === 'apps' && (
        <AppsTab
          orgId={id}
          canCreate={['owner', 'admin', 'developer'].includes(org.my_role)}
          apps={apps}
          isError={appsQuery.isError}
          error={appsQuery.error}
          onRetry={() => appsQuery.refetch()}
          queryClient={queryClient}
        />
      )}
      {tab === 'team' && (
        <TeamTab
          orgId={id}
          members={members}
          isError={membersQuery.isError}
          error={membersQuery.error}
          onRetry={() => membersQuery.refetch()}
          queryClient={queryClient}
        />
      )}
      {tab === 'branding' && <BrandingTab key={org.id} org={org} />}
    </div>
  );
}

function AppsTab({
  orgId, canCreate, apps, isError, error, onRetry, queryClient,
}: {
  orgId: number;
  canCreate: boolean;
  apps: App[];
  isError: boolean;
  error: unknown;
  onRetry: () => void;
  queryClient: ReturnType<typeof useQueryClient>;
}) {
  const [showCreate, setShowCreate] = useState(false);
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [revealed, setRevealed] = useState<RevealedSecret | null>(null);

  const copyClientId = (app: App) => {
    navigator.clipboard?.writeText(app.client_id);
    setCopiedId(app.id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  if (isError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={onRetry}>Retry</Button>}>
        Couldn't load apps. {(error as Error | null)?.message}
      </Callout>
    );
  }

  return (
    <div>
      {canCreate && (
        <div className="flex justify-end mb-4">
          <Button size="sm" onClick={() => setShowCreate(true)}><Plus size={16} className="mr-1.5" aria-hidden="true" /> New app</Button>
        </div>
      )}
      {!apps.length ? (
        <EmptyState
          icon={<AppWindow size={36} />}
          title="No apps"
          description="Create an app to get OAuth credentials."
          action={canCreate ? <Button onClick={() => setShowCreate(true)}>Create app</Button> : undefined}
        />
      ) : (
        <div className="space-y-3">
          {apps.map(app => (
            <Card key={app.id}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <h2 className="font-medium">{app.name}</h2>
                  <div className="flex items-center gap-2 mt-1">
                    <code className="text-xs bg-[var(--bg)] px-1.5 py-0.5 rounded border border-[var(--border)] truncate">
                      {app.client_id}
                    </code>
                    <button
                      type="button"
                      onClick={() => copyClientId(app)}
                      aria-label={`Copy client ID for ${app.name}`}
                      title="Copy client ID"
                      className="text-[var(--muted)] hover:text-[var(--fg)] shrink-0"
                    >
                      {copiedId === app.id ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
                    </button>
                  </div>
                </div>
                <Badge variant={app.status === 'active' ? 'success' : 'warning'}>{app.status}</Badge>
              </div>
              {app.scopes?.length > 0 && (
                <div className="mt-2 flex gap-1 flex-wrap">
                  {app.scopes.map(s => <Badge key={s} variant="info">{s}</Badge>)}
                </div>
              )}
            </Card>
          ))}
        </div>
      )}

      <CreateAppDialog
        orgId={orgId}
        open={showCreate}
        onOpenChange={setShowCreate}
        onCreated={(app) => {
          queryClient.invalidateQueries({ queryKey: ['apps', orgId] });
          if (app.client_secret && !app.is_public) {
            setRevealed({ appName: app.name, clientId: app.client_id, secret: app.client_secret });
          }
        }}
      />
      <ClientSecretDialog revealed={revealed} onClose={() => setRevealed(null)} />
    </div>
  );
}

function TeamTab({
  orgId, members, isError, error, onRetry, queryClient,
}: {
  orgId: number;
  members: Member[];
  isError: boolean;
  error: unknown;
  onRetry: () => void;
  queryClient: ReturnType<typeof useQueryClient>;
}) {
  const [showInvite, setShowInvite] = useState(false);
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<string>('developer');
  const [inviteLink, setInviteLink] = useState<{ email: string; url: string } | null>(null);
  const [linkCopied, setLinkCopied] = useState(false);
  const [removing, setRemoving] = useState<Member | null>(null);

  const { user } = useAuth();
  const myRole = members.find(m => m.user_id === user?.id)?.role;
  const canManage = myRole === 'owner' || myRole === 'admin';
  const base = `/api/v1/developer/organizations/${orgId}`;
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['members', orgId] });
    queryClient.invalidateQueries({ queryKey: ['invites', orgId] });
  };

  const { data: invites = [] } = useQuery({
    queryKey: ['invites', orgId],
    queryFn: () => apiFetch<PendingInvite[]>(`${base}/invites`),
    enabled: canManage,
  });

  const roleMutation = useMutation({
    mutationFn: ({ userId, newRole }: { userId: number; newRole: string }) =>
      apiFetch(`${base}/members/${userId}`, { method: 'PATCH', body: JSON.stringify({ role: newRole }) }),
    onSuccess: refresh,
  });
  const removeMutation = useMutation({
    mutationFn: (userId: number) => apiFetch(`${base}/members/${userId}`, { method: 'DELETE' }),
    onSuccess: () => {
      refresh();
      setRemoving(null);
    },
  });
  const cancelInviteMutation = useMutation({
    mutationFn: (inviteId: number) => apiFetch(`${base}/invites/${inviteId}`, { method: 'DELETE' }),
    onSuccess: refresh,
  });
  const teamError = roleMutation.error || cancelInviteMutation.error;

  const inviteMutation = useMutation({
    mutationFn: () =>
      apiFetch<{ email: string; token: string }>(`${base}/invites`, {
        method: 'POST',
        body: JSON.stringify({ email, role }),
      }),
    onSuccess: (invite) => {
      refresh();
      setShowInvite(false);
      setEmail('');
      // The invite is also emailed; this link is for sharing directly.
      setLinkCopied(false);
      setInviteLink({ email: invite.email, url: `${window.location.origin}/invite?token=${encodeURIComponent(invite.token)}` });
    },
  });

  if (isError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={onRetry}>Retry</Button>}>
        Couldn't load team members. {(error as Error | null)?.message}
      </Callout>
    );
  }

  return (
    <div>
      {canManage && (
        <div className="flex justify-end mb-4">
          <Button size="sm" onClick={() => setShowInvite(true)}><Plus size={16} className="mr-1.5" aria-hidden="true" /> Invite</Button>
        </div>
      )}
      {teamError && <p role="alert" className="text-sm text-[var(--danger-fg)] mb-3">{(teamError as Error).message}</p>}
      {!members.length ? (
        <EmptyState icon={<Users size={36} />} title="No team members" />
      ) : (
        <div className="space-y-2">
          {members.map(m => (
            <Card key={m.user_id} className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="text-sm font-medium">{m.full_name || m.email || `User #${m.user_id}`}</p>
                {m.full_name && m.email && <p className="text-xs text-[var(--muted)]">{m.email}</p>}
                <p className="text-xs text-[var(--muted)]">Joined {new Date(m.joined_at).toLocaleDateString()}</p>
              </div>
              {canManage && m.role !== 'owner' ? (
                <div className="flex items-center gap-2">
                  <Select
                    aria-label={`Role for ${m.email ?? m.user_id}`}
                    className="h-11 w-auto text-sm sm:h-8 sm:text-small"
                    value={m.role}
                    disabled={roleMutation.isPending}
                    onChange={e => roleMutation.mutate({ userId: m.user_id, newRole: e.target.value })}
                  >
                    {INVITE_ROLES.map(r => <option key={r.value} value={r.value}>{r.value}</option>)}
                  </Select>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => { removeMutation.reset(); setRemoving(m); }}
                  >
                    Remove
                  </Button>
                </div>
              ) : (
                <Badge>{m.role}</Badge>
              )}
            </Card>
          ))}
        </div>
      )}

      {canManage && invites.length > 0 && (
        <div className="mt-6">
          <h2 className="text-sm font-medium mb-2">Pending invites</h2>
          <div className="space-y-2">
            {invites.map(i => (
              <Card key={i.id} className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <p className="text-sm">{i.email}</p>
                  <p className="text-xs text-[var(--muted)]">{i.role} · expires {new Date(i.expires_at).toLocaleDateString()}</p>
                </div>
                <Button variant="ghost" size="sm" onClick={() => cancelInviteMutation.mutate(i.id)} disabled={cancelInviteMutation.isPending}>
                  Cancel invite
                </Button>
              </Card>
            ))}
          </div>
        </div>
      )}

      <Dialog
        open={removing !== null}
        onOpenChange={open => { if (!open && !removeMutation.isPending) setRemoving(null); }}
        title="Remove team member?"
        description={removing
          ? `Remove ${removing.user_id === user?.id ? 'yourself' : (removing.email ?? `User #${removing.user_id}`)} from this organization? They will lose access immediately.`
          : undefined}
      >
        <FormError>{(removeMutation.error as Error | null)?.message}</FormError>
        <div className="mt-3 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setRemoving(null)} disabled={removeMutation.isPending}>Cancel</Button>
          <Button variant="danger" onClick={() => removing && removeMutation.mutate(removing.user_id)} disabled={removeMutation.isPending}>
            {removeMutation.isPending ? 'Removing…' : 'Remove member'}
          </Button>
        </div>
      </Dialog>

      <Dialog open={showInvite} onOpenChange={setShowInvite} title="Invite team member">
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); inviteMutation.mutate(); }}>
          <Field label="Email address">
            <Input type="email" placeholder="teammate@company.com" value={email} onChange={e => setEmail(e.target.value)} required />
          </Field>
          <Field label="Role">
            <Select value={role} onChange={e => setRole(e.target.value)}>
              {INVITE_ROLES.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
            </Select>
          </Field>
          <FormError>{(inviteMutation.error as Error | null)?.message}</FormError>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={() => setShowInvite(false)}>Cancel</Button>
            <Button type="submit" disabled={inviteMutation.isPending}>
              {inviteMutation.isPending ? 'Creating…' : 'Create invite'}
            </Button>
          </div>
        </form>
      </Dialog>

      <Dialog
        open={inviteLink !== null}
        onOpenChange={open => { if (!open) setInviteLink(null); }}
        title="Share the invite link"
        description="We emailed this invite. You can also send the link yourself; it works once, for the invited email address."
      >
        {inviteLink && (
          <div className="space-y-4">
            <p className="text-xs text-[var(--muted)]">Invite for {inviteLink.email}</p>
            <div className="flex items-center gap-2">
              <code data-testid="invite-link" className="flex-1 text-xs bg-[var(--bg)] px-2 py-1.5 rounded border border-[var(--border)] break-all">{inviteLink.url}</code>
              <Button
                variant="secondary"
                size="sm"
                type="button"
                aria-label="Copy invite link"
                onClick={() => { navigator.clipboard?.writeText(inviteLink.url); setLinkCopied(true); }}
              >
                {linkCopied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
              </Button>
            </div>
            <div className="flex justify-end">
              <Button type="button" onClick={() => setInviteLink(null)}>Done</Button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}

const HEX = /^#[0-9a-fA-F]{6}$/;

/**
 * The organization's name, logo and colour on the sign-in, sign-up and consent pages its apps send people to.
 * Needs a plan with white-labelled pages; owners and admins edit it.
 */
function BrandingTab({ org }: { org: Org }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(org.brand_display_name ?? '');
  const [logo, setLogo] = useState(org.brand_logo_url ?? '');
  const [color, setColor] = useState(org.brand_primary_color ?? '');
  const [saved, setSaved] = useState(false);
  useEffect(() => setSaved(false), [name, logo, color]);
  const canEdit = org.white_label && (org.my_role === 'owner' || org.my_role === 'admin');
  const save = useMutation({
    mutationFn: () => apiFetch<Org>(`/api/v1/developer/organizations/${org.id}`, {
      method: 'PATCH',
      body: JSON.stringify({ brand_display_name: name.trim(), brand_logo_url: logo.trim(), brand_primary_color: color.trim() }),
    }),
    onSuccess: data => {
      queryClient.setQueryData(['org', org.id], data);
      queryClient.invalidateQueries({ queryKey: ['orgs'] });
      setSaved(true);
    },
  });
  const shown = name.trim() || org.name;
  const swatch = HEX.test(color) ? color : '#3b82f6';

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <h2 className="mb-1 text-base font-semibold">Your brand on sign-in pages</h2>
        <p className="mb-4 text-small text-[var(--muted)]">
          People signing in to your apps see your name, logo and colour instead of Vhealth's. Their account is still a Vhealth account.
        </p>
        {!org.white_label && (
          <Callout tone="info" className="mb-4" title="Not in your plan">
            Your plan doesn't include white-labelled pages.{' '}
            {org.can_manage_billing && <Link to="/billing" className={buttonClass({ variant: 'secondary', size: 'sm' })}>See plans</Link>}
          </Callout>
        )}
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); save.mutate(); }}>
          <fieldset disabled={!canEdit} className="space-y-4">
            <Field label="Name shown" hint={`Leave empty to use "${org.name}".`}>
              <Input value={name} onChange={e => setName(e.target.value)} maxLength={200} />
            </Field>
            <Field label="Logo URL" hint="An https:// link to a PNG, SVG or JPEG, about 32 pixels tall.">
              <Input type="url" value={logo} onChange={e => setLogo(e.target.value)} placeholder="https://example.com/logo.png" pattern="https://.*" maxLength={500} />
            </Field>
            <Field label="Button colour" hint="Hex, like #e11d48. Button text turns black or white to stay readable.">
              <div className="flex gap-2">
                <input type="color" aria-label="Pick a colour" value={swatch} onChange={e => setColor(e.target.value)}
                  className="h-11 w-14 shrink-0 cursor-pointer rounded-[var(--radius-sm)] border border-[var(--border)] bg-transparent sm:h-9" />
                <Input value={color} onChange={e => setColor(e.target.value)} placeholder="#3b82f6" pattern="#[0-9a-fA-F]{6}" />
              </div>
            </Field>
          </fieldset>
          <FormError>{(save.error as Error | null)?.message}</FormError>
          {canEdit && (
            <div className="flex items-center justify-end gap-3">
              {saved && <span className="text-small text-[var(--muted)]" role="status">Saved</span>}
              <Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save branding'}</Button>
            </div>
          )}
        </form>
      </Card>
      <Card>
        <h2 className="mb-3 text-base font-semibold">Preview</h2>
        <div className="rounded-[var(--radius-md)] p-6" style={{ background: '#1e293b', color: '#e2e8f0' }} aria-label="Sign-in page preview">
          <div className="mb-4 flex items-center gap-2.5 font-semibold">
            {logo.startsWith('https://') && <img src={logo} alt="" className="h-8 max-w-[160px] object-contain" referrerPolicy="no-referrer" />}
            <span>{shown}</span>
          </div>
          <p className="text-lg font-semibold">Sign in</p>
          <p className="mb-4 text-small" style={{ color: '#94a3b8' }}>Sign in to continue to {shown}.</p>
          <div className="rounded-lg px-3 py-2.5 text-center font-medium" style={{ background: swatch, color: onColor(swatch) }}>Sign in</div>
          <p className="mt-4 text-center text-xs" style={{ color: '#94a3b8' }}>Your account is secured by Vhealth</p>
        </div>
      </Card>
    </div>
  );
}

/** Black or white, whichever reads better on a hex colour (same rule as the server's branding_service.on_color). */
function onColor(hex: string): string {
  const ch = (i: number) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  const lum = 0.2126 * ch(1) + 0.7152 * ch(3) + 0.0722 * ch(5);
  return (lum + 0.05) / 0.05 > 1.05 / (lum + 0.05) ? '#000000' : '#ffffff';
}
