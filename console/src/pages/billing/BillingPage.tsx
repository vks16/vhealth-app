import { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { useCurrentOrg } from '@/lib/use-org';
import { PageHeader, Card, Badge, Button, Callout, StatCard, EmptyState, Skeleton, Input } from '@shared/components/ui';
import { useAuth } from '@shared/lib/auth';
import { CreditCard } from 'lucide-react';
import { STATUS_LABEL, STATUS_TONE, money, type Order } from '@shared/lib/orders';
import { BillingDetailsCard } from '@/components/billing/BillingDetailsCard';
import { InvoicesCard } from '@/components/billing/InvoicesCard';

/** GET .../billing/subscription: {status: "none"} when the org has no subscription. */
interface Subscription {
  status: string;
  id?: number;
  plan_code?: string | null;
  plan_name?: string | null;
  currency?: string;
  interval?: string;
  unit_amount?: number;
  trial_ends_at?: string | null;
  current_period_start?: string | null;
  current_period_end?: string | null;
  cancel_at_period_end?: boolean;
  /** The coupon the current period was bought with, and what was paid. */
  coupon?: { code: string; amount_after: number | null } | null;
  /** What renewing costs now per interval (the plan's latest version), minor units; empty unless active. */
  renew_prices?: Partial<Record<Interval, number>>;
}

/** POST .../billing/coupon: the terms of a code this person may use. */
export interface CouponTerms {
  code: string;
  discount_type: 'percent' | 'amount';
  percent_off: number | null;
  /** Cap on a percent discount, minor units; null = no cap. */
  max_discount: number | null;
  amount_off: number | null;
  /** The coupon only works on orders in this currency. */
  currency: string;
  /** null = every plan. */
  plan_codes: string[] | null;
  expires_at: string | null;
  /** How many more orders this organization can use it on. */
  uses_left: number;
}

/**
 * Price after a coupon, in minor units, matching the server (coupon_service.discounted): percent
 * rounds half up and is limited by max_discount; a fixed amount never goes below zero.
 */
export function applyCoupon(amount: number, c: Pick<CouponTerms, 'discount_type' | 'percent_off' | 'max_discount' | 'amount_off'>): number {
  if (c.discount_type === 'amount') return Math.max(0, amount - (c.amount_off ?? 0));
  const after = Math.round((amount * (100 - (c.percent_off ?? 0))) / 100);
  return c.max_discount != null && amount - after > c.max_discount ? amount - c.max_discount : after;
}

/** Whether a coupon can be used on this plan in this currency. */
const couponFits = (c: CouponTerms, planCode: string, currency: string) =>
  c.currency === currency && (!c.plan_codes || c.plan_codes.includes(planCode));

/** "15% off", "10% off (up to ₹50.00)", "₹500.00 off". */
const couponOff = (c: CouponTerms) =>
  c.discount_type === 'percent'
    ? `${c.percent_off}% off${c.max_discount ? ` (up to ${formatAmount(c.max_discount, c.currency)})` : ''}`
    : `${formatAmount(c.amount_off ?? 0, c.currency)} off`;

type Interval = 'month' | 'quarter' | 'year';
const INTERVALS: Interval[] = ['month', 'quarter', 'year'];
const INTERVAL_LABEL: Record<Interval, string> = { month: 'Monthly', quarter: 'Quarterly', year: 'Yearly' };

/** A plan from GET /api/v1/public/pricing, or a private offer from GET /developer/plans/{code}. Minor units. */
interface PublicPlan {
  code: string;
  name: string;
  audience?: string;
  visibility?: string;
  trial_days: number;
  prices: Record<string, Partial<Record<Interval, number>>>;
}

/** A trial or a paid-at-once (100% coupon) subscription, or an order to pay. */
interface CheckoutResult {
  order_id: number | null;
  subscription_id: number | null;
  status: string;
}

const formatAmount = (minor: number | undefined, currency: string) =>
  new Intl.NumberFormat(undefined, { style: 'currency', currency: currency.toUpperCase() }).format((minor ?? 0) / 100);

const errorText = (err: unknown) => (err instanceof Error ? err.message : 'Something went wrong');

/** Billing for the current organization: current plan, choose a plan and interval, apply a coupon, start checkout, past orders,
 * invoices to download and the billing details printed on them. Read-only for members without a billing role. */
export function BillingPage() {
  const { currentOrg, isLoading: orgLoading, isError: orgError, error: orgErrorObj, refetch: refetchOrgs } = useCurrentOrg();
  const orgId = currentOrg?.id;
  const queryClient = useQueryClient();
  const currency = currentOrg?.billing_country === 'IN' ? 'inr' : 'usd';

  const navigate = useNavigate();
  const [params] = useSearchParams();
  const offerCode = params.get('plan'); // link from an admin for a private (custom) plan
  const { user } = useAuth();

  const { data: sub, isLoading, isError: subError, error: subErrorObj, refetch: refetchSub } = useQuery({
    queryKey: ['subscription', orgId],
    queryFn: () => apiFetch<Subscription>(`/api/v1/developer/organizations/${orgId}/billing/subscription`),
    enabled: !!orgId,
  });
  // A canceled subscription or an abandoned checkout can start again.
  const hasSubscription = !!sub && !['none', 'canceled', 'incomplete'].includes(sub.status);
  // During a trial the plans stay on the page so it can be paid for before it ends.
  const trialing = sub?.status === 'trialing';
  const showPlans = !hasSubscription || trialing;
  const orders = useQuery({
    queryKey: ['orders', orgId],
    queryFn: () => apiFetch<Order[]>(`/api/v1/developer/organizations/${orgId}/billing/orders`),
    enabled: !!orgId,
  });
  const waiting = orders.data?.find(o => o.status === 'awaiting_approval');
  const unpaid = orders.data?.find(o => o.status === 'pending');

  const { data: pricing, isLoading: pricingLoading } = useQuery({
    queryKey: ['public-pricing'],
    queryFn: () => apiFetch<{ plans: PublicPlan[]; gst_rate_percent?: number }>('/api/v1/public/pricing'),
    enabled: !!orgId,
  });
  const offer = useQuery({
    queryKey: ['plan-offer', offerCode],
    queryFn: () => apiFetch<PublicPlan>(`/api/v1/developer/plans/${encodeURIComponent(offerCode!)}`),
    enabled: !!offerCode && showPlans,
    retry: false,
  });
  // An active plan can be renewed ahead of time: one more period at today's price, with a coupon if there is one.
  const renewable = sub?.status === 'active' && !!sub.plan_code && Object.keys(sub.renew_prices ?? {}).length > 0;
  const renewPlan: PublicPlan | null = renewable
    ? { code: sub!.plan_code!, name: sub!.plan_name || sub!.plan_code!, trial_days: 0, prices: { [sub!.currency || currency]: sub!.renew_prices! } }
    : null;
  const isPaid = (p: PublicPlan) => INTERVALS.some(i => (p.prices[currency]?.[i] ?? 0) > 0);
  const publicPlans = (pricing?.plans ?? []).filter(p => p.audience === 'developer' && isPaid(p));
  const paidPlans = offer.data ? [offer.data, ...publicPlans.filter(p => p.code !== offer.data!.code)] : publicPlans;

  const [couponText, setCouponText] = useState('');
  const couponMutation = useMutation({
    mutationFn: (code: string) =>
      apiFetch<CouponTerms>(`/api/v1/developer/organizations/${orgId}/billing/coupon`, { method: 'POST', body: JSON.stringify({ code }) }),
  });
  const coupon = couponMutation.data;


  const checkoutMutation = useMutation({
    mutationFn: ({ planCode, interval }: { planCode: string; interval: Interval }) => {
      return apiFetch<CheckoutResult>(`/api/v1/developer/organizations/${orgId}/billing/checkout`, {
        method: 'POST',
        body: JSON.stringify({
          org_id: orgId,
          plan_code: planCode,
          interval,
          coupon_code: coupon && couponFits(coupon, planCode, currency) ? coupon.code : undefined,
        }),
      });
    },
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ['orders', orgId] });
      // An order to pay opens its page; a trial or a free (100% coupon) plan is already active.
      if (data.order_id && data.status === 'pending') navigate(`/billing/orders/${data.order_id}`);
      else {
        queryClient.invalidateQueries({ queryKey: ['subscription', orgId] });
        queryClient.invalidateQueries({ queryKey: ['orgs'] });
      }
    },
  });

  if (orgLoading || isLoading) {
    return (
      <div>
        <Skeleton className="h-8 w-32 mb-6" />
        <div className="grid gap-4 sm:grid-cols-3">{[1, 2, 3].map(i => <Skeleton key={i} className="h-24" />)}</div>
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
    return <EmptyState icon={<CreditCard size={40} />} title="No organization selected" description="Create an organization first." />;
  }

  if (subError) {
    return (
      <div>
        <PageHeader title="Billing" description={currentOrg.name} />
        <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetchSub()}>Retry</Button>}>
          Couldn't load billing information. {(subErrorObj as Error | null)?.message}
        </Callout>
      </div>
    );
  }

  const couponForm = (
    <>
      <form
        className="flex max-w-md flex-wrap items-end gap-2"
        onSubmit={e => { e.preventDefault(); if (couponText.trim()) couponMutation.mutate(couponText.trim()); }}
      >
        <label className="min-w-0 flex-1">
          <span className="mb-1.5 block text-small font-medium">Coupon code</span>
          <Input value={couponText} onChange={e => setCouponText(e.target.value.toUpperCase())} maxLength={64} autoComplete="off" />
        </label>
        <Button type="submit" variant="secondary" disabled={couponMutation.isPending || !couponText.trim()}>
          {couponMutation.isPending ? 'Checking…' : 'Apply'}
        </Button>
      </form>
      {couponMutation.error && <p role="alert" className="text-sm text-[var(--danger-fg)]">{errorText(couponMutation.error)}</p>}
    </>
  );

  const statusVariant = (s: string) => {
    if (s === 'active') return 'success' as const;
    if (s === 'trialing') return 'info' as const;
    if (s === 'past_due') return 'danger' as const;
    return 'warning' as const;
  };


  return (
    <div>
      <PageHeader
        title="Billing"
        description={currentOrg.name}
      />

      {waiting && (
        <Callout tone="info" className="mb-4" title={`We're checking your payment for order #${waiting.id}`}>
          You'll get an email once it's approved. <Link to={`/billing/orders/${waiting.id}`} className="underline">View order</Link>
        </Callout>
      )}
      {!waiting && unpaid && (
        <Callout tone="warning" className="mb-4" title={`${unpaid.renews_subscription_id ? 'Renewal order' : 'Order'} #${unpaid.id} is waiting for payment`}>
          {unpaid.snapshot.plan.name}, {money(unpaid.amount, unpaid.currency)}. <Link to={`/billing/orders/${unpaid.id}`} className="underline">Continue to payment</Link>
        </Callout>
      )}
      {sub?.status === 'canceled' && (
        <p className="text-sm text-[var(--muted)] mb-4">Your previous subscription ended. Choose a plan to subscribe again.</p>
      )}
      {sub?.status === 'incomplete' && (
        <p className="text-sm text-[var(--muted)] mb-4">Your last checkout wasn't completed. Choose a plan to try again.</p>
      )}

      {showPlans && !currentOrg.can_manage_billing && (
        <Callout tone="info" className="mb-4" title="Ask someone who manages billing">
          Your role here is {currentOrg.my_role}. The owner, admins and billing members of {currentOrg.name} can choose and pay for its plan.
        </Callout>
      )}

      {!hasSubscription && offerCode && offer.isError && (
        <Callout tone="warning" className="mb-4">
          The plan in this link isn't available to {user?.email}. Sign in with the address it was offered to, or contact support.
        </Callout>
      )}

      {hasSubscription && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-3">
            <StatCard label="Plan" value={sub.plan_name || sub.plan_code || '—'} />
            <StatCard
              label="Price"
              value={sub.coupon?.amount_after === 0 ? 'Free' : `${formatAmount(sub.coupon?.amount_after ?? sub.unit_amount, sub.currency || currency)} / ${sub.interval || 'month'}`}
            />
            <StatCard label="Status" value={sub.status} />
          </div>

          <Card>
            <div className="flex items-center justify-between">
              <div>
                <h2 className="font-medium">Subscription</h2>
                <p className="text-sm text-[var(--muted)] mt-1">
                  {sub.plan_name || sub.plan_code} · {sub.interval}
                </p>
              </div>
              <Badge variant={statusVariant(sub.status)}>{sub.status}</Badge>
            </div>

            {sub.coupon && (
              <p className="text-sm text-[var(--muted)] mt-3">
                This period was bought with coupon {sub.coupon.code}: {sub.coupon.amount_after === 0 ? 'free' : `${formatAmount(sub.coupon.amount_after ?? 0, sub.currency || currency)} for the ${sub.interval}`}
                {sub.coupon.amount_after !== 0 && ` (normally ${formatAmount(sub.unit_amount, sub.currency || currency)})`}.
              </p>
            )}

            {sub.trial_ends_at && (
              <p className="text-sm text-[var(--muted)] mt-3">
                Trial ends: {new Date(sub.trial_ends_at).toLocaleDateString()}
              </p>
            )}

            {sub.status === 'active' && sub.current_period_end && (
              <p className="text-sm text-[var(--muted)] mt-2">
                Paid until {new Date(sub.current_period_end).toLocaleDateString()}. If it isn't renewed by then, the organization moves to the Free plan.
              </p>
            )}

            {sub.cancel_at_period_end && sub.current_period_end && (
              <p role="alert" className="text-sm text-[var(--danger-fg)] mt-2">
                Cancels on {new Date(sub.current_period_end).toLocaleDateString()}
              </p>
            )}
          </Card>
        </div>
      )}

      {renewPlan && currentOrg.can_manage_billing && (
        <div className="mt-8 space-y-4">
          <div>
            <h2 className="text-base font-semibold">Renew {renewPlan.name}</h2>
            <p className="mt-1 text-sm text-[var(--muted)]">
              Buy one more period now; it starts when the current one ends. Prices are today's for this plan. Have a coupon? Apply it first.
            </p>
          </div>
          {couponForm}
          {coupon && couponFits(coupon, renewPlan.code, sub!.currency || currency) && (
            <p role="status" className="text-sm text-[var(--success-fg)]">{coupon.code} applied: {couponOff(coupon)} on this renewal.</p>
          )}
          {coupon && !couponFits(coupon, renewPlan.code, sub!.currency || currency) && (
            <p role="status" className="text-sm text-[var(--muted)]">{coupon.code} doesn't apply to {renewPlan.name} in {(sub!.currency || currency).toUpperCase()}.</p>
          )}
          <div className="max-w-sm">
            <PlanCard
              plan={renewPlan}
              currency={sub!.currency || currency}
              gstRate={pricing?.gst_rate_percent ?? 18}
              coupon={coupon && couponFits(coupon, renewPlan.code, sub!.currency || currency) ? coupon : undefined}
              pending={checkoutMutation.isPending}
              disabled={checkoutMutation.isPending || !!waiting}
              actionLabel={per => `Renew for one more ${per}`}
              onChoose={interval => checkoutMutation.mutate({ planCode: renewPlan.code, interval })}
            />
          </div>
          {waiting && <p className="text-sm text-[var(--muted)]">You can renew again once we've checked your last payment.</p>}
          {checkoutMutation.error && <p role="alert" className="text-sm text-[var(--danger-fg)]">{errorText(checkoutMutation.error)}</p>}
        </div>
      )}

      {showPlans && currentOrg.can_manage_billing && (
        <div className={trialing ? 'mt-8' : ''}>
        {trialing && <h2 className="mb-3 text-base font-semibold">Pay now to keep your plan after the trial</h2>}
        {pricingLoading || offer.isLoading ? (
          <Skeleton className="h-32" />
        ) : paidPlans.length === 0 ? (
          <EmptyState
            icon={<CreditCard size={40} />}
            title="No plans available yet"
            description="Paid plans appear here once pricing is published. Your organization is on the free tier."
          />
        ) : (
          <div className="space-y-4">
            {!trialing && <p className="text-sm text-[var(--muted)]">Your organization is on the free tier. Choose a plan:</p>}
            {couponForm}
            {coupon && (
              <p role="status" className="text-sm text-[var(--success-fg)]">
                {coupon.code} applied: {couponOff(coupon)}
                {coupon.plan_codes ? ` on ${paidPlans.filter(p => coupon.plan_codes!.includes(p.code)).map(p => p.name).join(', ') || 'other plans'}` : ''}
                {' '}for one order. {coupon.uses_left > 1 ? `This organization can use it ${coupon.uses_left} more times.` : 'This organization can use it once.'}
              </p>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              {paidPlans.map(plan => (
                <PlanCard
                  key={plan.code}
                  plan={plan}
                  currency={currency}
                  gstRate={pricing?.gst_rate_percent ?? 18}
                  coupon={coupon && couponFits(coupon, plan.code, currency) ? coupon : undefined}
                  pending={checkoutMutation.isPending && checkoutMutation.variables?.planCode === plan.code}
                  disabled={checkoutMutation.isPending}
                  onChoose={interval => checkoutMutation.mutate({ planCode: plan.code, interval })}
                />
              ))}
            </div>
            {checkoutMutation.error && <p role="alert" className="text-sm text-[var(--danger-fg)]">{errorText(checkoutMutation.error)}</p>}
          </div>
        )}
        </div>
      )}

      {!!orders.data?.length && (
        <Card className="mt-8">
          <h2 className="mb-3 text-base font-semibold">Orders</h2>
          <ul className="divide-y divide-[var(--border)]">
            {orders.data.slice(0, 10).map(o => (
              <li key={o.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-small">
                <Link to={`/billing/orders/${o.id}`} className="text-[var(--accent)] hover:underline">
                  #{o.id} · {o.renews_subscription_id ? 'Renewal: ' : ''}{o.snapshot.plan.name}, {o.interval}ly · {money(o.amount, o.currency)}
                </Link>
                <Badge variant={STATUS_TONE[o.status]}>{STATUS_LABEL[o.status]}</Badge>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <InvoicesCard orgId={currentOrg.id} />
      <div className="mt-8"><BillingDetailsCard orgId={currentOrg.id} canEdit={currentOrg.can_manage_billing} /></div>
    </div>
  );
}

/** One plan with its period picker, price (after any coupon) and the button that starts checkout. */
function PlanCard({ plan, currency, gstRate, coupon, pending, disabled, onChoose, actionLabel }: {
  plan: PublicPlan; currency: string; gstRate: number; coupon?: CouponTerms; pending: boolean; disabled: boolean;
  onChoose: (interval: Interval) => void;
  /** Button text for the chosen period; default "Choose <plan>". */
  actionLabel?: (per: string) => string;
}) {
  const offered = INTERVALS.filter(i => plan.prices[currency]?.[i] !== undefined);
  const [interval, setPeriod] = useState<Interval>(offered[0] ?? 'month');
  const amount = plan.prices[currency]?.[interval];
  const per = { month: 'month', quarter: 'quarter', year: 'year' }[interval];

  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-medium">{plan.name}</h2>
        {plan.visibility === 'private' && <Badge variant="info">Custom plan for you</Badge>}
      </div>
      {offered.length > 1 && (
        <div role="radiogroup" aria-label={`${plan.name} billing period`} className="mt-3 inline-flex rounded-[var(--radius-sm)] border border-[var(--border)] p-0.5">
          {offered.map(i => (
            <button
              key={i}
              type="button"
              role="radio"
              aria-checked={i === interval}
              onClick={() => setPeriod(i)}
              className={`min-h-11 rounded-[calc(var(--radius-sm)-2px)] px-3 text-small sm:min-h-8 ${
                i === interval ? 'bg-[var(--accent-soft)] font-medium text-[var(--accent)]' : 'text-[var(--muted)] hover:text-[var(--fg)]'
              }`}
            >
              {INTERVAL_LABEL[i]}
            </button>
          ))}
        </div>
      )}
      <p className="mt-3 text-2xl font-semibold tabular-nums">
        {coupon && amount !== undefined ? (
          <>
            {applyCoupon(amount, coupon) === 0 ? 'Free' : formatAmount(applyCoupon(amount, coupon), currency)}{' '}
            <s className="text-base font-normal text-[var(--muted)]">{formatAmount(amount, currency)}</s>
          </>
        ) : formatAmount(amount, currency)}
        <span className="text-sm font-normal text-[var(--muted)]"> / {per}</span>
      </p>
      {coupon && <p className="mt-1 text-xs text-[var(--success-fg)]">With {coupon.code}, for this {per}.</p>}
      <p className="mt-1 text-xs text-[var(--muted)]">
        {currency === 'inr' ? `Includes ${gstRate}% GST.` : 'No GST for customers outside India.'}
        {/* A coupon is used when paying, so choosing a plan with one skips the free trial. */}
        {plan.trial_days > 0 && !coupon && ` ${plan.trial_days}-day free trial.`}
      </p>
      <Button className="mt-4 w-full" onClick={() => onChoose(interval)} disabled={disabled}>
        {pending ? 'Starting…' : actionLabel ? actionLabel(per) : `Choose ${plan.name}`}
      </Button>
    </Card>
  );
}
