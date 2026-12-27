import { describe, expect, it } from 'vitest';
import { discountLabel, endOfDayIST, lastDayIST } from './coupons';

describe('coupon labels', () => {
  it('describes percent, capped percent and fixed discounts in the coupon currency', () => {
    const base = { percent_off: null, max_discount: null, amount_off: null } as const;
    expect(discountLabel({ ...base, discount_type: 'percent', percent_off: 15, currency: 'inr' })).toBe('15% off');
    expect(discountLabel({ ...base, discount_type: 'percent', percent_off: 10, max_discount: 5000, currency: 'inr' })).toBe('10% off, up to ₹50');
    expect(discountLabel({ ...base, discount_type: 'amount', amount_off: 50000, currency: 'inr' })).toBe('₹500 off');
    expect(discountLabel({ ...base, discount_type: 'amount', amount_off: 499, currency: 'usd' })).toBe('$4.99 off');
  });

  it('uses India time for the last day', () => {
    expect(endOfDayIST('2026-12-31')).toBe('2026-12-31T23:59:59+05:30');
    expect(endOfDayIST('')).toBeNull();
    expect(lastDayIST('2026-12-31T18:29:59Z')).toBe('2026-12-31');  // 23:59 IST
    expect(lastDayIST('2026-12-31T18:30:00Z')).toBe('2027-01-01');
  });
});
