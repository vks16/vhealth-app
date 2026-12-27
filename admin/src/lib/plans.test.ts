import { describe, expect, it } from 'vitest';
import { fromMinor, gstSplit, toMinor } from './plans';

describe('plan money helpers', () => {
  it('matches the server GST split (tests/test_plan_editor.py)', () => {
    expect(gstSplit(249900, 18)).toEqual({ base: 211780, gst: 38120 });
    expect(gstSplit(118, 18)).toEqual({ base: 100, gst: 18 });
    for (const amount of [0, 1, 99, 100, 899900, 12345678]) {
      const { base, gst } = gstSplit(amount, 18);
      expect(base + gst).toBe(amount);
    }
  });

  it('reads blank as not sold, 0 as free, and rejects junk', () => {
    expect(toMinor('')).toBeNull();
    expect(toMinor('0')).toBe(0);
    expect(toMinor('2,499')).toBe(249900);
    expect(toMinor('24.99')).toBe(2499);
    expect(toMinor('24.999')).toBeNaN();
    expect(toMinor('-5')).toBeNaN();
    expect(fromMinor(249900)).toBe('2499');
    expect(fromMinor(2499)).toBe('24.99');
    expect(fromMinor(undefined)).toBe('');
  });
});
