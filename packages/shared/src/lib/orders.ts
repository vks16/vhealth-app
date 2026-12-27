/** Orders as the API returns them. Amounts are minor units (paise, cents). */
import type { Tone } from '@shared/components/ui/Badge';

export type OrderStatus = 'pending' | 'awaiting_approval' | 'paid' | 'payment_failed' | 'canceled';
/**
 * One way to pay an order, exactly as a payment plugin describes it (server/app/payments).
 * The console renders these generically, so a new plugin needs no frontend change.
 */
export interface PayOption {
  /** Plugin key, sent back when paying (e.g. "upi"). */
  key: string;
  /** Name customers see (e.g. "UPI"). */
  label: string;
  /** manual: pay us directly, then "I have paid"; hosted: a provider page confirms by itself. */
  kind: 'manual' | 'hosted';
  /** Label of the transaction-ID field in "I have paid" (manual methods). */
  reference_label: string;
  instructions?: string;
  /** Image data URI (e.g. a UPI QR code) with its alt text. */
  qr?: string;
  qr_alt?: string;
  /** Values the customer may want to copy (e.g. the UPI ID). */
  copy?: { label: string; value: string }[];
  /** A link to open (e.g. PayPal with the amount); mobile_only links show on phones only. */
  link?: { url: string; label: string; mobile_only?: boolean };
}

export interface OrderCoupon {
  code: string;
  discount_type: 'percent' | 'amount';
  percent_off: number | null;
  amount_off: number | null;
  /** Cap on a percent discount, minor units; null = no cap. */
  max_discount: number | null;
}

export interface Order {
  id: number;
  status: OrderStatus;
  /** Payment method key ("upi", "razorpay", "coupon" for free orders), and its display name. */
  method: string | null;
  method_label: string;
  currency: string;
  interval: string;
  list_amount: number;
  amount: number;
  ticket_id: number | null;
  subscription_id: number | null;
  /** Set on a renewal: the subscription it extends by one period when paid. */
  renews_subscription_id: number | null;
  decision_note: string | null;
  created_at: string | null;
  paid_at: string | null;
  decided_at: string | null;
  decided_by?: string | null;
  has_screenshot: boolean;
  snapshot: {
    plan: { code: string; name: string; version: number };
    discount: number;
    gst: { rate_percent: number; base: number; gst: number } | null;
    coupon: OrderCoupon | null;
    buyer: { email: string; name: string | null };
    owner: { type: string; id: number; name: string; billing_country: string | null };
    /** Renewals: the subscription and the end date it had when the order was made. */
    renewal?: { subscription_id: number; period_end: string | null } | null;
  };
  payment: {
    transaction_id?: string;
    amount?: number;
    paid_at?: string;
    payer_name?: string;
    note?: string;
    submitted_by?: string;
    payment_id?: string;
  };
  /** While pending: billing details still needed for the invoice; paying is refused until this is empty. */
  billing_missing?: string[];
  /** While pending: how it can be paid, and whether "I have paid" needs a screenshot. */
  pay?: {
    methods: PayOption[];
    proof_upload: boolean;
  };
}

export const STATUS_LABEL: Record<OrderStatus, string> = {
  pending: 'Waiting for payment',
  awaiting_approval: 'Payment being checked',
  paid: 'Paid',
  payment_failed: 'Payment not accepted',
  canceled: 'Canceled',
};

export const STATUS_TONE: Record<OrderStatus, Tone> = {
  pending: 'warning', awaiting_approval: 'info', paid: 'success', payment_failed: 'danger', canceled: 'default',
};

/** "₹2,124.15", "$29.00": always two decimals, so it matches what the customer paid to the paisa. */
export function money(minor: number, currency: string): string {
  return new Intl.NumberFormat(currency === 'inr' ? 'en-IN' : 'en-US', {
    style: 'currency', currency: currency.toUpperCase(),
  }).format(minor / 100);
}

/** A coupon's discount in words: "15% off", "10% off, up to ₹50.00", "₹500.00 off". */
export function couponTerms(c: OrderCoupon, currency: string): string {
  if (c.discount_type === 'percent') {
    return `${c.percent_off}% off${c.max_discount ? `, up to ${money(c.max_discount, currency)}` : ''}`;
  }
  return `${money(c.amount_off ?? 0, currency)} off`;
}
