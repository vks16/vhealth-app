import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { Button, Field, FormError, Input, Select } from '@shared/components/ui';
import { fromMinor, toMinor, type Currency, type Plan } from '@/lib/plans';
import { endOfDayIST, lastDayIST, type Coupon, type CouponSettings } from '@/lib/coupons';
import { UserPicker, type PickedUser } from './UserPicker';

/** What the form submits: the coupon's settings plus its code, name and picked accounts. */
export interface CouponFormValues extends CouponSettings {
  code: string;
  name: string;
  allowed_user_ids: number[];
}

/**
 * Create (with a code) or edit a coupon. One currency per coupon; percent (optionally
 * capped) or a fixed amount; last day; total uses; uses per organization; new customers only; plans;
 * picked accounts. The server re-validates everything.
 */
export function CouponForm({ coupon, submitLabel, pending, error, onSubmit, onCancel }: {
  coupon?: Coupon;
  submitLabel: string;
  pending: boolean;
  error: string | undefined;
  onSubmit: (values: CouponFormValues) => void;
  onCancel?: () => void;
}) {
  const plans = useQuery({ queryKey: ['platform', 'plans'], queryFn: () => apiFetch<Plan[]>('/api/v1/platform/plans') });
  const [code, setCode] = useState('');
  const [name, setName] = useState(coupon?.name ?? '');
  const [currency, setCurrency] = useState<Currency>(coupon?.currency ?? 'inr');
  const [kind, setKind] = useState<CouponSettings['discount_type']>(coupon?.discount_type ?? 'percent');
  const [percent, setPercent] = useState(String(coupon?.percent_off ?? 10));
  const [cap, setCap] = useState(fromMinor(coupon?.max_discount));
  const [amount, setAmount] = useState(fromMinor(coupon?.amount_off));
  const [planIds, setPlanIds] = useState<number[]>(coupon?.applies_to_plan_ids ?? []);
  const [totalUses, setTotalUses] = useState(coupon?.max_redemptions ? String(coupon.max_redemptions) : '');
  const [perCustomer, setPerCustomer] = useState(String(coupon?.max_per_customer ?? 1));
  const [newOnly, setNewOnly] = useState(coupon?.new_customers_only ?? false);
  const [lastDay, setLastDay] = useState(lastDayIST(coupon?.expires_at ?? null));
  const [people, setPeople] = useState<PickedUser[]>(coupon?.allowed_users ?? []);
  const [localError, setLocalError] = useState<string>();
  const symbol = currency === 'inr' ? '₹' : '$';

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const capMinor = toMinor(cap);
    const amountMinor = toMinor(amount);
    if (kind === 'percent' && Number.isNaN(capMinor)) return setLocalError('Enter the maximum discount like 50 or 4.99, or leave it blank');
    if (kind === 'amount' && (amountMinor === null || Number.isNaN(amountMinor) || amountMinor <= 0)) {
      return setLocalError('Enter the amount off, like 500 or 4.99');
    }
    setLocalError(undefined);
    onSubmit({
      code, name, currency, discount_type: kind,
      percent_off: kind === 'percent' ? Number(percent) : null,
      max_discount: kind === 'percent' ? capMinor : null,
      amount_off: kind === 'amount' ? amountMinor : null,
      applies_to_plan_ids: planIds,
      max_redemptions: totalUses.trim() ? Number(totalUses) : null,
      max_per_customer: Number(perCustomer) || 1,
      new_customers_only: newOnly,
      expires_at: endOfDayIST(lastDay),
      allowed_user_ids: people.map(p => p.id),
    });
  };

  return (
    <form className="grid gap-4 sm:grid-cols-2" onSubmit={submit}>
      {!coupon && (
        <Field label="Code" hint="What customers type. Letters, numbers, dashes and underscores.">
          <Input value={code} onChange={e => setCode(e.target.value.toUpperCase())} maxLength={64} pattern="[A-Za-z0-9_\-]+" placeholder="LAUNCH10" required />
        </Field>
      )}
      <Field label="Name" hint="Only admins see this.">
        <Input value={name} onChange={e => setName(e.target.value)} maxLength={200} placeholder="Launch week, 10% off" required />
      </Field>

      <Field label="Currency" hint="The coupon only works on orders in this currency. Make a second coupon for the other one.">
        <Select value={currency} onChange={e => setCurrency(e.target.value as Currency)}>
          <option value="inr">INR (customers in India)</option>
          <option value="usd">USD (customers outside India)</option>
        </Select>
      </Field>
      <Field label="Discount">
        <Select value={kind} onChange={e => setKind(e.target.value as CouponSettings['discount_type'])}>
          <option value="percent">Percent off</option>
          <option value="amount">Fixed amount off</option>
        </Select>
      </Field>
      {kind === 'percent' ? (
        <>
          <Field label="Percent off" hint="100 makes the order free.">
            <Input type="number" inputMode="numeric" min={1} max={100} step={1} value={percent} onChange={e => setPercent(e.target.value)} required />
          </Field>
          <Field label={`Maximum discount (${symbol}, optional)`} hint={`"10% up to ${symbol}50": never more off than this. Blank = no cap.`}>
            <Input inputMode="decimal" value={cap} onChange={e => setCap(e.target.value)} placeholder="50" />
          </Field>
        </>
      ) : (
        <Field label={`Amount off (${symbol})`} hint="Never takes an order below zero.">
          <Input inputMode="decimal" value={amount} onChange={e => setAmount(e.target.value)} placeholder="500" required />
        </Field>
      )}

      <Field label="Last day it works" hint="Ends 23:59 India time. Blank = no end date. After it, customers see that it has expired.">
        <Input type="date" value={lastDay} onChange={e => setLastDay(e.target.value)} />
      </Field>
      <Field label="Uses per organization" hint="Each use is one order. Every organization is billed separately and has its own allowance.">
        <Input type="number" inputMode="numeric" min={1} max={1000} step={1} value={perCustomer} onChange={e => setPerCustomer(e.target.value)} required />
      </Field>
      <Field label="Total uses (optional)" hint="Across all customers. Blank = unlimited.">
        <Input type="number" inputMode="numeric" min={1} step={1} value={totalUses} onChange={e => setTotalUses(e.target.value)} />
      </Field>
      <label className="flex min-h-11 items-center gap-2 self-end text-small sm:min-h-10">
        <input type="checkbox" checked={newOnly} onChange={e => setNewOnly(e.target.checked)} />
        New customers only (organizations that never bought a plan)
      </label>

      <fieldset className="sm:col-span-2">
        <legend className="mb-1.5 text-small font-medium">Plans</legend>
        <p className="mb-2 text-xs text-[var(--muted)]">Leave all unticked to allow every plan.</p>
        <div className="flex flex-wrap gap-2">
          {(plans.data ?? []).map(p => (
            <label key={p.id} className="inline-flex min-h-11 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] px-3 text-small sm:min-h-9">
              <input
                type="checkbox"
                checked={planIds.includes(p.id)}
                onChange={e => setPlanIds(ids => (e.target.checked ? [...ids, p.id] : ids.filter(id => id !== p.id)))}
              />
              {p.name}{p.audience === 'personal' && <span className="text-[var(--muted)]">(personal)</span>}
            </label>
          ))}
        </div>
      </fieldset>

      <div className="sm:col-span-2">
        <UserPicker label="Only for these people" hint="Search accounts by email and pick several. Nobody picked = anyone can use it."
          value={people} onChange={setPeople} />
      </div>

      <div className="sm:col-span-2"><FormError>{localError ?? error}</FormError></div>
      <div className="sm:col-span-2 flex justify-end gap-2">
        {onCancel && <Button variant="secondary" onClick={onCancel}>Cancel</Button>}
        <Button type="submit" disabled={pending}>{pending ? 'Saving…' : submitLabel}</Button>
      </div>
    </form>
  );
}
