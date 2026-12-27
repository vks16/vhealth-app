import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { apiFetch } from '@shared/lib/api';
import { useAuth } from '@shared/lib/auth';
import { Button, EmptyState } from '@shared/components/ui';
import { Users } from 'lucide-react';

/** /invite?token=…: accept an organization invite (sign-in happens first via RootLayout). */
export function InvitePage() {
  const [params] = useSearchParams();
  const token = params.get('token') || '';
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user } = useAuth();

  const accept = useMutation({
    mutationFn: () =>
      apiFetch<{ org_id: number; role: string }>('/api/v1/developer/organizations/invites/accept', {
        method: 'POST',
        body: JSON.stringify({ token }),
      }),
    onSuccess: (member) => {
      queryClient.invalidateQueries({ queryKey: ['orgs'] });
      navigate(`/orgs/${member.org_id}`, { replace: true });
    },
  });

  if (!token) {
    return <EmptyState icon={<Users size={40} />} title="Invalid invite link" description="This link has no invite token. Ask for a new invite." />;
  }

  return (
    <div className="max-w-md">
      <h1 className="mb-2 text-xl font-semibold tracking-heading">Join an organization</h1>
      <p className="text-sm text-[var(--muted)] mb-6">
        You were invited to a Vhealth organization. Accept to join it as <span className="font-medium">{user?.email}</span>.
      </p>
      {accept.error && <p role="alert" className="text-sm text-[var(--danger-fg)] mb-4">{(accept.error as Error).message}</p>}
      <Button onClick={() => accept.mutate()} disabled={accept.isPending}>
        {accept.isPending ? 'Joining…' : 'Accept invite'}
      </Button>
    </div>
  );
}
