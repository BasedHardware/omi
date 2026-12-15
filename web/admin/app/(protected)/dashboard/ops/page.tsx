"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import { Fragment, useMemo, useState } from "react";
import useSWR from "swr";
import { formatDistanceToNowStrict } from "date-fns";
import { ChevronDown, ChevronRight, RefreshCw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { useToast } from "@/hooks/use-toast";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import {
  authenticatedFetcher,
  useAuthFetch,
  useAuthToken,
} from "@/hooks/useAuthToken";
import type { OpsEvent, OpsJob, OpsMachine, OpsRun } from "@/lib/ops-jobs";

type JobsPayload = { jobs: OpsJob[]; machines: OpsMachine[] };
type Filter = "all" | "errors" | "off" | "silent";

/** A machine that has not reported for 45 min is probably down. */
const STALE_SYNC_MS = 45 * 60_000;

function ago(iso: string | null): string {
  if (!iso) return "never";
  return `${formatDistanceToNowStrict(new Date(iso))} ago`;
}

function duration(ms: number | null): string {
  if (ms == null) return "";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 120_000) return `${Math.round(ms / 1000)} s`;
  return `${Math.round(ms / 60_000)} min`;
}

function isNotReporting(job: OpsJob): boolean {
  return job.enabled && !job.last_status && job.schedule !== null;
}

function StatusBadge({ job }: { job: OpsJob }) {
  if (!job.enabled) return <Badge variant="outline">Off</Badge>;
  if (!job.last_status)
    return isNotReporting(job) ? (
      <Badge
        variant="secondary"
        title="Not wrapped yet, or has not run since it was"
      >
        Not reporting
      </Badge>
    ) : (
      <Badge variant="secondary">Always-on</Badge>
    );
  if (job.last_status === "ok")
    return (
      <Badge className="border-transparent bg-emerald-600 text-white hover:bg-emerald-600">
        OK
      </Badge>
    );
  if (job.last_status === "skipped")
    return <Badge variant="outline">Skipped</Badge>;
  return (
    <Badge variant="destructive">
      {job.last_status === "error" ? "Error" : job.last_status}
    </Badge>
  );
}

function History({ id }: { id: string }) {
  const { token } = useAuthToken();
  const { data, error, isLoading } = useSWR<{
    runs: OpsRun[];
    events: OpsEvent[];
  }>(
    token
      ? [`/api/omi/ops/jobs/history?id=${encodeURIComponent(id)}`, token]
      : null,
    authenticatedFetcher
  );
  if (isLoading)
    return <p className="text-sm text-muted-foreground">Loading history…</p>;
  if (error || !data)
    return (
      <p className="text-sm text-destructive">Could not load the history.</p>
    );
  return (
    <div className="grid gap-6 md:grid-cols-[2fr_1fr]">
      <div>
        <h4 className="mb-2 text-sm font-semibold">Recent runs</h4>
        {data.runs.length === 0 ? (
          <p className="text-sm text-muted-foreground">No runs reported yet.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {data.runs.map((run, i) => (
              <li key={i} className="flex flex-wrap gap-x-3">
                <span className="w-28 shrink-0 text-muted-foreground">
                  {ago(run.finished_at ?? run.started_at)}
                </span>
                <span
                  className={
                    run.status === "ok"
                      ? "text-emerald-800 dark:text-emerald-300"
                      : run.status === "skipped"
                      ? "text-muted-foreground"
                      : "text-destructive"
                  }
                >
                  {run.status ?? "?"}
                  {(run.run_count ?? 1) > 1 ? ` ×${run.run_count}` : ""}
                </span>
                <span className="text-muted-foreground">
                  {duration(run.duration_ms)}
                </span>
                {run.summary ? (
                  <span className="min-w-0 break-words">{run.summary}</span>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <h4 className="mb-2 text-sm font-semibold">Switched on or off</h4>
        {data.events.length === 0 ? (
          <p className="text-sm text-muted-foreground">No changes yet.</p>
        ) : (
          <ul className="space-y-2 text-sm">
            {data.events.map((event, i) => (
              <li key={i}>
                <span className="font-medium">{event.action}</span>{" "}
                <span className="text-muted-foreground">
                  {ago(event.at)}
                  {event.actor ? ` by ${event.actor}` : ""}
                </span>
                {event.note ? (
                  <div className="text-muted-foreground">{event.note}</div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

export default function OpsJobsPage() {
  const { token } = useAuthToken();
  const { fetchWithAuth } = useAuthFetch();
  const { can } = useAdminAccess();
  const { toast } = useToast();
  const canWrite = can("ops:write");

  const { data, error, isLoading, isValidating, mutate } = useSWR<JobsPayload>(
    token ? ["/api/omi/ops/jobs", token] : null,
    authenticatedFetcher,
    { refreshInterval: 5 * 60_000 }
  );

  const [machine, setMachine] = useState<string>("all");
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [pending, setPending] = useState<OpsJob | null>(null);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);

  const jobs = useMemo(() => data?.jobs ?? [], [data]);
  const counts = useMemo(
    () => ({
      all: jobs.length,
      errors: jobs.filter(
        (j) =>
          j.enabled &&
          j.last_status &&
          j.last_status !== "ok" &&
          j.last_status !== "skipped"
      ).length,
      off: jobs.filter((j) => !j.enabled).length,
      silent: jobs.filter(isNotReporting).length,
    }),
    [jobs]
  );

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return jobs.filter((j) => {
      if (machine !== "all" && j.machine !== machine) return false;
      if (
        filter === "errors" &&
        !(
          j.enabled &&
          j.last_status &&
          j.last_status !== "ok" &&
          j.last_status !== "skipped"
        )
      )
        return false;
      if (filter === "off" && j.enabled) return false;
      if (filter === "silent" && !isNotReporting(j)) return false;
      if (!q) return true;
      return [j.name, j.id, j.description, j.owner, j.schedule]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q));
    });
  }, [jobs, machine, filter, query]);

  async function confirmToggle() {
    if (!pending) return;
    const target = pending;
    const enabled = !target.enabled;
    setSaving(true);
    try {
      const response = await fetchWithAuth("/api/omi/ops/jobs", {
        method: "PATCH",
        body: JSON.stringify({
          id: target.id,
          enabled,
          note: note.trim() || undefined,
        }),
      });
      if (!response.ok) throw new Error(String(response.status));
      await mutate(
        (current) =>
          current && {
            ...current,
            jobs: current.jobs.map((j) =>
              j.id === target.id ? { ...j, enabled } : j
            ),
          },
        { revalidate: true }
      );
      toast({
        title: enabled ? "Switched on" : "Switched off",
        description: `${target.name} on ${target.machine}. The machine picks this up within 15 minutes.`,
      });
      setPending(null);
      setNote("");
    } catch {
      toast({ title: "Could not change the job", variant: "destructive" });
    } finally {
      setSaving(false);
    }
  }

  const now = Date.now();

  return (
    <div className="space-y-6">
      <AdminPageHeader
        title="Scheduled jobs"
        description="Review jobs on office machines. Switching a job off skips its next run and takes effect within 15 minutes."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => mutate()}
            disabled={isValidating}
          >
            <RefreshCw
              className={`mr-2 h-4 w-4 ${isValidating ? "animate-spin" : ""}`}
            />
            Refresh
          </Button>
        }
      />

      {data?.machines?.length ? (
        <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,15rem),1fr))] gap-3">
          {data.machines.map((m) => {
            const stale =
              !m.last_sync_at ||
              now - Date.parse(m.last_sync_at) > STALE_SYNC_MS;
            return (
              <Card
                key={m.machine}
                className={stale ? "border-destructive" : undefined}
              >
                <CardContent className="flex items-center gap-3 px-4 py-3">
                  <span
                    className={`h-2.5 w-2.5 rounded-full ${
                      stale ? "bg-destructive" : "bg-emerald-500"
                    }`}
                  />
                  <div className="text-sm">
                    <div className="font-medium capitalize [overflow-wrap:anywhere]">
                      {m.machine}
                    </div>
                    <div className="text-muted-foreground">
                      {stale ? "not reporting, last " : "reported "}
                      {ago(m.last_sync_at)}
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        {(["all", "errors", "off", "silent"] as Filter[]).map((f) => (
          <Button
            key={f}
            size="sm"
            variant={filter === f ? "default" : "outline"}
            aria-pressed={filter === f}
            onClick={() => setFilter(f)}
          >
            {
              {
                all: "All",
                errors: "Failing",
                off: "Off",
                silent: "Not reporting",
              }[f]
            }
            <span className="ml-1.5 opacity-70">{counts[f]}</span>
          </Button>
        ))}
        <select
          className="h-9 max-w-full rounded-md border bg-background px-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          value={machine}
          onChange={(e) => setMachine(e.target.value)}
          aria-label="Machine"
        >
          <option value="all">All machines</option>
          {(data?.machines ?? []).map((m) => (
            <option key={m.machine} value={m.machine}>
              {m.machine}
            </option>
          ))}
        </select>
        <Input
          className="h-9 w-full sm:w-64"
          placeholder="Search jobs"
          aria-label="Search jobs"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      {error ? (
        <Card>
          <CardContent className="p-6 text-sm">
            Control Tower did not answer.{" "}
            {error?.status === 403
              ? "Your role does not include scheduled jobs."
              : "Try Refresh in a minute; the machines keep running either way."}
          </CardContent>
        </Card>
      ) : isLoading ? (
        <p className="text-sm text-muted-foreground">Loading jobs…</p>
      ) : (
        <div className="overflow-hidden rounded-xl border bg-card text-card-foreground">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-16">On</TableHead>
                <TableHead>Job</TableHead>
                <TableHead className="hidden md:table-cell">Machine</TableHead>
                <TableHead className="hidden lg:table-cell">Schedule</TableHead>
                <TableHead>Last run</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="hidden text-right lg:table-cell">
                  Runs / errors
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.length === 0 ? (
                <TableRow>
                  <TableCell
                    colSpan={7}
                    className="py-8 text-center text-sm text-muted-foreground"
                  >
                    No jobs match.
                  </TableCell>
                </TableRow>
              ) : (
                shown.map((job) => {
                  const expanded = open === job.id;
                  return (
                    <Fragment key={job.id}>
                      <TableRow
                        className="cursor-pointer"
                        onClick={() => setOpen(expanded ? null : job.id)}
                      >
                        <TableCell onClick={(e) => e.stopPropagation()}>
                          <Switch
                            checked={job.enabled}
                            disabled={!canWrite}
                            aria-label={`${
                              job.enabled ? "Switch off" : "Switch on"
                            } ${job.name}`}
                            onCheckedChange={() => {
                              setNote("");
                              setPending(job);
                            }}
                          />
                        </TableCell>
                        <TableCell>
                          <div className="flex items-start gap-1.5">
                            {expanded ? (
                              <ChevronDown className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                            ) : (
                              <ChevronRight className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                            )}
                            <div className="min-w-0">
                              <div className="font-medium">{job.name}</div>
                              {job.description ? (
                                <div className="line-clamp-2 text-xs text-muted-foreground">
                                  {job.description}
                                </div>
                              ) : null}
                            </div>
                          </div>
                        </TableCell>
                        <TableCell className="hidden capitalize md:table-cell">
                          {job.machine}
                        </TableCell>
                        <TableCell className="hidden text-sm lg:table-cell">
                          {job.schedule ?? ""}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-sm">
                          {ago(job.last_run_at)}
                        </TableCell>
                        <TableCell>
                          <StatusBadge job={job} />
                        </TableCell>
                        <TableCell className="hidden text-right text-sm lg:table-cell">
                          {job.runs_total} / {job.errors_total}
                        </TableCell>
                      </TableRow>
                      {expanded ? (
                        <TableRow className="hover:bg-transparent">
                          <TableCell colSpan={7} className="bg-muted/40 p-4">
                            {job.last_error_summary ? (
                              <p className="mb-3 text-sm">
                                <span className="font-medium text-destructive">
                                  Last error
                                </span>{" "}
                                <span className="text-muted-foreground">
                                  {ago(job.last_error_at)}:
                                </span>{" "}
                                {job.last_error_summary}
                              </p>
                            ) : null}
                            <History id={job.id} />
                          </TableCell>
                        </TableRow>
                      ) : null}
                    </Fragment>
                  );
                })
              )}
            </TableBody>
          </Table>
        </div>
      )}

      <AlertDialog
        open={pending !== null}
        onOpenChange={(o) => !o && !saving && setPending(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {pending?.enabled ? "Switch off" : "Switch on"} {pending?.name}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              {pending?.enabled
                ? `It will be skipped on ${pending?.machine} from its next run (within 15 minutes) until someone switches it back on.`
                : `It runs again on ${pending?.machine} from its next scheduled time.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <Input
            placeholder="Why? (optional, shown in the history)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            maxLength={500}
          />
          <AlertDialogFooter>
            <AlertDialogCancel disabled={saving}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={saving}
              onClick={(e) => {
                e.preventDefault();
                confirmToggle();
              }}
            >
              {saving
                ? "Saving…"
                : pending?.enabled
                ? "Switch off"
                : "Switch on"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
