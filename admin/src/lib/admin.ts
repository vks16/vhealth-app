import { useEffect, useState } from 'react';

/** A date in India time, e.g. "2/12/2026"; "—" when missing. */
export const shortDate = (iso: string | null | undefined) =>
  (iso ? new Date(iso).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata' }) : '—');

/** A date and time in India time; "—" when missing. */
export const dateTime = (iso: string | null | undefined) =>
  (iso ? new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) : '—');

/** `value` once it has stopped changing for `ms` (search boxes). */
export function useDebounced<T>(value: T, ms = 250): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return settled;
}

/** A page of a list API: `{items, total}`. */
export interface Page<T> {
  items: T[];
  total: number;
}

/** An order as GET /platform/billing/orders lists it (from its snapshot). */
export interface OrderRow {
  id: number;
  status: import('@shared/lib/orders').OrderStatus;
  method_label: string;
  amount: number;
  currency: 'inr' | 'usd';
  interval: string;
  owner_type: string;
  owner_id: number;
  owner_name: string | null;
  buyer_email: string | null;
  plan_name: string | null;
  coupon: string | null;
  ticket_id: number | null;
  renews_subscription_id: number | null;
  created_at: string | null;
  paid_at: string | null;
}

/** Where an order opens: its payment ticket (with the proof) when there is one, else its own page. */
export const orderLink = (o: { id: number; ticket_id: number | null }) => (o.ticket_id ? `/tickets/${o.ticket_id}` : `/payments/${o.id}`);
