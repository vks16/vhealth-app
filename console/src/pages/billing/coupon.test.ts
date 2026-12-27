import { describe, expect, it } from 'vitest';
import { applyCoupon } from './BillingPage';

const percent = (p: number, cap: number | null = null) => ({ discount_type: 'percent' as const, percent_off: p, max_discount: cap, amount_off: null });

describe('applyCoupon', () => {
  it('matches the server (tests/test_coupons.py::test_discount_rounding_and_cap)', () => {
    expect(applyCoupon(249900, percent(15))).toBe(212415);
    expect(applyCoupon(999, percent(50))).toBe(500);
    expect(applyCoupon(249900, percent(100))).toBe(0);
    expect(applyCoupon(100000, percent(10, 5000))).toBe(95000); // 10% = ₹100, capped at ₹50
    expect(applyCoupon(30000, percent(10, 5000))).toBe(27000); // under the cap
    expect(applyCoupon(500, { discount_type: 'amount', percent_off: null, max_discount: null, amount_off: 800 })).toBe(0);
  });
});
