"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import { useState, useEffect, useReducer } from "react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Search,
  RefreshCw,
  DollarSign,
  ChevronLeft,
  ChevronRight,
  TrendingUp,
  Users,
  AlertTriangle,
} from "lucide-react";
import { useLatestRequest } from "@/hooks/useLatestRequest";
import { authenticatedFetcher, useAuthFetch } from "@/hooks/useAuthToken";
import {
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
} from "@/components/ui/chart";
import { Line, LineChart, XAxis, YAxis, CartesianGrid, Legend } from "recharts";
import { PeriodChangeIndicator } from "@/components/dashboard/period-change-indicator";
import { latestPeriodChange } from "@/lib/period-change";

import {
  matchesSubscription,
  type SubscriptionsResponse,
} from "@/lib/subscription-report";
import { SubscriptionExport } from "./subscription-export";

interface RevenueMetrics {
  mrr: number;
  arr: number;
}

interface SubscriptionCounts {
  monthly: number;
  annual: number;
}

interface SubscriptionTrendData {
  month: string;
  monthKey: string;
  monthly: number;
  annual: number;
}

interface MRRTrendData {
  month: string;
  monthKey: string;
  mrr: number;
}

export default function SubscriptionsPage() {
  const { fetchWithAuth, token } = useAuthFetch();
  const [revenueMetrics, setRevenueMetrics] = useState<RevenueMetrics | null>(
    null
  );
  const [subscriptionCounts, setSubscriptionCounts] =
    useState<SubscriptionCounts | null>(null);
  const [subscriptionTrends, setSubscriptionTrends] = useState<
    SubscriptionTrendData[]
  >([]);
  const [mrrTrends, setMrrTrends] = useState<MRRTrendData[]>([]);
  const [hasPartialData, setHasPartialData] = useState(false);
  const [metricsError, setMetricsError] = useState(false);
  const [searchTerm, setSearchTerm] = useState("");
  // Every list request goes forward. The API's has_previous flag only
  // describes ending_before queries, so keep the path to the current page.
  const [query, setQuery] = useState({
    status: "all",
    cursors: [] as string[],
  });
  const [page, setPage] = useState<SubscriptionsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const beginTable = useLatestRequest();
  const { status: statusFilter, cursors } = query;
  const subscriptions = page?.subscriptions ?? [];
  const nextPage = page?.has_more ? page.next_page : null;
  const hasPrevious = cursors.length > 0;
  const tableLoading = !page && !error;

  const navigate = (path: string[], status = statusFilter) => {
    beginTable();
    setPage(null);
    setError(null);
    setQuery({ status, cursors: path });
  };

  useEffect(() => {
    const current = beginTable();
    setPage(null);
    setError(null);
    if (!token) return;
    const params = new URLSearchParams();
    const cursor = query.cursors.at(-1);
    if (cursor) params.set("starting_after", cursor);
    if (query.status !== "all") params.set("status", query.status);
    const load = async () => {
      try {
        const response = await fetchWithAuth(
          `/api/omi/subscriptions?${params}`
        );
        if (!response.ok) throw new Error();
        const data: SubscriptionsResponse = await response.json();
        if (!Array.isArray(data.subscriptions)) throw new Error();
        if (current()) setPage(data);
      } catch {
        if (current()) setError("Could not load this page of subscriptions.");
      }
    };
    void load();
  }, [beginTable, query, fetchWithAuth, token]);

  // Page navigation must not trigger four more aggregate reads. A manual
  // refresh replaces this batch, including late errors from its predecessor.
  const [revision, refreshMetrics] = useReducer((n) => n + 1, 0);
  useEffect(() => {
    if (!token) return;
    let current = true;
    setHasPartialData(false);
    setMetricsError(false);
    setRevenueMetrics(null);
    setSubscriptionCounts(null);
    setSubscriptionTrends([]);
    setMrrTrends([]);
    const metrics = [
      ["revenue", setRevenueMetrics],
      ["subscriptions", setSubscriptionCounts],
      [
        "subscription-trends?months=6",
        (result: { data: SubscriptionTrendData[] }) =>
          setSubscriptionTrends(result.data),
      ],
      [
        "mrr-trends?months=6",
        (result: { data: MRRTrendData[] }) => setMrrTrends(result.data),
      ],
    ] as const;
    void Promise.allSettled(
      metrics.map(async ([path, apply]) => {
        try {
          const result = await authenticatedFetcher([
            `/api/omi/stats/${path}`,
            token,
          ]);
          if (!current) return;
          if (result.unavailable) {
            setMetricsError(true);
            return;
          }
          if (result.partial) setHasPartialData(true);
          apply(result);
        } catch {
          if (current) setMetricsError(true);
        }
      })
    );
    return () => {
      current = false;
    };
  }, [token, revision]);

  const handleRefresh = () => {
    navigate([]);
    refreshMetrics();
  };

  const formatDate = (timestamp: number) => {
    return new Date(timestamp * 1000).toLocaleDateString("en-US", {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  };

  const formatCurrency = (amount: number, currency: string) => {
    const formatter = new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: currency.toUpperCase(),
    });
    // Stripe keeps two charge decimals for ISK and UGX for compatibility.
    const decimals = ["isk", "ugx"].includes(currency.toLowerCase())
      ? 2
      : formatter.resolvedOptions().maximumFractionDigits ?? 2;
    return formatter.format(amount / 10 ** decimals);
  };

  const getStatusBadge = (status: string) => {
    const statusConfig = {
      active: { variant: "default" as const, label: "Active" },
      canceled: { variant: "destructive" as const, label: "Canceled" },
      past_due: { variant: "secondary" as const, label: "Past Due" },
      trialing: { variant: "outline" as const, label: "Trialing" },
      unpaid: { variant: "destructive" as const, label: "Unpaid" },
    };

    const config = statusConfig[status as keyof typeof statusConfig] || {
      variant: "outline" as const,
      label: status,
    };

    return <Badge variant={config.variant}>{config.label}</Badge>;
  };

  const filteredSubscriptions = subscriptions.filter(
    (row) =>
      (statusFilter === "all" || row.status === statusFilter) &&
      matchesSubscription(row, searchTerm)
  );

  const subscriptionTrendChange = latestPeriodChange(
    subscriptionTrends,
    (point) => point.monthly + point.annual,
    "vs previous month"
  );
  const mrrTrendChange = latestPeriodChange(
    mrrTrends,
    (point) => point.mrr,
    "vs previous month"
  );

  return (
    <div className="space-y-6">
      <AdminPageHeader
        title="Subscriptions"
        description="Track recurring revenue and review individual subscriptions."
        actions={
          <>
            <Button variant="outline" onClick={handleRefresh}>
              <RefreshCw className="mr-2 h-4 w-4" />
              Refresh
            </Button>
            <SubscriptionExport
              key={JSON.stringify([statusFilter, searchTerm, revision])}
              status={statusFilter}
              search={searchTerm}
              read={fetchWithAuth}
              disabled={!token || !page || !!error}
            />
          </>
        }
      />
      {metricsError && (
        <div
          className="flex items-center gap-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200"
          role="alert"
        >
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>
            Some metrics failed to load. Displayed values may be unavailable or
            incomplete.
          </span>
        </div>
      )}
      {hasPartialData && !metricsError && (
        <div
          className="flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
          role="status"
        >
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>
            Some data sources failed to load. Numbers may be incomplete.
          </span>
        </div>
      )}

      {/* Revenue Metrics Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">MRR</CardTitle>
            <TrendingUp className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
              {revenueMetrics
                ? `$${revenueMetrics.mrr.toLocaleString()}`
                : metricsError
                ? "N/A"
                : "…"}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">ARR</CardTitle>
            <DollarSign className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
              {revenueMetrics
                ? `$${revenueMetrics.arr.toLocaleString()}`
                : metricsError
                ? "N/A"
                : "…"}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">
              Monthly Subscriptions
            </CardTitle>
            <Users className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
              {subscriptionCounts
                ? subscriptionCounts.monthly.toLocaleString()
                : metricsError
                ? "N/A"
                : "…"}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              Active monthly subscriptions
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">
              Annual Subscriptions
            </CardTitle>
            <Users className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
              {subscriptionCounts
                ? subscriptionCounts.annual.toLocaleString()
                : metricsError
                ? "N/A"
                : "…"}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              Active annual subscriptions
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 space-y-0">
            <div className="min-w-0 flex-1 basis-56 space-y-1.5">
              <CardTitle>Subscription Creation Trends</CardTitle>
              <CardDescription>
                Monthly and annual subscriptions created over the last 6 months
              </CardDescription>
            </div>
            <PeriodChangeIndicator change={subscriptionTrendChange} />
          </CardHeader>
          <CardContent>
            {subscriptionTrends.length > 0 ? (
              <ChartContainer
                config={{
                  monthly: {
                    label: "Monthly",
                    color: "hsl(var(--chart-1))",
                  },
                  annual: {
                    label: "Annual",
                    color: "hsl(var(--chart-2))",
                  },
                }}
                className="h-[240px] w-full sm:h-[300px]"
              >
                <LineChart
                  data={subscriptionTrends}
                  margin={{ top: 5, right: 10, left: 0, bottom: 40 }}
                >
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis
                    dataKey="month"
                    tick={{ fontSize: 11 }}
                    interval="preserveStartEnd"
                    angle={-30}
                    textAnchor="end"
                    height={60}
                  />
                  <YAxis tick={{ fontSize: 12 }} />
                  <ChartTooltip content={<ChartTooltipContent />} />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="monthly"
                    stroke="hsl(var(--chart-1))"
                    strokeWidth={2}
                    dot={{ r: 4 }}
                    name="Monthly"
                  />
                  <Line
                    type="monotone"
                    dataKey="annual"
                    stroke="hsl(var(--chart-2))"
                    strokeWidth={2}
                    dot={{ r: 4 }}
                    name="Annual"
                  />
                </LineChart>
              </ChartContainer>
            ) : (
              <div className="flex h-[240px] items-center justify-center text-sm text-muted-foreground sm:h-[300px]">
                {metricsError
                  ? "Chart data unavailable"
                  : "Loading chart data..."}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 space-y-0">
            <div className="min-w-0 flex-1 basis-56 space-y-1.5">
              <CardTitle>Monthly Recurring Revenue (MRR)</CardTitle>
              <CardDescription>
                MRR trend over the last 6 months
              </CardDescription>
            </div>
            <PeriodChangeIndicator change={mrrTrendChange} />
          </CardHeader>
          <CardContent>
            {mrrTrends.length > 0 ? (
              <ChartContainer
                config={{
                  mrr: {
                    label: "MRR",
                    color: "hsl(var(--chart-1))",
                  },
                }}
                className="h-[240px] w-full sm:h-[300px]"
              >
                <LineChart
                  data={mrrTrends}
                  margin={{ top: 5, right: 10, left: 0, bottom: 40 }}
                >
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis
                    dataKey="month"
                    tick={{ fontSize: 11 }}
                    interval="preserveStartEnd"
                    angle={-30}
                    textAnchor="end"
                    height={60}
                  />
                  <YAxis
                    tick={{ fontSize: 12 }}
                    tickFormatter={(value) => `$${value.toLocaleString()}`}
                  />
                  <ChartTooltip
                    content={
                      <ChartTooltipContent
                        formatter={(value) =>
                          `$${Number(value).toLocaleString()}`
                        }
                      />
                    }
                  />
                  <Line
                    type="monotone"
                    dataKey="mrr"
                    stroke="hsl(var(--chart-1))"
                    strokeWidth={2}
                    dot={{ r: 4 }}
                    name="MRR"
                  />
                </LineChart>
              </ChartContainer>
            ) : (
              <div className="flex h-[240px] items-center justify-center text-sm text-muted-foreground sm:h-[300px]">
                {metricsError
                  ? "Chart data unavailable"
                  : "Loading chart data..."}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Filters */}
      <Card>
        <CardHeader>
          <CardTitle>Filters</CardTitle>
          <CardDescription>
            Search filters this page. CSV export applies both filters across all
            pages.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-col gap-3 sm:flex-row">
            <div className="min-w-0 flex-1">
              <div className="relative">
                <Search className="absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
                <Input
                  aria-label="Search this page by email, name, or subscription ID"
                  placeholder="Search this page by email, name, or subscription ID..."
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  className="pl-10"
                />
              </div>
            </div>
            <select
              aria-label="Subscription status"
              value={statusFilter}
              onChange={(e) => navigate([], e.target.value)}
              className="h-10 rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <option value="all">All statuses</option>
              <option value="active">Active</option>
              <option value="canceled">Canceled</option>
            </select>
          </div>
        </CardContent>
      </Card>

      {/* Subscriptions Table */}
      <Card>
        <CardHeader>
          <CardTitle>All Subscriptions</CardTitle>
          <CardDescription>
            {tableLoading
              ? "Loading…"
              : error
              ? "Page unavailable"
              : `${filteredSubscriptions.length} ${
                  filteredSubscriptions.length === 1
                    ? "subscription"
                    : "subscriptions"
                } on this page`}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3"
            >
              <p className="text-sm text-destructive">{error}</p>
              <Button variant="outline" onClick={() => navigate(cursors)}>
                Retry
              </Button>
            </div>
          ) : tableLoading ? (
            <div
              role="status"
              aria-label="Loading subscriptions"
              className="flex items-center justify-center py-8"
            >
              <RefreshCw className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Customer</TableHead>
                  <TableHead>Subscription ID</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Plan</TableHead>
                  <TableHead className="text-right">Amount</TableHead>
                  <TableHead>Created</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredSubscriptions.map((subscription) => (
                  <TableRow key={subscription.id}>
                    <TableCell>
                      <div>
                        <div className="font-medium">
                          {subscription.customer.name || "N/A"}
                        </div>
                        <div className="text-sm text-muted-foreground">
                          {subscription.customer.email || "N/A"}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {subscription.id}
                    </TableCell>
                    <TableCell>{getStatusBadge(subscription.status)}</TableCell>
                    <TableCell className="whitespace-nowrap tabular-nums">
                      {subscription.items.data.map((item) => (
                        <div key={item.id} className="text-sm">
                          {item.quantity != null && `${item.quantity}× `}
                          {item.price.recurring
                            ? item.price.recurring.interval_count > 1
                              ? `every ${item.price.recurring.interval_count} ${item.price.recurring.interval}s`
                              : item.price.recurring.interval
                            : "—"}
                        </div>
                      ))}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-right tabular-nums">
                      {subscription.items.data.map((item) => (
                        <div key={item.id} className="text-sm">
                          {item.price.unit_amount != null &&
                          item.quantity != null
                            ? formatCurrency(
                                item.price.unit_amount * item.quantity,
                                item.price.currency
                              )
                            : "—"}
                        </div>
                      ))}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-sm tabular-nums">
                      {formatDate(subscription.created)}
                    </TableCell>
                  </TableRow>
                ))}
                {filteredSubscriptions.length === 0 && (
                  <TableRow>
                    <TableCell
                      colSpan={6}
                      className="py-8 text-center text-muted-foreground"
                    >
                      No matching subscriptions on this page.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {/* Pagination Controls */}
      {(nextPage || hasPrevious) && (
        <Card>
          <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
            <div className="text-sm text-muted-foreground">
              Page {cursors.length + 1}
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => navigate(cursors.slice(0, -1))}
                disabled={!hasPrevious || tableLoading}
              >
                <ChevronLeft className="mr-1 h-4 w-4" />
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => nextPage && navigate([...cursors, nextPage])}
                disabled={!nextPage || tableLoading}
              >
                Next
                <ChevronRight className="ml-1 h-4 w-4" />
              </Button>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
