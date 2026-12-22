"use client";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Package,
  Loader2,
  MessageSquare,
  CreditCard,
  Smartphone,
  AlertTriangle,
} from "lucide-react";
import useSWR from "swr";
import { useAuthToken, authenticatedFetcher } from "@/hooks/useAuthToken";
import { useAdminAccess } from "@/hooks/useAdminAccess";

interface AppStats {
  total: number;
  approved: number;
  inReview: number;
  paid: number;
  partial?: boolean;
}

interface SubscriptionStats {
  totalSubscriptions: number;
  partial?: boolean;
  monthly: number;
  annual: number;
  trialing: number;
}

interface AppSubscriptionStats {
  totalAppSubscriptions: number;
  uniqueCustomers: number;
  priceBreakdown: Record<string, number>;
  uniquePriceIds: number;
}

const PartialDataBadge = () => (
  <span
    className="inline-flex items-center gap-1 text-xs text-amber-800 dark:text-amber-300"
    title="Some data sources failed to load. Numbers may be incomplete."
  >
    <AlertTriangle className="h-3 w-3" />
    <span>Partial</span>
  </span>
);

const StatItem = ({
  color,
  count,
  label,
}: {
  color: string;
  count: number;
  label: string;
}) => (
  <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
    <span className={`inline-block h-2.5 w-2.5 rounded-full ${color}`} />
    <span>{count.toLocaleString()}</span>
    <span>{label}</span>
  </div>
);

export function DashboardStats() {
  const { token, loading: tokenLoading } = useAuthToken();
  // The subscription cards read finance-scoped endpoints; without
  // finance:read they are neither fetched nor rendered — no 403 error
  // cards, no zeroed totals. The server's requireScope stays the authority.
  const { access, can } = useAdminAccess();
  const canSeeFinance = access ? can("finance:read") : false;

  // Fetch app stats using SWR with authentication
  const {
    data: appStats,
    error: appStatsError,
    isLoading: appStatsLoading,
  } = useSWR<AppStats>(
    token ? ["/api/omi/apps/stats", token] : null,
    authenticatedFetcher,
    { revalidateOnFocus: false }
  );

  // Fetch conversation count using SWR
  const {
    data: conversationData,
    error: conversationError,
    isLoading: conversationLoading,
  } = useSWR<{ totalConversations: number }>(
    token ? ["/api/omi/stats/conversation-count", token] : null,
    authenticatedFetcher,
    { revalidateOnFocus: false }
  );

  // Fetch subscription stats using SWR
  const {
    data: subscriptionData,
    error: subscriptionError,
    isLoading: subscriptionLoading,
  } = useSWR<SubscriptionStats>(
    token && canSeeFinance ? ["/api/omi/stats/subscriptions", token] : null,
    authenticatedFetcher,
    { revalidateOnFocus: false }
  );

  // Fetch app subscription stats using SWR
  const {
    data: appSubscriptionData,
    error: appSubscriptionError,
    isLoading: appSubscriptionLoading,
  } = useSWR<AppSubscriptionStats>(
    token && canSeeFinance ? ["/api/omi/stats/app-subscriptions", token] : null,
    authenticatedFetcher,
    { revalidateOnFocus: false }
  );

  // Helper to render a generic loading card
  const LoadingCard = ({ height = "h-[180px]" }: { height?: string }) => (
    <Card className={height}>
      <CardContent className="flex h-full items-center justify-center p-6">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </CardContent>
    </Card>
  );

  // Helper to render a generic error card
  const ErrorCard = ({ title, error }: { title: string; error: any }) => {
    const errorMessage =
      error?.info?.message || error?.message || "Could not load data.";
    return (
      <Card className="min-h-[180px]">
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
          <CardTitle className="text-sm font-medium text-muted-foreground">
            {title}
          </CardTitle>
        </CardHeader>
        <CardContent className="flex grow flex-col items-center justify-center p-4 text-center [overflow-wrap:anywhere]">
          <p className="mb-1 text-sm text-destructive">Error</p>
          <p className="text-xs text-muted-foreground">{errorMessage}</p>
        </CardContent>
      </Card>
    );
  };

  // Main render logic - Use grid layout
  return (
    <div
      className={
        canSeeFinance
          ? "grid grid-cols-1 gap-4 md:grid-cols-2 2xl:grid-cols-4"
          : "grid grid-cols-1 gap-4 md:grid-cols-2"
      }
    >
      {/* --- Apps Card --- */}
      {appStatsError ? (
        <ErrorCard title="Apps" error={appStatsError} />
      ) : tokenLoading || appStatsLoading ? (
        <LoadingCard />
      ) : appStats && appStats.total !== undefined ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <div className="flex items-center gap-2">
              <CardTitle className="text-sm font-medium text-muted-foreground">
                Apps
              </CardTitle>
              {appStats.partial && <PartialDataBadge />}
            </div>
            <Package className="h-5 w-5 text-muted-foreground" />
          </CardHeader>
          <CardContent className="space-y-3 px-6 pb-6 pt-0">
            <div className="flex flex-wrap items-baseline gap-2">
              <p className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
                {(appStats.total ?? 0).toLocaleString()}
              </p>
              <p className="text-sm text-muted-foreground">Total</p>
            </div>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
              <StatItem
                color="bg-green-500"
                count={appStats.approved ?? 0}
                label="Approved"
              />
              <StatItem
                color="bg-yellow-500"
                count={appStats.inReview ?? 0}
                label="In Review"
              />
              <StatItem
                color="bg-blue-500"
                count={appStats.paid ?? 0}
                label="Paid"
              />
            </div>
          </CardContent>
        </Card>
      ) : (
        <Card className="h-[180px]">
          <CardContent className="flex h-full items-center justify-center p-6">
            <p className="text-muted-foreground">No app data available.</p>
          </CardContent>
        </Card>
      )}

      {/* --- Conversations Card --- */}
      {conversationError ? (
        <ErrorCard title="Conversations" error={conversationError} />
      ) : tokenLoading || conversationLoading ? (
        <LoadingCard />
      ) : conversationData &&
        conversationData.totalConversations !== undefined ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium text-muted-foreground">
              Conversations
            </CardTitle>
            <MessageSquare className="h-5 w-5 text-muted-foreground" />
          </CardHeader>
          <CardContent className="space-y-3 px-6 pb-6 pt-0">
            <div className="flex flex-wrap items-baseline gap-2">
              <p className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
                {(conversationData.totalConversations ?? 0).toLocaleString()}
              </p>
              <p className="text-sm text-muted-foreground">Total</p>
            </div>
          </CardContent>
        </Card>
      ) : (
        <Card className="h-[180px]">
          <CardContent className="flex h-full items-center justify-center p-6">
            <p className="text-muted-foreground">
              Conversation data unavailable.
            </p>
          </CardContent>
        </Card>
      )}

      {/* --- Subscriptions Card (finance:read) --- */}
      {canSeeFinance &&
        (subscriptionError ? (
          <ErrorCard
            title="Active OMI Subscriptions"
            error={subscriptionError}
          />
        ) : tokenLoading || subscriptionLoading ? (
          <LoadingCard />
        ) : subscriptionData &&
          subscriptionData.totalSubscriptions !== undefined ? (
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
              <div className="flex items-center gap-2">
                <CardTitle className="text-sm font-medium text-muted-foreground">
                  Active OMI Subscriptions
                </CardTitle>
                {subscriptionData.partial && <PartialDataBadge />}
              </div>
              <CreditCard className="h-5 w-5 text-muted-foreground" />
            </CardHeader>
            <CardContent className="space-y-3 px-6 pb-6 pt-0">
              <div className="flex flex-wrap items-baseline gap-2">
                <p className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
                  {(subscriptionData.totalSubscriptions ?? 0).toLocaleString()}
                </p>
                <p className="text-sm text-muted-foreground">Total</p>
              </div>
              <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
                <StatItem
                  color="bg-purple-500"
                  count={subscriptionData.monthly ?? 0}
                  label="Monthly"
                />
                <StatItem
                  color="bg-indigo-500"
                  count={subscriptionData.annual ?? 0}
                  label="Annual"
                />
              </div>
            </CardContent>
          </Card>
        ) : (
          <Card className="h-[180px]">
            <CardContent className="flex h-full items-center justify-center p-6">
              <p className="text-muted-foreground">
                Subscription data unavailable.
              </p>
            </CardContent>
          </Card>
        ))}

      {/* --- App Subscriptions Card (finance:read) --- */}
      {canSeeFinance &&
        (appSubscriptionError ? (
          <ErrorCard title="App Subscriptions" error={appSubscriptionError} />
        ) : tokenLoading || appSubscriptionLoading ? (
          <LoadingCard />
        ) : appSubscriptionData &&
          appSubscriptionData.totalAppSubscriptions !== undefined ? (
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
              <CardTitle className="text-sm font-medium text-muted-foreground">
                App Subscriptions
              </CardTitle>
              <Smartphone className="h-5 w-5 text-muted-foreground" />
            </CardHeader>
            <CardContent className="space-y-3 px-6 pb-6 pt-0">
              <div className="flex flex-wrap items-baseline gap-2">
                <p className="text-2xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere]">
                  {(
                    appSubscriptionData.totalAppSubscriptions ?? 0
                  ).toLocaleString()}
                </p>
                <p className="text-sm text-muted-foreground">Total</p>
              </div>
              <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
                <StatItem
                  color="bg-emerald-500"
                  count={appSubscriptionData.uniqueCustomers ?? 0}
                  label="Customers"
                />
                <StatItem
                  color="bg-teal-500"
                  count={appSubscriptionData.uniquePriceIds ?? 0}
                  label="Price Plans"
                />
              </div>
            </CardContent>
          </Card>
        ) : (
          <Card className="h-[180px]">
            <CardContent className="flex h-full items-center justify-center p-6">
              <p className="text-muted-foreground">
                App subscription data unavailable.
              </p>
            </CardContent>
          </Card>
        ))}
    </div>
  );
}
