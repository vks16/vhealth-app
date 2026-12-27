import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { useCurrentOrg } from '@/lib/use-org';
import { PageHeader, Card, Badge, Button, Callout, Dialog, FormError, EmptyState, Skeleton } from '@shared/components/ui';
import { CreateAppDialog, EditAppDialog, type CreatedApp, type EditableApp } from '@/components/apps/CreateAppDialog';
import { ClientSecretDialog, type RevealedSecret } from '@/components/apps/ClientSecretDialog';
import { AppWindow, Plus, Copy, Check, RotateCw, Pencil } from 'lucide-react';

interface App extends EditableApp {
  client_id: string;
  status: string;
  created_at: string;
}

/** Apps tab: register OAuth apps, edit redirect URIs and scopes, rotate the secret (shown once), disable. */
export function AppsPage() {
  const { currentOrg, isLoading: orgLoading, isError: orgError, error: orgErrorObj, refetch: refetchOrgs } = useCurrentOrg();
  const queryClient = useQueryClient();
  const [showCreate, setShowCreate] = useState(false);
  const [editing, setEditing] = useState<App | null>(null);
  const [confirmRotate, setConfirmRotate] = useState<App | null>(null);
  const [confirmDisable, setConfirmDisable] = useState<App | null>(null);
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [revealed, setRevealed] = useState<RevealedSecret | null>(null);

  const orgId = currentOrg?.id;

  const reveal = (app: CreatedApp) => {
    // Public clients authenticate with PKCE only; their secret is never used.
    if (app.client_secret && !app.is_public) setRevealed({ appName: app.name, clientId: app.client_id, secret: app.client_secret });
  };

  const { data: apps, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['apps', orgId],
    queryFn: () => apiFetch<App[]>(`/api/v1/developer/organizations/${orgId}/apps`),
    enabled: !!orgId,
  });

  const invalidateApps = () => {
    queryClient.invalidateQueries({ queryKey: ['apps', orgId] });
    queryClient.invalidateQueries({ queryKey: ['org', orgId] });
  };

  const rotateMutation = useMutation({
    mutationFn: (appId: number) =>
      apiFetch<CreatedApp>(`/api/v1/developer/organizations/${orgId}/apps/${appId}/rotate-secret`, { method: 'POST' }),
    onSuccess: (app) => {
      invalidateApps();
      setConfirmRotate(null);
      reveal(app);
    },
  });

  const disableMutation = useMutation({
    mutationFn: (appId: number) =>
      apiFetch<App>(`/api/v1/developer/organizations/${orgId}/apps/${appId}/disable`, { method: 'POST' }),
    onSuccess: () => {
      invalidateApps();
      setConfirmDisable(null);
    },
  });

  const copyClientId = (app: App) => {
    navigator.clipboard?.writeText(app.client_id);
    setCopiedId(app.id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  if (orgLoading || isLoading) {
    return (
      <div>
        <Skeleton className="h-8 w-32 mb-6" />
        <div className="space-y-3">{[1, 2, 3].map(i => <Skeleton key={i} className="h-24" />)}</div>
      </div>
    );
  }

  if (orgError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetchOrgs()}>Retry</Button>}>
        Couldn't load organizations. {(orgErrorObj as Error | null)?.message}
      </Callout>
    );
  }

  if (!currentOrg) {
    return <EmptyState icon={<AppWindow size={40} />} title="No organization selected" description="Create an organization first." />;
  }

  if (isError) {
    return (
      <div>
        <PageHeader title="Apps" description={`OAuth apps for ${currentOrg.name}`} />
        <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Retry</Button>}>
          Couldn't load apps. {(error as Error | null)?.message}
        </Callout>
      </div>
    );
  }

  const canWrite = ['owner', 'admin', 'developer'].includes(currentOrg.my_role);
  const canAdmin = ['owner', 'admin'].includes(currentOrg.my_role);

  return (
    <div>
      <PageHeader
        title="Apps"
        description={`OAuth apps for ${currentOrg.name}`}
        action={canWrite && <Button size="sm" onClick={() => setShowCreate(true)}><Plus size={16} className="mr-1.5" aria-hidden="true" /> New app</Button>}
      />

      {!apps?.length ? (
        <EmptyState
          icon={<AppWindow size={40} />}
          title="No apps yet"
          description={canWrite ? 'Create an app to get OAuth client credentials.' : 'Owners, admins and developers can register apps for this organization.'}
          action={canWrite ? <Button onClick={() => setShowCreate(true)}>Create app</Button> : undefined}
        />
      ) : (
        <div className="space-y-3">
          {apps.map(app => {
            const active = app.status === 'active';
            return (
              <Card key={app.id}>
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h2 className="font-medium">
                      {app.name}
                      {app.is_public && <span className="ml-2 text-xs text-[var(--muted)]">public client</span>}
                    </h2>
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
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    {canWrite && active && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setEditing(app)}
                        aria-label={`Edit ${app.name}`}
                        title="Edit app"
                      >
                        <Pencil size={14} aria-hidden="true" />
                      </Button>
                    )}
                    {canAdmin && active && !app.is_public && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => { rotateMutation.reset(); setConfirmRotate(app); }}
                        aria-label={`Rotate secret for ${app.name}`}
                        title="Rotate secret"
                      >
                        <RotateCw size={14} aria-hidden="true" />
                      </Button>
                    )}
                    {canAdmin && active && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => { disableMutation.reset(); setConfirmDisable(app); }}
                      >
                        Disable
                      </Button>
                    )}
                    <Badge variant={active ? 'success' : 'warning'}>{app.status}</Badge>
                  </div>
                </div>
                {app.scopes?.length > 0 && (
                  <div className="mt-2 flex gap-1 flex-wrap">
                    {app.scopes.map(s => <Badge key={s} variant="info">{s}</Badge>)}
                  </div>
                )}
                {app.redirect_uris?.length > 0 && (
                  <p className="text-xs text-[var(--muted)] mt-2 truncate">
                    Redirects: {app.redirect_uris.join(', ')}
                  </p>
                )}
              </Card>
            );
          })}
        </div>
      )}

      <CreateAppDialog
        orgId={currentOrg.id}
        open={showCreate}
        onOpenChange={setShowCreate}
        onCreated={(app) => {
          invalidateApps();
          reveal(app);
        }}
      />
      <EditAppDialog
        orgId={currentOrg.id}
        app={editing}
        onOpenChange={open => { if (!open) setEditing(null); }}
        onSaved={invalidateApps}
      />
      <Dialog
        open={confirmRotate !== null}
        onOpenChange={open => { if (!open && !rotateMutation.isPending) setConfirmRotate(null); }}
        title={confirmRotate ? `Rotate secret for ${confirmRotate.name}?` : 'Rotate secret?'}
        description="The current client secret stops working immediately. You will get a new one shown once."
      >
        <FormError>{(rotateMutation.error as Error | null)?.message}</FormError>
        <div className="mt-3 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmRotate(null)} disabled={rotateMutation.isPending}>Cancel</Button>
          <Button variant="danger" onClick={() => confirmRotate && rotateMutation.mutate(confirmRotate.id)} disabled={rotateMutation.isPending}>
            {rotateMutation.isPending ? 'Rotating…' : 'Rotate secret'}
          </Button>
        </div>
      </Dialog>
      <Dialog
        open={confirmDisable !== null}
        onOpenChange={open => { if (!open && !disableMutation.isPending) setConfirmDisable(null); }}
        title={confirmDisable ? `Disable ${confirmDisable.name}?` : 'Disable app?'}
        description="Users will no longer be able to sign in through this app, and its existing OAuth tokens stop working immediately."
      >
        <FormError>{(disableMutation.error as Error | null)?.message}</FormError>
        <div className="mt-3 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmDisable(null)} disabled={disableMutation.isPending}>Cancel</Button>
          <Button variant="danger" onClick={() => confirmDisable && disableMutation.mutate(confirmDisable.id)} disabled={disableMutation.isPending}>
            {disableMutation.isPending ? 'Disabling…' : 'Disable app'}
          </Button>
        </div>
      </Dialog>
      <ClientSecretDialog revealed={revealed} onClose={() => setRevealed(null)} />
    </div>
  );
}
