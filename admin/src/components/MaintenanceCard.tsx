import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { MAINTENANCE_STATUS_KEY } from '@shared/lib/maintenance';
import { Badge, Button, Callout, Card, Dialog, Field, FormError, Skeleton, Textarea } from '@shared/components/ui';

const NOTE_MAX = 200;
const ADMIN_KEY = ['platform', 'maintenance'] as const;

interface MaintenanceAdmin {
  enabled: boolean;
  note: string | null;
  since: string | null;
  updated_by: { id: number; email: string } | null;
  /** Billing details still missing; switching off is refused until this is empty. */
  billing_missing: string[];
}

/** Platform dashboard: turn maintenance mode on/off, with an optional public note. */
export function MaintenanceCard() {
  const queryClient = useQueryClient();
  const state = useQuery({
    queryKey: ADMIN_KEY,
    queryFn: () => apiFetch<MaintenanceAdmin>('/api/v1/platform/maintenance'),
  });
  const [note, setNote] = useState('');
  const [confirmOpen, setConfirmOpen] = useState(false);

  useEffect(() => {
    if (state.data) setNote(state.data.note ?? '');
  }, [state.data]);

  const save = useMutation({
    mutationFn: (body: { enabled: boolean; note: string | null }) =>
      apiFetch<MaintenanceAdmin>('/api/v1/platform/maintenance', { method: 'PUT', body: JSON.stringify(body) }),
    onSuccess: data => {
      queryClient.setQueryData(ADMIN_KEY, data);
      queryClient.setQueryData(MAINTENANCE_STATUS_KEY, { maintenance: data.enabled, note: data.note });
      queryClient.invalidateQueries({ queryKey: ['platform', 'audit'] });
      setConfirmOpen(false);
    },
  });

  if (state.isLoading) {
    return <Card className="mb-6"><Skeleton className="h-24" /></Card>;
  }
  if (state.error || !state.data) {
    return (
      <Card className="mb-6">
        <h2 className="mb-1 text-base font-semibold">Maintenance mode</h2>
        <p className="text-sm text-[var(--muted)]">Only admins can manage maintenance mode.</p>
      </Card>
    );
  }

  const current = state.data;
  const trimmed = note.trim();
  const noteChanged = trimmed !== (current.note ?? '');

  return (
    <Card className="mb-6">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
        <h2 className="text-base font-semibold">Maintenance mode</h2>
        <Badge variant={current.enabled ? 'warning' : 'success'}>{current.enabled ? 'On' : 'Off'}</Badge>
      </div>
      <p className="text-sm text-[var(--muted)] mb-4">
        {current.enabled ? (
          <>
            Everyone except admins sees the maintenance page, and API and MCP calls get a 503.
            {current.since && <> On since {new Date(current.since).toLocaleString()}</>}
            {current.updated_by && <> by {current.updated_by.email}</>}.
          </>
        ) : (
          'When on, everyone except admins sees a maintenance page in the console, and the API answers 503 for apps and MCP clients. The web site stays up.'
        )}
      </p>

      <Field label="Note on the maintenance page (optional, public)" hint={`${note.length}/${NOTE_MAX} characters`}>
        <Textarea rows={2} maxLength={NOTE_MAX} value={note} onChange={e => setNote(e.target.value)} placeholder="Back at 6 PM IST" />
      </Field>
      <div className="mb-4" />

      {current.enabled && current.billing_missing.length > 0 && (
        <Callout tone="warning" className="mb-4" title="Fill in the billing details before switching off maintenance mode"
          action={<Link to="/settings" className="text-small font-medium underline">Open settings</Link>}>
          Invoices can't be issued without them. Still needed: {current.billing_missing.join(', ')}.
        </Callout>
      )}
      <div className="mb-3"><FormError>{(save.error as Error | null)?.message}</FormError></div>

      <div className="flex flex-wrap gap-2">
        {current.enabled ? (
          <>
            <Button onClick={() => save.mutate({ enabled: false, note: null })} disabled={save.isPending}>
              {save.isPending ? 'Saving…' : 'Turn off maintenance'}
            </Button>
            <Button
              variant="secondary"
              onClick={() => save.mutate({ enabled: true, note: trimmed || null })}
              disabled={save.isPending || !noteChanged}
            >
              Save note
            </Button>
          </>
        ) : (
          <Button variant="danger" onClick={() => setConfirmOpen(true)} disabled={save.isPending}>
            Turn on maintenance
          </Button>
        )}
      </div>

      <Dialog
        open={confirmOpen}
        onOpenChange={open => { if (!save.isPending) setConfirmOpen(open); }}
        title="Turn on maintenance mode?"
        description="Everyone except admins will see the maintenance page in the console. Apps and MCP clients will get 503 errors until you turn it off. The web site stays up."
      >
        {trimmed && (
          <p className="text-sm mb-4">
            Note shown on the page: <span className="font-medium">{trimmed}</span>
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmOpen(false)} disabled={save.isPending}>Cancel</Button>
          <Button variant="danger" onClick={() => save.mutate({ enabled: true, note: trimmed || null })} disabled={save.isPending}>
            {save.isPending ? 'Turning on…' : 'Turn on'}
          </Button>
        </div>
      </Dialog>
    </Card>
  );
}
