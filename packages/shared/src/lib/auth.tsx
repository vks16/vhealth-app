import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import {
  REFRESH_TOKEN_KEY, apiFetch, getAccessToken, getStoredRefreshToken, refreshSession, setAccessToken,
  setStoredRefreshToken,
} from './api';

export interface AuthUser {
  id: number;
  email: string;
  full_name: string;
  plan_tier: string;
  is_admin: boolean;
  email_verified: boolean;
}

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  /** Re-read the user (e.g. after verifying the email in another tab). */
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** Holds the signed-in user for the app: restores the session on load and provides login, logout and refreshUser through `useAuth`. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchMe = useCallback(async () => {
    // Nothing to restore: skip the request (and its 401) for signed-out visitors.
    if (!getAccessToken() && !getStoredRefreshToken()) {
      setUser(null);
      setLoading(false);
      return;
    }
    // After a reload only the refresh token survives: renew first instead of
    // letting /auth/me fail with a 401 and retry.
    if (!getAccessToken() && !(await refreshSession())) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      const data = await apiFetch<AuthUser>('/api/v1/auth/me');
      setUser(data);
    } catch {
      setUser(null);
      setAccessToken(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchMe(); }, [fetchMe]);

  // Signing out in another tab removes the stored refresh token: follow it here.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === REFRESH_TOKEN_KEY && e.newValue === null) {
        setAccessToken(null);
        setUser(null);
      }
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const data = await apiFetch<{ access_token: string; refresh_token: string }>('/api/v1/account/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
    setAccessToken(data.access_token);
    setStoredRefreshToken(data.refresh_token);
    await fetchMe();
  }, [fetchMe]);

  const logout = useCallback(() => {
    const refreshToken = getStoredRefreshToken();
    if (refreshToken && getAccessToken()) {
      // Best effort: revoke server-side so the stored token is useless if copied.
      apiFetch('/api/v1/auth/logout', {
        method: 'POST',
        body: JSON.stringify({ refresh_token: refreshToken }),
      }).catch(() => {});
    }
    setStoredRefreshToken(null);
    setAccessToken(null);
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, refreshUser: fetchMe }}>
      {children}
    </AuthContext.Provider>
  );
}

/** The signed-in user, loading state, login, logout and refreshUser. Must be used inside AuthProvider. */
export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
