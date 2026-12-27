export const API_BASE = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000';

/** localStorage key for the console's refresh token (rotated on every refresh). */
export const REFRESH_TOKEN_KEY = 'vh-refresh';

let accessToken: string | null = null;
let csrfToken: string | null = null;

/** Set the in-memory access token sent as `Authorization: Bearer` (null signs out). */
export function setAccessToken(token: string | null) {
  accessToken = token;
}

/** The current access token, or null when signed out. */
export function getAccessToken() {
  return accessToken;
}

/** Set the CSRF token sent as `X-CSRF-Token` on every request. */
export function setCsrfToken(token: string) {
  csrfToken = token;
}

/** The refresh token saved in this browser, or null (also when storage is blocked). */
export function getStoredRefreshToken(): string | null {
  try {
    return localStorage.getItem(REFRESH_TOKEN_KEY);
  } catch {
    return null;
  }
}

/** Save or clear the refresh token in this browser (ignored when storage is blocked). */
export function setStoredRefreshToken(token: string | null) {
  try {
    if (token) localStorage.setItem(REFRESH_TOKEN_KEY, token);
    else localStorage.removeItem(REFRESH_TOKEN_KEY);
  } catch {
    /* storage unavailable (private mode, blocked): session lasts until reload */
  }
}

function buildHeaders(extra?: Record<string, string>, form = false): Record<string, string> {
  // A FormData body (file upload) needs the browser to set the multipart Content-Type with its boundary.
  const h: Record<string, string> = { ...(form ? {} : { 'Content-Type': 'application/json' }), ...extra };
  if (accessToken) h['Authorization'] = `Bearer ${accessToken}`;
  if (csrfToken) h['X-CSRF-Token'] = csrfToken;
  return h;
}

/** An API error: HTTP status, the server's error code and message, and details (the server's `{error: {...}}` envelope). */
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

type MaintenanceListener = (note: string | null) => void;
const maintenanceListeners = new Set<MaintenanceListener>();

/** Called when the API answers 503 `maintenance` (maintenance mode turned on meanwhile). */
export function onMaintenance(listener: MaintenanceListener): () => void {
  maintenanceListeners.add(listener);
  return () => {
    maintenanceListeners.delete(listener);
  };
}

let refreshInFlight: Promise<boolean> | null = null;

/**
 * Exchange the stored refresh token for a new access token.
 *
 * The server revokes a refresh token when it issues the next one, so it must
 * never be spent twice: concurrent callers in a tab share one request, and a
 * Web Lock makes tabs take turns, each reading the latest token from storage.
 */
export function refreshSession(): Promise<boolean> {
  if (!refreshInFlight) {
    refreshInFlight = withRefreshLock(doRefresh).finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

async function withRefreshLock(fn: () => Promise<boolean>): Promise<boolean> {
  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined;
  if (!locks) return fn();
  return await locks.request('vh-refresh', fn);
}

async function doRefresh(): Promise<boolean> {
  const token = getStoredRefreshToken();
  if (!token) return false;
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/v1/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: token }),
    });
  } catch {
    return false; // network error: keep the token and try again later
  }
  if (!res.ok) {
    // Drop a rejected token, unless another tab already replaced it.
    if (res.status === 401 && getStoredRefreshToken() === token) setStoredRefreshToken(null);
    return false;
  }
  const data = await res.json();
  setAccessToken(data.access_token);
  setStoredRefreshToken(data.refresh_token);
  return true;
}

async function parseError(res: Response): Promise<ApiError> {
  const err = await res.json().catch(() => ({}));
  const code = err?.error?.code || 'api_error';
  let message = err?.error?.message || `API error: ${res.status}`;
  // Validation errors: surface the first field problem instead of "Request validation failed".
  const first = err?.error?.details?.errors?.[0];
  if (code === 'validation_error' && typeof first?.msg === 'string') {
    message = first.msg.replace(/^Value error, /, '');
  }
  return new ApiError(res.status, code, message, err?.error?.details || {});
}

/** Call the API with the session's tokens. Refreshes the session once on a 401, announces maintenance to listeners, and throws ApiError for any non-2xx reply. */
export async function apiFetch<T = unknown>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const res = await apiResponse(path, options);
  if (res.status === 204) return undefined as T;
  return res.json();
}

/**
 * Download a file the API serves only to signed-in callers (e.g. an invoice PDF) and save it as `filename`.
 * A plain link can't send the access token, so the file is fetched and handed to the browser as a blob.
 */
export async function apiDownload(path: string, filename: string): Promise<void> {
  const blob = await (await apiResponse(path)).blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

/** The successful Response for a request (see {@link apiFetch} for refresh, maintenance and errors). */
async function apiResponse(path: string, options: RequestInit = {}): Promise<Response> {
  const send = () =>
    fetch(`${API_BASE}${path}`, {
      ...options,
      headers: buildHeaders(options.headers as Record<string, string> | undefined, options.body instanceof FormData),
      credentials: 'include',
    });

  let res = await send();

  if (res.status === 401 && !path.includes('/login')) {
    if (!(await refreshSession())) {
      setAccessToken(null);
      throw new ApiError(401, 'session_expired', 'Session expired');
    }
    res = await send();
  }

  if (!res.ok) {
    const error = await parseError(res);
    if (error.code === 'maintenance') {
      const note = typeof error.details.note === 'string' ? error.details.note : null;
      maintenanceListeners.forEach(listener => listener(note));
    }
    throw error;
  }
  return res;
}
