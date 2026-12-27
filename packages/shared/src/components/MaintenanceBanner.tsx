import type { ReactNode } from 'react';
import { Callout } from './ui';

/** Admins keep working during maintenance; this reminds them it's on. `action` links to the switch. */
export function MaintenanceBanner({ note, action }: { note: string | null; action?: ReactNode }) {
  return (
    <Callout tone="warning" title="Maintenance mode is on." action={action} className="mb-6">
      Only admins can use the console and the API.{note && <> Note: {note}</>}
    </Callout>
  );
}
