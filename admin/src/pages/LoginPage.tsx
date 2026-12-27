import { useState } from 'react';
import { useAuth } from '@shared/lib/auth';
import { API_BASE } from '@shared/lib/api';
import { useMaintenanceStatus } from '@shared/lib/maintenance';
import { Button, Callout, Field, FormError, Input } from '@shared/components/ui';

/** Admin sign-in. No sign-up here: platform admins are existing accounts with is_admin. */
export function LoginPage() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const { login } = useAuth();
  const maintenance = useMaintenanceStatus();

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
      <p className="mt-1 mb-6 text-sm text-[var(--muted)]">Platform administration, for admin accounts only.</p>
      {maintenance.data?.maintenance && (
        <Callout tone="info" className="mb-6">Maintenance mode is on. Admins can still sign in.</Callout>
      )}
      <form onSubmit={handleSubmit} className="space-y-4">
        <Field label="Email">
          <Input type="email" autoComplete="username" value={email} onChange={e => setEmail(e.target.value)} required />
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
      </p>
    </div>
  );
}
