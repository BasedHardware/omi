// Falling back to the next agent when a run dies.
//
// adapter-scoring.ts ranks the connected agents and produces a chain; that
// chain has to survive somewhere, because a spawn cannot observe the failure it
// is supposed to recover from. `spawnBackgroundAgent` creates the durable run
// and returns a receipt, then executes the adapter asynchronously (`void
// execution` in kernel-runs.ts) — so "the agent could not start" lands after
// the caller already has its answer.
//
// The untried remainder of the chain therefore rides on the run itself, and
// this supervisor watches terminal run failures. When a failed run still
// has agents left, it re-dispatches the same prompt to the next one. Each retry
// carries a shorter chain, so the sequence always terminates.
//
// Kernel-side facts come from `agentFallbackPlanForRun`; the decision to retry
// is made here, so the kernel keeps no retry policy of its own.
//
// The chain is not caller metadata. It travels as a kernel-owned stamp
// (`AgentFallbackStamp`) recorded beside the run's metadata: callers cannot
// write it through `metadata`, the kernel strips the fallback keys from any
// metadata it is handed, and a child pinned to its coordinator's session never
// gets a stamp at all. The keys below are written back into the run's metadata
// only so surfaces can read them; nothing decides a retry from them.

import type { AgentEvent } from "./types.js";

/**
 * Run-input key, beside `metadata` rather than inside it, holding the
 * kernel-owned retry stamp. Only `spawnBackgroundAgent` writes it, from its
 * typed `agentFallback` input; `agentFallbackPlanForRun` reads only this.
 */
export const AGENT_FALLBACK_STAMP_KEY = "agentFallback";

/** Run-metadata key showing the untried remainder of the routing chain. */
export const AGENT_FALLBACK_CHAIN_KEY = "agentFallbackChain";

/**
 * Run-metadata key listing the agents that already failed this task, oldest
 * first. This is how a fallback becomes visible: the retry run itself records
 * what it replaced, so any surface reading the run can say "Claude Code failed,
 * Hermes took over" instead of the task quietly changing agents.
 */
export const AGENT_FALLBACK_FROM_KEY = "agentFallbackFrom";

/**
 * Run-metadata key recording the surface ref (usually a pill) the failed task
 * belonged to. The retry cannot rejoin that pill: the pill's session is pinned
 * to the agent that failed, and a live session's adapter is immutable
 * (INV-AGENT-*), so the kernel rejects another agent's run in it. The retry is
 * its own session instead, and carries this link so a surface can show the two
 * as one task.
 */
export const AGENT_FALLBACK_EXTERNAL_REF_KEY = "agentFallbackExternalRef";

/** Every metadata key a surface reads; none of them can be supplied by a caller. */
const AGENT_FALLBACK_METADATA_KEYS = [
  AGENT_FALLBACK_CHAIN_KEY,
  AGENT_FALLBACK_FROM_KEY,
  AGENT_FALLBACK_EXTERNAL_REF_KEY,
] as const;

/**
 * What a run needs for a later failure to be retried, owned by the kernel.
 *
 * `allowedAdapterIds` is the originating caller's authority, persisted: every
 * agent that caller was allowed to start when it spawned the task. Provider
 * boundaries are per adapter, so a credential-scope check alone would let a
 * Hermes task be retried on Claude Code; every hop is checked against this
 * set instead, and it never grows.
 */
export interface AgentFallbackStamp {
  /** Agents still untried, in order. */
  readonly chain: readonly string[];
  /** Every agent the originating caller was allowed to start. */
  readonly allowedAdapterIds: readonly string[];
  /** Agents that already failed this task, oldest first. */
  readonly failedAdapterIds?: readonly string[];
  /** The surface ref (usually a pill) the original task belonged to. */
  readonly externalRef?: { readonly kind: string; readonly id: string };
}

/** Caller metadata with every fallback key removed: callers cannot set them. */
export function withoutAgentFallbackMetadata(
  metadata: Record<string, unknown> | undefined,
): Record<string, unknown> {
  const clean = { ...(metadata ?? {}) };
  for (const key of AGENT_FALLBACK_METADATA_KEYS) delete clean[key];
  return clean;
}

/**
 * The metadata a run is stored with: the caller's, stripped of fallback keys,
 * plus the read-only view of the kernel's stamp when there is one.
 */
export function runMetadataWithAgentFallback(
  metadata: Record<string, unknown> | undefined,
  stamp: AgentFallbackStamp | undefined,
): Record<string, unknown> {
  const clean = withoutAgentFallbackMetadata(metadata);
  if (!stamp) return clean;
  return {
    ...clean,
    [AGENT_FALLBACK_CHAIN_KEY]: [...stamp.chain],
    ...(stamp.failedAdapterIds?.length ? { [AGENT_FALLBACK_FROM_KEY]: [...stamp.failedAdapterIds] } : {}),
    ...(stamp.externalRef ? { [AGENT_FALLBACK_EXTERNAL_REF_KEY]: { ...stamp.externalRef } } : {}),
  };
}

/** The one event that means an agent finished without doing the job. */
const RUN_FAILED_EVENT = "run.failed";

/**
 * A hard ceiling on retries per originating request, independent of the chain
 * length. The chain already shrinks on every hop; this only bounds pathological
 * cases such as hand-written metadata.
 */
const MAX_FALLBACKS_PER_REQUEST = 4;

export interface AgentFallbackPlan {
  readonly ownerId: string;
  readonly sessionId: string;
  /** The run that just failed. */
  readonly failedRunId: string;
  readonly clientId: string;
  /** Request id of the failed run, used to derive the retry's own id. */
  readonly requestId: string;
  readonly prompt: string;
  readonly cwd?: string;
  /** How the failed run ran; the retry keeps it rather than defaulting to act. */
  readonly mode: "ask" | "act";
  /** The surface the failed run was admitted for. */
  readonly surfaceKind: string;
  readonly title?: string;
  /** The agent that just failed. */
  readonly failedAdapterId: string;
  /** The agent to try now. */
  readonly nextAdapterId: string;
  /** Agents still untried after this one. */
  readonly remainingChain: readonly string[];
  /** The caller's own metadata for the retry, with every fallback key removed. */
  readonly metadata: Record<string, unknown>;
  /** The retry's stamp: `remainingChain`, the same allowed set, the failed trail. */
  readonly agentFallback: AgentFallbackStamp;
}

export interface AgentFallbackSpawnInput {
  ownerId: string;
  clientId: string;
  requestId: string;
  prompt: string;
  adapterId: string;
  defaultAdapterId: string;
  cwd?: string;
  mode: "ask" | "act";
  surfaceKind: string;
  title?: string;
  mcpServers?: Record<string, unknown>[];
  /** The same retry budget and recovery hook a control-tool spawn of this agent gets. */
  maxAttempts?: number;
  recoverAfterError?: (error: unknown) => Promise<boolean>;
  metadata: Record<string, unknown>;
  agentFallback: AgentFallbackStamp;
  trustedUserSpawn: true;
}

/** What the daemon needs to build a run's MCP servers (screen context, Omi tools). */
export interface AgentFallbackMcpServerInput {
  ownerId: string;
  clientId: string;
  requestId: string;
  adapterId: string;
  mode: "ask" | "act";
  cwd?: string;
  surfaceKind: string;
}

export interface AgentFallbackSupervisorOptions {
  /** Kernel-side facts about a failed run. Null when nothing is left to try. */
  planForRun: (runId: string) => AgentFallbackPlan | null;
  /** Starts the retry. Rejections are logged, never thrown at the emitter. */
  spawn: (input: AgentFallbackSpawnInput) => Promise<unknown>;
  /**
   * Builds the retry's MCP servers. They are request-scoped (bound to the
   * request id and adapter), so the failed run's servers cannot be reused: the
   * retry gets its own, built for its own request id and agent.
   */
  buildMcpServers?: (input: AgentFallbackMcpServerInput) => Record<string, unknown>[] | undefined;
  /**
   * The recovery inputs a control-tool spawn of this agent gets
   * (`controlRunRecovery`: `maxAttempts`, `recoverAfterError`), so a retry is
   * not weaker than the run it replaces.
   */
  recoverRunInput?: (adapterId: string) => AgentFallbackRecoveryInput;
  /**
   * Whether this owner still holds the runtime. The caller's execution lease
   * has ended by the time a run fails, so the retry cannot inherit it; instead
   * a retry is never started for an owner who signed out or was replaced.
   */
  isOwnerActive?: (ownerId: string) => boolean;
  log?: (message: string) => void;
}

export interface AgentFallbackRecoveryInput {
  maxAttempts?: number;
  recoverAfterError?: (error: unknown) => Promise<boolean>;
}

/**
 * A kernel event subscriber that retries failed runs on their next agent.
 *
 * Returns synchronously: subscribers run inside the kernel's emit path, so the
 * retry is started and awaited out of band. A failure to re-dispatch is logged
 * and dropped — a broken fallback must never take down the run that reported it.
 */
export function createAgentFallbackSupervisor(
  options: AgentFallbackSupervisorOptions,
): (event: AgentEvent) => void {
  const { planForRun, spawn, buildMcpServers, recoverRunInput, isOwnerActive, log } = options;
  // A run reports terminal failure once, but a duplicate emit must not spawn
  // twice; ids are retained only while the process lives.
  const handledRunIds = new Set<string>();

  return (event: AgentEvent): void => {
    if (event.type !== RUN_FAILED_EVENT || !event.runId) return;
    if (handledRunIds.has(event.runId)) return;

    const plan = planForRun(event.runId);
    if (!plan) return;

    if (isOwnerActive && !isOwnerActive(plan.ownerId)) {
      log?.(`agent_fallback_skipped run=${plan.failedRunId} reason=owner_inactive`);
      return;
    }

    const attempt = fallbackAttemptNumber(plan);
    if (attempt > MAX_FALLBACKS_PER_REQUEST) {
      log?.(`agent_fallback_exhausted run=${plan.failedRunId} attempts=${attempt}`);
      return;
    }

    handledRunIds.add(event.runId);
    if (handledRunIds.size > 512) {
      // Bounded so a long-lived daemon cannot grow this without limit.
      const oldest = handledRunIds.values().next().value as string | undefined;
      if (oldest) handledRunIds.delete(oldest);
    }

    log?.(
      `agent_fallback run=${plan.failedRunId} from=${plan.failedAdapterId} next=${plan.nextAdapterId} remaining=${plan.remainingChain.length}`,
    );
    const requestId = fallbackRequestId(plan, attempt);
    const surface = {
      mode: plan.mode,
      surfaceKind: plan.surfaceKind,
      ...(plan.title !== undefined ? { title: plan.title } : {}),
    };
    let mcpServers: Record<string, unknown>[] | undefined;
    let recovery: AgentFallbackRecoveryInput = {};
    try {
      recovery = recoverRunInput?.(plan.nextAdapterId) ?? {};
      mcpServers = buildMcpServers?.({
        ownerId: plan.ownerId,
        clientId: plan.clientId,
        requestId,
        adapterId: plan.nextAdapterId,
        mode: plan.mode,
        cwd: plan.cwd,
        surfaceKind: plan.surfaceKind,
      });
    } catch (error) {
      // Subscribers run inside the kernel's emit path: never throw from here.
      log?.(`agent_fallback_failed run=${plan.failedRunId} next=${plan.nextAdapterId} error=${
        error instanceof Error ? error.message : String(error)
      }`);
      return;
    }
    void spawn({
      ownerId: plan.ownerId,
      clientId: plan.clientId,
      requestId,
      prompt: plan.prompt,
      adapterId: plan.nextAdapterId,
      defaultAdapterId: plan.nextAdapterId,
      cwd: plan.cwd,
      ...surface,
      ...(mcpServers ? { mcpServers } : {}),
      ...(recovery.maxAttempts !== undefined ? { maxAttempts: recovery.maxAttempts } : {}),
      ...(recovery.recoverAfterError ? { recoverAfterError: recovery.recoverAfterError } : {}),
      metadata: plan.metadata,
      agentFallback: plan.agentFallback,
      // The retry runs on daemon authority, bounded by the originating caller's
      // persisted allowed set (checked in agentFallbackPlanForRun) and by the
      // owner still holding the runtime (checked above). It has no caller
      // session or execution lease of its own: that caller's turn has ended.
      trustedUserSpawn: true,
    }).catch((error: unknown) => {
      log?.(
        `agent_fallback_failed run=${plan.failedRunId} next=${plan.nextAdapterId} error=${
          error instanceof Error ? error.message : String(error)
        }`,
      );
    });
  };
}

/** How many hops this request has already taken, derived from its request id. */
function fallbackAttemptNumber(plan: AgentFallbackPlan): number {
  const match = /-fallback-(\d+)$/.exec(plan.requestId);
  return match ? Number(match[1]) + 1 : 1;
}

/** A distinct request id per hop, so no retry replays an earlier one by key. */
function fallbackRequestId(plan: AgentFallbackPlan, attempt: number): string {
  const base = plan.requestId.replace(/-fallback-\d+$/, "");
  return `${base}-fallback-${attempt}`;
}
