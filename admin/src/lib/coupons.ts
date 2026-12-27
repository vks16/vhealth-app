/** Coupon types and labels for the admin site. Amounts are minor units (paise, cents). */
import { formatMoney, type Currency } from './plans';

/** A coupon's rules, as the API takes and returns them. */
export interface CouponSettings {
  discount_type: 'percent' | 'amount';
  percent_off: number | null;
  /** Cap on a percent discount ("10% up to ₹50"); null = no cap. */
  max_discount: number | null;
  amount_off: number | null;
  /** Every coupon is in one currency and only works on orders in that currency. */
  currency: Currency;
  /** Empty = every plan. */
  applies_to_plan_ids: number[];
  /** Total uses across everyone; null = unlimited. */
  max_redemptions: number | null;
  /** Uses per organization (each is billed separately), one order each; 1 by default. */
  max_per_customer: number;
  /** Only organizations that have never bought a plan. */
  new_customers_only: boolean;
  /** ISO time of the last moment it works; null = no end. */
  expires_at: string | null;
}

/** One use of a coupon, with the discount it got. */
export interface Redemption {
  id: number;
  org_id: number | null;
  user_email: string | null;
  subscription_id: number | null;
  redeemed_at: string | null;
  currency: Currency;
  interval: string;
  list_amount: number;
  amount_after: number;
}

/** A coupon as GET /platform/coupons(/id) returns it. */
export interface Coupon extends CouponSettings {
  id: number;
  code: string;
  name: string;
  status: 'active' | 'inactive';
  /** Uses held right now (unpaid orders included). */
  redemptions: number;
  /** The accounts allowed to use it; empty = anyone. */
  allowed_users: { id: number; email: string }[];
  redemption_list?: Redemption[];
}

/** The discount in words: "15% off", "10% off, up to ₹50", "₹500 off". */
export function discountLabel(c: Pick<CouponSettings, 'discount_type' | 'percent_off' | 'max_discount' | 'amount_off' | 'currency'>): string {
  if (c.discount_type === 'percent') {
    return `${c.percent_off}% off${c.max_discount ? `, up to ${formatMoney(c.max_discount, c.currency)}` : ''}`;
  }
  return `${formatMoney(c.amount_off ?? 0, c.currency)} off`;
}

/** The last day a coupon works, as YYYY-MM-DD in India time (what the date field shows). */
export function lastDayIST(iso: string | null): string {
  return iso ? new Date(iso).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' }) : '';
}

/** The end of a YYYY-MM-DD day in India time, as sent to the API (coupons stop working after it). */
export function endOfDayIST(date: string): string | null {
  return date ? `${date}T23:59:59+05:30` : null;
}
