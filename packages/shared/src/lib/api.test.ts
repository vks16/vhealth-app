import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError, REFRESH_TOKEN_KEY, apiFetch, getAccessToken, getStoredRefreshToken, onMaintenance, refreshSession,
  setAccessToken, setCsrfToken,
} from './api';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

function mockFetch(...responses: Response[]) {
  const fn = vi.fn<typeof fetch>();
  for (const r of responses) fn.mockResolvedValueOnce(r);
  vi.stubGlobal('fetch', fn);
  return fn;
}

const headersOf = (fn: ReturnType<typeof mockFetch>, call: number) =>
  fn.mock.calls[call][1]?.headers as Record<string, string>;
const bodyOf = (fn: ReturnType<typeof mockFetch>, call: number) =>
  JSON.parse(String(fn.mock.calls[call][1]?.body));

let store: Map<string, string>;

beforeEach(() => {
  store = new Map();
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  setAccessToken(null);
});

describe('apiFetch', () => {
  it('lets the browser set the multipart Content-Type for FormData uploads', async () => {
    const fn = mockFetch(json(200, {}));
    setCsrfToken('csrf-1');
    const form = new FormData();
    form.set('transaction_id', '123');
    await apiFetch('/upload', { method: 'POST', body: form });
    expect(headersOf(fn, 0)['Content-Type']).toBeUndefined();
    expect(headersOf(fn, 0)['X-CSRF-Token']).toBe('csrf-1');
    setCsrfToken('');
  });

  it('reports a 503 maintenance answer (with the note) to maintenance listeners', async () => {
    mockFetch(
      json(503, { error: { code: 'maintenance', message: 'Down for maintenance', details: { note: 'Back at 6 PM IST' } } }),
      json(503, { error: { code: 'service_unavailable', message: 'Other outage', details: {} } }),
    );
    const notes: (string | null)[] = [];
    const stop = onMaintenance(note => notes.push(note));

    await expect(apiFetch('/api/v1/meals')).rejects.toMatchObject({ status: 503, code: 'maintenance' });
    await expect(apiFetch('/api/v1/meals')).rejects.toMatchObject({ status: 503, code: 'service_unavailable' });
    stop();
    expect(notes).toEqual(['Back at 6 PM IST']);
  });

  it('sends bearer and CSRF headers with cookies included', async () => {
    const fetchMock = mockFetch(json(200, { ok: true }));
    setAccessToken('tok-1');
    setCsrfToken('csrf-1');

    await expect(apiFetch('/api/v1/auth/me')).resolves.toEqual({ ok: true });
    expect(headersOf(fetchMock, 0)).toMatchObject({ Authorization: 'Bearer tok-1', 'X-CSRF-Token': 'csrf-1' });
    expect(fetchMock.mock.calls[0][1]?.credentials).toBe('include');
  });

  it('refreshes with the stored token on 401, stores the rotated token and retries', async () => {
    store.set(REFRESH_TOKEN_KEY, 'refresh-1');
    const fetchMock = mockFetch(
      json(401, {}),
      json(200, { access_token: 'tok-2', refresh_token: 'refresh-2' }),
      json(200, { id: 7 }),
    );
    setAccessToken('expired');

    await expect(apiFetch('/api/v1/auth/me')).resolves.toEqual({ id: 7 });
    expect(String(fetchMock.mock.calls[1][0])).toMatch(/\/api\/v1\/auth\/refresh$/);
    expect(bodyOf(fetchMock, 1)).toEqual({ refresh_token: 'refresh-1' });
    expect(headersOf(fetchMock, 2).Authorization).toBe('Bearer tok-2');
    expect(getAccessToken()).toBe('tok-2');
    expect(getStoredRefreshToken()).toBe('refresh-2');
  });

  it('reports session_expired without calling refresh when no token is stored', async () => {
    const fetchMock = mockFetch(json(401, {}));

    await expect(apiFetch('/api/v1/auth/me')).rejects.toMatchObject({ status: 401, code: 'session_expired' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('drops a rejected refresh token and reports session_expired', async () => {
    store.set(REFRESH_TOKEN_KEY, 'revoked');
    mockFetch(json(401, {}), json(401, {}));
    setAccessToken('expired');

    await expect(apiFetch('/api/v1/auth/me')).rejects.toMatchObject({ status: 401, code: 'session_expired' });
    expect(getAccessToken()).toBeNull();
    expect(getStoredRefreshToken()).toBeNull();
  });

  it('keeps the refresh token when the refresh request fails on the network', async () => {
    store.set(REFRESH_TOKEN_KEY, 'refresh-1');
    const fn = vi.fn<typeof fetch>().mockRejectedValueOnce(new TypeError('offline'));
    vi.stubGlobal('fetch', fn);

    await expect(refreshSession()).resolves.toBe(false);
    expect(getStoredRefreshToken()).toBe('refresh-1');
  });

  it('spends the refresh token once when requests fail together', async () => {
    store.set(REFRESH_TOKEN_KEY, 'refresh-1');
    const fn = vi.fn<typeof fetch>(async (input) => {
      const url = String(input);
      if (url.endsWith('/auth/refresh')) return json(200, { access_token: 'tok-2', refresh_token: 'refresh-2' });
      return getAccessToken() === 'tok-2' ? json(200, { url }) : json(401, {});
    });
    vi.stubGlobal('fetch', fn);

    await Promise.all([apiFetch('/a'), apiFetch('/b'), apiFetch('/c')]);
    const refreshCalls = fn.mock.calls.filter(([u]) => String(u).endsWith('/auth/refresh'));
    expect(refreshCalls).toHaveLength(1);
  });

  it('returns undefined for 204 No Content', async () => {
    setAccessToken('tok-1');
    mockFetch(new Response(null, { status: 204 }));
    await expect(apiFetch('/api/v1/auth/logout', { method: 'POST' })).resolves.toBeUndefined();
  });

  it('shows the first field error for validation failures', async () => {
    mockFetch(json(422, { error: { code: 'validation_error', message: 'Request validation failed', details: {
      errors: [{ loc: ['body', 'redirect_uris'], msg: 'Value error, Redirect URI must use https' }],
    } } }));
    await expect(apiFetch('/x', { method: 'POST' })).rejects.toMatchObject({ status: 422, message: 'Redirect URI must use https' });
  });

  it('surfaces the API error code and message', async () => {
    mockFetch(json(403, { error: { code: 'premium_required', message: 'Upgrade to Premium' } }));

    const err = await apiFetch('/api/v1/meals/log-text').catch(e => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 403, code: 'premium_required', message: 'Upgrade to Premium' });
  });
});
