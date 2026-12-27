/** Plan editor types and money helpers. Amounts are minor units (paise, cents). */

export type Interval = 'month' | 'quarter' | 'year';
export type Currency = 'inr' | 'usd';
export type PriceGrid = Partial<Record<Currency, Partial<Record<Interval, number>>>>;

export interface PlanCatalog {
  limits: { key: string; label: string; default: number | null }[];
  features: { key: string; label: string }[];
  intervals: Interval[];
  currencies: Currency[];
  gst_rate_percent: number;
}

export interface PlanVersion {
  id: number;
  version: number;
  status: 'draft' | 'published';
  current: boolean;
  published_at: string | null;
  trial_days: number;
  limits: Record<string, number | null>;
  features: Record<string, boolean>;
  prices: PriceGrid;
  subscriptions: number;
  locked: boolean;
}

export interface Plan {
  id: number;
  code: string;
  name: string;
  audience: 'developer' | 'personal';
  status: 'draft' | 'active' | 'inactive';
  visibility: 'public' | 'private';
  allowed_emails: string[];
  current_version_id: number | null;
  subscriptions: number;
  prices?: PriceGrid;
  versions?: PlanVersion[];
}

export const INTERVAL_LABEL: Record<Interval, string> = { month: 'Monthly', quarter: 'Quarterly', year: 'Yearly' };

/** "2499" or "24.99" -> minor units; blank -> null (not sold); anything else -> NaN. */
export function toMinor(text: string): number | null {
  const t = text.trim().replace(/,/g, '');
  if (t === '') return null;
  return /^\d+(\.\d{1,2})?$/.test(t) ? Math.round(Number(t) * 100) : NaN;
}

/** Minor units to the text shown in a price field ("499" or "499.50"); blank for no price. */
export function fromMinor(minor: number | null | undefined): string {
  if (minor === null || minor === undefined) return '';
  return minor % 100 === 0 ? String(minor / 100) : (minor / 100).toFixed(2);
}

/** Minor units as money in the currency's locale (₹ for INR, $ for USD). */
export function formatMoney(minor: number, currency: Currency): string {
  return new Intl.NumberFormat(currency === 'inr' ? 'en-IN' : 'en-US', {
    style: 'currency', currency: currency.toUpperCase(), maximumFractionDigits: minor % 100 === 0 ? 0 : 2,
  }).format(minor / 100);
}

/** Same rounding as the server's gst_split: base rounds half up, base + GST = the price. */
export function gstSplit(inclusive: number, ratePercent: number): { base: number; gst: number } {
  const base = Math.round((inclusive * 100) / (100 + ratePercent));
  return { base, gst: inclusive - base };
}
