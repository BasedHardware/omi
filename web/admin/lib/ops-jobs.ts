import { GoogleAuth } from "google-auth-library";
import { DEV_BYPASS_ENABLED } from "@/lib/dev-auth";

/**
 * Scheduled jobs on the office machines live in Control Tower (a small
 * Vercel API + Postgres the machines report to). This server calls it with a
 * Google ID token minted for the Cloud Run runtime identity, so no shared
 * secret is stored here. Control Tower accepts that identity only from its
 * allowlist, shows it the team machines only, and lets it switch jobs on or
 * off (nothing else).
 */
export const CONTROL_TOWER_ORIGIN = "https://control-tower-kappa-three.vercel.app";

export class ControlTowerUnavailableError extends Error {
  constructor(readonly status?: number) {
    super("Control Tower is unavailable");
    this.name = "ControlTowerUnavailableError";
  }
}

export type OpsJob = {
  id: string;
  name: string;
  machine: string;
  runner: string | null;
  owner: string | null;
  schedule: string | null;
  description: string | null;
  enabled: boolean;
  last_run_at: string | null;
  last_status: string | null;
  last_duration_ms: number | null;
  last_summary: string | null;
  last_error_at: string | null;
  last_error_summary: string | null;
  runs_total: number;
  errors_total: number;
};

export type OpsMachine = {
  machine: string;
  last_sync_at: string | null;
  agent_version: string | null;
};

export type OpsRun = {
  started_at: string | null;
  finished_at: string | null;
  status: string | null;
  exit_code: number | null;
  duration_ms: number | null;
  run_count: number | null;
  error_count: number | null;
  skipped_count: number | null;
  summary: string | null;
};

export type OpsEvent = {
  action: string;
  actor: string | null;
  note: string | null;
  at: string;
};

let auth: GoogleAuth | undefined;

/** Bearer for Control Tower: the runtime's Google ID token, or a local dev token. */
async function bearer(): Promise<string> {
  // Local preview only (never in production): a Control Tower token from the
  // developer's own environment.
  const devToken = process.env.CONTROL_TOWER_DEV_TOKEN?.trim();
  if (DEV_BYPASS_ENABLED && devToken) return devToken;
  auth ??= new GoogleAuth();
  const client = await auth.getIdTokenClient(CONTROL_TOWER_ORIGIN);
  const headers: unknown = await client.getRequestHeaders();
  const value =
    headers instanceof Headers
      ? headers.get("authorization")
      : (headers as Record<string, string>)?.Authorization;
  const token = value?.replace(/^Bearer\s+/i, "").trim();
  if (!token) throw new ControlTowerUnavailableError();
  return token;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(CONTROL_TOWER_ORIGIN + path, {
      ...init,
      headers: {
        Authorization: `Bearer ${await bearer()}`,
        "Content-Type": "application/json",
      },
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
  } catch {
    throw new ControlTowerUnavailableError();
  }
  if (!response.ok) throw new ControlTowerUnavailableError(response.status);
  return (await response.json()) as T;
}

const str = (v: unknown) => (typeof v === "string" ? v : null);
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** Only the fields the page shows; anything else Control Tower adds stays out. */
export function pickJob(raw: Record<string, unknown>): OpsJob {
  return {
    id: String(raw.id ?? ""),
    name: String(raw.name ?? raw.id ?? ""),
    machine: String(raw.machine ?? ""),
    runner: str(raw.runner),
    owner: str(raw.owner),
    schedule: str(raw.schedule),
    description: str(raw.description),
    enabled: raw.enabled !== false,
    last_run_at: str(raw.last_run_at),
    last_status: str(raw.last_status),
    last_duration_ms: num(raw.last_duration_ms),
    last_summary: str(raw.last_summary),
    last_error_at: str(raw.last_error_at),
    last_error_summary: str(raw.last_error_summary),
    runs_total: num(raw.runs_total) ?? 0,
    errors_total: num(raw.errors_total) ?? 0,
  };
}

export async function listOpsJobs(): Promise<{ jobs: OpsJob[]; machines: OpsMachine[] }> {
  const data = await call<{ jobs?: Record<string, unknown>[]; machines?: Record<string, unknown>[] }>(
    "/api/jobs"
  );
  return {
    jobs: (data.jobs ?? []).map(pickJob),
    machines: (data.machines ?? []).map((m) => ({
      machine: String(m.machine ?? ""),
      last_sync_at: str(m.last_sync_at),
      agent_version: str(m.agent_version),
    })),
  };
}

export async function opsJobHistory(id: string): Promise<{ runs: OpsRun[]; events: OpsEvent[] }> {
  const data = await call<{ runs?: OpsRun[]; events?: OpsEvent[] }>(
    `/api/history?job=${encodeURIComponent(id)}&limit=30`
  );
  return { runs: data.runs ?? [], events: data.events ?? [] };
}

export async function setOpsJobEnabled(
  id: string,
  enabled: boolean,
  actor: string,
  note?: string
): Promise<{ id: string; enabled: boolean }> {
  return call("/api/jobs", {
    method: "PATCH",
    body: JSON.stringify({ id, enabled, actor, note }),
  });
}
