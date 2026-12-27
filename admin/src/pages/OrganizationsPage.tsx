import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, EmptyState, Field, FormError, Input, PageHeader, ResponsiveTable, Select, Skeleton } from '@shared/components/ui';
import { Pager } from '@/components/Pager';
import { shortDate, useDebounced, type Page } from '@/lib/admin';

/** A row of GET /platform/organizations. */
interface OrgRow {
  id: number;
  name: string;
  slug: string;
  billing_country: string | null;
  status: string;
  created_at: string | null;
  plan: { name: string | null; status: string } | null;
}

const LIMIT = 50;

/** Every organization, searchable, with its plan; "Create organization" sets one up for a customer. */
export function OrganizationsPage() {
  const [text, setText] = useState('');
  const [status, setStatus] = useState('');
  const [offset, setOffset] = useState(0);
  const [creating, setCreating] = useState(false);
  const q = useDebounced(text.trim());
  const orgs = useQuery({
    queryKey: ['platform', 'orgs', q, status, offset],
    queryFn: () => apiFetch<Page<OrgRow>>(`/api/v1/platform/organizations?limit=${LIMIT}&offset=${offset}&q=${encodeURIComponent(q)}${status ? `&status=${status}` : ''}`),
  });

  return (
    <div>
      <PageHeader
        title="Organizations"
        description="Customers' organizations. Deleting one archives it: its payments stay for the books."
        action={<Button onClick={() => setCreating(true)}><Plus size={16} aria-hidden="true" /> Create organization</Button>}
      />
      <div className="mb-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
        <Field label="Search">
          <Input type="search" value={text} onChange={e => { setText(e.target.value); setOffset(0); }} placeholder="Name or slug" />
        </Field>
        <Field label="Status">
          <Select value={status} onChange={e => { setStatus(e.target.value); setOffset(0); }}>
            <option value="">All</option>
            <option value="active">Active</option>
            <option value="suspended">Suspended</option>
            <option value="deleted">Deleted</option>
          </Select>
        </Field>
      </div>
      {orgs.isLoading ? <Skeleton className="h-40" /> : orgs.error ? (
        <Callout tone="danger">Couldn't load organizations. {(orgs.error as Error).message}</Callout>
      ) : !orgs.data?.items.length ? (
        <Card><EmptyState title="No organizations" description={q || status ? 'Nothing matches.' : 'Organizations appear here when developers or you create them.'} /></Card>
      ) : (
        <>
          <ResponsiveTable<OrgRow>
            caption="Organizations"
            rows={orgs.data.items}
            rowKey={o => o.id}
            columns={[
              { key: 'name', header: 'Organization', primary: true, cell: o => <Link to={`/organizations/${o.id}`} className="font-medium text-[var(--accent)] hover:underline">{o.name}</Link> },
              { key: 'plan', header: 'Plan', cell: o => (o.plan ? `${o.plan.name}${o.plan.status !== 'active' ? ` (${o.plan.status})` : ''}` : 'Free') },
              { key: 'country', header: 'Billed in', cell: o => (o.billing_country === 'IN' ? 'INR' : 'USD') },
              { key: 'status', header: 'Status', cell: o => <Badge variant={o.status === 'active' ? 'success' : o.status === 'deleted' ? 'default' : 'warning'}>{o.status}</Badge> },
              { key: 'created', header: 'Created', cell: o => shortDate(o.created_at) },
            ]}
          />
          <Pager total={orgs.data.total} offset={offset} limit={LIMIT} onChange={setOffset} />
        </>
      )}
      <Dialog open={creating} onOpenChange={setCreating} title="Create organization" className="max-w-[520px]">
        <CreateOrgForm onCancel={() => setCreating(false)} />
      </Dialog>
    </div>
  );
}

/** Name, owner (an existing account, by email), billing country and optional GSTIN; opens the new organization. */
function CreateOrgForm({ onCancel }: { onCancel: () => void }) {
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [owner, setOwner] = useState('');
  const [india, setIndia] = useState(true);
  const [country, setCountry] = useState('US');
  const [gstin, setGstin] = useState('');
  const create = useMutation({
    mutationFn: () => apiFetch<{ id: number }>('/api/v1/platform/organizations', {
      method: 'POST',
      body: JSON.stringify({ name, owner_email: owner, billing_country: india ? 'IN' : country.toUpperCase(), gstin: india && gstin ? gstin : null }),
    }),
    onSuccess: org => navigate(`/organizations/${org.id}`),
  });
  return (
    <form className="space-y-4" onSubmit={e => { e.preventDefault(); create.mutate(); }}>
      <Field label="Organization name">
        <Input value={name} onChange={e => setName(e.target.value)} required maxLength={200} />
      </Field>
      <Field label="Owner's email" hint="They must have signed up already; they become the owner.">
        <Input type="email" value={owner} onChange={e => setOwner(e.target.value)} required autoComplete="off" />
      </Field>
      <Field label="Billing">
        <Select value={india ? 'IN' : 'other'} onChange={e => setIndia(e.target.value === 'IN')}>
          <option value="IN">India: INR, prices include GST</option>
          <option value="other">Another country: USD</option>
        </Select>
      </Field>
      {india ? (
        <Field label="GSTIN (optional)" hint="For businesses registered for GST; printed on invoices.">
          <Input value={gstin} onChange={e => setGstin(e.target.value.toUpperCase())} maxLength={15} />
        </Field>
      ) : (
        <Field label="Country code" hint="Two letters, e.g. US, GB, AE.">
          <Input value={country} onChange={e => setCountry(e.target.value.toUpperCase())} pattern="[A-Za-z]{2}" maxLength={2} required />
        </Field>
      )}
      <FormError>{(create.error as Error | null)?.message}</FormError>
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={create.isPending}>{create.isPending ? 'Creating…' : 'Create organization'}</Button>
      </div>
    </form>
  );
}
