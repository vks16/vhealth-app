import { useState } from 'react';
import { apiFetch } from '@shared/lib/api';
import { useAuth } from '@shared/lib/auth';
import { Callout } from '@shared/components/ui';

/** Shown until the email is verified: organizations need a confirmed address. */
export function VerifyEmailBanner() {
  const { user, refreshUser } = useAuth();
  const [state, setState] = useState<'idle' | 'sending' | 'sent' | 'error'>('idle');
  const [message, setMessage] = useState('');

  if (!user || user.email_verified) return null;

  const resend = async () => {
    setState('sending');
    try {
      await apiFetch('/api/v1/account/resend-verification', { method: 'POST' });
      setState('sent');
    } catch (err) {
      setState('error');
      setMessage(err instanceof Error ? err.message : 'Could not send the email');
    }
  };

  return (
    <Callout
      tone="warning"
      className="mb-6"
      title="Verify your email address"
      action={
        <>
          <button type="button" className="min-h-11 font-medium underline sm:min-h-0" onClick={resend} disabled={state === 'sending'}>
            {state === 'sending' ? 'Sending…' : 'Resend email'}
          </button>
          <button type="button" className="min-h-11 font-medium underline sm:min-h-0" onClick={() => refreshUser()}>
            I've verified
          </button>
        </>
      }
    >
      You need a confirmed address to create organizations and accept invites. We sent a link to{' '}
      <span className="font-medium">{user.email}</span>.
      {state === 'sent' && <span className="block mt-1">Sent. Check your inbox.</span>}
      {state === 'error' && <span className="block mt-1">{message}</span>}
    </Callout>
  );
}
