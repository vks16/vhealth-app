import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Pencil } from 'lucide-react';
import { ApiError, apiDownload, apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, Field, FormError, Input, Select, Skeleton } from '@shared/components/ui';

type ImageKind = 'logo' | 'signature';

/** GET /api/v1/platform/billing/seller (server/app/services/billing_details_service.py `admin_view`). */
export interface SellerBilling {
  /** Every field, blank when not set. */
  details: Record<string, string>;
  labels: Record<string, string>;
  /** Fields invoices can't be issued without. */
  required: string[];
  states: { code: string; name: string }[];
  /** Size and upload time of each private image; the image itself is never sent to the browser. */
  images: Record<ImageKind, { bytes: number; uploaded_at: string } | null>;
  /** PayPal (USD) is on, so export invoices need a current LUT. */
  lut_needed: boolean;
  financial_year: string;
  /** What stops invoices and the maintenance switch-off; empty when complete. */
  missing: string[];
}

export const SELLER_KEY = ['platform', 'billing-seller'];
const URL = '/api/v1/platform/billing/seller';

const GROUPS: { title: string; fields: string[] }[] = [
  { title: 'Business', fields: ['legal_name', 'trade_name', 'email'] },
  { title: 'Address', fields: ['address_line1', 'address_line2', 'city', 'pin', 'state_code'] },
  { title: 'Tax and numbering', fields: ['gstin', 'sac_code', 'purpose_code', 'invoice_prefix', 'credit_note_prefix'] },
  { title: 'Signatory', fields: ['signatory_name', 'designation'] },
  { title: 'Letter of Undertaking (exports)', fields: ['lut_arn', 'lut_financial_year'] },
];

const HINTS: Record<string, string> = {
  legal_name: 'As on your GST registration (for a sole proprietor, your own name).',
  trade_name: 'Optional; printed above the legal name.',
  gstin: '15 characters; the first two digits must match the state.',
  sac_code: 'Service code from your GST registration: 4–8 digits starting with 99.',
  purpose_code: 'RBI purpose code for foreign payments, printed on export invoices.',
  invoice_prefix: 'Up to 4 characters. Invoice numbers look like VH/26-27/00001.',
  credit_note_prefix: 'Up to 4 characters, different from the invoice prefix.',
  designation: 'How you sign, e.g. Proprietor.',
  lut_arn: 'From your LUT acknowledgement (form RFD-11). Needed while PayPal is on.',
  lut_financial_year: 'The year the LUT covers, e.g. 2026-27. File a new LUT every April.',
};

const IMAGES: { kind: ImageKind; label: string; hint: string }[] = [
  { kind: 'logo', label: 'Logo', hint: 'Optional. Top right of every invoice.' },
  { kind: 'signature', label: 'Signature', hint: 'Required. Sign on white paper, photograph or scan it, crop it close.' },
];

/**
 * Admin → Settings: the seller details every invoice prints, and the logo and signature.
 * The images are stored privately in the database and only ever appear inside invoice PDFs, so this card
 * shows when each was uploaded, never the image itself. Issued invoices keep the versions they were issued with.
 */
export function BillingDetailsCard() {
  const queryClient = useQueryClient();
  const seller = useQuery({ queryKey: SELLER_KEY, queryFn: () => apiFetch<SellerBilling>(URL) });
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);
  // Unsaved edits; null means "show what's saved" (so an image upload doesn't wipe half-typed changes).
  const [edits, setEdits] = useState<Record<string, string> | null>(null);
  const done = (data: SellerBilling) => {
    queryClient.setQueryData(SELLER_KEY, data);
    queryClient.invalidateQueries({ queryKey: ['platform', 'maintenance'] });
  };
  const save = useMutation({
    mutationFn: (values: Record<string, string>) => apiFetch<SellerBilling>(URL, { method: 'PUT', body: JSON.stringify(values) }),
    onSuccess: data => {
      done(data);
      setEdits(null);
      setEditing(false);
      setSaved(true);
    },
  });

  if (seller.isLoading) return <Card><Skeleton className="h-64" /></Card>;
  if (seller.error || !seller.data) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => seller.refetch()}>Retry</Button>}>
        Couldn't load billing details. {(seller.error as Error | null)?.message}
      </Callout>
    );
  }

  const data = seller.data;
  const values = edits ?? data.details;
  const fieldErrors = (save.error instanceof ApiError ? save.error.details.fields : undefined) as Record<string, string> | undefined;
  const set = (key: string, value: string) => setEdits({ ...values, [key]: value });
  const startEdit = () => {
    setEdits(null);
    save.reset();
    setSaved(false);
    setEditing(true);
  };
  const cancelEdit = () => {
    setEdits(null);
    save.reset();
    setEditing(false);
  };
  const formatValue = (key: string) => {
    const raw = data.details[key] ?? '';
    if (!raw) return null;
    if (key === 'state_code') {
      const match = data.states.find(s => s.code === raw);
      return match ? `${match.name} (${match.code})` : raw;
    }
    return raw;
  };

  return (
    <Card>
      <div className="mb-1 flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold">Billing details</h2>
          <Badge variant={data.missing.length ? 'warning' : 'success'}>{data.missing.length ? 'incomplete' : 'complete'}</Badge>
          {saved && !editing && <span role="status" className="text-small text-[var(--success-fg)]">Saved</span>}
        </div>
        {!editing && (
          <Button variant="ghost" size="sm" onClick={startEdit} aria-label="Edit billing details" title="Edit billing details">
            <Pencil size={15} aria-hidden="true" />
          </Button>
        )}
      </div>
      <p className="mb-4 text-small text-[var(--muted)]">
        Printed on every invoice. Invoices wait in the queue, and maintenance mode can't be switched off, until these are complete.
      </p>
      {data.missing.length > 0 && (
        <Callout tone="warning" title="Still needed" className="mb-4">
          <ul className="list-disc pl-5">{data.missing.map(m => <li key={m}>{m}</li>)}</ul>
        </Callout>
      )}

      {editing ? (
        <form onSubmit={e => { e.preventDefault(); save.mutate(values); }}>
          {GROUPS.map(group => (
            <fieldset key={group.title} className="mb-5">
              <legend className="mb-3 text-small font-semibold">{group.title}</legend>
              <div className="grid gap-4 sm:grid-cols-2">
                {group.fields.map(key => {
                  const label = data.labels[key] + (data.required.includes(key) ? '' : ' (optional)');
                  const hint = fieldErrors?.[key]
                    ? <span className="text-[var(--danger-fg)]">{fieldErrors[key]}</span>
                    : HINTS[key];
                  return (
                    <Field key={key} label={label} hint={hint}>
                      {key === 'state_code' ? (
                        <Select value={values[key] ?? ''} onChange={e => set(key, e.target.value)}>
                          <option value="">Choose a state</option>
                          {data.states.map(s => <option key={s.code} value={s.code}>{s.name} ({s.code})</option>)}
                        </Select>
                      ) : (
                        <Input value={values[key] ?? ''} autoComplete="off" onChange={e => set(key, e.target.value)}
                          type={key === 'email' ? 'email' : 'text'}
                          placeholder={key === 'lut_financial_year' ? data.financial_year : undefined} />
                      )}
                    </Field>
                  );
                })}
              </div>
            </fieldset>
          ))}
          <div className="mb-3"><FormError>{(save.error as Error | null)?.message}</FormError></div>
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save billing details'}</Button>
            <Button variant="secondary" onClick={cancelEdit} disabled={save.isPending}>Cancel</Button>
          </div>
        </form>
      ) : (
        <div className="space-y-5">
          {GROUPS.map(group => (
            <section key={group.title}>
              <h3 className="mb-2.5 text-small font-semibold">{group.title}</h3>
              <dl className="grid gap-x-4 gap-y-3 sm:grid-cols-2">
                {group.fields.map(key => {
                  const val = formatValue(key);
                  return (
                    <div key={key} className="min-w-0">
                      <dt className="text-xs font-medium text-[var(--muted)]">{data.labels[key]}</dt>
                      <dd className="mt-0.5 break-words text-small font-medium">
                        {val || <span className="font-normal text-[var(--muted)]">Not set</span>}
                      </dd>
                    </div>
                  );
                })}
              </dl>
            </section>
          ))}
        </div>
      )}

      <div className="mt-6 grid gap-4 border-t border-[var(--border)] pt-5 sm:grid-cols-2">
        {IMAGES.map(img => <ImageSlot key={img.kind} {...img} info={data.images[img.kind]} onChange={done} />)}
      </div>
      <PreviewButton />
    </Card>
  );
}

/** Download a sample invoice built from the saved details: the only place the uploaded logo and signature can be seen. */
function PreviewButton() {
  const preview = useMutation({ mutationFn: () => apiDownload(`${URL}/preview.pdf`, 'invoice-preview.pdf') });
  return (
    <div className="mt-6 border-t border-[var(--border)] pt-5">
      <Button variant="secondary" onClick={() => preview.mutate()} disabled={preview.isPending}>
        {preview.isPending ? 'Preparing…' : 'Preview invoice PDF'}
      </Button>
      <p className="mt-2 text-xs text-[var(--muted)]">A sample invoice with the saved details, logo and signature. Save your changes first.</p>
      <FormError>{(preview.error as Error | null)?.message}</FormError>
    </div>
  );
}

/** Upload, replace or delete one private image. Shows its size and upload time, never the picture. */
function ImageSlot({ kind, label, hint, info, onChange }: {
  kind: ImageKind; label: string; hint: string;
  info: SellerBilling['images'][ImageKind]; onChange: (data: SellerBilling) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const upload = useMutation({
    mutationFn: (file: File) => {
      const body = new FormData();
      body.append('file', file);
      return apiFetch<SellerBilling>(`${URL}/images/${kind}`, { method: 'PUT', body });
    },
    onSuccess: onChange,
    onSettled: () => { if (input.current) input.current.value = ''; },
  });
  const remove = useMutation({
    mutationFn: () => apiFetch<SellerBilling>(`${URL}/images/${kind}`, { method: 'DELETE' }),
    onSuccess: data => { onChange(data); setConfirmDelete(false); },
  });

  return (
    <div>
      <p className="mb-1 flex flex-wrap items-center gap-2 text-small font-medium">
        {label}
        <Badge variant={info ? 'success' : kind === 'signature' ? 'warning' : 'default'}>{info ? 'uploaded' : 'none'}</Badge>
      </p>
      <p className="mb-3 text-xs text-[var(--muted)]">
        {info ? `Uploaded ${new Date(info.uploaded_at).toLocaleString()} · ${Math.ceil(info.bytes / 1024)} KB. ` : ''}
        {hint} PNG or JPEG, up to 1 MB. Kept privately; it only appears inside invoice PDFs, and issued invoices keep the version they were issued with.
      </p>
      {/* Hidden picker opened by the button below; kept out of the tab order and the accessibility tree so it isn't announced twice. */}
      <input ref={input} type="file" name={kind} accept="image/png,image/jpeg" className="sr-only" tabIndex={-1} aria-hidden="true"
        onChange={e => { const f = e.target.files?.[0]; if (f) upload.mutate(f); }} />
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" size="sm" onClick={() => input.current?.click()} disabled={upload.isPending}>
          {upload.isPending ? 'Uploading…' : info ? `Replace ${label.toLowerCase()}` : `Upload ${label.toLowerCase()}`}
        </Button>
        {info && <Button variant="danger" size="sm" onClick={() => setConfirmDelete(true)}>Delete</Button>}
      </div>
      <div className="mt-2"><FormError>{(upload.error as Error | null)?.message}</FormError></div>
      <Dialog open={confirmDelete} onOpenChange={open => { if (!remove.isPending) setConfirmDelete(open); }}
        title={`Delete the ${label.toLowerCase()}?`}
        description={kind === 'signature'
          ? 'New invoices wait in the queue until you upload another signature. Invoices already issued keep the signature they were issued with (kept privately); otherwise it is deleted.'
          : 'New invoices show your name instead of a logo. Invoices already issued keep the logo they were issued with (kept privately); otherwise it is deleted.'}>
        <FormError>{(remove.error as Error | null)?.message}</FormError>
        <div className="mt-2 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmDelete(false)} disabled={remove.isPending}>Cancel</Button>
          <Button variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>{remove.isPending ? 'Deleting…' : 'Delete'}</Button>
        </div>
      </Dialog>
    </div>
  );
}
