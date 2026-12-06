import type {
  AdapterAttemptResult,
  AdapterBindingHandle,
  CancelDispatchResult,
  OpenedBinding,
  RuntimeAdapter,
} from "../adapters/interface.js";
import { adapterCapabilitiesFor, isProductionAdapterId } from "../adapters/interface.js";
import { routeAgentRequest, type AgentRoute, type AgentRouteRequest } from "./agent-routing.js";
import { credentialScopeForBoundary, providerBoundaryForAdapter } from "./execution-policy.js";
import type { AdapterCandidate, AgentTaskRequirements } from "./adapter-scoring.js";
import {
  AGENT_FALLBACK_CHAIN_KEY,
  AGENT_FALLBACK_EXTERNAL_REF_KEY,
  AGENT_FALLBACK_FROM_KEY,
  type AgentFallbackPlan,
} from "./agent-fallback.js";
import type { OutboundMessage } from "../protocol.js";
import { AdapterRegistry } from "./adapter-registry.js";
import { AdapterRuntimeError, failureFromError } from "./failures.js";
import {
  clearOwnerSurfaceState,
  importLegacyMainChatSessions,
  resolveSurfaceSession,
  type LegacyMainChatSessionEntry,
  type ResolveSurfaceSessionInput,
  type ResolveSurfaceSessionResult,
} from "./surface-session.js";
import type {
  AdapterBinding,
  AgentArtifact,
  AgentDelegation,
  AgentRun,
  AgentSession,
  AgentStore,
  AgentGrant,
  NewAgentArtifact,
  NewAgentGrant,
  RunAttempt,
  RunStatus,
  DelegationStatus,
  DesktopAttentionOverride,
  NewDesktopCoordinatorDispatch,
  DesktopCoordinatorDispatch,
  NewDesktopContextPacket,
} from "./types.js";
import { buildDesktopActionQueue, type DesktopActionQueueItem } from "./desktop-action-queue.js";
import { buildDesktopContextPacket, type BuiltDesktopContextPacket, type DesktopContextPacketBuildInput } from "./desktop-context-packet.js";
import {
  DesktopIntentRouter,
  type DesktopIntentEffectKind,
  type DesktopIntentRoute,
  type DesktopIntentRouteAuthority,
  type DesktopIntentRouteRequest,
  type DesktopIntentSyntaxFacts,
  type DesktopIntentTarget,
} from "./desktop-intent-router.js";
import { OmiArtifactStorage } from "./artifact-storage.js";
import { writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import {
  ACTIVE_STATUSES,
  TERMINAL_STATUSES,
  DEFAULT_DELEGATION_MAX_DEPTH,
  HARD_DELEGATION_MAX_DEPTH,
  DEFAULT_DELEGATION_MAX_BUDGET_USD,
  HARD_DELEGATION_MAX_BUDGET_USD,
  requiresVerifiedContextDispatch,
  bindingMetadata,
  stableHash,
  stableJsonStringify,
  stableMcpServerConfig,
  stableJsonHash,
  parseJsonObject,
  placeholders,
  isStaleBindingError,
  messageFrom,
  boundedLimit,
  sessionFromRow,
  runFromRow,
  delegationFromRow,
  delegationValues,
  buildDelegatedPrompt,
  requiredChildSessionId,
  attemptFromRow,
  bindingFromRow,
  eventFromRow,
  artifactFromRow,
  desktopDispatchFromRow,
  desktopArtifactDeliveryFromRow,
  desktopMemoryCandidateFromRow,
  desktopTaskCandidateFromRow,
  desktopAttentionOverrideFromRow,
  dispatchToQueueInput,
  deliveryToQueueInput,
  memoryCandidateToQueueInput,
  taskCandidateToQueueInput,
  overrideToQueueInput,
  intentCandidateStatus,
  updateByColumns,
  queueRunGoalText,
  stringValue,
  numberValue,
  nullableString,
  nullableNumber,
  nullableText,
  text,
} from "./kernel-support.js";
import type {
  KernelSessionResolutionInput,
  ExecuteAgentRunInput,
  KernelRunResult,
  CancelRunResult,
  ListSessionsInput,
  KernelSessionSummary,
  GetRunInput,
  KernelRunDetails,
  InspectArtifactsInput,
  DesktopAwarenessSnapshotInput,
  DesktopAwarenessSnapshot,
  DesktopActionQueueInput,
  DesktopOpenLoopsInput,
  DesktopContextPacketPersistInput,
  ResolveDesktopDispatchInput,
  ResolveDesktopDispatchResult,
  UpdateArtifactLifecycleInput,
  UpdateArtifactLifecycleResult,
  PersistArtifactInput,
  InvalidateBindingsInput,
  InvalidateBindingsResult,
  StaleProcessLocalBindingsInput,
  StaleProcessLocalBindingsResult,
  SendAgentMessageInput,
  SpawnBackgroundAgentInput,
  SpawnBackgroundAgentResult,
  DelegateAgentInput,
  DelegateAgentResult,
  KernelEventSubscriber,
  AgentRuntimeKernelOptions,
} from "./kernel-types.js";
import { StaleAdapterBindingError } from "./kernel-types.js";

import { KernelSessions } from "./kernel-sessions.js";
import {
  buildWorkstreamOpenLoopSnapshot,
  deliverDesktopTaskCandidate,
  exportWorkstreamContinuationCheckpoint,
  importWorkstreamContinuationCheckpoint,
  migrateTaskSessionsToWorkstreams,
  persistWorkstreamArtifactVersion,
  persistAuthorizedPreparedArtifact,
  persistWorkstreamContextPacket,
  projectWorkstreamContinuity,
  projectCanonicalCandidateResolution,
  readWorkstreamContinuationCheckpoint,
  reconcileLegacyTaskCandidateOutbox,
  resolveWorkstreamSession,
  type CanonicalCandidateTransport,
  type PersistWorkstreamArtifactVersionInput,
  type PersistAuthorizedPreparedArtifactInput,
  type PersistWorkstreamContextInput,
  type TaskSessionMigrationReport,
  type WorkstreamContinuationCheckpoint,
  type WorkstreamOpenLoopSnapshot,
  type WorkstreamProductContext,
  type WorkstreamSessionInput,
} from "./workstream-continuity.js";

export class AgentRuntimeKernel extends KernelSessions {
  private readonly desktopIntentRouter = new DesktopIntentRouter();

  resolveWorkstreamSession(input: WorkstreamSessionInput): ResolveSurfaceSessionResult {
    return resolveWorkstreamSession(this.store, input);
  }

  persistWorkstreamContextPacket(input: PersistWorkstreamContextInput): BuiltDesktopContextPacket {
    return persistWorkstreamContextPacket(this.store, input);
  }

  persistWorkstreamArtifactVersion(input: PersistWorkstreamArtifactVersionInput) {
    return persistWorkstreamArtifactVersion(this.store, input);
  }

  persistAuthorizedPreparedArtifact(input: PersistAuthorizedPreparedArtifactInput) {
    return persistAuthorizedPreparedArtifact(this.store, input);
  }

  projectWorkstreamContinuity(input: { ownerId: string; workstreamId: string; nowMs?: number }) {
    return projectWorkstreamContinuity(this.store, input);
  }

  exportWorkstreamContinuationCheckpoint(input: WorkstreamSessionInput & {
    sourceRuntimeId?: string;
    context: WorkstreamProductContext;
    ttlMs: number;
    nowMs?: number;
    exportDispatchId?: string;
  }): WorkstreamContinuationCheckpoint {
    return exportWorkstreamContinuationCheckpoint(this.store, {
      ...input,
      sourceRuntimeId: input.sourceRuntimeId ?? this.runtimeNodeId,
    });
  }

  importWorkstreamContinuationCheckpoint(
    checkpoint: WorkstreamContinuationCheckpoint,
    input: { targetRuntimeId?: string; nowMs?: number } = {},
  ): ResolveSurfaceSessionResult {
    return importWorkstreamContinuationCheckpoint(this.store, checkpoint, {
      ...input,
      targetRuntimeId: input.targetRuntimeId ?? this.runtimeNodeId,
    });
  }

  deliverDesktopTaskCandidate(input: {
    ownerId: string;
    candidateId: string;
    transport: CanonicalCandidateTransport;
    nowMs?: () => number;
  }) {
    return deliverDesktopTaskCandidate(this.store, input);
  }

  projectCanonicalCandidateResolution(input: Parameters<typeof projectCanonicalCandidateResolution>[1]) {
    return projectCanonicalCandidateResolution(this.store, input);
  }

  reconcileLegacyTaskCandidateOutbox(input: Parameters<typeof reconcileLegacyTaskCandidateOutbox>[1]) {
    return reconcileLegacyTaskCandidateOutbox(this.store, input);
  }

  readWorkstreamContinuationCheckpoint(input: Parameters<typeof readWorkstreamContinuationCheckpoint>[1]) {
    return readWorkstreamContinuationCheckpoint(this.store, input);
  }

  buildWorkstreamOpenLoopSnapshot(input: {
    ownerId?: string;
    ttlMs?: number;
    nowMs?: number;
    limit?: number;
  } = {}): WorkstreamOpenLoopSnapshot {
    const ownerId = input.ownerId ?? "desktop-local-user";
    const sessionWorkstreamIds = new Map(
      this.store
        .allRows(
          `SELECT session_id, external_ref_id FROM sessions
           WHERE owner_id = ? AND external_ref_kind = 'workstream'`,
          [ownerId],
        )
        .map((row) => [String(row.session_id), String(row.external_ref_id)] as const),
    );
    return buildWorkstreamOpenLoopSnapshot({
      ownerId,
      sourceRuntimeId: this.runtimeNodeId,
      actionQueue: this.listDesktopActionQueue({ ownerId, limit: input.limit }),
      sessionWorkstreamIds,
      ttlMs: input.ttlMs,
      nowMs: input.nowMs,
    });
  }

  migrateTaskSessionsToWorkstreams(input: {
    ownerId: string;
    mappings: Array<{ taskId: string; workstreamId: string }>;
    nowMs?: number;
  }): TaskSessionMigrationReport {
    return migrateTaskSessionsToWorkstreams(this.store, {
      ...input,
      sourceRuntimeId: this.runtimeNodeId,
    });
  }

  buildDesktopAwarenessSnapshot(input: DesktopAwarenessSnapshotInput): DesktopAwarenessSnapshot {
    const ownerId = input.ownerId ?? "desktop-local-user";
    const limit = boundedLimit(input.limit, 50, 200);
    const sessions = this.listSessions({ ownerId, limit });
    const runs = this.store
      .allRows(
        `SELECT r.*
         FROM runs r
         JOIN sessions s ON s.session_id = r.session_id
         WHERE s.owner_id = ?
         ORDER BY r.updated_at_ms DESC
         LIMIT ?`,
        [ownerId, limit],
      )
      .map(runFromRow);
    const dispatches = this.readDesktopDispatches(ownerId, limit);
    const artifactDeliveries = this.readDesktopArtifactDeliveries(ownerId, limit);
    const memoryCandidates = this.readDesktopMemoryCandidates(ownerId, limit);
    const taskCandidates = this.readDesktopTaskCandidates(ownerId, limit);
    return {
      ownerId,
      generatedAtMs: Date.now(),
      sessions,
      runs,
      dispatches,
      artifactDeliveries,
      memoryCandidates,
      taskCandidates,
      actionQueue: this.listDesktopActionQueue({ ownerId, limit }),
      runtime: {
        activeExecutionCount: this.activeExecutions.size,
        registeredAdapters: this.registry.adapterIds(),
      },
    };
  }

  listDesktopActionQueue(input: DesktopActionQueueInput): DesktopActionQueueItem[] {
    const ownerId = input.ownerId ?? "desktop-local-user";
    const limit = boundedLimit(input.limit, 50, 200);
    const nowMs = Date.now();
    const runWindow = this.readDesktopQueueRuns(ownerId, Math.max(limit * 5, 200));
    const queue = buildDesktopActionQueue({
      nowMs,
      staleAfterMs: input.staleAfterMs,
      dispatches: this.readDesktopDispatches(ownerId, limit).map(dispatchToQueueInput),
      runs: runWindow,
      runItemLimit: limit,
      runSuppressionContext: runWindow,
      artifactDeliveries: this.readDesktopArtifactDeliveries(ownerId, limit).map(deliveryToQueueInput),
      candidates: [
        ...this.readDesktopMemoryCandidates(ownerId, limit).map(memoryCandidateToQueueInput),
        ...this.readDesktopTaskCandidates(ownerId, limit).map(taskCandidateToQueueInput),
      ],
      overrides: this.readDesktopAttentionOverrides(ownerId).map(overrideToQueueInput),
    });
    return queue.slice(0, limit);
  }

  listDesktopAttentionOverrides(ownerId: string): DesktopAttentionOverride[] {
    return this.readDesktopAttentionOverrides(ownerId);
  }

  setDesktopAttentionOverride(input: {
    ownerId: string;
    subjectKind: string;
    subjectId: string;
    dismissedAtMs?: number | null;
    hiddenUntilMs?: number | null;
    reason?: string | null;
  }): DesktopAttentionOverride {
    return this.store.upsertDesktopAttentionOverride({
      ownerId: input.ownerId,
      subjectKind: input.subjectKind,
      subjectId: input.subjectId,
      dismissedAtMs: input.dismissedAtMs ?? null,
      hiddenUntilMs: input.hiddenUntilMs ?? null,
      reason: input.reason ?? null,
    });
  }

  getDesktopOpenLoops(input: DesktopOpenLoopsInput): WorkstreamOpenLoopSnapshot {
    return this.buildWorkstreamOpenLoopSnapshot(input);
  }

  persistDesktopContextPacket(input: DesktopContextPacketPersistInput): BuiltDesktopContextPacket {
    const ownerId = input.ownerId ?? "desktop-local-user";
    this.validateSensitiveContextDispatches({ ...input, ownerId });
    const built = buildDesktopContextPacket({ ...input, ownerId });
    this.withTransaction(() => {
      this.store.insertDesktopContextPacket({
        ...(built.packet as unknown as NewDesktopContextPacket),
        packetJson: JSON.stringify(built.packet.packetJson),
        redactedPreviewJson: JSON.stringify(built.packet.redactedPreviewJson),
      });
      for (const accessLog of built.accessLogs) {
        this.store.insertDesktopContextAccessLog(accessLog);
      }
    });
    return built;
  }

  routeDesktopIntent(input: DesktopIntentRouteRequest & { ownerId?: string; callerSessionId?: string }): DesktopIntentRoute {
    const ownerId = input.ownerId ?? "desktop-local-user";
    const caller = this.desktopIntentCallerAuthority({
      ownerId,
      callerSessionId: input.callerSessionId,
      requestedSurfaceKind: input.surfaceKind,
    });
    const request = this.desktopIntentRequest(input, caller.surfaceKind);
    return this.desktopIntentRouter.route(request, this.desktopIntentAuthority(ownerId, caller.executionRole, request.syntaxFacts));
  }

  async applyDesktopIntentEffect<T>(
    input: {
      ownerId?: string;
      callerSessionId?: string;
      restrictiveCallerExecutionRole?: "coordinator" | "leaf";
      surfaceKind: string;
      snapshotVersion?: string;
      utterance: string;
      effect: DesktopIntentEffectKind;
      syntaxFacts?: DesktopIntentSyntaxFacts;
    },
    effect: (decision: Extract<DesktopIntentRoute, { intent: DesktopIntentEffectKind }>) => T | Promise<T>,
  ): Promise<{ decision: Extract<DesktopIntentRoute, { intent: DesktopIntentEffectKind }>; result: T }> {
    const ownerId = input.ownerId ?? "desktop-local-user";
    const caller = this.desktopIntentCallerAuthority({
      ownerId,
      callerSessionId: input.callerSessionId,
      requestedSurfaceKind: input.surfaceKind,
      restrictiveCallerExecutionRole: input.restrictiveCallerExecutionRole,
    });
    const request: DesktopIntentRouteRequest = {
      utterance: input.utterance,
      surfaceKind: caller.surfaceKind,
      snapshotVersion: input.snapshotVersion,
      syntaxFacts: input.syntaxFacts,
      proposal: { intent: input.effect },
    };
    const applied = await this.desktopIntentRouter.routeAndApply(
      request,
      this.desktopIntentAuthority(ownerId, caller.executionRole, input.syntaxFacts),
      input.effect,
      effect,
    );
    return applied as {
      decision: Extract<DesktopIntentRoute, { intent: DesktopIntentEffectKind }>;
      result: T;
    };
  }

  private desktopIntentRequest(
    input: DesktopIntentRouteRequest & { callerSessionId?: string },
    surfaceKind: string,
  ): DesktopIntentRouteRequest {
    return {
      utterance: input.utterance,
      surfaceKind,
      taskId: input.taskId,
      snapshotVersion: input.snapshotVersion,
      syntaxFacts: input.syntaxFacts,
      proposal: input.proposal,
    };
  }

  private desktopIntentCallerAuthority(input: {
    ownerId: string;
    callerSessionId?: string;
    requestedSurfaceKind: string;
    restrictiveCallerExecutionRole?: "coordinator" | "leaf";
  }): { executionRole: "coordinator" | "leaf"; surfaceKind: string } {
    let executionRole: "coordinator" | "leaf" = "coordinator";
    let surfaceKind = input.requestedSurfaceKind;
    if (input.callerSessionId) {
      const session = this.readSession(input.callerSessionId);
      this.assertSessionOwner(session, input.ownerId);
      executionRole = session.executionRole;
      surfaceKind = session.surfaceKind;
    }
    // A call-site hint can only reduce authority. It can never promote a
    // persisted leaf session into a coordinator.
    if (input.restrictiveCallerExecutionRole === "leaf") {
      executionRole = "leaf";
    }
    return { executionRole, surfaceKind };
  }

  /**
   * The registered adapters, paired with their declared capabilities, as
   * selection candidates. Placeholder adapters are excluded — they are
   * registerable but cannot run a task.
   */
  private connectedAdapterCandidates(): readonly AdapterCandidate[] {
    return this.registry
      .adapterIds()
      .filter(isProductionAdapterId)
      .map((adapterId) => ({ adapterId, capabilities: adapterCapabilitiesFor(adapterId) }));
  }

  /**
   * Resolve which agent should run an utterance, against the adapters actually
   * registered in this runtime.
   *
   * Callers use this when no adapter was named explicitly in the request. It
   * returns a decision only — `install_required` and `no_agent_available` are
   * answers for the user, not failures — and the caller still passes the chosen
   * provider through the normal `applyDesktopIntentEffect` authority checks.
   */
  resolveAgentRoute(
    utterance: string,
    requirements?: AgentTaskRequirements,
    caller: Pick<AgentRouteRequest, "defaultAdapterId" | "isAllowed"> = {},
  ): AgentRoute {
    return routeAgentRequest({
      utterance,
      connected: this.connectedAdapterCandidates(),
      requirements,
      ...caller,
    });
  }

  /**
   * Everything needed to retry a failed run on the next agent in its chain, or
   * null when that run has no untried agents left.
   *
   * The kernel exposes the facts; it does not decide whether to retry. The
   * policy lives in agent-fallback.ts, which is what the daemon subscribes.
   */
  agentFallbackPlanForRun(runId: string): AgentFallbackPlan | null {
    let run: AgentRun;
    try {
      run = this.readRun(runId);
    } catch {
      return null;
    }

    const input = parseJsonObject(run.inputJson) as Record<string, unknown>;
    const rawMetadata = input.metadata;
    const metadata =
      rawMetadata && typeof rawMetadata === "object" && !Array.isArray(rawMetadata)
        ? (rawMetadata as Record<string, unknown>)
        : {};
    const chain = metadata[AGENT_FALLBACK_CHAIN_KEY];
    if (!Array.isArray(chain)) return null;

    // Run metadata is caller-supplied, so the chain is re-validated on read
    // rather than trusted. Only a real production adapter that is actually
    // registered in this runtime can be retried, which makes explicit what was
    // previously only implied by chains being built solely by
    // `resolveAgentRoute`: a hand-written `agentFallbackChain` cannot point the
    // retry at an arbitrary or unregistered provider.
    let session: AgentSession;
    try {
      session = this.readSession(run.sessionId);
    } catch {
      return null;
    }

    // A retry also stays inside the failed session's credential scope
    // (INV-AGENT-*: never select outside the session's provider boundary). A
    // local agent's failure must never re-send the prompt and cwd to Omi cloud,
    // or a managed run's to a local agent, without the user choosing it.
    const scope = credentialScopeForBoundary(session.providerBoundary);
    const untried = chain.filter(
      (id): id is string =>
        typeof id === "string"
        && isProductionAdapterId(id)
        && this.registry.has(id)
        && credentialScopeForBoundary(providerBoundaryForAdapter(id)) === scope,
    );
    if (untried.length === 0) return null;

    const prompt = typeof input.prompt === "string" ? input.prompt : "";
    if (!prompt) return null;

    const [nextAdapterId, ...remainingChain] = untried;
    // The session is pinned to the agent that ran, so its default adapter is
    // the one that just failed.
    const failedAdapterId = session.defaultAdapterId;
    const previouslyFailed = Array.isArray(metadata[AGENT_FALLBACK_FROM_KEY])
      ? (metadata[AGENT_FALLBACK_FROM_KEY] as unknown[]).filter(
          (id): id is string => typeof id === "string",
        )
      : [];
    // The remainder is carried forward so each retry shortens the chain and the
    // sequence always terminates; the failed-agent trail grows alongside it so
    // the surface can name every agent that was tried.
    const nextMetadata = {
      ...metadata,
      [AGENT_FALLBACK_CHAIN_KEY]: remainingChain,
      [AGENT_FALLBACK_FROM_KEY]: [...previouslyFailed, failedAdapterId],
      // The pill stays with the failed run's session, which is pinned to the
      // agent that failed; the retry links back to it instead.
      ...(session.externalRefKind && session.externalRefId
        ? { [AGENT_FALLBACK_EXTERNAL_REF_KEY]: { kind: session.externalRefKind, id: session.externalRefId } }
        : metadata[AGENT_FALLBACK_EXTERNAL_REF_KEY] !== undefined
          ? { [AGENT_FALLBACK_EXTERNAL_REF_KEY]: metadata[AGENT_FALLBACK_EXTERNAL_REF_KEY] }
          : {}),
    };

    // The retry is the same task, so it keeps how the failed run ran: its mode,
    // the surface it was admitted for, and its title.
    const admittedSurface = typeof input.surfaceKind === "string" ? input.surfaceKind : undefined;
    return {
      ownerId: session.ownerId,
      sessionId: run.sessionId,
      failedRunId: run.runId,
      clientId: run.clientId,
      requestId: run.requestId,
      prompt,
      cwd: run.cwd ?? undefined,
      mode: run.mode,
      surfaceKind: admittedSurface ?? session.surfaceKind,
      title: session.title ?? undefined,
      failedAdapterId,
      nextAdapterId,
      remainingChain,
      metadata: nextMetadata,
    };
  }

  private desktopIntentAuthority(
    ownerId: string,
    callerExecutionRole: "coordinator" | "leaf",
    syntaxFacts: DesktopIntentSyntaxFacts | undefined,
  ): DesktopIntentRouteAuthority {
    return {
      ownerId,
      callerExecutionRole,
      availableAdapterIds: this.registry.adapterIds(),
      continuationTarget: this.desktopIntentContinuationTarget(ownerId, syntaxFacts),
      parentRunAvailable: this.desktopIntentParentRunAvailable(ownerId, syntaxFacts?.parentRunId),
      nowMs: Date.now(),
    };
  }

  private desktopIntentContinuationTarget(
    ownerId: string,
    syntaxFacts: DesktopIntentSyntaxFacts | undefined,
  ): DesktopIntentTarget | null {
    const requestedSessionId = syntaxFacts?.explicitSessionId?.trim() || null;
    const requestedRunId = syntaxFacts?.explicitRunId?.trim() || null;
    if (!requestedSessionId && !requestedRunId) return null;
    try {
      const run = requestedRunId ? this.readRun(requestedRunId) : null;
      const sessionId = requestedSessionId ?? run?.sessionId ?? null;
      if (!sessionId || (run && run.sessionId !== sessionId)) return null;
      const session = this.readSession(sessionId);
      this.assertSessionOwner(session, ownerId);
      return {
        sessionId,
        runId: run?.runId ?? null,
        status: session.status === "open" ? "open" : "closed",
      };
    } catch {
      return null;
    }
  }

  private desktopIntentParentRunAvailable(ownerId: string, parentRunId: string | null | undefined): boolean | undefined {
    const normalizedParentRunId = parentRunId?.trim();
    if (!normalizedParentRunId) return undefined;
    try {
      this.assertRunOwner(this.readRun(normalizedParentRunId), ownerId);
      return true;
    } catch {
      return false;
    }
  }

  createDesktopDispatch(input: NewDesktopCoordinatorDispatch): DesktopCoordinatorDispatch {
    return this.store.insertDesktopDispatch(input);
  }

  resolveDesktopDispatch(dispatchId: string, input: ResolveDesktopDispatchInput): ResolveDesktopDispatchResult {
    return this.withTransaction(() => {
      const dispatch = this.store.resolveDesktopDispatch(dispatchId, input);
      let grant: AgentGrant | null = null;
      if (input.status === "resolved" && input.grant && input.grant.effect === "allow") {
        const resolution = parseJsonObject(input.resolutionJson);
        if (dispatch.kind !== "approval") {
          throw new Error("Only approval dispatches can mint grants");
        }
        if (resolution.decision !== "allow") {
          throw new Error("Resolved dispatch grants require an allow resolution");
        }
        if (!dispatch.capability || input.grant.capability !== dispatch.capability) {
          throw new Error("Resolved dispatch grant capability must match the approval request");
        }
        if (!dispatch.operation || input.grant.operation !== dispatch.operation) {
          throw new Error("Resolved dispatch grant operation must match the approval request");
        }
        if (!dispatch.resourceRef || input.grant.resourcePattern !== dispatch.resourceRef) {
          throw new Error("Resolved dispatch grant resource must match the approval request");
        }
        if (!Number.isFinite(input.grant.expiresAtMs)) {
          throw new Error("Resolved dispatch grants require a finite expiry");
        }
        const sessionId = input.grant.sessionId ?? dispatch.sourceSessionId;
        if (!sessionId) {
          throw new Error("Resolved dispatch grants require a session scope");
        }
        this.assertSessionOwner(this.readSession(sessionId), input.ownerId);
        grant = this.store.insertGrant({
          ...input.grant,
          sessionId,
          runId: input.grant.runId ?? dispatch.sourceRunId,
          source: input.grant.source ?? "user",
        });
      }
      const event = dispatch.sourceSessionId
        ? this.appendEvent({
            sessionId: dispatch.sourceSessionId,
            runId: dispatch.sourceRunId,
            attemptId: dispatch.sourceAttemptId,
            type: "approval.resolved",
            payload: {
              dispatchId: dispatch.dispatchId,
              status: dispatch.status,
              resolvedBy: dispatch.resolvedBy,
              resolution: parseJsonObject(dispatch.resolutionJson),
              grantId: grant?.grantId ?? null,
            },
          })
        : null;
      return { dispatch, grant, event };
    });
  }
}
