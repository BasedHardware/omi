"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import { useState } from "react";
import { SWRConfig } from "swr";
import { useAuth } from "@/components/auth-provider";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { useAllPayouts } from "@/hooks/useAllPayouts";
import type { PayoutWithAppInfo } from "@/lib/services/omi-api/types";
import { formatCurrency, formatDate } from "@/lib/utils";
import { DollarSign, RefreshCw, Filter } from "lucide-react";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

function PayoutStatusBadge({ status }: { status: string }) {
  const statusConfig = {
    paid: { variant: "default" as const, label: "Paid" },
    pending: { variant: "secondary" as const, label: "Pending" },
    in_transit: { variant: "outline" as const, label: "In Transit" },
    canceled: { variant: "destructive" as const, label: "Canceled" },
    failed: { variant: "destructive" as const, label: "Failed" },
  };

  const config = statusConfig[status as keyof typeof statusConfig] || {
    variant: "outline" as const,
    label: status,
  };

  return <Badge variant={config.variant}>{config.label}</Badge>;
}

// Stripe amounts are expressed in minor units. ISK and UGX retain a
// two-decimal wire representation even though displayed without decimals.
// https://docs.stripe.com/currencies#special-cases
function formatPayout(amount: number, currency: string) {
  const code = currency.toUpperCase();
  const decimals =
    code === "ISK" || code === "UGX"
      ? 2
      : new Intl.NumberFormat("en-US", {
          style: "currency",
          currency: code,
        }).resolvedOptions().maximumFractionDigits ?? 2;
  return formatCurrency(amount / 10 ** decimals, code);
}

function PayoutCard({ payoutData }: { payoutData: PayoutWithAppInfo }) {
  const { payout, apps } = payoutData;

  return (
    <Card className="[overflow-wrap:anywhere]">
      <CardContent className="pt-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-lg font-semibold tabular-nums">
              {formatPayout(payout.amount, payout.currency)}
            </h3>
            <p className="text-sm text-muted-foreground">
              Payout ID: {payout.id}
            </p>
          </div>
          <PayoutStatusBadge status={payout.status} />
        </div>

        <div className="mb-4 grid grid-cols-1 gap-4 text-sm md:grid-cols-2 lg:grid-cols-3">
          <div className="md:col-span-1 lg:col-span-2">
            <span className="text-muted-foreground">
              Linked apps and user IDs
            </span>
            <ul className="space-y-1">
              {apps.map((app) => (
                <li key={app.id}>
                  <span className="font-medium">{app.name}</span>{" "}
                  <span className="font-mono text-xs text-muted-foreground">
                    {app.uid}
                  </span>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <span className="text-muted-foreground">Created:</span>
            <p>{formatDate(payout.created * 1000)}</p>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-4 text-sm lg:grid-cols-5">
          <div>
            <span className="text-muted-foreground">Method:</span>
            <p className="capitalize">{payout.method?.replaceAll("_", " ")}</p>
          </div>
          <div>
            <span className="text-muted-foreground">Type:</span>
            <p className="capitalize">{payout.type?.replaceAll("_", " ")}</p>
          </div>
          <div>
            <span className="text-muted-foreground">Arrival Date:</span>
            <p>{formatDate(payout.arrival_date * 1000)}</p>
          </div>
          <div>
            <span className="text-muted-foreground">Automatic:</span>
            <p>{payout.automatic ? "Yes" : "No"}</p>
          </div>
          <div>
            <span className="text-muted-foreground">Live Mode:</span>
            <p>{payout.livemode ? "Yes" : "No"}</p>
          </div>
        </div>

        {payout.description && (
          <div className="mt-4">
            <span className="text-sm text-muted-foreground">Description:</span>
            <p className="text-sm">{payout.description}</p>
          </div>
        )}

        {payout.failure_message && (
          <Alert className="mt-4">
            <AlertDescription className="text-destructive">
              {payout.failure_message}
            </AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}

export default function PayoutsPage() {
  const { user } = useAuth();
  const [generation, setGeneration] = useState(0);
  // Keep finance pages out of the dashboard's persistent SWR cache.
  // Account switches and Refresh detach all old requests and filters.
  return (
    <SWRConfig
      key={JSON.stringify([user?.uid, generation])}
      value={{ provider: () => new Map() }}
    >
      <PayoutResults refresh={() => setGeneration((value) => value + 1)} />
    </SWRConfig>
  );
}

function PayoutResults({ refresh }: { refresh: () => void }) {
  const {
    payouts,
    loading,
    error,
    skippedAccounts,
    canRetry,
    retry,
    hasMore,
    loadMorePayouts,
  } = useAllPayouts();
  const [statusFilter, setStatusFilter] = useState("all");
  const [appFilter, setAppFilter] = useState("all");

  const uniqueApps = Array.from(
    new Map(
      payouts.flatMap((row) => row.apps.map((app) => [app.id, app] as const))
    ).values()
  ).sort((a, b) => a.name.localeCompare(b.name));
  const names = new Set<string>();
  const ambiguous = new Set<string>();
  for (const app of uniqueApps) {
    if (names.has(app.name)) ambiguous.add(app.name);
    names.add(app.name);
  }
  const filteredPayouts = payouts.filter(
    ({ payout, apps }) =>
      (statusFilter === "all" || payout.status === statusFilter) &&
      (appFilter === "all" || apps.some((app) => "app:" + app.id === appFilter))
  );

  const header = (
    <AdminPageHeader
      title="All App Payouts"
      description="Review payout records for connected apps. Filters apply to the rows loaded so far."
      actions={
        <Button
          variant="outline"
          disabled={loading && !payouts.length}
          onClick={refresh}
        >
          <RefreshCw className="mr-2 h-4 w-4" />
          Refresh
        </Button>
      }
    />
  );

  if (loading && !payouts.length) {
    return (
      <div className="space-y-6">
        {header}
        <Skeleton className="h-16 w-full" />

        <div className="space-y-4">
          {[...Array(3)].map((_, i) => (
            <Card key={i}>
              <CardContent className="pt-6">
                <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                  <Skeleton className="h-6 w-32" />
                  <Skeleton className="h-6 w-16" />
                </div>
                <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
                  <Skeleton className="h-4 w-24" />
                  <Skeleton className="h-4 w-24" />
                  <Skeleton className="h-4 w-24" />
                  <Skeleton className="h-4 w-24" />
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      </div>
    );
  }

  const errorAlert = error && (
    <Alert className="border-destructive/40 text-destructive">
      <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
        <span>{error}</span>
        {canRetry && (
          <Button variant="outline" size="sm" onClick={retry}>
            Retry
          </Button>
        )}
      </AlertDescription>
    </Alert>
  );
  if (error && !payouts.length)
    return (
      <div className="space-y-6">
        {header}
        {errorAlert}
      </div>
    );

  return (
    <div className="space-y-6">
      {header}
      {skippedAccounts.length > 0 && (
        <Alert className="border-amber-400/60 bg-amber-500/10 text-amber-900 dark:text-amber-200">
          <AlertTitle>
            {skippedAccounts.length} Stripe{" "}
            {skippedAccounts.length === 1
              ? "account skipped"
              : "accounts skipped"}
          </AlertTitle>
          <AlertDescription>
            <p>
              Some payouts may be missing. Use Refresh to retry all accounts
              from the beginning.
            </p>
            <ul className="mt-2 list-disc pl-5 [overflow-wrap:anywhere]">
              {skippedAccounts.map(({ account, apps }) => (
                <li key={account}>
                  {apps.map((app) => app.name).join(", ")}{" "}
                  <span className="font-mono text-xs">({account})</span>
                </li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2 rounded-xl border bg-card p-4 text-card-foreground">
        <p className="text-sm font-medium tabular-nums">
          {filteredPayouts.length} of {payouts.length} loaded rows
        </p>
        <p className="max-w-prose text-sm text-muted-foreground">
          Each payout appears once. Linked apps share the payout account.
          Amounts are account-wide.
        </p>
      </div>

      {/* Filters */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Filter className="h-5 w-5" />
            Filters
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label
                htmlFor="payout-status"
                className="mb-2 block text-sm font-medium text-muted-foreground"
              >
                Status
              </label>
              <Select value={statusFilter} onValueChange={setStatusFilter}>
                <SelectTrigger id="payout-status">
                  <SelectValue placeholder="All statuses" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All statuses</SelectItem>
                  <SelectItem value="paid">Paid</SelectItem>
                  <SelectItem value="pending">Pending</SelectItem>
                  <SelectItem value="in_transit">In Transit</SelectItem>
                  <SelectItem value="canceled">Canceled</SelectItem>
                  <SelectItem value="failed">Failed</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div>
              <label
                htmlFor="payout-app"
                className="mb-2 block text-sm font-medium text-muted-foreground"
              >
                App
              </label>
              <Select value={appFilter} onValueChange={setAppFilter}>
                <SelectTrigger
                  id="payout-app"
                  className="min-h-10 h-auto text-left [&>span]:line-clamp-none [&>span]:[overflow-wrap:anywhere]"
                >
                  <SelectValue placeholder="All Apps" />
                </SelectTrigger>
                <SelectContent className="max-w-[calc(100vw-2rem)]">
                  <SelectItem value="all">All Apps</SelectItem>
                  {uniqueApps.map((app) => (
                    <SelectItem
                      className="[overflow-wrap:anywhere]"
                      key={app.id}
                      value={"app:" + app.id}
                    >
                      {ambiguous.has(app.name)
                        ? app.name + " (" + app.id + ")"
                        : app.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Payouts List */}
      {filteredPayouts.length === 0 ? (
        <Card>
          <CardContent className="pt-6">
            <div className="py-8 text-center">
              <DollarSign className="mx-auto mb-4 h-12 w-12 text-muted-foreground" />
              <h3 className="mb-2 text-lg font-semibold">No Payouts Found</h3>
              <p className="text-muted-foreground">
                {payouts.length === 0
                  ? "No payout records were returned for connected apps."
                  : "No loaded rows match the current filters."}
              </p>
            </div>
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          {filteredPayouts.map((payoutData) => (
            <PayoutCard key={payoutData.payout.id} payoutData={payoutData} />
          ))}
        </div>
      )}
      {errorAlert}
      {loading && (
        <p role="status" className="text-sm text-muted-foreground">
          Loading more payouts…
        </p>
      )}
      {hasMore && payouts.length > 0 && (
        <div className="pt-4 text-center">
          <Button onClick={loadMorePayouts} variant="outline">
            Load More Payouts
          </Button>
        </div>
      )}
    </div>
  );
}
