"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import useSWR from "swr";
import { Loader2, AlertTriangle, ExternalLink } from "lucide-react";
import { useAuthToken, authenticatedFetcher } from "@/hooks/useAuthToken";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import {
  desktopReleaseLifecycleLabel,
  type DesktopReleaseChannel,
  type DesktopReleaseLifecycle,
} from "@/lib/desktop-release-lifecycle";

interface ReleaseRow {
  version: string;
  tag: string;
  published_at: string;
  html_url: string;
  crash_rate: number | null;
  crash_count: number | null;
  session_count: number | null;
  feedback_count: number | null;
  broken_count: number | null;
  rating: number | null;
  summary: string | null;
  beta_live: boolean;
  stable_candidate: boolean;
  stable_candidate_at: string | null;
  stable_candidate_by: string | null;
  lifecycle_state: DesktopReleaseLifecycle;
  channel: DesktopReleaseChannel;
}

interface ReleasesResponse {
  releases: ReleaseRow[];
  github_error: string | null;
  posthog_error: string | null;
  appcast_error: string | null;
  partial: boolean;
}

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "—";
  }
}

function CrashRateCell({ row }: { row: ReleaseRow }) {
  if (row.crash_rate === null || row.session_count === null) {
    return <span className="text-muted-foreground">—</span>;
  }
  const pct = row.crash_rate * 100;
  const color =
    pct >= 2
      ? "text-red-800 dark:text-red-300"
      : pct >= 0.5
      ? "text-amber-800 dark:text-amber-300"
      : "text-emerald-800 dark:text-emerald-300";
  return (
    <div className="flex flex-col">
      <span className={cn("font-mono font-semibold", color)}>
        {pct.toFixed(2)}%
      </span>
      <span className="font-mono text-[11px] text-muted-foreground">
        {row.crash_count?.toLocaleString()} /{" "}
        {row.session_count?.toLocaleString()} sessions
      </span>
    </div>
  );
}

function RatingBadge({ rating }: { rating: number | null }) {
  if (rating === null) return <span className="text-muted-foreground">—</span>;
  const color =
    rating >= 4
      ? "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/30"
      : rating >= 2.5
      ? "bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/30"
      : "bg-red-500/15 text-red-800 dark:text-red-300 border-red-500/30";
  return (
    <span
      className={cn(
        "inline-flex items-center justify-center rounded-md border px-2.5 py-1 font-mono text-base font-bold",
        color
      )}
    >
      {rating.toFixed(1)}
    </span>
  );
}

function FeedbackCell({ row }: { row: ReleaseRow }) {
  const fb = row.feedback_count ?? 0;
  const broken = row.broken_count ?? 0;
  if (fb === 0 && broken === 0) {
    return <span className="text-xs text-muted-foreground">none</span>;
  }
  return (
    <div className="flex flex-col gap-0.5">
      {fb > 0 && (
        <span className="text-xs">
          <span className="font-semibold">{fb}</span>{" "}
          <span className="text-muted-foreground">
            feedback{fb !== 1 ? "s" : ""}
          </span>
        </span>
      )}
      {broken > 0 && (
        <span className="text-xs">
          <span className="font-semibold">{broken}</span>{" "}
          <span className="text-muted-foreground">capture failures</span>
        </span>
      )}
    </div>
  );
}

function LifecycleCell({ row }: { row: ReleaseRow }) {
  const lifecycleLabel = desktopReleaseLifecycleLabel(row.lifecycle_state);
  if (row.lifecycle_state === "stable") {
    return (
      <span className="text-xs font-medium text-sky-500">{lifecycleLabel}</span>
    );
  }
  if (row.lifecycle_state === "stable_candidate") {
    const label = row.stable_candidate_at
      ? formatDate(row.stable_candidate_at)
      : "recently";
    return (
      <span
        className="text-xs font-medium text-amber-800 dark:text-amber-300"
        title={row.stable_candidate_by ?? undefined}
      >
        {lifecycleLabel} {label}
      </span>
    );
  }
  if (row.lifecycle_state === "build_candidate") {
    return (
      <span className="text-xs text-muted-foreground">{lifecycleLabel}</span>
    );
  }
  return (
    <span className="text-xs font-medium text-emerald-800 dark:text-emerald-300">
      {lifecycleLabel}
    </span>
  );
}

export default function ReleasesPage() {
  const { token } = useAuthToken();
  const { data, error, isLoading } = useSWR<ReleasesResponse>(
    token ? ["/api/omi/releases", token] : null,
    authenticatedFetcher,
    { revalidateOnFocus: false, refreshInterval: 5 * 60 * 1000 }
  );

  if (isLoading) {
    return (
      <div
        role="status"
        aria-label="Loading releases"
        className="flex items-center justify-center py-24"
      >
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error) {
    return (
      <div
        role="alert"
        className="flex flex-col items-center justify-center gap-2 py-24"
      >
        <AlertTriangle className="h-8 w-8 text-red-800 dark:text-red-300" />
        <p className="text-sm text-muted-foreground">
          Failed to load releases: {String(error?.message || error)}
        </p>
      </div>
    );
  }

  const releases = data?.releases ?? [];
  const newestStableIndex = releases.findIndex(
    (row) => row.channel === "stable"
  );
  const deployableCandidates =
    newestStableIndex >= 0 ? releases.slice(0, newestStableIndex) : releases;
  const newestStableCandidate = deployableCandidates.find(
    (row) => row.stable_candidate && row.lifecycle_state === "stable_candidate"
  );

  return (
    <div className="space-y-6">
      <AdminPageHeader
        title="Desktop Releases"
        description="Track crash rates, feedback and promotion status across desktop versions."
      />

      {newestStableCandidate && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-800 dark:text-emerald-300">
          Stable candidate ready for explicit promotion: v
          {newestStableCandidate.version}
          {newestStableCandidate.stable_candidate_at
            ? `, nominated ${formatDate(
                newestStableCandidate.stable_candidate_at
              )}`
            : ""}
        </div>
      )}

      {data?.partial && (
        <div className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-300">
          <AlertTriangle className="mt-0.5 h-4 w-4 flex-shrink-0" />
          <span>
            {data.posthog_error
              ? `PostHog unavailable: ${data.posthog_error}`
              : data.appcast_error
              ? `Beta appcast unavailable: ${data.appcast_error}`
              : "Some metrics may be incomplete."}
          </span>
        </div>
      )}

      <div className="overflow-hidden rounded-xl border bg-card text-card-foreground">
        <Table className="min-w-[55rem] tabular-nums">
          <TableHeader>
            <TableRow>
              <TableHead className="w-[100px]">Version</TableHead>
              <TableHead className="w-[140px]">Released</TableHead>
              <TableHead className="w-[140px]">Crash Rate</TableHead>
              <TableHead className="w-[120px]">Issues</TableHead>
              <TableHead className="w-[60px] text-center">Rating</TableHead>
              <TableHead className="w-[160px]">Lifecycle</TableHead>
              <TableHead>Summary</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {releases.length === 0 && (
              <TableRow>
                <TableCell
                  colSpan={7}
                  className="py-8 text-center text-muted-foreground"
                >
                  No releases found.
                </TableCell>
              </TableRow>
            )}
            {releases.map((r) => (
              <TableRow key={r.tag}>
                <TableCell className="font-mono text-sm">
                  <a
                    href={r.html_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 hover:underline"
                  >
                    {r.version}
                    <ExternalLink className="h-3 w-3 opacity-40" />
                  </a>
                </TableCell>
                <TableCell className="text-xs text-muted-foreground">
                  {formatDate(r.published_at)}
                </TableCell>
                <TableCell>
                  <CrashRateCell row={r} />
                </TableCell>
                <TableCell>
                  <FeedbackCell row={r} />
                </TableCell>
                <TableCell className="text-center">
                  <RatingBadge rating={r.rating} />
                </TableCell>
                <TableCell>
                  <LifecycleCell row={r} />
                </TableCell>
                <TableCell className="max-w-sm text-sm">
                  {r.summary || (
                    <span className="text-muted-foreground">—</span>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
