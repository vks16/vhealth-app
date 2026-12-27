import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { API_BASE, onMaintenance } from './api';

export interface MaintenanceStatus {
  maintenance: boolean;
  note: string | null;
}

export const MAINTENANCE_STATUS_KEY = ['maintenance-status'] as const;
const OPEN: MaintenanceStatus = { maintenance: false, note: null };

async function fetchStatus(): Promise<MaintenanceStatus> {
  try {
    const res = await fetch(`${API_BASE}/api/v1/public/status`);
    if (!res.ok) return OPEN;
    const data = await res.json();
    return { maintenance: data.maintenance === true, note: typeof data.note === 'string' ? data.note : null };
  } catch {
    return OPEN; // API unreachable: the console shows its usual errors instead
  }
}

/**
 * Maintenance mode, checked on load and every minute, so the maintenance page
 * goes away by itself when an admin turns it off. A 503 `maintenance` from any API call
 * switches it on immediately.
 */
export function useMaintenanceStatus() {
  const queryClient = useQueryClient();
  useEffect(
    () => onMaintenance(note => queryClient.setQueryData(MAINTENANCE_STATUS_KEY, { maintenance: true, note })),
    [queryClient],
  );
  return useQuery({
    queryKey: MAINTENANCE_STATUS_KEY,
    queryFn: fetchStatus,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
    staleTime: 0,
    retry: false,
  });
}
