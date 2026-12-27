import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Badge, Button, Callout, Card, Dialog, EmptyState, PageHeader, ResponsiveTable, Skeleton } from '@shared/components/ui';
import { CouponForm, type CouponFormValues } from '@/components/CouponForm';
import { discountLabel, type Coupon } from '@/lib/coupons';

/** Who may use a coupon, in a few words: "2 people · new customers · 1 plan · until 31/12/2026". */
function audience(c: Coupon): string {
  const parts = [];
  if (c.allowed_users.length) parts.push(`${c.allowed_users.length} ${c.allowed_users.length === 1 ? 'person' : 'people'}`);
  if (c.new_customers_only) parts.push('new organizations');
  if (c.applies_to_plan_ids.length) parts.push(`${c.applies_to_plan_ids.length} plan${c.applies_to_plan_ids.length === 1 ? '' : 's'}`);
  if (c.expires_at) parts.push(`until ${new Date(c.expires_at).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata' })}`);
  return parts.length ? parts.join(' · ') : 'Anyone';
}

/** All coupons. A 100% coupon is how to give someone a plan for free. */
export function CouponsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const coupons = useQuery({ queryKey: ['platform', 'coupons'], queryFn: () => apiFetch<Coupon[]>('/api/v1/platform/coupons') });
  const [creating, setCreating] = useState(false);
  const create = useMutation({
    mutationFn: (values: CouponFormValues) => apiFetch<Coupon>('/api/v1/platform/coupons', { method: 'POST', body: JSON.stringify(values) }),
    onSuccess: c => {
      queryClient.invalidateQueries({ queryKey: ['platform', 'coupons'] });
      navigate(`/coupons/${c.id}`);
    },
  });

  return (
    <div>
      <PageHeader
        title="Coupons"
        description="Discount codes customers enter when they choose a plan. Use 100% off to give someone a plan free for a while."
        action={<Button onClick={() => setCreating(true)}><Plus size={16} aria-hidden="true" /> New coupon</Button>}
      />

      {coupons.isLoading ? <Skeleton className="h-40" /> : coupons.error ? (
        <Callout tone="danger">Couldn't load coupons. {(coupons.error as Error).message}</Callout>
      ) : !coupons.data?.length ? (
        <Card><EmptyState title="No coupons yet" description="Create a code, choose the discount and who can use it." action={<Button onClick={() => setCreating(true)}>New coupon</Button>} /></Card>
      ) : (
        <ResponsiveTable<Coupon>
          caption="Coupons"
          rows={coupons.data}
          rowKey={c => c.id}
          columns={[
            {
              key: 'code', header: 'Code', primary: true,
              cell: c => (
                <Link to={`/coupons/${c.id}`} className="font-medium text-[var(--accent)] hover:underline">
                  {c.code} <span className="font-normal text-[var(--muted)]">{c.name}</span>
                </Link>
              ),
            },
            { key: 'discount', header: 'Discount', cell: discountLabel },
            { key: 'currency', header: 'Currency', cell: c => c.currency.toUpperCase() },
            { key: 'who', header: 'For', cell: audience },
            { key: 'per', header: 'Per org', align: 'right', cell: c => c.max_per_customer },
            { key: 'status', header: 'Status', cell: c => <Badge variant={c.status === 'active' ? 'success' : 'default'}>{c.status}</Badge> },
            { key: 'used', header: 'Used', align: 'right', cell: c => (c.max_redemptions ? `${c.redemptions} / ${c.max_redemptions}` : c.redemptions) },
          ]}
        />
      )}

      <Dialog open={creating} onOpenChange={setCreating} title="New coupon" className="max-w-[640px]">
        <CouponForm
          submitLabel="Create coupon"
          pending={create.isPending}
          error={(create.error as Error | null)?.message}
          onSubmit={values => create.mutate(values)}
          onCancel={() => setCreating(false)}
        />
      </Dialog>
    </div>
  );
}
