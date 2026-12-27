import { useQuery } from '@tanstack/react-query';
import { useSyncExternalStore } from 'react';
import { apiFetch } from '@shared/lib/api';
import { useAuth } from '@shared/lib/auth';

const ORG_KEY = 'vh-org';

function readStoredOrgId(): number | null {
  try {
    const s = localStorage.getItem(ORG_KEY);
    if (!s) return null;
    const n = Number(s);
    return Number.isFinite(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

let activeOrgId: number | null = readStoredOrgId();
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (e.key === ORG_KEY) {
      activeOrgId = readStoredOrgId();
      listener();
    }
  };
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

function getSnapshot() {
  return activeOrgId;
}

/** Switch the active organization across all mounted console views and remember it in this browser. */
export function selectOrg(id: number) {
  if (activeOrgId === id) return;
  activeOrgId = id;
  try { localStorage.setItem(ORG_KEY, String(id)); } catch { /* noop */ }
  listeners.forEach(l => l());
}

/** An organization as GET /developer/organizations returns it. */
export interface Org {
  id: number;
  name: string;
  slug: string;
  billing_country: string;
  /** GST number (Indian businesses), printed on invoices. */
  gstin: string | null;
  status: string;
  created_at: string;
  /** The signed-in person's role here. */
  my_role: 'owner' | 'admin' | 'developer' | 'billing' | 'viewer';
  /** Owner, admin and billing members can buy and pay; developers and viewers can't. */
  can_manage_billing: boolean;
  /** Current plan; null on the free tier. */
  plan: { code: string | null; name: string | null; status: string } | null;
  /** Whether health data from this organization's apps lives in its own database (set up by Vhealth support). */
  own_database: boolean;
  /** Whether the plan includes white-labelled sign-in and consent pages. */
  white_label: boolean;
  brand_display_name: string | null;
  brand_logo_url: string | null;
  brand_primary_color: string | null;
}

/** Whether an organization can upgrade: on the free tier, or still in a free trial. */
export const canUpgrade = (org: Org) => org.can_manage_billing && (org.plan === null || org.plan.status === 'trialing');

/** The signed-in person's organizations (not fetched while signed out). */
export function useOrgs() {
  const { user } = useAuth();
  return useQuery({
    queryKey: ['orgs'],
    queryFn: () => apiFetch<Org[]>('/api/v1/developer/organizations'),
    enabled: !!user,
  });
}

/** The organization the console is working on (remembered in this browser), the list to switch between, and `selectOrg` to switch. */
export function useCurrentOrg() {
  const { data: orgs = [], isLoading, isError, error, refetch } = useOrgs();
  const selectedId = useSyncExternalStore(subscribe, getSnapshot, () => null);
  const currentOrg = orgs.find(o => o.id === selectedId) || orgs[0] || null;

  return { orgs, currentOrg, selectOrg, isLoading, isError, error, refetch };
}
