"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import { Button } from "@/components/ui/button";
import { Loader2, RefreshCw } from "lucide-react";
import { lazy, Suspense, useEffect, useState } from "react";
import useSWR from "swr";
import { grafanaRenewalDelay } from "@/lib/grafana-renewal";
import { authenticatedFetcher, useAuthToken } from "@/hooks/useAuthToken";
import { useSearchParams } from "next/navigation";

// Flag-off and rollback use the existing authenticated native analytics page.
const ClassicDashboard = lazy(() => import("./classic/page"));

function GrafanaFrame() {
  const params = useSearchParams();
  const { token } = useAuthToken();
  const [retry, setRetry] = useState(0);
  const {
    data: embed,
    error,
    isLoading,
    mutate,
  } = useSWR(
    token ? ["/api/grafana/embed", token, retry] : null,
    ([url, auth]: [string, string, number]) =>
      authenticatedFetcher([url, auth]),
    {
      refreshInterval: (data) =>
        data?.enabled ? grafanaRenewalDelay(data.expiresAt) : 0,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    }
  );
  useEffect(() => {
    const resume = () => {
      if (
        document.visibilityState === "visible" &&
        embed?.enabled &&
        embed.expiresAt <= Date.now() + 60_000
      )
        void mutate();
    };
    window.addEventListener("focus", resume);
    document.addEventListener("visibilitychange", resume);
    return () => {
      window.removeEventListener("focus", resume);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [embed, mutate]);
  const tvParam = params?.get("tv") ?? null;
  const scale = tvParam
    ? Math.min(Math.max(parseFloat(tvParam) || 1, 0.25), 1)
    : 1;
  if (!embed && (isLoading || !token))
    return (
      <div
        role="status"
        className="flex min-h-[24rem] items-center justify-center gap-3 text-sm text-muted-foreground"
      >
        <Loader2 className="h-5 w-5 animate-spin" /> Loading dashboard…
      </div>
    );
  if (error) {
    // The Business board needs finance:read; a member without it gets the
    // classic analytics dashboard, which is scoped to analytics:read.
    if ((error as { status?: number }).status === 403) {
      return (
        <Suspense fallback={<p role="status">Loading analytics…</p>}>
          <ClassicDashboard />
        </Suspense>
      );
    }
    return (
      <div className="space-y-6">
        <AdminPageHeader title="Business overview" />
        <div
          role="alert"
          className="space-y-4 rounded-xl border bg-card p-5 text-card-foreground"
        >
          <p className="font-medium">Dashboard login unavailable.</p>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={() => setRetry((value) => value + 1)}>
              Retry dashboard login
            </Button>
            <Button size="sm" variant="outline" asChild>
              <a href="/dashboard/classic">Open analytics dashboard</a>
            </Button>
          </div>
        </div>
      </div>
    );
  }
  if (!embed?.enabled)
    return (
      <Suspense fallback={<p role="status">Loading analytics…</p>}>
        <ClassicDashboard />
      </Suspense>
    );
  const pct = `${(100 / scale).toFixed(4)}%`;

  const frame = (
    <iframe
      src={embed.url}
      title="Omi analytics (Grafana)"
      referrerPolicy="no-referrer"
      className="block border-0"
      allow="fullscreen"
      style={{
        width: pct,
        height: pct,
        transform: `scale(${scale})`,
        transformOrigin: "top left",
      }}
    />
  );

  // Keep the original full-bleed scaled display for TV links.
  if (tvParam !== null) {
    return (
      <div className="-m-4 h-[calc(100vh-3.5rem)] overflow-hidden md:-m-6">
        <button
          className="absolute right-4 top-16 z-10 rounded bg-background px-2 py-1 text-xs"
          onClick={() => setRetry((value) => value + 1)}
        >
          Refresh dashboard login
        </button>
        {frame}
      </div>
    );
  }

  return (
    <div className="-m-4 flex h-[calc(100dvh-3.5rem)] flex-col md:-m-6">
      <AdminPageHeader
        className="shrink-0 items-center gap-y-2 border-b bg-card px-4 py-3 md:px-6"
        title="Business overview"
        actions={
          <Button
            size="sm"
            variant="outline"
            onClick={() => setRetry((value) => value + 1)}
          >
            <RefreshCw className="mr-2 h-4 w-4" />
            Refresh dashboard login
          </Button>
        }
      />
      <div className="min-h-0 flex-1 overflow-hidden">{frame}</div>
    </div>
  );
}

export default function AnalyticsPage() {
  return (
    <Suspense fallback={null}>
      <GrafanaFrame />
    </Suspense>
  );
}
