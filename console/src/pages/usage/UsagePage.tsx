import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '@shared/lib/api';
import { useCurrentOrg } from '@/lib/use-org';
import { Button, Callout, Card, EmptyState, PageHeader, Skeleton, StatCard } from '@shared/components/ui';
import { BarChart3 } from 'lucide-react';

/** GET /api/v1/developer/organizations/{id}/usage (period = "YYYY-MM", UTC). */
interface UsageSummary {
  org_id: number;
  period: string;
  meters: {
    api_request: number;
    mcp_call: number;
    ai_credit: number;
    mau: number;
    storage_bytes: number;
  };
}

const periodLabel = (period: string) => {
  const [y, m] = period.split('-').map(Number);
  if (!y || !m) return period;
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, { month: 'long', year: 'numeric', timeZone: 'UTC' });
};

/** This month's usage for the current organization against its plan limits. */
export function UsagePage() {
  const { currentOrg, isLoading: orgLoading, isError: orgError, error: orgErrorObj, refetch: refetchOrgs } = useCurrentOrg();
  const orgId = currentOrg?.id;

  const { data: usage, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['usage', orgId],
    queryFn: () => apiFetch<UsageSummary>(`/api/v1/developer/organizations/${orgId}/usage`),
    enabled: !!orgId,
  });

  if (orgLoading || isLoading) {
    return (
      <div>
        <Skeleton className="h-8 w-32 mb-6" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[1, 2, 3, 4].map(i => <Skeleton key={i} className="h-24" />)}
        </div>
      </div>
    );
  }

  if (orgError) {
    return (
      <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetchOrgs()}>Retry</Button>}>
        Couldn't load organizations. {(orgErrorObj as Error | null)?.message}
      </Callout>
    );
  }

  if (!currentOrg) {
    return <EmptyState icon={<BarChart3 size={40} />} title="No organization selected" description="Create an organization first." />;
  }

  if (isError) {
    return (
      <div>
        <PageHeader title="Usage" description={currentOrg.name} />
        <Callout tone="danger" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Retry</Button>}>
          Couldn't load usage. {(error as Error | null)?.message}
        </Callout>
      </div>
    );
  }

  if (!usage) {
    return (
      <div>
        <PageHeader title="Usage" description={currentOrg.name} />
        <EmptyState icon={<BarChart3 size={40} />} title="No usage data yet" description="Usage data will appear once your apps start making API calls." />
      </div>
    );
  }

  return (
    <div>
      <PageHeader title="Usage" description={`${currentOrg.name} · ${periodLabel(usage.period)} (UTC)`} />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4 mb-6">
        <StatCard label="Monthly Active Users" value={usage.meters.mau.toLocaleString()} />
        <StatCard label="API Calls" value={usage.meters.api_request.toLocaleString()} />
        <StatCard label="MCP Calls" value={usage.meters.mcp_call.toLocaleString()} />
        <StatCard label="AI Credits" value={usage.meters.ai_credit.toLocaleString()} />
      </div>

      <Card>
        <h2 className="font-medium mb-2">Storage</h2>
        <p className="text-figure-sm font-semibold leading-tight tracking-display tabular-nums">{(usage.meters.storage_bytes / (1024 * 1024)).toFixed(1)} MB</p>
        <p className="text-xs text-[var(--muted)] mt-2">Counts calls made by your apps with users' OAuth tokens.</p>
      </Card>
    </div>
  );
}
