/** Support tickets as the API returns them, shared by the console and admin ticket pages. */
import type { Tone } from '@shared/components/ui/Badge';

/** One message. author_type: "customer" (whoever raised the ticket), "organization" (the app's makers), "agent" (VHealth). */
export interface TicketMessage {
  id: number;
  author_type: 'customer' | 'organization' | 'agent';
  /** Shown to organizations and VHealth staff only. */
  author_email: string | null;
  body_text: string;
  is_internal_note: boolean;
  created_at: string | null;
}

/** A ticket with the messages the caller may read. */
export interface Ticket {
  id: number;
  public_id: string;
  subject: string;
  status: string;
  priority: string;
  category: string;
  /** Who answers it: the organization behind the app, or VHealth staff. */
  level: 'organization' | 'platform';
  /** An end user raised it about one of the organization's apps. */
  from_end_user: boolean;
  escalated_at: string | null;
  org_id: number | null;
  org_name: string | null;
  app_id: number | null;
  app_name: string | null;
  requester_email: string | null;
  created_at: string | null;
  messages: TicketMessage[];
}

/** Badge colour for a ticket status. */
export const TICKET_TONE: Record<string, Tone> = { open: 'warning', pending: 'info', resolved: 'success', closed: 'default' };

/** Who wrote a message, in words, for organization members and VHealth staff. */
export function authorLabel(t: Ticket, m: TicketMessage): string {
  if (m.author_type === 'agent') return 'VHealth support';
  if (m.author_type === 'organization') return `${t.org_name ?? 'Organization'}${m.author_email ? ` · ${m.author_email}` : ''}`;
  return t.from_end_user ? `End user · ${m.author_email ?? t.requester_email ?? ''}` : `Customer · ${m.author_email ?? ''}`;
}
