import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { useCurrentOrg } from '@/lib/use-org';
import { PageHeader, Card, Button, Callout, Field, FormError, Input, EmptyState, Skeleton } from '@shared/components/ui';
import { Pencil, Settings } from 'lucide-react';

/** Organization settings: name, billing country and GSTIN (admins and owners). */
export function SettingsPage() {
  const { currentOrg, isLoading: orgLoading, isError: orgError, error: orgErrorObj, refetch } = useCurrentOrg();
  const queryClient = useQueryClient();
  const orgId = currentOrg?.id;

  const [name, setName] = useState('');
  const [country, setCountry] = useState('');
  const [gstin, setGstin] = useState('');
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);

  const updateMutation = useMutation({
    mutationFn: () => {
      const normalizedCountry = country.trim().toUpperCase();
      return apiFetch(`/api/v1/developer/organizations/${orgId}`, {
        method: 'PATCH',
        body: JSON.stringify({
          name: name.trim() || undefined,
          billing_country: normalizedCountry || undefined,
          gstin: normalizedCountry === 'IN' ? gstin.trim().toUpperCase() : '',
        }),
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['orgs'] });
      queryClient.invalidateQueries({ queryKey: ['org', orgId] });
      queryClient.invalidateQueries({ queryKey: ['billing-details', orgId] });
      queryClient.invalidateQueries({ queryKey: ['orders', orgId] });
      setEditing(false);
      setSaved(true);
    },
  });

  if (orgLoading) return <Skeleton className="h-64" />;

  if (orgError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Retry</Button>}>
        Couldn't load organization settings. {(orgErrorObj as Error | null)?.message}
      </Callout>
    );
  }

  if (!currentOrg) {
    return <EmptyState icon={<Settings size={40} />} title="No organization selected" description="Create an organization first." />;
  }

  const canEdit = currentOrg.my_role === 'owner' || currentOrg.my_role === 'admin';

  const startEditing = () => {
    setName(currentOrg.name);
    setCountry(currentOrg.billing_country);
    setGstin(currentOrg.gstin ?? '');
    updateMutation.reset();
    setSaved(false);
    setEditing(true);
  };

  const cancelEditing = () => {
    updateMutation.reset();
    setEditing(false);
  };

  return (
    <div>
      <PageHeader
        title="Settings"
        description={currentOrg.name}
      />

      <Card>
        <div className="mb-4 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h2 className="text-base font-semibold">Organization details</h2>
            {saved && !editing && <span role="status" className="text-small text-[var(--success-fg)]">Saved</span>}
          </div>
          {canEdit && !editing && (
            <Button variant="ghost" size="sm" onClick={startEditing} aria-label="Edit organization settings" title="Edit organization settings">
              <Pencil size={15} aria-hidden="true" />
            </Button>
          )}
        </div>

        {editing ? (
          <form
            className="space-y-4"
            onSubmit={e => { e.preventDefault(); updateMutation.mutate(); }}
          >
            <Field label="Organization name">
              <Input value={name} onChange={e => setName(e.target.value)} required />
            </Field>
            <Field label="Billing country" hint="Two-letter code. IN is billed in INR with GST, everything else in USD.">
              <Input maxLength={2} value={country} onChange={e => setCountry(e.target.value.toUpperCase())} required />
            </Field>
            {country.trim().toUpperCase() === 'IN' && (
              <Field label="GSTIN (optional)" hint="15-character GST number printed on invoices.">
                <Input maxLength={15} value={gstin} onChange={e => setGstin(e.target.value.toUpperCase())} placeholder="27ABCDE1234F1Z0" autoComplete="off" />
              </Field>
            )}
            <FormError>{(updateMutation.error as Error | null)?.message}</FormError>
            <div className="flex gap-2">
              <Button type="submit" disabled={updateMutation.isPending}>
                {updateMutation.isPending ? 'Saving…' : 'Save'}
              </Button>
              <Button variant="secondary" type="button" onClick={cancelEditing} disabled={updateMutation.isPending}>Cancel</Button>
            </div>
          </form>
        ) : (
          <>
            <dl className="grid gap-4 sm:grid-cols-2">
              <div>
                <dt className="text-xs font-medium text-[var(--muted)]">Name</dt>
                <dd className="mt-1 text-small font-medium">{currentOrg.name}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-[var(--muted)]">Slug</dt>
                <dd className="mt-1 font-mono text-small">{currentOrg.slug}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-[var(--muted)]">Billing country</dt>
                <dd className="mt-1 text-small font-medium">{currentOrg.billing_country}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-[var(--muted)]">Status</dt>
                <dd className="mt-1 text-small font-medium">{currentOrg.status}</dd>
              </div>
              {currentOrg.billing_country === 'IN' && (
                <div>
                  <dt className="text-xs font-medium text-[var(--muted)]">GSTIN</dt>
                  <dd className="mt-1 font-mono text-small">
                    {currentOrg.gstin || <span className="font-sans text-[var(--muted)]">Not set</span>}
                  </dd>
                </div>
              )}
            </dl>
            {!canEdit && (
              <p className="mt-4 text-small text-[var(--muted)]">Only organization owners and admins can edit these settings.</p>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
