import { useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '@shared/lib/auth';
import { API_BASE } from '@shared/lib/api';
import { Button, Field, FormError, Input } from '@shared/components/ui';

/** Console sign-in with email and password (forgot password goes to the hosted account page). */
export function LoginPage() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const { login } = useAuth();
  const { search } = useLocation();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign in failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <h1 className="text-xl font-semibold tracking-heading">Sign in</h1>
      <p className="mt-1 mb-6 text-sm text-[var(--muted)]">Welcome back to the developer console.</p>
      <form onSubmit={handleSubmit} className="space-y-4">
        <Field label="Email">
          <Input type="email" autoComplete="email" placeholder="you@company.com" value={email} onChange={e => setEmail(e.target.value)} required />
        </Field>
        <Field label="Password">
          <Input type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required />
        </Field>
        <FormError>{error}</FormError>
        <Button type="submit" className="w-full" disabled={loading}>
          {loading ? 'Signing in…' : 'Sign in'}
        </Button>
      </form>
      <p className="text-sm text-[var(--muted)] mt-4 text-center">
        <a href={`${API_BASE}/account/forgot-password`} className="text-[var(--accent)]">Forgot password?</a>
        <span className="mx-2">·</span>
        Don't have an account? <Link to={`/signup${search}`} className="text-[var(--accent)]">Sign up</Link>
      </p>
    </div>
  );
}
