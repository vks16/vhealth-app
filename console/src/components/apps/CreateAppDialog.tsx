import { useEffect, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { Button, Dialog, Field, FormError, Input, Textarea } from '@shared/components/ui';
import { OAUTH_SCOPES } from './oauthScopes';

export interface CreatedApp {
  id: number;
  name: string;
  client_id: string;
  client_secret?: string;
  is_public?: boolean;
}

export interface EditableApp {
  id: number;
  name: string;
  redirect_uris: string[];
  scopes: string[];
  is_public?: boolean;
}

/** Create an OAuth app: name, redirect URIs, scopes, public (PKCE) or confidential client. */
export function CreateAppDialog({
  orgId, open, onOpenChange, onCreated,
}: {
  orgId: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (app: CreatedApp) => void;
}) {
  const [name, setName] = useState('');
  const [redirectUris, setRedirectUris] = useState('');
  const [scopes, setScopes] = useState<string[]>(['profile:read']);
  const [isPublic, setIsPublic] = useState(false);

  const reset = () => { setName(''); setRedirectUris(''); setScopes(['profile:read']); setIsPublic(false); };

  const createMutation = useMutation({
    mutationFn: () =>
      apiFetch<CreatedApp>(`/api/v1/developer/organizations/${orgId}/apps`, {
        method: 'POST',
        body: JSON.stringify({
          name,
          redirect_uris: redirectUris.split('\n').map(u => u.trim()).filter(Boolean),
          scopes,
          is_public: isPublic,
        }),
      }),
    onSuccess: (app) => {
      reset();
      onOpenChange(false);
      onCreated(app);
    },
  });

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      createMutation.reset();
      reset();
    }
    onOpenChange(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} title="Create app">
      <AppForm
        name={name}
        setName={setName}
        redirectUris={redirectUris}
        setRedirectUris={setRedirectUris}
        scopes={scopes}
        setScopes={setScopes}
        isPublic={isPublic}
        setIsPublic={setIsPublic}
        pending={createMutation.isPending}
        submitLabel={createMutation.isPending ? 'Creating…' : 'Create'}
        error={(createMutation.error as Error | null)?.message}
        onCancel={() => handleOpenChange(false)}
        onSubmit={() => createMutation.mutate()}
      />
    </Dialog>
  );
}

/** Edit an existing OAuth app's name, redirect URIs, scopes, or public-client setting. */
export function EditAppDialog({
  orgId, app, onOpenChange, onSaved,
}: {
  orgId: number;
  app: EditableApp | null;
  onOpenChange: (open: boolean) => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState('');
  const [redirectUris, setRedirectUris] = useState('');
  const [scopes, setScopes] = useState<string[]>(['profile:read']);
  const [isPublic, setIsPublic] = useState(false);

  const saveMutation = useMutation({
    mutationFn: () =>
      apiFetch(`/api/v1/developer/organizations/${orgId}/apps/${app!.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          name,
          redirect_uris: redirectUris.split('\n').map(u => u.trim()).filter(Boolean),
          scopes,
          is_public: isPublic,
        }),
      }),
    onSuccess: () => {
      onOpenChange(false);
      onSaved();
    },
  });

  const resetMutation = saveMutation.reset;
  useEffect(() => {
    if (app) {
      setName(app.name);
      setRedirectUris((app.redirect_uris ?? []).join('\n'));
      setScopes(app.scopes ?? ['profile:read']);
      setIsPublic(!!app.is_public);
      resetMutation();
    }
  }, [app, resetMutation]);

  const handleOpenChange = (next: boolean) => {
    if (!next) saveMutation.reset();
    onOpenChange(next);
  };

  return (
    <Dialog open={app !== null} onOpenChange={handleOpenChange} title={app ? `Edit ${app.name}` : 'Edit app'}>
      <AppForm
        name={name}
        setName={setName}
        redirectUris={redirectUris}
        setRedirectUris={setRedirectUris}
        scopes={scopes}
        setScopes={setScopes}
        isPublic={isPublic}
        setIsPublic={setIsPublic}
        pending={saveMutation.isPending}
        submitLabel={saveMutation.isPending ? 'Saving…' : 'Save changes'}
        error={(saveMutation.error as Error | null)?.message}
        onCancel={() => handleOpenChange(false)}
        onSubmit={() => saveMutation.mutate()}
      />
    </Dialog>
  );
}

function AppForm({
  name, setName, redirectUris, setRedirectUris, scopes, setScopes, isPublic, setIsPublic,
  pending, submitLabel, error, onCancel, onSubmit,
}: {
  name: string; setName: (v: string) => void;
  redirectUris: string; setRedirectUris: (v: string) => void;
  scopes: string[]; setScopes: React.Dispatch<React.SetStateAction<string[]>>;
  isPublic: boolean; setIsPublic: (v: boolean) => void;
  pending: boolean; submitLabel: string; error?: string;
  onCancel: () => void; onSubmit: () => void;
}) {
  const toggle = (value: string) =>
    setScopes(s => (s.includes(value) ? s.filter(x => x !== value) : [...s, value]));

  return (
    <form className="space-y-4" onSubmit={e => { e.preventDefault(); onSubmit(); }}>
      <Field label="App name">
        <Input placeholder="Acme Coach" value={name} onChange={e => setName(e.target.value)} required />
      </Field>
      <Field label="Redirect URIs (one per line)" hint="https, http://localhost, or a native app scheme like com.example.app:/callback">
        <Textarea rows={3} placeholder="https://example.com/callback" value={redirectUris} onChange={e => setRedirectUris(e.target.value)} />
      </Field>
      <fieldset>
        <legend className="mb-1.5 text-small font-medium">Scopes users can grant</legend>
        <div className="grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-2">
          {OAUTH_SCOPES.map(s => (
            <label key={s.value} className="flex min-h-11 items-center gap-2 text-sm sm:min-h-8">
              <input type="checkbox" checked={scopes.includes(s.value)} onChange={() => toggle(s.value)} />
              <span title={s.value}>{s.label}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1" checked={isPublic} onChange={e => setIsPublic(e.target.checked)} />
        <span>
          Public client (mobile or single-page app)
          <span className="block text-xs text-[var(--muted)]">No secret in the app; sign-in must use PKCE.</span>
        </span>
      </label>
      <FormError>{error}</FormError>
      <div className="flex justify-end gap-2">
        <Button variant="secondary" type="button" onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={pending || scopes.length === 0}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
