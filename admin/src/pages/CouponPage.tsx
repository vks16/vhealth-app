import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, EmptyState, FormError, PageHeader, ResponsiveTable, Skeleton } from '@shared/components/ui';
import { CouponForm, type CouponFormValues } from '@/components/CouponForm';
import { discountLabel, type Coupon, type Redemption } from '@/lib/coupons';
import { formatMoney } from '@/lib/plans';

/** One coupon: its settings and everyone who used it. */
export function CouponPage() {
  const couponId = Number(useParams().couponId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const key = ['platform', 'coupon', couponId];
  const coupon = useQuery({ queryKey: key, queryFn: () => apiFetch<Coupon>(`/api/v1/platform/coupons/${couponId}`) });
  const [confirmDelete, setConfirmDelete] = useState(false);

  const patch = useMutation({
    mutationFn: (body: object) => apiFetch<Coupon>(`/api/v1/platform/coupons/${couponId}`, { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: c => {
      queryClient.setQueryData(key, c);
      queryClient.invalidateQueries({ queryKey: ['platform', 'coupons'] });
    },
  });
  const remove = useMutation({
    mutationFn: () => apiFetch(`/api/v1/platform/coupons/${couponId}`, { method: 'DELETE' }),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['platform', 'coupons'] }); navigate('/coupons'); },
  });

  if (coupon.isLoading) return <Skeleton className="h-64" />;
  if (coupon.error || !coupon.data) return <Callout tone="danger">Couldn't load this coupon. {(coupon.error as Error | null)?.message}</Callout>;
  const c = coupon.data;
  // The server ignores the (empty) code field in settings.
  const save = (values: CouponFormValues) => patch.mutate({ name: values.name, settings: values });

  return (
    <div>
      <Link to="/coupons" className="mb-4 inline-flex min-h-11 items-center gap-1.5 text-sm text-[var(--muted)] hover:text-[var(--fg)] sm:min-h-0">
        <ArrowLeft size={16} aria-hidden="true" /> Coupons
      </Link>
      <PageHeader
        title={c.code}
        description={`${c.name} · ${discountLabel(c)}`}
        action={
          <>
            <Button variant="secondary" onClick={() => patch.mutate({ status: c.status === 'active' ? 'inactive' : 'active' })} disabled={patch.isPending}>
              {c.status === 'active' ? 'Turn off' : 'Turn on'}
            </Button>
            {c.redemptions === 0 && <Button variant="danger" onClick={() => setConfirmDelete(true)}>Delete</Button>}
          </>
        }
      />
      <div className="mb-6 flex flex-wrap gap-2">
        <Badge variant={c.status === 'active' ? 'success' : 'default'}>{c.status === 'active' ? 'active' : 'off: nobody can use it'}</Badge>
        <Badge>{c.max_redemptions ? `used ${c.redemptions} of ${c.max_redemptions}` : `used ${c.redemptions}`}</Badge>
      </div>

      <Card className="mb-6">
        <h2 className="mb-1 text-base font-semibold">Settings</h2>
        <p className="mb-4 text-small text-[var(--muted)]">Changes apply to new uses. People who already used it keep the discount they got.</p>
        <CouponForm
          key={JSON.stringify(c)}
          coupon={c}
          submitLabel="Save changes"
          pending={patch.isPending}
          error={(patch.error as Error | null)?.message}
          onSubmit={save}
        />
        {patch.isSuccess && <p role="status" className="mt-2 text-right text-small text-[var(--success-fg)]">Saved</p>}
      </Card>

      <h2 className="mb-3 text-base font-semibold">Used by</h2>
      {!c.redemption_list?.length ? (
        <Card><EmptyState title="Nobody has used it yet" description="Uses appear here when someone checks out with this code." /></Card>
      ) : (
        <ResponsiveTable<Redemption>
          caption="Coupon uses"
          rows={c.redemption_list}
          rowKey={r => r.id}
          columns={[
            { key: 'who', header: 'Person', primary: true, cell: r => r.user_email ?? '—' },
            { key: 'org', header: 'Organization', cell: r => (r.org_id ? `#${r.org_id}` : 'Personal') },
            { key: 'when', header: 'Used on', cell: r => (r.redeemed_at ? new Date(r.redeemed_at).toLocaleDateString() : '—') },
            {
              key: 'price', header: 'Price', align: 'right',
              cell: r => `${formatMoney(r.amount_after, r.currency)} (was ${formatMoney(r.list_amount, r.currency)}) / ${r.interval}`,
            },
          ]}
        />
      )}

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete} title={`Delete ${c.code}?`} description="Only possible because nobody has used it.">
        <FormError>{(remove.error as Error | null)?.message}</FormError>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmDelete(false)}>Cancel</Button>
          <Button variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>Delete</Button>
        </div>
      </Dialog>
    </div>
  );
}
