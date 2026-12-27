import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { apiFetch } from '@shared/lib/api';
import { readPendingPlan } from '@/lib/pending-plan';
import { Button, Field, FormError, Input } from '@shared/components/ui';

/** Console signup; mentions the plan chosen on the pricing page, which is bought after the organization is created. */
export function SignupPage() {
  const pending = readPendingPlan(); // chosen on the website's pricing page
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const navigate = useNavigate();
  const { search } = useLocation();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      await apiFetch('/api/v1/account/signup', {
        method: 'POST',
        body: JSON.stringify({ email, password, full_name: fullName }),
      });
      navigate(`/login${search}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign up failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <h1 className="text-xl font-semibold tracking-heading">Create account</h1>
      <p className="mt-1 mb-6 text-sm text-[var(--muted)]">
        {pending
          ? `Next, you'll create your organization and pay for the ${pending.plan} plan you chose.`
          : 'Build on the Vhealth API.'}
      </p>
      <form onSubmit={handleSubmit} className="space-y-4">
        <Field label="Full name">
          <Input autoComplete="name" value={fullName} onChange={e => setFullName(e.target.value)} required />
        </Field>
        <Field label="Email">
          <Input type="email" autoComplete="email" placeholder="you@company.com" value={email} onChange={e => setEmail(e.target.value)} required />
        </Field>
        <Field label="Password">
          <Input type="password" autoComplete="new-password" value={password} onChange={e => setPassword(e.target.value)} required />
        </Field>
        <FormError>{error}</FormError>
        <Button type="submit" className="w-full" disabled={loading}>
          {loading ? 'Creating account…' : 'Create account'}
        </Button>
      </form>
      <p className="text-sm text-[var(--muted)] mt-4 text-center">
        Already have an account? <Link to={`/login${search}`} className="text-[var(--accent)]">Sign in</Link>
      </p>
    </div>
  );
}
