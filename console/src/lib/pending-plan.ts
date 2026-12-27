/**
 * The plan someone picked on the website's pricing page, carried through signup.
 *
 * The pricing page links to `/signup?choose=<plan code>&interval=<month|quarter|year>`. We keep the
 * choice in this browser until an organization exists to buy it for; then the console starts the
 * checkout and opens the order page. Stored per browser only, so it is a convenience, never required.
 */

/** A plan picked on the pricing page. */
export interface PendingPlan {
  plan: string;
  interval: 'month' | 'quarter' | 'year';
}

const KEY = 'vh-pending-plan';
const INTERVALS = ['month', 'quarter', 'year'];

/** Remember `?choose=&interval=` from the URL the console was opened with (call once at startup). */
export function capturePendingPlan(search: string): void {
  const params = new URLSearchParams(search);
  const plan = params.get('choose');
  if (!plan || !/^[a-z0-9_]{1,32}$/.test(plan)) return;
  const interval = INTERVALS.includes(params.get('interval') ?? '') ? params.get('interval') : 'month';
  try {
    localStorage.setItem(KEY, JSON.stringify({ plan, interval }));
  } catch { /* storage blocked: the visitor just picks the plan again on Billing */ }
}

/** The remembered plan, or null. */
export function readPendingPlan(): PendingPlan | null {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) ?? 'null');
    return value && typeof value.plan === 'string' && INTERVALS.includes(value.interval) ? value : null;
  } catch {
    return null;
  }
}

/** Forget the remembered plan (bought, or the visitor said "not now"). */
export function clearPendingPlan(): void {
  try { localStorage.removeItem(KEY); } catch { /* nothing to clear */ }
}
