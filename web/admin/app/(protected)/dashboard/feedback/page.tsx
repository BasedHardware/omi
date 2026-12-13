"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useLatestRequest } from "@/hooks/useLatestRequest";
import { useAuthFetch } from "@/hooks/useAuthToken";

// Daily thumbs-down report. The list of entries is pointers only — the report
// document holds message ids, senders and timestamps, never text. Expanding an
// entry calls the context route, which asks the backend to decrypt that one
// conversation window for this request. That is why context loads per-row
// instead of arriving with the report.

type FeedbackEvent = {
  id: string;
  uid: string;
  surface: string;
  target_kind: string;
  target_id: string;
  value: number;
  created_at: string;
  reason?: string | null;
  comment?: string | null;
  platform?: string | null;
  app_version?: string | null;
  chat_session_id?: string | null;
  prompt_name?: string | null;
  prompt_commit?: string | null;
};

type ContextTurn = {
  message_id: string;
  sender: string;
  created_at: string;
  position: "before" | "rated" | "after";
  seconds_from_rated: number;
};

type ContextPointer = {
  event_id: string;
  target_kind: string;
  turns: ContextTurn[];
  follow_up_count: number;
  follow_up_window_seconds: number;
  truncated_before: boolean;
  truncated_after: boolean;
  resolution_error?: string | null;
};

type ReportEntry = { event: FeedbackEvent; context: ContextPointer };

type Report = {
  date: string;
  generated_at: string;
  total_negative: number;
  counts_by_surface: Record<string, number>;
  counts_by_reason: Record<string, number>;
  counts_by_platform: Record<string, number>;
  entries: ReportEntry[];
  truncated: boolean;
};

type HydratedTurn = ContextTurn & { text: string };
type HydratedContext = {
  event_id: string;
  turns: HydratedTurn[];
  unavailable: string[];
};

const SURFACE_LABELS: Record<string, string> = {
  chat_text: "Chat",
  chat_voice: "Voice",
  chat_notification: "Notification card",
  conversation_summary: "Summary",
  memory: "Memory",
};

const REASON_LABELS: Record<string, string> = {
  too_verbose: "Too long",
  incorrect_or_hallucination: "Incorrect",
  not_helpful_or_irrelevant: "Not helpful",
  didnt_follow_instructions: "Ignored instructions",
  other: "Other",
  not_captured: "Not captured",
};

function yesterdayUtc(): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

function formatOffset(seconds: number): string {
  if (seconds === 0) return "rated";
  const sign = seconds < 0 ? "−" : "+";
  const abs = Math.abs(seconds);
  if (abs < 60) return `${sign}${abs}s`;
  return `${sign}${Math.floor(abs / 60)}m${abs % 60 ? ` ${abs % 60}s` : ""}`;
}

function CountRow({
  title,
  counts,
  labels,
}: {
  title: string;
  counts: Record<string, number>;
  labels?: Record<string, string>;
}) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  return (
    <div>
      <div className="mb-2 text-sm font-medium text-muted-foreground">
        {title}
      </div>
      {entries.length === 0 ? (
        <div className="text-sm text-muted-foreground">—</div>
      ) : (
        <div className="flex flex-wrap gap-2">
          {entries.map(([key, count]) => (
            <Badge
              key={key}
              variant="secondary"
              className="max-w-full whitespace-normal tabular-nums [overflow-wrap:anywhere]"
            >
              {labels?.[key] ?? key}: {count}
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * What the window actually says about this thumbs-down.
 *
 * "The user stopped here" is a claim about the user's behaviour, and it is only
 * true when we successfully looked for follow-up turns and found none. It is
 * wrong for a summary or memory rating (there is no turn stream to follow up
 * in) and wrong when the window could not be resolved at all — in both cases
 * the honest answer is that we do not know, not that the user gave up.
 */
function followUpSummary(entry: ReportEntry): string {
  const { context } = entry;
  if (context.target_kind !== "chat_message") {
    return "No conversation window — this rating is on a single artifact.";
  }
  if (context.resolution_error) {
    return "Follow-up unknown — the conversation window could not be resolved.";
  }
  if (context.follow_up_count > 0) {
    const minutes = Math.round(context.follow_up_window_seconds / 60);
    return `${context.follow_up_count} follow-up turn(s) within ${minutes} min`;
  }
  const minutes = Math.round(context.follow_up_window_seconds / 60);
  return `No follow-up within ${minutes} min — the user stopped here.`;
}

function EntryCard({
  entry,
  reportDate,
  fetchWithAuth,
}: {
  entry: ReportEntry;
  reportDate: string;
  fetchWithAuth: (url: string, init?: RequestInit) => Promise<Response>;
}) {
  const [expanded, setExpanded] = useState(false);
  const [context, setContext] = useState<HydratedContext | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { event } = entry;

  const toggle = useCallback(async () => {
    if (expanded) {
      setExpanded(false);
      return;
    }
    setExpanded(true);
    if (context || loading) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetchWithAuth(
        `/api/omi/feedback/events/${encodeURIComponent(
          event.id
        )}/context?report_date=${encodeURIComponent(reportDate)}`
      );
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(
          body?.error || `Failed to load context (${res.status})`
        );
      }
      setContext(await res.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load context");
    } finally {
      setLoading(false);
    }
  }, [expanded, context, loading, event.id, reportDate, fetchWithAuth]);

  return (
    <Card className="[overflow-wrap:anywhere]">
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge>{SURFACE_LABELS[event.surface] ?? event.surface}</Badge>
          <Badge variant="outline">
            {REASON_LABELS[event.reason ?? "not_captured"] ?? event.reason}
          </Badge>
          {event.platform && (
            <Badge variant="secondary">
              {event.platform}
              {event.app_version ? ` ${event.app_version}` : ""}
            </Badge>
          )}
          <span className="text-xs text-muted-foreground">
            {new Date(event.created_at).toLocaleString()}
          </span>
          <span className="ml-auto text-xs text-muted-foreground">
            uid {event.uid.slice(0, 8)}…
          </span>
        </div>
        {event.comment && (
          <CardDescription className="pt-2 text-base leading-relaxed text-foreground">
            “{event.comment}”
          </CardDescription>
        )}
        <div className="pt-1 text-xs text-muted-foreground">
          {followUpSummary(entry)}
          {entry.context.truncated_before && " · earlier turns truncated"}
          {entry.context.truncated_after && " · later turns truncated"}
          {entry.context.resolution_error &&
            ` · context unavailable (${entry.context.resolution_error})`}
          {event.prompt_name &&
            ` · prompt ${event.prompt_name}${
              event.prompt_commit ? `@${event.prompt_commit.slice(0, 7)}` : ""
            }`}
        </div>
      </CardHeader>
      <CardContent>
        <Button
          variant="outline"
          size="sm"
          aria-expanded={expanded}
          onClick={toggle}
        >
          {expanded ? "Hide conversation" : "Show conversation"}
        </Button>

        {expanded && loading && (
          <div className="pt-3 text-sm text-muted-foreground">
            Decrypting conversation…
          </div>
        )}
        {expanded && error && (
          <div className="pt-3 text-sm text-destructive">{error}</div>
        )}
        {expanded && context && (
          <div className="space-y-2 pt-3">
            {context.turns.length === 0 && (
              <div className="text-sm text-muted-foreground">
                No turns could be read back for this event.
              </div>
            )}
            {context.turns.map((turn) => (
              <div
                key={turn.message_id}
                className={
                  turn.position === "rated"
                    ? "rounded border-l-4 border-destructive bg-muted/50 p-2"
                    : "rounded border-l-4 border-transparent p-2"
                }
              >
                <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span className="font-medium">
                    {turn.sender === "human" ? "User" : "Omi"}
                  </span>
                  <span>{formatOffset(turn.seconds_from_rated)}</span>
                  {turn.position === "rated" && (
                    <Badge
                      variant="destructive"
                      className="h-4 px-1 text-[10px]"
                    >
                      thumbs down
                    </Badge>
                  )}
                  {turn.position === "after" && (
                    <Badge variant="outline" className="h-4 px-1 text-[10px]">
                      follow-up
                    </Badge>
                  )}
                </div>
                <div className="whitespace-pre-wrap text-sm leading-relaxed">
                  {turn.text}
                </div>
              </div>
            ))}
            {context.unavailable.length > 0 && (
              <div className="text-xs text-muted-foreground">
                {context.unavailable.length} turn(s) deleted since the report
                ran.
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export default function FeedbackPage() {
  const { fetchWithAuth, token } = useAuthFetch();
  const [date, setDate] = useState(yesterdayUtc());
  const [report, setReport] = useState<Report | null>(null);
  const [pending, setPending] = useState<"load" | "generate" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const beginReport = useLatestRequest();
  const generations = useRef(new Map<string, Promise<void>>());

  const load = useCallback(
    async (target: string, regenerate = false) => {
      // Regeneration and its follow-up GET share ownership of one date.
      const isCurrent = beginReport();
      setReport(null);
      setError(null);
      if (!target) {
        setPending(null);
        return;
      }
      let generation = generations.current.get(target);
      setPending(regenerate || generation ? "generate" : "load");
      const url = `/api/omi/feedback/reports/${encodeURIComponent(target)}`;
      try {
        // A date change or renewed token retires the view, but the server
        // keeps writing. A new reader for that date must wait for the write.
        if (regenerate && !generation) {
          generation = fetchWithAuth(url, { method: "POST" })
            .then(async (result) => {
              if (result.ok) return;
              const body = await result.json().catch(() => ({}));
              throw new Error(
                body?.error || `Failed to generate (${result.status})`
              );
            })
            .finally(() => generations.current.delete(target));
          generations.current.set(target, generation);
        }
        if (generation) {
          await generation;
          if (!isCurrent()) return;
        }
        const res = await fetchWithAuth(url);
        if (!isCurrent()) return;
        if (res.status === 404) {
          setReport(null);
          setError(
            `No report for ${target} yet. The nightly job may not have run — generate it below.`
          );
          return;
        }
        if (!res.ok) {
          const body = await res.json().catch(() => ({}));
          throw new Error(
            body?.error || `Failed to load report (${res.status})`
          );
        }
        const body = await res.json();
        if (!isCurrent()) return;
        if (body.date !== target)
          throw new Error("Report date does not match the selection.");
        setReport(body);
      } catch (e) {
        if (!isCurrent()) return;
        setReport(null);
        setError(e instanceof Error ? e.message : "Failed to load report");
      } finally {
        if (isCurrent()) setPending(null);
      }
    },
    [fetchWithAuth, beginReport]
  );

  useEffect(() => {
    if (token) void load(date);
  }, [token, date, load]);

  return (
    <div className="space-y-6">
      <AdminPageHeader
        title="Negative feedback"
        description="Review daily thumbs-down reports in UTC. Reports store references only. Opening a conversation decrypts its text and logs the read."
        actions={
          <>
            <input
              type="date"
              aria-label="UTC report date"
              value={date}
              onChange={(e) => {
                beginReport();
                setDate(e.target.value);
              }}
              className="h-10 min-w-0 rounded-md border bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring dark:[color-scheme:dark]"
            />
            <Button
              variant="outline"
              onClick={() => void load(date)}
              disabled={!date || pending !== null}
            >
              {pending === "load" ? "Loading…" : "Reload"}
            </Button>
            <Button
              onClick={() => void load(date, true)}
              disabled={!date || pending !== null}
            >
              {pending === "generate" ? "Generating…" : "Regenerate"}
            </Button>
          </>
        }
      />

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        >
          {error}
        </div>
      )}

      {report && report.date === date && (
        <>
          <Card>
            <CardHeader>
              <CardTitle>
                {report.total_negative} thumbs-down on {report.date}
              </CardTitle>
              <CardDescription>
                Generated {new Date(report.generated_at).toLocaleString()}
                {report.truncated && " · report capped, more events exist"}
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              <CountRow
                title="Surface"
                counts={report.counts_by_surface}
                labels={SURFACE_LABELS}
              />
              <CountRow
                title="Reason"
                counts={report.counts_by_reason}
                labels={REASON_LABELS}
              />
              <CountRow title="Platform" counts={report.counts_by_platform} />
            </CardContent>
          </Card>

          <div className="space-y-3">
            {report.entries.map((entry) => (
              <EntryCard
                key={entry.event.id}
                entry={entry}
                reportDate={report.date}
                fetchWithAuth={fetchWithAuth}
              />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
