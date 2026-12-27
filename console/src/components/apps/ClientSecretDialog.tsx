import { useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { Button, Dialog } from '@shared/components/ui';

export interface RevealedSecret {
  appName: string;
  clientId: string;
  secret: string;
}

/** Shows a client secret once (create / rotate responses are the only place it appears). */
export function ClientSecretDialog({ revealed, onClose }: { revealed: RevealedSecret | null; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <Dialog
      open={revealed !== null}
      onOpenChange={open => { if (!open) { setCopied(false); onClose(); } }}
      title="Save your client secret"
      description="This is the only time the secret is shown. Store it somewhere safe; if you lose it, rotate the secret to get a new one."
    >
      {revealed && (
        <div className="space-y-4">
          <div>
            <p className="text-xs text-[var(--muted)] mb-1">{revealed.appName} · client ID</p>
            <code className="block text-xs bg-[var(--bg)] px-2 py-1.5 rounded border border-[var(--border)] break-all">{revealed.clientId}</code>
          </div>
          <div>
            <p className="text-xs text-[var(--muted)] mb-1">Client secret</p>
            <div className="flex items-center gap-2">
              <code data-testid="client-secret" className="flex-1 text-xs bg-[var(--bg)] px-2 py-1.5 rounded border border-[var(--border)] break-all">{revealed.secret}</code>
              <Button
                variant="secondary"
                size="sm"
                type="button"
                aria-label="Copy client secret"
                onClick={() => { navigator.clipboard?.writeText(revealed.secret); setCopied(true); }}
              >
                {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
              </Button>
            </div>
          </div>
          <div className="flex justify-end">
            <Button type="button" onClick={() => { setCopied(false); onClose(); }}>Done</Button>
          </div>
        </div>
      )}
    </Dialog>
  );
}
