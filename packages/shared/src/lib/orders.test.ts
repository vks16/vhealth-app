import { describe, expect, it } from 'vitest';
import { couponTerms, money } from './orders';

describe('order helpers', () => {
  it('shows amounts to the paisa or cent', () => {
    expect(money(212415, 'inr')).toBe('₹2,124.15');
    expect(money(249900, 'inr')).toBe('₹2,499.00');
    expect(money(2900, 'usd')).toBe('$29.00');
  });

  it('describes coupon terms', () => {
    const base = { code: 'X', percent_off: null, amount_off: null, max_discount: null };
    expect(couponTerms({ ...base, discount_type: 'percent', percent_off: 15 }, 'inr')).toBe('15% off');
    expect(couponTerms({ ...base, discount_type: 'percent', percent_off: 10, max_discount: 5000 }, 'inr')).toBe('10% off, up to ₹50.00');
    expect(couponTerms({ ...base, discount_type: 'amount', amount_off: 50000 }, 'inr')).toBe('₹500.00 off');
  });
});
