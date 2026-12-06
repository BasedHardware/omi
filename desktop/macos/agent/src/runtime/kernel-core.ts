import type {
  AdapterAttemptResult,
  AdapterBindingHandle,
  CancelDispatchResult,
  OpenedBinding,
  RuntimeAdapter,
} from "../adapters/interface.js";
import type { ContextSnapshotProjection, OutboundMessage, OutboundMessageDraft } from "../protocol.js";
import { AdapterRegistry } from "./adapter-registry.js";
import { generateAgentId } from "./sqlite-store.js";
import {
  AdapterRuntimeError,
  attachWorkerRecycle,
  failureFromError,
  workerRecycleDisposition,
  type RuntimeFailure,
} from "./failures.js";
import {
  clearOwnerSurfaceState,
  importLegacyMainChatSessions,
  resolveSurfaceSession,
  type LegacyMainChatSessionEntry,
  type ResolveSurfaceSessionInput,
} from "./surface-session.js";
import {
  conversationIdForOwnedSurfaceSession,
  conversationIdForSession,
} from "./conversation-turns.js";
import {
  buildContextSnapshot,
  inheritContextSnapshotForSession,
  kernelSystemPolicy,
  renderContextSnapshot,
  renderContextSnapshotForBinding,
  type ContextDeliveryCursor,
} from "./context-snapshot.js";
import { repairPersistedAgentSpawnJournals } from "./agent-spawn-journal.js";
import {
  AGENT_FALLBACK_STAMP_KEY,
  runMetadataWithAgentFallback,
  withoutAgentFallbackMetadata,
} from "./agent-fallback.js";
import { renderAttachmentsSection } from "./attachment-prompt.js";
import {
  materializeExternalSurfaceRunJournal,
  type ExternalSurfaceJournalChange,
} from "./external-surface-journal.js";
import {
  bindProducingJournalTurn,
  readConversationEvidence,
  searchJournalConversation,
  searchConversationEvidence,
  validateProducingJournalTurnAdmission,
} from "./conversation-journal.js";
import type {
  AdapterBinding,
  AgentArtifact,
  AgentDelegation,
  AgentEvent,
  AgentRun,
  AgentSession,
  AgentStore,
  AgentGrant,
  NewAgentArtifact,
  NewAgentGrant,
  RunAttempt,
  RunStatus,
  AttemptStatus,
  DelegationStatus,
  DesktopAttentionOverride,
  NewDesktopCoordinatorDispatch,
  DesktopCoordinatorDispatch,
  DesktopArtifactDelivery,
  DesktopMemoryCandidate,
  DesktopTaskCandidate,
} from "./types.js";
import type { QueueRunInput } from "./desktop-action-queue.js";
import { buildDesktopActionQueue } from "./desktop-action-queue.js";
import type { DesktopContextPacketBuildInput } from "./desktop-context-packet.js";
import type { DesktopIntentSessionCandidate } from "./desktop-intent-router.js";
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
  refreshMcpAttemptContext,
  mcpServersForBinding,
  canonicalAdapterEventType,
  runColumnMap,
  attemptColumnMap,
  bindingColumnMap,
  configuredRunTimeoutMs,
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
  PersistArtifactInput,
  UpdateArtifactLifecycleInput,
  SendAgentMessageInput,
  SpawnBackgroundAgentInput,
  SpawnBackgroundAgentResult,
  DelegateAgentInput,
  DelegateAgentResult,
  BeginExternalSurfaceRunInput,
  BeginExternalSurfaceRunResult,
  CompleteExternalSurfaceRunInput,
  CompleteExternalSurfaceRunResult,
  KernelEventSubscriber,
  AgentRuntimeKernelOptions,
} from "./kernel-types.js";
import { ExternalSurfaceAuthorityError, StaleAdapterBindingError } from "./kernel-types.js";
import { AdapterWorkerRecycledError } from "./worker-pool.js";
import {
  adapterUsesCloudModelQoSHint,
  providerBoundaryForAdapter,
  resolveAdapterWithinBoundary,
  runRequestedModelIdForSession,
  shouldRecordServedModelAsRunRequestedId,
} from "./execution-policy.js";
import type { SurfaceRef } from "./surface-session.js";

function runtimeAdapterMetadata(input: ExecuteAgentRunInput, session: AgentSession): Record<string, unknown> {
  return {
    ...(input.metadata ?? {}),
    executionRole: session.executionRole,
    providerBoundary: session.providerBoundary,
    // The run's surface, not the session's. One shell means main Chat and the
    // floating bar project the same conversation, so a session first registered
    // by the floating bar keeps `surface_kind = floating_chat` while main-Chat
    // runs execute on it. Every chat-first gate downstream — the pi-mono env,
    // `effectiveChatFirstCapability`, the tool projection — admits `main_chat`
    // only, so stamping the session's surface here told them a main-Chat turn
    // was a floating one and the model was never offered `render_chat_blocks`.
    surfaceKind: input.surfaceKind || session.surfaceKind,
    chatFirstUi: input.admittedContextSnapshot?.capabilities.chatFirstUi === true,
    chatFirstControlGeneration:
      input.admittedContextSnapshot?.capabilities.chatFirstControlGeneration ?? null,
  };
}
import {
  RunToolCapabilityBroker,
  type AuthorizedRunToolInvocation,
  type RunToolExecutionLease,
  type RunToolCapabilityRevocationReason,
} from "./run-tool-capability.js";
import type { ToolInvocationIdentity } from "./tool-invocation-ledger.js";
import { normalizeOmiToolName } from "./omi-tool-manifest.js";
import { routeExternalSurfaceTool } from "./external-surface-tool-policy.js";
import type { ChatFirstCapabilityProjection } from "./chat-first-capability.js";
import {
  applyExecutionProfileToSession,
  readSessionExecutionProfile,
} from "./session-execution-profile.js";


interface ActiveExecution {
  adapter: RuntimeAdapter;
  abortController: AbortController;
  binding: AdapterBindingHandle;
  attemptId: string;
  sessionId: string;
}

/**
 * Raised when a run exceeds its wall-clock deadline. The kernel maps this to
 * the `timed_out` terminal status rather than a generic failure, and never
 * retries it: a deadline is a property of the run, not a transient error.
 */
export class RunDeadlineExceededError extends Error {
  readonly timeoutMs: number;

  constructor(timeoutMs: number) {
    super(`Agent run exceeded its ${Math.round(timeoutMs / 1000)}s deadline`);
    this.name = "RunDeadlineExceededError";
    this.timeoutMs = timeoutMs;
  }
}

/**
 * Raised when a binding resolution finishes after the run it belonged to went
 * terminal. The result is discarded instead of being published as an active
 * binding, so a later run cannot resume a native session whose worker is gone.
 */
export class AbandonedBindingError extends Error {
  constructor() {
    super("Binding resolution was abandoned because the run is already terminal");
    this.name = "AbandonedBindingError";
  }
}

function externalSurfacePromptIsSynthetic(metadata: unknown): boolean {
  if (!metadata || typeof metadata !== "object") return false;
  const external = (metadata as Record<string, unknown>).externalSurface;
  if (!external || typeof external !== "object") return false;
  return (external as Record<string, unknown>).promptIsSynthetic === true;
}

export class KernelCore {
  protected readonly store: AgentStore;
  protected readonly registry: AdapterRegistry;
  protected readonly runtimeNodeId: string;
  protected readonly artifactStorage?: OmiArtifactStorage;
  protected readonly recoverRunInput?: AgentRuntimeKernelOptions["recoverRunInput"];
  protected readonly runTimeoutMs: number;
  protected readonly subscribers = new Set<KernelEventSubscriber>();
  protected readonly activeExecutions = new Map<string, ActiveExecution>();
  protected readonly bindingResolutionLocks = new Map<string, Promise<void>>();
  protected readonly contextDeliveryByBinding = new Map<string, ContextDeliveryCursor>();
  protected readonly toolCapabilities: RunToolCapabilityBroker;
  /**
   * The one immutable server-derived Main Chat sample for this process, keyed
   * `ownerId:sessionId`. Process-local only: never back this with SQLite or a
   * user preference.
   *
   * It lives on the base class because *run admission* needs it, not only
   * session resolution. A run that builds its own context snapshot without it
   * projects a capability-off tool surface, and the adapter metadata derived
   * from that snapshot is what decides whether the model is offered
   * `render_chat_blocks` at all.
   */
  protected readonly chatFirstCapabilities = new Map<string, ChatFirstCapabilityProjection>();
  private transactionDepth = 0;
  private pendingSubscriberEvents: AgentEvent[] = [];

  protected chatFirstCapability(
    sessionId: string,
    ownerId: string,
    surfaceKind?: string
  ): ChatFirstCapabilityProjection | undefined {
    if (surfaceKind !== "main_chat") return undefined;
    return this.chatFirstCapabilities.get(`${ownerId}:${sessionId}`);
  }

  constructor(options: AgentRuntimeKernelOptions) {
    this.store = options.store;
    this.registry = options.registry;
    this.runtimeNodeId = options.runtimeNodeId ?? "desktop-local";
    this.artifactStorage = options.artifactStorage;
    this.recoverRunInput = options.recoverRunInput;
    this.runTimeoutMs = options.runTimeoutMs ?? configuredRunTimeoutMs();
    this.toolCapabilities = new RunToolCapabilityBroker({
      store: this.store,
      onRejected: options.onToolCapabilityRejected,
      profileForSession: options.toolCapabilityProfileForSession ?? ((sessionId) => {
        const profile = readSessionExecutionProfile(this.store, sessionId);
        return {
          generation: profile.generation,
          adapterId: profile.adapterId,
          executionRole: profile.executionRole,
        };
      }),
    });
    repairPersistedAgentSpawnJournals(this.store);
  }

  authorizeRunToolInvocation(input: {
    capabilityRef: string;
    invocationId: string;
    runId: string;
    attemptId: string;
    toolName: string;
    toolInput: Record<string, unknown>;
    activeOwnerId: string;
  }): AuthorizedRunToolInvocation {
    return this.toolCapabilities.authorize(input);
  }

  authorizeRelayedRunToolInvocation(input: {
    capabilityRef: string;
    invocationId: string;
    toolName: string;
    toolInput: Record<string, unknown>;
    activeOwnerId: string;
  }): AuthorizedRunToolInvocation {
    return this.toolCapabilities.authorizeRelayInvocation(input);
  }

  routeRelayedRunToolProposal(input: {
    capabilityRef: string;
    toolName: string;
    toolInput: Record<string, unknown>;
    activeOwnerId: string;
  }): { toolName: string; toolInput: Record<string, unknown>; recoveredFromDelegation: boolean } {
    const capability = this.toolCapabilities.activeCapabilityForProposal(input.capabilityRef, input.activeOwnerId);
    const adapter = capability.adapterId === "pi-mono" ? "pi-mono" : "omi-tools-stdio";
    const canonicalToolName = normalizeOmiToolName(adapter, requiredExternalIdentity(input.toolName, "toolName"))
      .canonicalName;
    const decision = routeExternalSurfaceTool({
      toolName: canonicalToolName,
      toolInput: input.toolInput,
      originatingPrompt: capability.originatingUserText,
      precedingAssistantText: capability.precedingAssistantText,
    });
    if (decision.action === "reject") {
      throw new ExternalSurfaceAuthorityError(decision.code, decision.message);
    }
    return decision;
  }

  assertLiveRunToolCapability(input: { capabilityRef: string; activeOwnerId: string }) {
    return this.toolCapabilities.assertLiveCapability(input.capabilityRef, input.activeOwnerId);
  }

  /**
   * Parent-kernel dispatch for the chat-first local history tool. The stdio
   * child only relays its request; this method requires the already-admitted
   * one-use invocation before it can read the caller's journal.
   */
  searchAuthorizedChatHistory(input: {
    invocation: AuthorizedRunToolInvocation;
    toolInput: Record<string, unknown>;
    activeOwnerId: () => string;
  }) {
    const { invocation } = input;
    if (
      invocation.canonicalToolName !== "search_chat_history"
      || invocation.surfaceKind !== "main_chat"
      || invocation.chatFirstUi !== true
      || !Number.isSafeInteger(invocation.chatFirstControlGeneration)
      || invocation.tool.executor.kind !== "nodeTool"
    ) {
      throw new Error("search_chat_history requires an enabled main-Chat tool capability");
    }
    const toolInput = chatHistorySearchToolInput(input.toolInput);
    const lease = this.acquireRunToolExecutionLease(invocation, input.activeOwnerId);
    try {
      lease.assertCurrentAuthority();
      const session = this.readSession(invocation.sessionId);
      this.assertSessionOwner(session, invocation.ownerId);
      if (session.surfaceKind !== "main_chat") {
        throw new Error("search_chat_history requires the caller's main Chat session");
      }
      if (invocation.externalRefKind !== "chat" || !invocation.externalRefId) {
        throw new Error("search_chat_history requires the caller's canonical Chat reference");
      }
      const conversationId = conversationIdForOwnedSurfaceSession(this.store, {
        ownerId: invocation.ownerId,
        sessionId: session.sessionId,
        surfaceKind: "main_chat",
        externalRefKind: invocation.externalRefKind,
        externalRefId: invocation.externalRefId,
      });
      if (!conversationId) throw new Error("search_chat_history requires an exact canonical Chat conversation");
      const matches = searchJournalConversation(this.store, {
        ownerId: invocation.ownerId,
        conversationId,
        ...toolInput,
      });
      lease.assertCurrentAuthority();
      return { matches };
    } finally {
      lease.release();
    }
  }

  /**
   * Read evidence through the caller's mounted conversation. The model only
   * supplies stable evidence/turn references; owner and conversation scope
   * come from the live run capability and exact surface mapping.
   */
  readAuthorizedConversationEvidence(input: {
    invocation: AuthorizedRunToolInvocation;
    toolInput: Record<string, unknown>;
    activeOwnerId: () => string;
  }): Record<string, unknown> {
    const { invocation } = input;
    if (
      invocation.canonicalToolName !== "read_conversation_evidence"
      || invocation.tool.executor.kind !== "nodeTool"
    ) {
      throw new Error("read_conversation_evidence requires a node tool capability");
    }
    const toolInput = conversationEvidenceReadToolInput(input.toolInput);
    const lease = this.acquireRunToolExecutionLease(invocation, input.activeOwnerId);
    try {
      lease.assertCurrentAuthority();
      const session = this.readSession(invocation.sessionId);
      this.assertSessionOwner(session, invocation.ownerId);
      const conversationId = this.authorizedConversationId(invocation, session.surfaceKind);
      if (!conversationId) throw new Error("read_conversation_evidence requires an exact conversation binding");
      const read = readConversationEvidence(this.store, {
        ownerId: invocation.ownerId,
        conversationId,
        turnId: toolInput.turnId,
        evidenceId: toolInput.evidenceId,
        maxChars: Math.min(
          toolInput.maxChars,
          invocation.surfaceKind === "realtime_voice" || invocation.surfaceKind === "realtime" ? 5_000 : 12_000,
        ),
        offset: toolInput.offset,
      });
      lease.assertCurrentAuthority();
      if (!read) {
        return {
          found: false,
          available: false,
          readable: false,
          complete: true,
          availability: "unavailable",
          turnId: toolInput.turnId,
          evidenceId: toolInput.evidenceId,
        };
      }
      // `found` means the stable descriptor was present. `available` is the
      // descriptor's source availability, while `readable` means this local
      // mirror actually yielded extracted body content. Keep these separate:
      // an unavailable/bodyless descriptor must never look like a successful
      // body read merely because its metadata was found.
      const readable = read.availability !== "unavailable"
        && read.extractionCompleteness !== "none"
        && (read.chunk.length > 0 || read.nextOffset !== null);
      const { conversationId: _conversationId, ...readResult } = read;
      return {
        found: true,
        readable,
        ...readResult,
        available: read.available,
      };
    } finally {
      lease.release();
    }
  }

  /** Search evidence through the caller's mounted conversation. */
  searchAuthorizedConversationEvidence(input: {
    invocation: AuthorizedRunToolInvocation;
    toolInput: Record<string, unknown>;
    activeOwnerId: () => string;
  }): Record<string, unknown> {
    const { invocation } = input;
    if (
      invocation.canonicalToolName !== "search_conversation_evidence"
      || invocation.tool.executor.kind !== "nodeTool"
    ) {
      throw new Error("search_conversation_evidence requires a node tool capability");
    }
    const toolInput = conversationEvidenceSearchToolInput(input.toolInput);
    const lease = this.acquireRunToolExecutionLease(invocation, input.activeOwnerId);
    try {
      lease.assertCurrentAuthority();
      const session = this.readSession(invocation.sessionId);
      this.assertSessionOwner(session, invocation.ownerId);
      const conversationId = this.authorizedConversationId(invocation, session.surfaceKind);
      if (!conversationId) throw new Error("search_conversation_evidence requires an exact conversation binding");
      const result = searchConversationEvidence(this.store, {
        ownerId: invocation.ownerId,
        conversationId,
        query: toolInput.query,
        limit: toolInput.limit,
        maxChars: invocation.surfaceKind === "realtime_voice" || invocation.surfaceKind === "realtime" ? 280 : 320,
        offset: toolInput.offset,
      });
      lease.assertCurrentAuthority();
      const { matches, offset, nextOffset, hasMore, scanned } = result;
      return { matches, offset, nextOffset, hasMore, scanned };
    } finally {
      lease.release();
    }
  }

  private authorizedConversationId(invocation: AuthorizedRunToolInvocation, surfaceKind: string): string | null {
    if (!invocation.externalRefKind || !invocation.externalRefId) return null;
    return conversationIdForOwnedSurfaceSession(this.store, {
      ownerId: invocation.ownerId,
      sessionId: invocation.sessionId,
      surfaceKind,
      externalRefKind: invocation.externalRefKind,
      externalRefId: invocation.externalRefId,
    });
  }

  markRunToolInvocationDispatched(invocation: AuthorizedRunToolInvocation): void {
    this.toolCapabilities.markInvocationDispatched(invocation);
  }

  acquireRunToolExecutionLease(
    invocation: AuthorizedRunToolInvocation,
    activeOwnerId: () => string,
  ): RunToolExecutionLease {
    return this.toolCapabilities.acquireExecutionLease(invocation, activeOwnerId);
  }

  completeRunToolInvocation(input: ToolInvocationIdentity & {
    capabilityRef: string;
    activeOwnerId: string;
    outcome: "succeeded" | "failed";
    result: string;
  }): void {
    this.toolCapabilities.completeInvocation(input);
  }

  markRunToolInvocationOutcomeUnknown(
    invocation: AuthorizedRunToolInvocation,
    errorCode: string,
  ): void {
    this.toolCapabilities.markInvocationOutcomeUnknown(invocation, errorCode);
  }

  revokeRunToolCapabilities(reason: RunToolCapabilityRevocationReason = "runtime_stopped"): number {
    return this.toolCapabilities.revokeAll(reason);
  }

  revokeRunToolCapabilitiesForOwner(
    ownerId: string,
    reason: RunToolCapabilityRevocationReason = "owner_changed",
  ): number {
    return this.toolCapabilities.revokeForOwner(ownerId, reason);
  }

  beginExternalSurfaceRun(input: BeginExternalSurfaceRunInput): BeginExternalSurfaceRunResult {
    const ownerId = requiredExternalIdentity(input.ownerId, "ownerId");
    const sessionId = requiredExternalIdentity(input.sessionId, "sessionId");
    const turnId = requiredExternalIdentity(input.turnId, "turnId");
    const clientId = requiredExternalIdentity(input.clientId, "clientId");
    const requestId = requiredExternalIdentity(input.requestId, "requestId");
    if (!input.prompt.trim()) {
      throw new ExternalSurfaceAuthorityError("invalid_external_request", "External surface prompt is required");
    }
    if (input.mode !== "ask" && input.mode !== "act") {
      throw new ExternalSurfaceAuthorityError("invalid_external_request", "External surface mode is invalid");
    }
    const session = this.readSession(sessionId);
    if (session.ownerId !== ownerId) {
      throw new ExternalSurfaceAuthorityError("owner_mismatch", "External surface session owner does not match");
    }
    this.assertExternalRealtimeMapping(sessionId, ownerId);

    const idempotencyKey = `external_surface:${stableHash(turnId)}`;
    const existingRow = this.store.getOptionalRow(
      "SELECT * FROM runs WHERE session_id = ? AND idempotency_key = ?",
      [sessionId, idempotencyKey],
    );
    let duplicate = false;
    let run: AgentRun;
    let attempt: RunAttempt;
    if (existingRow) {
      duplicate = true;
      run = runFromRow(existingRow);
      this.assertExternalRunIdentity(run, { ownerId, sessionId, turnId, prompt: input.prompt, mode: input.mode });
      const latestAttemptRow = this.store.getOptionalRow(
        "SELECT * FROM run_attempts WHERE run_id = ? ORDER BY attempt_no DESC LIMIT 1",
        [run.runId],
      );
      if (TERMINAL_STATUSES.includes(run.status) && run.status !== "orphaned") {
        if (!latestAttemptRow) {
          throw new ExternalSurfaceAuthorityError("run_terminal", "External surface run is terminal without an attempt");
        }
        attempt = attemptFromRow(latestAttemptRow);
        return {
          ownerId,
          sessionId,
          surfaceKind: session.surfaceKind,
          turnId,
          runId: run.runId,
          attemptId: attempt.attemptId,
          duplicate,
        };
      }
      const latestAttempt = latestAttemptRow ? attemptFromRow(latestAttemptRow) : undefined;
      if (run.status === "orphaned" || !latestAttempt || TERMINAL_STATUSES.includes(latestAttempt.status)) {
        this.withTransaction(() => {
          // A recycled run must not carry the previous attempt's answer while it
          // is queued again: the context snapshot and control list both read
          // final_text for active runs (#12731).
          this.updateRun(run.runId, {
            status: "queued",
            completedAtMs: null,
            finalText: null,
            resultJson: null,
            errorCode: null,
            errorMessage: null,
            updatedAtMs: Date.now(),
          });
        });
        attempt = this.createAttempt({
          runId: run.runId,
          attemptNo: (latestAttempt?.attemptNo ?? 0) + 1,
          adapterId: session.defaultAdapterId,
          retryReason: latestAttempt ? "daemon_restart_external_surface" : null,
          resumeFromAttemptId: latestAttempt?.attemptId ?? null,
        });
        this.markExternalAttemptRunning(session, attempt);
      } else {
        attempt = latestAttempt;
      }
    } else {
      const accepted = this.createAcceptedRun({
        ownerId,
        sessionId,
        surfaceKind: "realtime_voice",
        clientId,
        requestId,
        idempotencyKey,
        prompt: input.prompt,
        mode: input.mode,
        metadata: {
          externalSurface: {
            authority: "swift_realtime",
            turnId,
            ...(input.promptIsSynthetic === true ? { promptIsSynthetic: true } : {}),
          },
        },
      });
      run = accepted.run;
      attempt = this.createAttempt({
        runId: run.runId,
        attemptNo: 1,
        adapterId: session.defaultAdapterId,
        retryReason: null,
        resumeFromAttemptId: null,
      });
      this.markExternalAttemptRunning(session, attempt);
    }
    this.toolCapabilities.register({ ownerId, sessionId, runId: run.runId, attemptId: attempt.attemptId });
    return {
      ownerId,
      sessionId,
      surfaceKind: session.surfaceKind,
      turnId,
      runId: run.runId,
      attemptId: attempt.attemptId,
      duplicate,
    };
  }

  authorizeExternalSurfaceToolInvocation(input: {
    ownerId: string;
    sessionId: string;
    runId: string;
    attemptId: string;
    invocationId: string;
    toolName: string;
    toolInput: Record<string, unknown>;
    activeOwnerId: string;
  }): AuthorizedRunToolInvocation {
    this.assertExternalRunTuple(input);
    const capability = this.toolCapabilities.activeCapabilityForAttempt(input.attemptId)
      ?? this.toolCapabilities.register({
        ownerId: input.ownerId,
        sessionId: input.sessionId,
        runId: input.runId,
        attemptId: input.attemptId,
      });
    return this.toolCapabilities.authorize({
      capabilityRef: capability.capabilityRef,
      invocationId: requiredExternalIdentity(input.invocationId, "invocationId"),
      runId: input.runId,
      attemptId: input.attemptId,
      toolName: requiredExternalIdentity(input.toolName, "toolName"),
      toolInput: input.toolInput,
      activeOwnerId: input.activeOwnerId,
    });
  }

  routeExternalSurfaceToolInvocation(input: {
    ownerId: string;
    sessionId: string;
    runId: string;
    attemptId: string;
    invocationId: string;
    toolName: string;
    toolInput: Record<string, unknown>;
  }): { toolName: string; toolInput: Record<string, unknown>; recoveredFromDelegation: boolean } {
    const { session, run } = this.assertExternalRunTuple(input);
    const adapter = session.defaultAdapterId === "pi-mono" ? "pi-mono" : "omi-tools-stdio";
    const canonicalToolName = normalizeOmiToolName(adapter, requiredExternalIdentity(input.toolName, "toolName"))
      .canonicalName;
    const runInput = parseJsonObject(run.inputJson);
    const decision = routeExternalSurfaceTool({
      toolName: canonicalToolName,
      toolInput: input.toolInput,
      originatingPrompt: typeof runInput.prompt === "string" ? runInput.prompt : "",
      precedingAssistantText: this.toolCapabilities.activeCapabilityForAttempt(input.attemptId)?.precedingAssistantText,
    });
    if (decision.action === "reject") {
      throw new ExternalSurfaceAuthorityError(decision.code, decision.message);
    }
    if (decision.toolName !== "spawn_agent") return decision;
    const prepared = this.prepareAuthorizedSpawnAgentControlInvocation({
      ownerId: input.ownerId,
      sessionId: input.sessionId,
      runId: input.runId,
      attemptId: input.attemptId,
      invocationId: input.invocationId,
      surfaceKind: "realtime_voice",
      toolInput: decision.toolInput,
    });
    return {
      ...decision,
      toolInput: prepared.toolInput,
    };
  }

  prepareAuthorizedSpawnAgentControlInvocation(input: {
    ownerId: string;
    sessionId: string;
    runId: string;
    attemptId: string;
    invocationId: string;
    surfaceKind: string;
    toolInput: Record<string, unknown>;
  }): {
    toolInput: Record<string, unknown>;
    producerJournal: import("./agent-spawn-journal.js").AgentSpawnProducerJournalDescriptor;
    parentRunId: string;
  } {
    const session = this.readSession(input.sessionId);
    const run = this.readRun(input.runId);
    const attempt = this.readAttempt(input.attemptId);
    if (session.ownerId !== input.ownerId || run.sessionId !== session.sessionId || attempt.runId !== run.runId) {
      throw new Error("Authorized spawn caller tuple is outside owner/session scope");
    }
    if (this.readLatestAttempt(run.runId).attemptId !== attempt.attemptId) {
      throw new Error("Authorized spawn caller attempt was superseded");
    }
    const objective = typeof input.toolInput.objective === "string"
      ? input.toolInput.objective.trim()
      : typeof input.toolInput.brief === "string"
        ? input.toolInput.brief.trim()
        : "";
    if (!objective) throw new Error("Authorized spawn objective is required");
    const producerSurface = this.store.getOptionalRow(
      `SELECT surface_kind, external_ref_kind, external_ref_id
       FROM surface_conversations
       WHERE owner_id = ? AND agent_session_id = ?
       ORDER BY CASE WHEN surface_kind = ? THEN 0 ELSE 1 END,
                last_active_at_ms DESC LIMIT 1`,
      [input.ownerId, input.sessionId, input.surfaceKind],
    );
    if (!producerSurface) throw new Error("Authorized spawn caller has no exact journal surface");
    const runInput = parseJsonObject(run.inputJson);
    const runMetadata = runInput.metadata;
    const externalSurface = runMetadata && typeof runMetadata === "object" && !Array.isArray(runMetadata)
      ? (runMetadata as Record<string, unknown>).externalSurface
      : undefined;
    const externalTurnId = externalSurface && typeof externalSurface === "object" && !Array.isArray(externalSurface)
      ? String((externalSurface as Record<string, unknown>).turnId ?? "").trim()
      : "";
    const producerTurnId = typeof runInput.producingTurnId === "string"
      ? runInput.producingTurnId.trim()
      : "";
    const pillId = stableExternalSpawnPillId(requiredExternalIdentity(input.invocationId, "invocationId"));
    const proposedTitle = typeof input.toolInput.title === "string" ? input.toolInput.title.trim() : "";
    const title = proposedTitle || `Delegated: ${objective.slice(0, 80)}`;
    const suppliedMetadata = input.toolInput.metadata;
    const metadata = suppliedMetadata && typeof suppliedMetadata === "object" && !Array.isArray(suppliedMetadata)
      ? { ...(suppliedMetadata as Record<string, unknown>) }
      : {};
    delete metadata.producerJournal;
    const surfaceKind = String(producerSurface.surface_kind);
    const originSurfaceKind = surfaceKind === "main_chat" ? "main_chat"
      : surfaceKind === "task_chat" ? "task_chat"
        : ["realtime", "realtime_voice"].includes(surfaceKind) ? "realtime"
          : ["floating_chat", "floating_bar"].includes(surfaceKind) ? "floating_bar"
            : "agent_control";
    const producerJournal = {
      schemaVersion: 1 as const,
      surface: {
        surfaceKind,
        externalRefKind: String(producerSurface.external_ref_kind),
        externalRefId: String(producerSurface.external_ref_id),
      },
      continuityKey: externalTurnId
        ? `voice:${externalTurnId.toLowerCase()}`
        : `agent_spawn:${input.invocationId}`,
      pillId,
      ...(producerTurnId ? { producerRunId: run.runId, producerTurnId } : {}),
      // A synthetic authorization prompt drove this run but is not something the
      // user said. Empty user text makes the journal skip the user row entirely
      // rather than attributing an internal instruction to the user.
      userText: externalSurfacePromptIsSynthetic(runMetadata)
        ? ""
        : typeof runInput.prompt === "string"
          ? runInput.prompt
          : "",
      assistantText: "I started a background agent for that.",
      objective,
      title,
    };
    return {
      parentRunId: run.runId,
      producerJournal,
      toolInput: {
        ...input.toolInput,
        originSurfaceKind,
        parentRunId: run.runId,
        externalRefId: pillId,
        title,
        metadata: { ...metadata, producerJournal },
      },
    };
  }

  completeExternalSurfaceRun(input: CompleteExternalSurfaceRunInput): CompleteExternalSurfaceRunResult {
    if (!(["completed", "failed", "cancelled"] as const).includes(input.terminalStatus)) {
      throw new ExternalSurfaceAuthorityError("invalid_external_request", "External terminalStatus is invalid");
    }
    const { run, attempt } = this.assertExternalRunTuple(input);
    const persistedStatus = input.terminalStatus === "completed" ? "succeeded" : input.terminalStatus;
    if (TERMINAL_STATUSES.includes(run.status) || TERMINAL_STATUSES.includes(attempt.status)) {
      if (run.status === persistedStatus && attempt.status === persistedStatus) {
        // Wrapped, like the first-completion path below. Until the missing-user-turn
        // repair landed this branch made a single write, so atomicity was free; it now
        // restores the question and updates the answer, and a partial failure between
        // them would leave a half-repaired exchange until some later replay finished
        // the job. Re-entrancy makes that recoverable rather than corrupting, but
        // recoverable-by-retry is a weaker property than the first write already has,
        // and there is no reason for the two paths to differ. `withTransaction` tracks
        // nesting depth, so this composes with the transactions the journal helpers
        // open themselves.
        const journal = run.status === "succeeded"
          ? this.withTransaction(() => materializeExternalSurfaceRunJournal(this.store, {
            ownerId: input.ownerId,
            run,
            attempt,
            finalText: run.finalText,
          }))
          : { materialized: false, changes: [] as ExternalSurfaceJournalChange[] };
        // First write wins, so a replayed frame's text is deliberately not
        // stored. Say so rather than letting the surface read ok and assume it
        // landed — that silence is the shape of #12731 itself.
        return {
          ...input,
          duplicate: true,
          finalTextPersisted: false,
          journalMaterialized: journal.materialized,
          journalChanges: journal.changes,
        };
      }
      throw new ExternalSurfaceAuthorityError("run_terminal", "External surface run already has a different terminal state");
    }
    const pendingInvocations = Number(this.store.getRow(
      `SELECT COUNT(*) AS count FROM tool_invocation_ledger
       WHERE run_id = ? AND attempt_id = ? AND status IN ('prepared', 'dispatched')`,
      [input.runId, input.attemptId],
    ).count);
    if (pendingInvocations > 0) {
      throw new ExternalSurfaceAuthorityError(
        "external_invocations_pending",
        "External surface run cannot complete while tool invocations are pending",
      );
    }
    const errorCode = input.errorCode?.trim();
    if (errorCode && !/^[a-z0-9_]{1,64}$/.test(errorCode)) {
      throw new ExternalSurfaceAuthorityError("invalid_external_request", "External surface errorCode is invalid");
    }
    if (input.finalText !== undefined && typeof input.finalText !== "string") {
      throw new ExternalSurfaceAuthorityError("invalid_external_request", "External surface finalText must be a string");
    }
    // The kernel never observes an external surface's stream, so terminalization is
    // the only point at which this run's answer can be captured. Persisted for every
    // terminal status, following the internal adapter path, which likewise stores
    // whatever text was produced and marks failure through errorCode instead. The
    // internal path stores "" as-is; here an empty string collapses to null so
    // "produced no text" reads identically whether the surface omitted the field
    // or sent "" (#12731).
    const trimmed = input.finalText?.trim();
    const finalText = trimmed ? trimmed : null;
    const journal = this.withTransaction(() => {
      this.finishAttemptAndRun({
        sessionId: input.sessionId,
        runId: input.runId,
        attemptId: input.attemptId,
        status: persistedStatus,
        finalText,
        errorCode: persistedStatus === "failed" ? errorCode ?? "external_surface_failed" : null,
        errorMessage: persistedStatus === "failed" ? "External surface execution failed" : null,
      });
      return persistedStatus === "succeeded"
        ? materializeExternalSurfaceRunJournal(this.store, {
          ownerId: input.ownerId,
          run: { ...run, status: persistedStatus, finalText },
          attempt: { ...attempt, status: persistedStatus },
          finalText,
        })
        : { materialized: false, changes: [] as ExternalSurfaceJournalChange[] };
    });
    return {
      ...input,
      duplicate: false,
      finalTextPersisted: finalText !== null,
      journalMaterialized: journal.materialized,
      journalChanges: journal.changes,
    };
  }

  private assertExternalRunIdentity(
    run: AgentRun,
    expected: { ownerId: string; sessionId: string; turnId: string; prompt: string; mode: "ask" | "act" },
  ): void {
    if (run.sessionId !== expected.sessionId || run.mode !== expected.mode) {
      throw new ExternalSurfaceAuthorityError(
        "external_run_identity_collision",
        "External surface turn identity collides with a different run",
      );
    }
    const input = parseJsonObject(run.inputJson);
    const metadata = input.metadata;
    const externalSurface = metadata && typeof metadata === "object" && !Array.isArray(metadata)
      ? (metadata as Record<string, unknown>).externalSurface
      : undefined;
    if (
      input.prompt !== expected.prompt
      || !externalSurface
      || typeof externalSurface !== "object"
      || Array.isArray(externalSurface)
      || (externalSurface as Record<string, unknown>).authority !== "swift_realtime"
      || (externalSurface as Record<string, unknown>).turnId !== expected.turnId
    ) {
      throw new ExternalSurfaceAuthorityError(
        "external_run_identity_collision",
        "External surface turn identity was replayed with different input",
      );
    }
    this.assertSessionOwner(this.readSession(run.sessionId), expected.ownerId);
  }

  private assertExternalRunTuple(input: {
    ownerId: string;
    sessionId: string;
    runId: string;
    attemptId: string;
  }): { session: AgentSession; run: AgentRun; attempt: RunAttempt } {
    const ownerId = requiredExternalIdentity(input.ownerId, "ownerId");
    const sessionId = requiredExternalIdentity(input.sessionId, "sessionId");
    const runId = requiredExternalIdentity(input.runId, "runId");
    const attemptId = requiredExternalIdentity(input.attemptId, "attemptId");
    const session = this.readSession(sessionId);
    if (session.ownerId !== ownerId) {
      throw new ExternalSurfaceAuthorityError("owner_mismatch", "External surface session owner does not match");
    }
    this.assertExternalRealtimeMapping(sessionId, ownerId);
    const run = this.readRun(runId);
    if (run.sessionId !== sessionId) {
      throw new ExternalSurfaceAuthorityError("run_mismatch", "External surface run does not belong to the session");
    }
    const runInput = parseJsonObject(run.inputJson);
    const metadata = runInput.metadata;
    const externalSurface = metadata && typeof metadata === "object" && !Array.isArray(metadata)
      ? (metadata as Record<string, unknown>).externalSurface
      : undefined;
    if (
      !externalSurface
      || typeof externalSurface !== "object"
      || Array.isArray(externalSurface)
      || (externalSurface as Record<string, unknown>).authority !== "swift_realtime"
    ) {
      throw new ExternalSurfaceAuthorityError("run_mismatch", "Run is not owned by external surface authority");
    }
    const attempt = this.readAttempt(attemptId);
    if (attempt.runId !== runId) {
      throw new ExternalSurfaceAuthorityError("attempt_mismatch", "External surface attempt does not belong to the run");
    }
    const latest = this.readLatestAttempt(runId);
    if (latest.attemptId !== attemptId) {
      throw new ExternalSurfaceAuthorityError("attempt_superseded", "External surface attempt has been superseded");
    }
    return { session, run, attempt };
  }

  private markExternalAttemptRunning(session: AgentSession, attempt: RunAttempt): void {
    const now = Date.now();
    this.withTransaction(() => {
      this.updateRun(attempt.runId, { status: "running", updatedAtMs: now });
      this.updateAttempt(attempt.attemptId, {
        status: "running",
        adapterInstanceId: "swift-realtime",
        startedAtMs: now,
        metadataJson: JSON.stringify({ externalSurfaceAuthority: "swift_realtime" }),
        updatedAtMs: now,
      });
      this.appendEvent({
        sessionId: session.sessionId,
        runId: attempt.runId,
        attemptId: attempt.attemptId,
        type: "attempt.started",
        payload: { attemptId: attempt.attemptId, authority: "swift_realtime" },
      });
      this.appendEvent({
        sessionId: session.sessionId,
        runId: attempt.runId,
        attemptId: attempt.attemptId,
        type: "run.running",
        payload: { runId: attempt.runId, attemptId: attempt.attemptId, authority: "swift_realtime" },
      });
    });
  }

  private assertExternalRealtimeMapping(sessionId: string, ownerId: string): void {
    const mapping = this.store.getOptionalRow(
      `SELECT 1 FROM surface_conversations
       WHERE agent_session_id = ? AND owner_id = ? AND surface_kind IN ('realtime_voice', 'realtime')
       LIMIT 1`,
      [sessionId, ownerId],
    );
    if (!mapping) {
      throw new ExternalSurfaceAuthorityError(
        "invalid_external_surface",
        "External run authority requires a resolved realtime_voice surface mapping",
      );
    }
  }

  subscribe(subscriber: KernelEventSubscriber): () => void {
    this.subscribers.add(subscriber);
    return () => this.subscribers.delete(subscriber);
  }

  protected createAcceptedRun(input: ExecuteAgentRunInput): {
    session: AgentSession;
    run: AgentRun;
    contextSnapshot: ContextSnapshotProjection;
  } {
    return this.withTransaction(() => {
      const session = this.resolveSession({ ...input, modelProfile: input.model ?? input.modelProfile });
      if (input.adapterId !== undefined && input.adapterId !== session.defaultAdapterId) {
        throw new Error("Existing session execution profile rejects adapter override");
      }
      if (input.model !== undefined && input.model !== session.modelProfile) {
        throw new Error("Existing session execution profile rejects model override");
      }
      resolveAdapterWithinBoundary({
        providerBoundary: session.providerBoundary,
        defaultAdapterId: session.defaultAdapterId,
        requestedAdapterId: session.defaultAdapterId,
      });
      const contextSnapshot = input.admittedContextSnapshot
        ? input.admittedContextSnapshot.sessionId === session.sessionId
          ? input.admittedContextSnapshot
          : inheritContextSnapshotForSession(
              this.store,
              input.admittedContextSnapshot,
              session.sessionId,
              session.ownerId,
            )
        : buildContextSnapshot(
            this.store,
            session.sessionId,
            session.ownerId,
            Date.now(),
            input.surfaceKind,
            // Main Chat runs arrive with no client-supplied snapshot, so this
            // branch builds every one of them. Dropping the capability here
            // made the run's own snapshot say capability-off however the shell
            // had resolved it, and that snapshot is what
            // `runtimeAdapterMetadata` hands the adapter.
            this.chatFirstCapability(session.sessionId, session.ownerId, input.surfaceKind),
          );
      const expectationCount = [
        input.expectedContextSnapshotVersion,
        input.expectedContextSnapshotGeneration,
        input.expectedContextRendererFingerprint,
        input.expectedCapabilityVersion,
      ].filter((value) => value !== undefined).length;
      if (expectationCount !== 0 && expectationCount !== 4) {
        throw new Error("Run admission context freshness requires version, generation, renderer, and capability");
      }
      if (
        expectationCount === 4
        && (
          input.expectedContextSnapshotVersion !== contextSnapshot.version
          || input.expectedContextSnapshotGeneration !== contextSnapshot.snapshotGeneration
          || input.expectedContextRendererFingerprint !== contextSnapshot.rendererFingerprint
          || input.expectedCapabilityVersion !== contextSnapshot.capabilityVersion
        )
      ) {
        throw new Error("context_snapshot_projection_mismatch");
      }
      if (input.producingTurnId) {
        const conversationId = conversationIdForSession(this.store, session.sessionId);
        if (!conversationId) {
          throw new Error("Producing turn admission requires a canonical session conversation");
        }
        validateProducingJournalTurnAdmission(this.store, {
          ownerId: session.ownerId,
          sessionId: session.sessionId,
          conversationId,
          turnId: input.producingTurnId,
        });
      }
      const run = this.store.insertRun({
        sessionId: session.sessionId,
        parentRunId: input.parentRunId ?? null,
        clientId: input.clientId,
        requestId: input.requestId,
        idempotencyKey: input.idempotencyKey ?? null,
        status: "queued",
        mode: input.mode ?? "ask",
        profileGeneration: session.executionProfileGeneration,
        inputJson: JSON.stringify({
          prompt: input.prompt,
          producingTurnId: input.producingTurnId ?? null,
          // Fallback keys are kernel-owned: whatever a caller wrote under them is
          // dropped, and only a stamp from spawnBackgroundAgent is shown.
          metadata: runMetadataWithAgentFallback(input.metadata, input.agentFallback),
          ...(input.agentFallback ? { [AGENT_FALLBACK_STAMP_KEY]: input.agentFallback } : {}),
          // The surface this run was admitted for, which is not always the one
          // its session was first registered under: one shell means main Chat
          // and the floating bar share a session. Recorded here because the
          // tool-capability broker has to gate on the run, and the session row
          // is the wrong authority for that.
          surfaceKind: input.surfaceKind,
          contextSnapshotVersion: contextSnapshot.version,
          contextSnapshotGeneration: contextSnapshot.snapshotGeneration,
          contextRendererFingerprint: contextSnapshot.rendererFingerprint,
          contextCapabilityVersion: contextSnapshot.capabilityVersion,
          admittedContextSnapshot: contextSnapshot,
        }),
        modelProfile: session.modelProfile,
        requestedModelId: runRequestedModelIdForSession(session),
        cwd: session.defaultCwd,
      });
      this.appendEvent({
        sessionId: session.sessionId,
        runId: run.runId,
        type: "run.queued",
        payload: { runId: run.runId, requestId: run.requestId, clientId: run.clientId },
      });
      this.touchSession(session.sessionId);
      return { session, run, contextSnapshot };
    });
  }

  protected async executeAcceptedRun(
    input: ExecuteAgentRunInput,
    accepted: { session: AgentSession; run: AgentRun; contextSnapshot: ContextSnapshotProjection }
  ): Promise<KernelRunResult> {

    const assertExecutionAuthority = (): void => {
      if (!input.authoritySignal?.aborted) return;
      throw input.authoritySignal.reason instanceof Error
        ? input.authoritySignal.reason
        : new Error("Run execution authority was revoked");
    };
    assertExecutionAuthority();
    input.authoritySignal?.addEventListener("abort", () => {
      this.activeExecutions.get(accepted.run.runId)?.abortController.abort(input.authoritySignal?.reason);
    }, { once: true });

    const adapterId = accepted.session.defaultAdapterId;
    input = {
      ...input,
      defaultAdapterId: adapterId,
      adapterId,
      model: adapterUsesCloudModelQoSHint(accepted.session)
        ? (accepted.session.modelProfile ?? undefined)
        : undefined,
      cwd: accepted.session.defaultCwd ?? undefined,
      systemPrompt: kernelSystemPolicy(
        accepted.session.surfaceKind,
        accepted.session.executionRole,
        accepted.contextSnapshot.contextPlan,
      ),
      systemPromptCacheIdentity: accepted.contextSnapshot.contextPlan.stableCacheIdentity,
      dynamicContextIdentity: accepted.contextSnapshot.contextPlan.dynamicContextIdentity,
      contextPlanId: accepted.contextSnapshot.contextPlan.planId,
      admittedContextSnapshot: accepted.contextSnapshot,
    };
    if (!input.recoverAfterError) {
      const recovery = this.recoverRunInput?.(adapterId);
      if (recovery) {
        input = {
          ...input,
          maxAttempts: input.maxAttempts ?? recovery.maxAttempts,
          recoverAfterError: recovery.recoverAfterError,
        };
      }
    }
    const maxAttempts = Math.max(1, input.maxAttempts ?? 2);
    const runTimeoutMs = this.runTimeoutMsFor(input);
    const runDeadlineAtMs = runTimeoutMs > 0 ? Date.now() + runTimeoutMs : null;
    let retryReason: string | null = null;
    let resumeFromAttemptId: string | null = null;
    let lastAttempt: RunAttempt | undefined;
    let completionDeltaArtifacts: AgentArtifact[] = [];
    const surfaceRef = this.surfaceRefForInput(input);
    const conversationId = conversationIdForSession(this.store, accepted.session.sessionId);
    if (input.producingTurnId && !conversationId) {
      throw new Error("Producing turn admission lost its canonical session conversation");
    }

    for (let attemptNo = 1; attemptNo <= maxAttempts; attemptNo += 1) {
      assertExecutionAuthority();
      const attempt = this.createAttempt({
        runId: accepted.run.runId,
        attemptNo,
        adapterId,
        retryReason,
        resumeFromAttemptId,
        producingTurn: input.producingTurnId ? {
          ownerId: accepted.session.ownerId,
          sessionId: accepted.session.sessionId,
          conversationId: conversationId!,
          turnId: input.producingTurnId,
        } : undefined,
      });
      lastAttempt = attempt;
      if (runDeadlineAtMs !== null && Date.now() >= runDeadlineAtMs) {
        this.finishRunAsTimedOut({
          sessionId: accepted.session.sessionId,
          runId: accepted.run.runId,
          attemptId: attempt.attemptId,
          adapterId,
          timeoutMs: runTimeoutMs,
        });
        break;
      }
      const toolCapability = this.toolCapabilities.register({
        ownerId: accepted.session.ownerId,
        sessionId: accepted.session.sessionId,
        runId: accepted.run.runId,
        attemptId: attempt.attemptId,
      });
      const attemptInput = this.inputWithManagedArtifactCwd(input, accepted.session, accepted.run.runId, attempt.attemptId);
      if (attemptInput.cwd && attemptInput.cwd !== (input.cwd ?? accepted.session.defaultCwd ?? undefined)) {
        this.withTransaction(() => {
          this.updateRun(accepted.run.runId, { cwd: attemptInput.cwd, updatedAtMs: Date.now() });
        });
      }

      if (!this.registry.has(adapterId)) {
        const failure: RuntimeFailure = {
          code: "adapter_not_registered",
          source: "runtime",
          adapterId,
          retryable: false,
          userMessage: `Adapter not registered: ${adapterId}`,
          technicalMessage: `Adapter not registered: ${adapterId}`,
        };
        this.failAttemptBeforeExecution(
          attempt,
          "adapter_not_registered",
          failure.userMessage,
          false,
          failure
        );
        break;
      }
      const pool = this.registry.get(adapterId);

      let binding: AdapterBinding;
      let handle: AdapterBindingHandle;
      let bindingResolutionProtectedBindingId: string | null = null;
      let adapterDispatchStarted = false;
      let bindingTimedOut = false;
      // Set when the deadline abandons binding resolution. The abandoned
      // `openBinding`/`resumeBinding` promise keeps running, so it must be
      // fenced from publishing a binding for a run that is already terminal.
      let bindingAbandoned = false;
      try {
        assertExecutionAuthority();
        const resolved = await this.withBindingResolutionLock(accepted.session.sessionId, adapterId, async () => {
          const existingBinding = this.readActiveBinding(accepted.session.sessionId, adapterId);
          const bindingQueueKey = existingBinding ? this.handleForExistingBinding(existingBinding) : undefined;
          return pool.runExclusiveQueued(
            bindingQueueKey,
            `${attempt.attemptId}:binding`,
            async (worker) => {
              // Binding resolution can hang (for example ACP `session/new` has
              // no request timeout), so the run deadline must cover it too.
              const remainingMs = runDeadlineAtMs === null ? null : runDeadlineAtMs - Date.now();
              if (remainingMs !== null && remainingMs <= 0) {
                bindingTimedOut = true;
                bindingAbandoned = true;
                throw new RunDeadlineExceededError(runTimeoutMs);
              }
              const resolution = this.resolveBindingForAttempt({
                input: attemptInput,
                session: accepted.session,
                adapter: worker.adapter,
                attempt,
                adapterId,
                isAbandoned: () => bindingAbandoned || this.isTerminalRun(accepted.run.runId),
              });
              const resolved = remainingMs === null
                ? await resolution
                : await this.raceWithRunDeadline({
                    execution: resolution,
                    remainingMs,
                    onDeadline: () => {
                      bindingTimedOut = true;
                      bindingAbandoned = true;
                      // Terminalize before the pool awaits `adapter.stop()`.
                      // A slow or hung subprocess must not keep the run
                      // `starting` with live tool authority while shutdown is
                      // pending.
                      try {
                        this.finishRunAsTimedOut({
                          sessionId: accepted.session.sessionId,
                          runId: accepted.run.runId,
                          attemptId: attempt.attemptId,
                          adapterId,
                          timeoutMs: runTimeoutMs,
                        });
                      } catch {
                        // The catch path retries terminalization after the
                        // race rejects; never throw out of a timer callback.
                      }
                      return new RunDeadlineExceededError(runTimeoutMs);
                    },
                  });
              if (worker.adapter.capabilities.requiresPinnedWorker) {
                if (resolved.replacesBindingId) {
                  worker.replacePinnedBinding(resolved.replacesBindingId, resolved.handle);
                } else {
                  worker.pinBinding(resolved.handle);
                }
              }
              return resolved;
            },
            {
              ...(bindingQueueKey
                ? {}
                : {
                    onIdlePinnedBindingEvicted: (evictedBindingId: string) => {
                      this.markEvictedBindingStale(evictedBindingId, "pinned_worker_reassigned");
                    },
                  }),
              recycleWorkerOnError: true,
              // A worker whose binding request will not settle must be stopped
              // and removed, never reused with the pending request still live.
              shouldRecycleWorkerOnError: () => bindingTimedOut,
              onWorkerBindingInvalidated: (bindingId) => {
                if (!bindingId) return;
                this.markEvictedBindingStale(bindingId, "pinned_worker_recycled_after_binding_timeout");
              },
              onWorkerRecycled: (bindingId, outcome) => {
                this.appendEvent({
                  sessionId: accepted.session.sessionId,
                  runId: accepted.run.runId,
                  attemptId: attempt.attemptId,
                  type: "worker.recycled",
                  payload: {
                    adapterId,
                    recoveryAction: "worker_recycled",
                    phase: "binding",
                    bindingId,
                    recoveryOutcome: !outcome.stopSucceeded
                      ? "stop_failed"
                      : outcome.bindingInvalidationSucceeded
                        ? "recovered"
                        : "binding_stale_failed",
                    bindingStalePersisted: outcome.bindingInvalidationSucceeded,
                    retryDisposition: "next_send",
                  },
                });
              },
              protectPinnedBindingAfterWork: true,
            },
          );
        });
        binding = resolved.binding;
        handle = resolved.handle;
        assertExecutionAuthority();
        bindingResolutionProtectedBindingId = pool.requiresPinnedWorkers ? (handle.bindingId ?? null) : null;
      } catch (error) {
        pool.unprotectPinnedBinding(bindingResolutionProtectedBindingId);
        if (bindingTimedOut) {
          this.finishRunAsTimedOut({
            sessionId: accepted.session.sessionId,
            runId: accepted.run.runId,
            attemptId: attempt.attemptId,
            adapterId,
            timeoutMs: runTimeoutMs,
          });
          break;
        }
        if (error instanceof AbandonedBindingError) {
          // The run went terminal while binding resolution was in flight. The
          // terminal transition already owns the outcome; the late binding was
          // discarded rather than published.
          break;
        }
        if (input.authoritySignal?.aborted) {
          if (!this.isTerminalRun(accepted.run.runId)) {
            const failure = failureFromError(error, {
              code: "execution_authority_revoked",
              source: "runtime",
              adapterId: attempt.adapterId,
              retryable: false,
            });
            this.failAttemptBeforeExecution(
              attempt,
              "execution_authority_revoked",
              failure.userMessage,
              false,
              failure,
            );
          }
          break;
        }
        if (isStaleBindingError(error)) {
          const failure = failureFromError(error, {
            code: "stale_binding",
            source: "adapter_process",
            adapterId: attempt.adapterId,
            retryable: attemptNo < maxAttempts,
          });
          this.failAttemptBeforeExecution(attempt, "stale_binding", failure.userMessage, attemptNo < maxAttempts, failure);
          retryReason = "stale_binding";
          resumeFromAttemptId = attempt.attemptId;
          continue;
        }
        if (await this.tryRecoverAttempt(input, attempt, error, "binding_failed", attemptNo < maxAttempts)) {
          retryReason = "recoverable_error";
          resumeFromAttemptId = attempt.attemptId;
          continue;
        }
        const failure = failureFromError(error, {
          code: "binding_failed",
          source: "adapter_process",
          adapterId: attempt.adapterId,
          retryable: false,
        });
        this.failAttemptBeforeExecution(attempt, "binding_failed", failure.userMessage, false, failure);
        break;
      }

      const abortController = new AbortController();
      const protectedPinnedBindingId = pool.requiresPinnedWorkers ? handle.bindingId : null;
      pool.protectPinnedBinding(protectedPinnedBindingId);

      let effectivePrompt = attemptInput.prompt;
      let effectivePromptBlocks = attemptInput.promptBlocks;
      let nextContextDelivery: ContextDeliveryCursor | undefined;
      if (surfaceRef) {
        const snapshot = attemptInput.admittedContextSnapshot;
        if (!snapshot) throw new Error("Run is missing its admitted context snapshot");
        const attachments = renderAttachmentsSection(input.attachments);
        const renderedContext = adapterId === "pi-mono" && handle.bindingId
          ? renderContextSnapshotForBinding(
              snapshot,
              accepted.session.surfaceKind,
              accepted.session.executionRole,
              this.contextDeliveryByBinding.get(handle.bindingId),
            )
          : {
              rendered: renderContextSnapshot(
                snapshot,
                accepted.session.surfaceKind,
                accepted.session.executionRole,
              ),
              next: undefined,
            };
        nextContextDelivery = renderedContext.next;
        effectivePrompt = `${renderedContext.rendered}${attachments}\n\n# User Message\n${input.prompt}`;
        effectivePromptBlocks = attemptInput.promptBlocks
          ? attemptInput.promptBlocks.map((block) =>
              block.type === "text" ? { ...block, text: effectivePrompt } : block,
            )
          : undefined;
      }

      const servedModelIds = new Set<string>();
      let timedOut = false;
      try {
        const result = await pool.runExclusiveQueued(handle, attempt.attemptId, async (worker) => {
          assertExecutionAuthority();
          if (this.runStatus(accepted.run.runId) === "cancelling") {
            throw new Error("cancelled_before_adapter_dispatch");
          }
          const remainingMs = runDeadlineAtMs === null ? null : runDeadlineAtMs - Date.now();
          if (remainingMs !== null && remainingMs <= 0) {
            timedOut = true;
            throw new RunDeadlineExceededError(runTimeoutMs);
          }
          this.activeExecutions.set(accepted.run.runId, {
            adapter: worker.adapter,
            abortController,
            binding: handle,
            attemptId: attempt.attemptId,
            sessionId: accepted.session.sessionId,
          });
          refreshMcpAttemptContext(
            mcpServersForBinding(
              attemptInput.mcpServers ?? [],
              accepted.session.sessionId,
              adapterId,
              this.runtimeNodeId,
              attemptInput.cwd,
            ),
            { capabilityRef: toolCapability.capabilityRef },
          );
          this.markAttemptRunning(attempt, binding);
          adapterDispatchStarted = true;
          const execution = worker.adapter.executeAttempt(
            {
              sessionId: accepted.session.sessionId,
              ownerId: input.ownerId,
              requestId: accepted.run.requestId,
              clientId: accepted.run.clientId,
              runId: accepted.run.runId,
              attemptId: attempt.attemptId,
              toolCapabilityRef: toolCapability.capabilityRef,
              builtInToolPolicy: toolCapability.builtInToolPolicy,
              binding: handle,
              prompt: effectivePromptBlocks ?? [{ type: "text", text: effectivePrompt }],
              mode: input.mode ?? "ask",
              model: input.model,
              tools: input.tools ?? [],
              metadata: input.metadata,
            },
            (event) => {
              if (event.type === "model_used") {
                const served = (event as { model?: unknown }).model;
                if (typeof served === "string" && served.length > 0) {
                  servedModelIds.add(served);
                }
              }
              this.persistAdapterEvent(accepted.session.sessionId, accepted.run.runId, attempt.attemptId, event);
            },
            abortController.signal,
          );
          if (remainingMs === null) return execution;
          return await this.raceWithRunDeadline({
            execution,
            remainingMs,
            onDeadline: () => {
              timedOut = true;
              const error = new RunDeadlineExceededError(runTimeoutMs);
              // Terminalize immediately, before the worker-pool recycling path
              // awaits `adapter.stop()`. A subprocess that ignores SIGTERM (or
              // shuts down slowly) must not keep the run `running` with live
              // tool authority while shutdown is pending.
              try {
                this.finishRunAsTimedOut({
                  sessionId: accepted.session.sessionId,
                  runId: accepted.run.runId,
                  attemptId: attempt.attemptId,
                  adapterId,
                  timeoutMs: runTimeoutMs,
                });
              } catch {
                // The catch path retries terminalization after the race
                // rejects; never throw out of a timer callback.
              }
              // Ask the adapter to stop the in-flight prompt, then revoke the
              // signal. The race releases the worker even if the adapter never
              // settles, so a stalled provider cannot pin it forever.
              void worker.adapter.cancelAttempt({
                sessionId: accepted.session.sessionId,
                ownerId: input.ownerId,
                requestId: accepted.run.requestId,
                clientId: accepted.run.clientId,
                runId: accepted.run.runId,
                attemptId: attempt.attemptId,
                binding: handle,
              }).catch(() => {});
              abortController.abort(error);
              return error;
            },
          });
        }, {
          // Recycle on a run deadline for every adapter: the race can release
          // the lease while the adapter is still executing the abandoned
          // prompt, so the worker must be poisoned and stopped rather than
          // reused by a follow-up. Non-timeout errors keep the old behavior
          // (pi-mono recycles, every other adapter rethrows untouched).
          recycleWorkerOnError: true,
          shouldRecycleWorkerOnError: () => (
            adapterDispatchStarted
            && !input.authoritySignal?.aborted
            && (
              timedOut
              || (adapterId === "pi-mono" && !abortController.signal.aborted)
            )
            && this.runStatus(accepted.run.runId) !== "cancelling"
            && this.readAttempt(attempt.attemptId).status !== "cancelling"
          ),
          onWorkerBindingInvalidated: () => {
            this.markBindingStale(binding, attempt, "pinned_worker_recycled_after_execution_error");
          },
          onWorkerRecycled: (_bindingId, outcome, originalError) => {
            this.appendEvent({
              sessionId: accepted.session.sessionId,
              runId: accepted.run.runId,
              attemptId: attempt.attemptId,
              type: "worker.recycled",
              payload: {
                adapterId,
                recoveryAction: "worker_recycled",
                recoveryOutcome: !outcome.stopSucceeded
                  ? "stop_failed"
                  : outcome.bindingInvalidationSucceeded
                    ? "recovered"
                    : "binding_stale_failed",
                bindingStalePersisted: outcome.bindingInvalidationSucceeded,
                retryDisposition: workerRecycleDisposition({
                  ...outcome,
                  canRetry: timedOut ? false : attemptNo < maxAttempts,
                  originalError,
                }),
              },
            });
          },
        });
        this.activeExecutions.delete(accepted.run.runId);
        assertExecutionAuthority();
        if (handle.bindingId && nextContextDelivery) {
          this.contextDeliveryByBinding.set(handle.bindingId, nextContextDelivery);
        }
        if (
          (
            this.runStatus(accepted.run.runId) === "cancelling"
            || this.readAttempt(attempt.attemptId).status === "cancelling"
          )
          && result.terminalStatus !== "cancelled"
        ) {
          throw new Error("cancelled_before_adapter_result_commit");
        }
        const completed = this.completeAttemptAndRun(
          accepted.session,
          accepted.run.runId,
          attempt,
          binding,
          result,
          {
            conversationId,
            surfaceKind: surfaceRef?.surfaceKind ?? accepted.session.surfaceKind,
          },
          [...servedModelIds],
        );
        return { ...completed, completionDeltaArtifacts };
      } catch (error) {
        this.activeExecutions.delete(accepted.run.runId);
        if (timedOut) {
          this.finishRunAsTimedOut({
            sessionId: accepted.session.sessionId,
            runId: accepted.run.runId,
            attemptId: attempt.attemptId,
            adapterId,
            timeoutMs: runTimeoutMs,
          });
          break;
        }
        if (input.authoritySignal?.aborted) {
          if (!this.isTerminalRun(accepted.run.runId)) {
            this.finishAttemptAndRun({
              sessionId: accepted.session.sessionId,
              runId: accepted.run.runId,
              attemptId: attempt.attemptId,
              status: "cancelled",
              finalText: null,
              errorCode: "execution_authority_revoked",
              errorMessage: "Run execution authority was revoked",
              failure: null,
            });
          }
          break;
        }
        const workerRecovery = error instanceof AdapterWorkerRecycledError ? error : null;
        const executionError = workerRecovery?.originalError ?? error;
        const adapterTimeout = this.adapterTimeoutFailure(executionError, attempt.adapterId);
        if (adapterTimeout) {
          this.finishRunAsTimedOut({
            sessionId: accepted.session.sessionId,
            runId: accepted.run.runId,
            attemptId: attempt.attemptId,
            adapterId,
            timeoutMs: runTimeoutMs,
            failure: adapterTimeout,
          });
          break;
        }
        if (isStaleBindingError(executionError)) {
          if (!workerRecovery?.bindingInvalidationSucceeded) {
            this.markBindingStale(binding, attempt, messageFrom(executionError));
          }
          const failure = failureFromError(executionError, {
            code: "stale_binding",
            source: "adapter_execution",
            adapterId: attempt.adapterId,
            retryable: attemptNo < maxAttempts,
          });
          this.failAttemptBeforeExecution(attempt, "stale_binding", failure.userMessage, attemptNo < maxAttempts, failure);
          retryReason = "stale_binding";
          resumeFromAttemptId = attempt.attemptId;
          continue;
        }
        if (workerRecovery) {
          const retryDisposition = workerRecycleDisposition({
            stopSucceeded: workerRecovery.stopSucceeded,
            bindingInvalidationSucceeded: workerRecovery.bindingInvalidationSucceeded,
            canRetry: attemptNo < maxAttempts,
            originalError: executionError,
          });
          if (retryDisposition === "same_turn") {
            const failure: RuntimeFailure = {
              ...failureFromError(executionError, {
                code: "adapter_execution_failed",
                source: "adapter_execution",
                adapterId: attempt.adapterId,
                retryable: true,
              }),
              recoveryAction: "worker_recycled",
              recoveryOutcome: "recovered",
              retryDisposition: "same_turn",
            };
            this.failAttemptBeforeExecution(
              attempt,
              "adapter_execution_failed",
              failure.userMessage,
              true,
              failure,
            );
            retryReason = "worker_recycled";
            resumeFromAttemptId = attempt.attemptId;
            continue;
          }
        }
        if (
          !workerRecovery
          && await this.tryRecoverAttempt(input, attempt, error, "adapter_execution_failed", attemptNo < maxAttempts)
        ) {
          retryReason = "recoverable_error";
          resumeFromAttemptId = attempt.attemptId;
          continue;
        }
        const wasCancelling = this.runStatus(accepted.run.runId) === "cancelling";
        const status: AttemptStatus = wasCancelling ? "cancelled" : "failed";
        const baseFailure = wasCancelling ? null : failureFromError(
          workerRecovery?.originalError ?? error,
          {
            code: "adapter_execution_failed",
            source: "adapter_execution",
            adapterId: attempt.adapterId,
            retryable: Boolean(workerRecovery),
          },
        );
        const failure = baseFailure && workerRecovery
          ? attachWorkerRecycle(baseFailure, {
            stopSucceeded: workerRecovery.stopSucceeded,
            bindingInvalidationSucceeded: workerRecovery.bindingInvalidationSucceeded,
          })
          : baseFailure;
        this.finishAttemptAndRun({
          sessionId: accepted.session.sessionId,
          runId: accepted.run.runId,
          attemptId: attempt.attemptId,
          status,
          finalText: null,
          errorCode: wasCancelling ? null : "adapter_execution_failed",
          errorMessage: failure?.userMessage ?? null,
          failure,
        });
        break;
      } finally {
        pool.unprotectPinnedBinding(protectedPinnedBindingId);
      }
    }

    const finalRun = this.readRun(accepted.run.runId);
    const attempt = lastAttempt
      ? this.readAttempt(lastAttempt.attemptId)
      : this.readLatestAttempt(accepted.run.runId);
    return {
      session: accepted.session,
      run: finalRun,
      attempt,
      artifacts: this.readArtifacts({ runId: accepted.run.runId, limit: 50 }),
      adapterSessionId: null,
      terminalStatus: finalRun.status === "cancelled" ? "cancelled" : "failed",
      text: finalRun.finalText ?? "",
      completionDeltaArtifacts,
    };
  }

  /**
   * Resolves the wall-clock deadline for a run. A per-run `timeoutMs` wins;
   * otherwise the kernel default applies. `0` disables the deadline.
   */
  protected runTimeoutMsFor(input: ExecuteAgentRunInput): number {
    const requested = input.timeoutMs;
    if (typeof requested === "number" && Number.isFinite(requested) && requested >= 0) {
      return requested;
    }
    return this.runTimeoutMs;
  }

  /**
   * Races an adapter execution against the run deadline. The deadline rejects
   * even when the adapter never settles, so the worker lease is released and
   * the run can be terminalized as `timed_out`.
   */
  private raceWithRunDeadline<T>(input: {
    execution: Promise<T>;
    remainingMs: number;
    onDeadline: () => Error;
  }): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      let settled = false;
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        reject(input.onDeadline());
      }, Math.max(0, input.remainingMs));
      timer.unref?.();
      input.execution.then(
        (value) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          resolve(value);
        },
        (error) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          reject(error);
        },
      );
    });
  }

  private timedOutFailure(adapterId: string, timeoutMs: number): RuntimeFailure {
    const seconds = Math.max(1, Math.round(timeoutMs / 1000));
    return {
      code: "run_timed_out",
      failureCode: "timeout",
      source: "runtime",
      adapterId,
      retryable: false,
      userMessage: `The agent run exceeded its ${seconds}-second deadline and was stopped.`,
      technicalMessage: `Run exceeded the ${timeoutMs}ms wall-clock deadline`,
    };
  }

  /**
   * An adapter that enforces its own prompt deadline reports a timeout-class
   * failure. That is still a timed-out run, not a generic adapter failure, so
   * it terminalizes the same way.
   */
  private adapterTimeoutFailure(error: unknown, adapterId: string): RuntimeFailure | null {
    const failure = failureFromError(error, {
      code: "adapter_execution_failed",
      source: "adapter_execution",
      adapterId,
    });
    return failure.code === "adapter_prompt_timeout" ? failure : null;
  }

  /**
   * Terminalizes the current attempt and run as `timed_out`. This is the only
   * live producer of the `timed_out` status; it is never retried because the
   * deadline belongs to the run, not to a transient adapter error.
   */
  protected finishRunAsTimedOut(input: {
    sessionId: string;
    runId: string;
    attemptId: string;
    adapterId: string;
    timeoutMs: number;
    failure?: RuntimeFailure;
  }): void {
    if (this.isTerminalRun(input.runId)) return;
    const failure = input.failure ?? this.timedOutFailure(input.adapterId, input.timeoutMs);
    this.finishAttemptAndRun({
      sessionId: input.sessionId,
      runId: input.runId,
      attemptId: input.attemptId,
      status: "timed_out",
      finalText: null,
      errorCode: failure.code,
      errorMessage: failure.userMessage,
      failure,
    });
  }

  protected surfaceRefForInput(input: ExecuteAgentRunInput): SurfaceRef | null {
    if (!input.surfaceKind || !input.externalRefKind || !input.externalRefId) return null;
    return {
      surfaceKind: input.surfaceKind,
      externalRefKind: input.externalRefKind,
      externalRefId: input.externalRefId,
    };
  }
  protected validateSensitiveContextDispatches(input: DesktopContextPacketBuildInput): void {
    for (const snippet of input.snippets) {
      if (snippet.selected === false || !requiresVerifiedContextDispatch(snippet)) continue;
      const dispatchId = snippet.dispatchId?.trim();
      if (!dispatchId) {
        throw new Error(`Sensitive context snippet ${snippet.snippetId} requires a dispatch id`);
      }
      const row = this.store.getOptionalRow("SELECT * FROM desktop_dispatches WHERE dispatch_id = ? AND owner_id = ?", [
        dispatchId,
        input.ownerId,
      ]);
      if (!row) {
        throw new Error(`Sensitive context dispatch ${dispatchId} was not found for owner`);
      }
      const dispatch = desktopDispatchFromRow(row);
      const resolution = parseJsonObject(dispatch.resolutionJson);
      if (!["approval", "screen_context"].includes(dispatch.kind)) {
        throw new Error(`Sensitive context dispatch ${dispatchId} has invalid kind`);
      }
      if (dispatch.status !== "resolved" || resolution.decision !== "allow") {
        throw new Error(`Sensitive context dispatch ${dispatchId} is not approved`);
      }
      if (dispatch.operation && dispatch.operation !== snippet.operation) {
        throw new Error(`Sensitive context dispatch ${dispatchId} operation does not match snippet`);
      }
    }
  }
  private admittedContextSnapshotForRun(run: AgentRun): ContextSnapshotProjection {
    const input = parseJsonObject(run.inputJson);
    const snapshot = input.admittedContextSnapshot;
    if (
      !snapshot
      || typeof snapshot !== "object"
      || Array.isArray(snapshot)
      || typeof (snapshot as Record<string, unknown>).version !== "string"
      || !Number.isSafeInteger((snapshot as Record<string, unknown>).snapshotGeneration)
      || !Array.isArray((snapshot as Record<string, unknown>).recentTurns)
      || !Array.isArray((snapshot as Record<string, unknown>).sourceOutcomes)
      || !Array.isArray((snapshot as Record<string, unknown>).activeRuns)
    ) {
      throw new Error(`Parent run ${run.runId} is missing its admitted context snapshot`);
    }
    return snapshot as ContextSnapshotProjection;
  }

  protected createDelegatedRun(
    parentSession: AgentSession,
    parentRun: AgentRun,
    childRunInput: ExecuteAgentRunInput,
    input: DelegateAgentInput
  ): { session: AgentSession; run: AgentRun; delegation: AgentDelegation; contextSnapshot: ContextSnapshotProjection } {
    return this.withTransaction(() => {
      const session = this.resolveSession(childRunInput);
      if (session.sessionId === parentSession.sessionId) {
        throw new Error("Delegated child session must be distinct from parent session");
      }
      const contextSnapshot = inheritContextSnapshotForSession(
        this.store,
        this.admittedContextSnapshotForRun(parentRun),
        session.sessionId,
        session.ownerId,
      );
      const run = this.store.insertRun({
        sessionId: session.sessionId,
        parentRunId: parentRun.runId,
        clientId: childRunInput.clientId,
        requestId: childRunInput.requestId,
        status: "queued",
        mode: childRunInput.mode ?? "ask",
        inputJson: JSON.stringify({
          prompt: childRunInput.prompt,
          metadata: withoutAgentFallbackMetadata(childRunInput.metadata),
          contextSnapshotVersion: contextSnapshot.version,
          contextSnapshotGeneration: contextSnapshot.snapshotGeneration,
          contextRendererFingerprint: contextSnapshot.rendererFingerprint,
          contextCapabilityVersion: contextSnapshot.capabilityVersion,
          admittedContextSnapshot: contextSnapshot,
        }),
        requestedModelId: childRunInput.model ?? null,
        cwd: childRunInput.cwd ?? session.defaultCwd,
      });
      const now = Date.now();
      const delegation: AgentDelegation = {
        delegationId: generateAgentId("delegation"),
        parentSessionId: parentSession.sessionId,
        parentRunId: parentRun.runId,
        childSessionId: session.sessionId,
        childRunId: run.runId,
        mode: input.mode,
        status: "pending",
        objective: input.objective,
        requestJson: JSON.stringify({
          mode: input.mode,
          objective: input.objective,
          contextProvided: Boolean(input.context),
          childSurfaceKind: childRunInput.surfaceKind,
          childExternalRefKind: childRunInput.externalRefKind ?? null,
          childExternalRefId: childRunInput.externalRefId ?? null,
          maxDepth: input.maxDepth ?? DEFAULT_DELEGATION_MAX_DEPTH,
          maxBudgetUsd: input.maxBudgetUsd ?? DEFAULT_DELEGATION_MAX_BUDGET_USD,
        }),
        resultArtifactId: null,
        createdAtMs: now,
        completedAtMs: null,
      };
      this.store.execute(
        `INSERT INTO delegations (
          delegation_id, parent_session_id, parent_run_id, child_session_id, child_run_id,
          mode, status, objective, request_json, result_artifact_id, created_at_ms, completed_at_ms
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        delegationValues(delegation),
      );
      this.appendEvent({
        sessionId: parentSession.sessionId,
        runId: parentRun.runId,
        type: "delegation.created",
        payload: {
          delegationId: delegation.delegationId,
          mode: delegation.mode,
          childSessionId: session.sessionId,
          childRunId: run.runId,
        },
      });
      this.appendEvent({
        sessionId: session.sessionId,
        runId: run.runId,
        type: "run.queued",
        payload: {
          runId: run.runId,
          requestId: run.requestId,
          clientId: run.clientId,
          parentRunId: parentRun.runId,
          delegationId: delegation.delegationId,
        },
      });
      this.touchSession(session.sessionId);
      return { session, run, delegation, contextSnapshot };
    });
  }

  protected async executeDelegationAsync(
    childRunInput: ExecuteAgentRunInput,
    created: {
      session: AgentSession;
      run: AgentRun;
      delegation: AgentDelegation;
      contextSnapshot: ContextSnapshotProjection;
    },
    markRunning = true
  ): Promise<DelegateAgentResult> {
    if (markRunning) {
      created = { ...created, delegation: this.updateDelegationStatus(created.delegation, "running") };
    }
    const result = await this.executeAcceptedRun(childRunInput, {
      session: created.session,
      run: created.run,
      contextSnapshot: created.contextSnapshot,
    });
    const status = result.terminalStatus === "succeeded" ? "succeeded" : result.terminalStatus;
    const delegation = this.updateDelegationStatus(created.delegation, status);
    const artifacts = this.readArtifacts({ runId: result.run.runId, limit: 50 });
    return {
      delegation,
      childSession: result.session,
      childRun: result.run,
      childAttempt: result.attempt,
      adapterSessionId: result.adapterSessionId,
      terminalStatus: result.terminalStatus,
      result: {
        summary: result.text,
        artifacts,
        verifiedEffects: [],
        openQuestions: [],
        usage: {
          inputTokens: result.run.inputTokens,
          outputTokens: result.run.outputTokens,
          cacheReadTokens: result.run.cacheReadTokens,
          cacheWriteTokens: result.run.cacheWriteTokens,
          costUsd: result.run.costUsd,
        },
      },
    };
  }

  protected updateDelegationStatus(delegation: AgentDelegation, status: DelegationStatus, errorMessage?: string): AgentDelegation {
    const now = Date.now();
    this.withTransaction(() => {
      this.store.execute(
        `UPDATE delegations
         SET status = ?, completed_at_ms = ?, result_artifact_id = result_artifact_id
         WHERE delegation_id = ?`,
        [status, status === "running" || status === "pending" ? null : now, delegation.delegationId],
      );
      if (status !== "running") {
        this.appendEvent({
          sessionId: delegation.parentSessionId,
          runId: delegation.parentRunId,
          type: "delegation.completed",
          payload: {
            delegationId: delegation.delegationId,
            childSessionId: delegation.childSessionId,
            childRunId: delegation.childRunId,
            status,
            errorMessage,
          },
        });
      }
    });
    return this.readDelegation(delegation.delegationId);
  }

  protected assertDelegationConstraints(input: DelegateAgentInput): void {
    const maxDepth = input.maxDepth ?? DEFAULT_DELEGATION_MAX_DEPTH;
    if (!Number.isInteger(maxDepth) || maxDepth < 1 || maxDepth > HARD_DELEGATION_MAX_DEPTH) {
      throw new Error(`Delegation maxDepth must be between 1 and ${HARD_DELEGATION_MAX_DEPTH}`);
    }
    const maxBudgetUsd = input.maxBudgetUsd ?? DEFAULT_DELEGATION_MAX_BUDGET_USD;
    if (!Number.isFinite(maxBudgetUsd) || maxBudgetUsd <= 0 || maxBudgetUsd > HARD_DELEGATION_MAX_BUDGET_USD) {
      throw new Error(`Delegation maxBudgetUsd must be greater than 0 and at most ${HARD_DELEGATION_MAX_BUDGET_USD}`);
    }
    const parentDepth = this.delegationDepth(input.parentRunId);
    if (parentDepth + 1 > maxDepth) {
      throw new Error(`Delegation depth ${parentDepth + 1} exceeds maxDepth ${maxDepth}`);
    }
  }

  protected resolveSession(input: KernelSessionResolutionInput): AgentSession {
    // An explicit canonical session is authoritative even when the caller also
    // supplies a new surface reference. This is how one long-running thread can
    // move between task scopes without silently forking its runtime identity.
    if (input.sessionId) {
      const existing = this.findExistingSession(input);
      if (existing) return existing;
    }
    if (input.surfaceKind && input.externalRefKind && input.externalRefId) {
      const resolved = resolveSurfaceSession(
        this.store,
        {
          ownerId: input.ownerId,
          surfaceRef: {
            surfaceKind: input.surfaceKind,
            externalRefKind: input.externalRefKind,
            externalRefId: input.externalRefId,
          },
          defaultAdapterId: input.defaultAdapterId,
          executionRole: input.executionRole,
          providerBoundary: input.providerBoundary,
          modelProfile: input.modelProfile,
          defaultCwd: "cwd" in input ? (input as ExecuteAgentRunInput).cwd ?? null : null,
          executionProfileSource: input.executionProfileSource,
          title: input.title ?? null,
        },
        () => Date.now(),
      );
      const session = this.readSession(resolved.agentSessionId);
      const hasCreationEvent = this.store.getOptionalRow(
        "SELECT event_id FROM events WHERE session_id = ? AND type = 'session.created' LIMIT 1",
        [session.sessionId],
      );
      if (!hasCreationEvent) {
        this.appendEvent({
          sessionId: session.sessionId,
          type: "session.created",
          payload: { sessionId: session.sessionId, ownerId: session.ownerId, surfaceKind: session.surfaceKind },
        });
      }
      return session;
    }
    const existing = this.findExistingSession(input);
    if (existing) return existing;
    const session = this.store.insertSession({
      ownerId: input.ownerId,
      surfaceKind: input.surfaceKind,
      externalRefKind: input.externalRefKind ?? null,
      externalRefId: input.externalRefId ?? null,
      title: input.title ?? null,
      defaultAdapterId: input.defaultAdapterId ?? "acp",
      executionRole: input.executionRole ?? "coordinator",
      providerBoundary:
        input.providerBoundary ?? providerBoundaryForAdapter(input.defaultAdapterId ?? "acp"),
      modelProfile: input.modelProfile ?? null,
      defaultCwd: "cwd" in input ? (input as ExecuteAgentRunInput).cwd ?? null : null,
      executionProfileSource: input.executionProfileSource,
    });
    this.appendEvent({
      sessionId: session.sessionId,
      type: "session.created",
      payload: { sessionId: session.sessionId, ownerId: session.ownerId, surfaceKind: session.surfaceKind },
    });
    return session;
  }

  protected findExistingSession(input: KernelSessionResolutionInput): AgentSession | undefined {
    if (input.sessionId) {
      const session = this.readSession(input.sessionId);
      if (session.ownerId !== input.ownerId) {
        throw new Error(`Session ${input.sessionId} does not belong to owner ${input.ownerId}`);
      }
      return session;
    }
    if (input.surfaceKind && input.externalRefKind && input.externalRefId) {
      const mapped = this.store.getOptionalRow(
        `SELECT agent_session_id FROM surface_conversations
         WHERE owner_id = ? AND surface_kind = ? AND external_ref_kind = ? AND external_ref_id = ?`,
        [input.ownerId, input.surfaceKind, input.externalRefKind, input.externalRefId],
      );
      if (mapped) {
        return this.readSession(String(mapped.agent_session_id));
      }
    }
    if (input.externalRefKind && input.externalRefId) {
      const row = this.store.getOptionalRow(
        "SELECT * FROM sessions WHERE owner_id = ? AND external_ref_kind = ? AND external_ref_id = ?",
        [input.ownerId, input.externalRefKind, input.externalRefId],
      );
      if (row) return sessionFromRow(row);
      return undefined;
    }
    return undefined;
  }

  protected findInvalidationSessionIds(input: KernelSessionResolutionInput): string[] {
    if (input.sessionId || input.externalRefKind || input.externalRefId) {
      return [];
    }
    return this.store
      .allRows("SELECT session_id FROM sessions WHERE owner_id = ?", [input.ownerId])
      .map((row) => String(row.session_id));
  }

  protected createAttempt(input: {
    runId: string;
    attemptNo: number;
    adapterId: string;
    retryReason: string | null;
    resumeFromAttemptId: string | null;
    producingTurn?: {
      ownerId: string;
      sessionId: string;
      conversationId: string;
      turnId: string;
    };
  }): RunAttempt {
    return this.withTransaction(() => {
      const active = this.readActiveAttempt(input.runId);
      if (active) {
        throw new Error(`Run ${input.runId} already has active attempt ${active.attemptId}`);
      }
      this.updateRun(input.runId, {
        status: "starting",
        startedAtMs: input.attemptNo === 1 ? Date.now() : undefined,
        updatedAtMs: Date.now(),
      });
      const run = this.readRun(input.runId);
      const attempt = this.store.insertAttempt({
        runId: input.runId,
        attemptNo: input.attemptNo,
        profileGeneration: run.profileGeneration,
        status: "starting",
        adapterId: input.adapterId,
        adapterInstanceId: "",
        runtimeNodeId: this.runtimeNodeId,
        retryReason: input.retryReason,
        resumeFromAttemptId: input.resumeFromAttemptId,
        retryable: input.retryReason ? 1 : 0,
      });
      if (input.producingTurn) {
        bindProducingJournalTurn(this.store, {
          ...input.producingTurn,
          runId: input.runId,
          attemptId: attempt.attemptId,
        });
      }
      this.appendEvent({
        sessionId: run.sessionId,
        runId: input.runId,
        type: "run.starting",
        payload: { runId: input.runId, attemptNo: input.attemptNo },
      });
      this.appendEvent({
        sessionId: run.sessionId,
        runId: input.runId,
        attemptId: attempt.attemptId,
        type: "attempt.created",
        payload: {
          attemptId: attempt.attemptId,
          attemptNo: attempt.attemptNo,
          retryReason: input.retryReason,
          resumeFromAttemptId: input.resumeFromAttemptId,
        },
      });
      return attempt;
    });
  }

  protected async resolveBindingForAttempt(input: {
    input: ExecuteAgentRunInput;
    session: AgentSession;
    adapter: RuntimeAdapter;
    attempt: RunAttempt;
    adapterId: string;
    /**
     * True once the run deadline (or another terminal transition) has
     * abandoned this resolution. A late `openBinding`/`resumeBinding` result
     * must never be published as an active binding in that case.
     */
    isAbandoned?: () => boolean;
  }): Promise<{ binding: AdapterBinding; handle: AdapterBindingHandle; replacesBindingId?: string }> {
    const active = this.readActiveBinding(input.session.sessionId, input.adapterId);
    if (active) {
      const handle = await this.resumeOrReplaceBinding(active, input);
      return { binding: this.readBinding(handle.bindingId!), handle, replacesBindingId: handle.replacesBindingId };
    }

    const nextGeneration = this.nextBindingGeneration(input.session.sessionId, input.adapterId);
    const previousBinding = nextGeneration > 1 ? this.readLatestBinding(input.session.sessionId, input.adapterId) : undefined;
    return this.openNewBinding(input, nextGeneration, previousBinding?.bindingId ?? null);
  }

  protected handleForExistingBinding(binding: AdapterBinding): AdapterBindingHandle {
    return {
      bindingId: binding.bindingId,
      sessionId: binding.sessionId,
      adapterId: binding.adapterId,
      adapterNativeSessionId: binding.adapterNativeSessionId ?? "",
      resumeFidelity: binding.resumeFidelity,
      cwd: binding.cwd ?? process.cwd(),
      model: binding.modelId ?? undefined,
    };
  }

  protected isBindingCompatible(
    binding: AdapterBinding,
    input: {
      input: ExecuteAgentRunInput;
      session: AgentSession;
      adapter?: RuntimeAdapter;
    }
  ): boolean {
    if (binding.profileGeneration !== input.session.executionProfileGeneration) {
      return false;
    }
    const requestedCwd = input.input.cwd ?? input.session.defaultCwd ?? process.cwd();
    const bindingCwd = binding.cwd ?? process.cwd();
    if (bindingCwd !== requestedCwd) {
      return false;
    }
    if (input.input.model !== undefined && binding.modelId !== input.input.model) {
      return false;
    }
    const requestedSystemPromptHash = stableHash(
      input.input.systemPromptCacheIdentity ?? input.input.systemPrompt);
    if (binding.systemPromptHash !== null && binding.systemPromptHash !== requestedSystemPromptHash) {
      return false;
    }
    const metadata = parseJsonObject(binding.metadataJson);
    const effectiveMcpServers = input.adapter?.effectiveMcpServers
      ? input.adapter.effectiveMcpServers(input.input.mcpServers ?? [])
      : input.input.mcpServers ?? [];
    const expectedMcpServersHash = stableJsonHash(stableMcpServerConfig(effectiveMcpServers));
    if (metadata.mcpServersHash === undefined) {
      return true;
    }
    return metadata.mcpServersHash === expectedMcpServersHash;
  }

  protected async resumeOrReplaceBinding(
    binding: AdapterBinding,
    input: {
      input: ExecuteAgentRunInput;
      session: AgentSession;
      adapter: RuntimeAdapter;
      attempt: RunAttempt;
      adapterId: string;
      isAbandoned?: () => boolean;
    }
  ): Promise<AdapterBindingHandle & { replacesBindingId?: string }> {
    if (!this.isBindingCompatible(binding, input)) {
      this.markBindingStale(binding, input.attempt, "binding_context_changed");
      const opened = await this.openNewBinding(input, binding.bindingGeneration + 1, binding.bindingId);
      return { ...opened.handle, replacesBindingId: opened.replacesBindingId };
    }
    const canUseProcessLocalBinding =
      binding.adapterInstanceId === this.runtimeNodeId &&
      binding.adapterNativeSessionId &&
      binding.resumeFidelity === "none";
    if (!binding.adapterNativeSessionId || (!input.adapter.capabilities.supportsNativeResume && !canUseProcessLocalBinding)) {
      this.markBindingStale(binding, input.attempt, "binding_not_resumable");
      const opened = await this.openNewBinding(input, binding.bindingGeneration + 1, binding.bindingId);
      return { ...opened.handle, replacesBindingId: opened.replacesBindingId };
    }
    try {
      const resumed = await input.adapter.resumeBinding({
        sessionId: input.session.sessionId,
        adapterNativeSessionId: binding.adapterNativeSessionId,
        cwd: input.input.cwd ?? binding.cwd ?? input.session.defaultCwd ?? process.cwd(),
        model: input.input.model ?? binding.modelId ?? undefined,
        systemPrompt: input.input.systemPrompt,
        mcpServers: mcpServersForBinding(
          input.input.mcpServers ?? [],
          input.session.sessionId,
          input.adapterId,
          this.runtimeNodeId,
          input.input.cwd,
        ),
        metadata: runtimeAdapterMetadata(input.input, input.session),
      });
      if (input.isAbandoned?.()) {
        // The run went terminal while `session/resume` was in flight. Do not
        // refresh the binding row for an attempt nobody will execute.
        await this.discardAbandonedBinding(input.adapter, resumed);
        throw new AbandonedBindingError();
      }
      this.withTransaction(() => {
        this.updateBinding(binding.bindingId, {
          adapterInstanceId: this.runtimeNodeId,
          cwd: input.input.cwd ?? binding.cwd ?? input.session.defaultCwd ?? null,
          modelId: input.input.model ?? binding.modelId ?? null,
          systemPromptHash: stableHash(input.input.systemPromptCacheIdentity ?? input.input.systemPrompt),
          metadataJson: bindingMetadata(input.input, input.adapter),
          lastUsedAtMs: Date.now(),
          updatedAtMs: Date.now(),
        });
        this.appendEvent({
          sessionId: input.session.sessionId,
          runId: input.attempt.runId,
          attemptId: input.attempt.attemptId,
          type: "binding.resumed",
          payload: {
            bindingId: binding.bindingId,
            adapterId: input.adapterId,
            bindingGeneration: binding.bindingGeneration,
            systemPromptCacheIdentity: input.input.systemPromptCacheIdentity ?? null,
            dynamicContextIdentity: input.input.dynamicContextIdentity ?? null,
            contextPlanId: input.input.contextPlanId ?? null,
          },
        });
      });
      return {
        ...resumed,
        bindingId: binding.bindingId,
        sessionId: input.session.sessionId,
        adapterId: input.adapterId,
      };
    } catch (error) {
      this.markBindingStale(binding, input.attempt, messageFrom(error));
      throw new StaleAdapterBindingError(messageFrom(error));
    }
  }

  protected async openNewBinding(
    input: {
      input: ExecuteAgentRunInput;
      session: AgentSession;
      adapter: RuntimeAdapter;
      attempt: RunAttempt;
      adapterId: string;
      isAbandoned?: () => boolean;
    },
    generation: number,
    replacesBindingId: string | null
  ): Promise<{ binding: AdapterBinding; handle: AdapterBindingHandle; replacesBindingId?: string }> {
    const opened = await input.adapter.openBinding({
      sessionId: input.session.sessionId,
      cwd: input.input.cwd ?? input.session.defaultCwd ?? process.cwd(),
      model: input.input.model,
      systemPrompt: input.input.systemPrompt,
      mcpServers: mcpServersForBinding(
        input.input.mcpServers ?? [],
        input.session.sessionId,
        input.adapterId,
        this.runtimeNodeId,
        input.input.cwd,
      ),
      metadata: runtimeAdapterMetadata(input.input, input.session),
    });
    if (input.isAbandoned?.()) {
      // `session/new` answered after the deadline abandoned this resolution.
      // The worker that owns the native session is already being recycled, so
      // publishing an `active` row here would leave a binding the next run
      // tries to resume against a stopped process.
      await this.discardAbandonedBinding(input.adapter, opened);
      throw new AbandonedBindingError();
    }
    const binding = this.withTransaction(() => {
      this.closeConflictingNativeBinding(
        input.adapterId,
        opened.adapterNativeSessionId,
        input.attempt,
        "native_session_reused"
      );
      const created = this.store.insertAdapterBinding({
        sessionId: input.session.sessionId,
        adapterId: input.adapterId,
        bindingGeneration: generation,
        profileGeneration: input.session.executionProfileGeneration,
        adapterNativeSessionId: opened.adapterNativeSessionId,
        adapterInstanceId: this.runtimeNodeId,
        resumeFidelity: opened.resumeFidelity,
        status: "active",
        cwd: opened.cwd,
        modelId: opened.model ?? input.input.model ?? null,
        systemPromptHash: stableHash(input.input.systemPromptCacheIdentity ?? input.input.systemPrompt),
        metadataJson: bindingMetadata(input.input, input.adapter),
        lastUsedAtMs: Date.now(),
      });
      this.appendEvent({
        sessionId: input.session.sessionId,
        runId: input.attempt.runId,
        attemptId: input.attempt.attemptId,
        type: replacesBindingId ? "binding.replaced" : "binding.created",
        payload: {
          bindingId: created.bindingId,
          replacesBindingId,
          bindingGeneration: created.bindingGeneration,
          adapterId: input.adapterId,
          resumeFidelity: created.resumeFidelity,
          systemPromptCacheIdentity: input.input.systemPromptCacheIdentity ?? null,
          dynamicContextIdentity: input.input.dynamicContextIdentity ?? null,
          contextPlanId: input.input.contextPlanId ?? null,
        },
      });
      return created;
    });
    return {
      binding,
      replacesBindingId: replacesBindingId ?? undefined,
      handle: {
        ...opened,
        bindingId: binding.bindingId,
        sessionId: input.session.sessionId,
        adapterId: input.adapterId,
      },
    };
  }

  /**
   * Best-effort release of a native session whose binding was never published
   * because the run went terminal first. The owning worker is normally being
   * recycled, which stops the adapter process anyway; this covers adapters
   * that keep the session alive across a worker recycle.
   */
  private async discardAbandonedBinding(
    adapter: RuntimeAdapter,
    opened: AdapterBindingHandle,
  ): Promise<void> {
    if (!adapter.closeBinding) return;
    try {
      await adapter.closeBinding(opened);
    } catch {
      // Best-effort only: the run is already terminal and the worker is
      // quarantined, so a failed close must not surface as a run failure.
    }
  }

  protected markAttemptRunning(attempt: RunAttempt, binding: AdapterBinding): void {
    const run = this.readRun(attempt.runId);
    this.withTransaction(() => {
      this.updateRun(attempt.runId, { status: "running", updatedAtMs: Date.now() });
      this.updateAttempt(attempt.attemptId, {
        status: "running",
        bindingId: binding.bindingId,
        adapterInstanceId: this.runtimeNodeId,
        startedAtMs: Date.now(),
        updatedAtMs: Date.now(),
      });
      this.appendEvent({
        sessionId: run.sessionId,
        runId: attempt.runId,
        attemptId: attempt.attemptId,
        type: "attempt.started",
        payload: { attemptId: attempt.attemptId, bindingId: binding.bindingId },
      });
      this.appendEvent({
        sessionId: run.sessionId,
        runId: attempt.runId,
        attemptId: attempt.attemptId,
        type: "run.running",
        payload: { runId: attempt.runId, attemptId: attempt.attemptId },
      });
    });
  }

  protected completeAttemptAndRun(
    session: AgentSession,
    runId: string,
    attempt: RunAttempt,
    binding: AdapterBinding,
    result: AdapterAttemptResult,
    turnRecord?: { conversationId: string | null; surfaceKind: string },
    servedModelIds: string[] = [],
  ): KernelRunResult {
    const status = result.terminalStatus;
    this.withTransaction(() => {
      const bindingPatch: Partial<AdapterBinding> = {
        adapterNativeSessionId: result.adapterSessionId,
        lastUsedAtMs: Date.now(),
        updatedAtMs: Date.now(),
      };
      if (
        status === "succeeded"
        && servedModelIds.length > 0
        && shouldRecordServedModelAsRunRequestedId(session)
      ) {
        bindingPatch.modelId = servedModelIds[0] ?? null;
      }
      this.updateBinding(binding.bindingId, bindingPatch);
      const emittedArtifacts = result.artifacts ?? [];
      const existingArtifacts = this.readArtifacts({ sessionId: session.sessionId, limit: 500 });
      const runScope = {
        ownerId: session.ownerId,
        sessionId: session.sessionId,
        runId,
        attemptId: attempt.attemptId,
      };
      const runDirectoryArtifacts = this.artifactStorage?.discoverRunArtifacts(
        runScope,
        [...emittedArtifacts, ...existingArtifacts]
      ) ?? [];
      const artifacts = [
        ...emittedArtifacts,
        ...runDirectoryArtifacts,
        ...(this.artifactStorage?.discoverReportedTerminalArtifacts(
          result.text,
          [...emittedArtifacts, ...existingArtifacts, ...runDirectoryArtifacts]
        ) ?? []),
      ];
      for (const rawArtifact of artifacts) {
        const artifact = this.artifactStorage?.normalizeArtifact(rawArtifact, runScope) ?? rawArtifact;
        this.persistArtifactInTransaction({
          sessionId: session.sessionId,
          runId,
          attemptId: attempt.attemptId,
          kind: artifact.kind,
          role: artifact.role,
          uri: artifact.uri,
          displayName: artifact.displayName,
          mimeType: artifact.mimeType,
          contentHash: artifact.contentHash,
          sizeBytes: artifact.sizeBytes,
          metadata: artifact.metadata,
        });
      }
      this.finishAttemptAndRun({
        sessionId: session.sessionId,
        runId,
        attemptId: attempt.attemptId,
        status,
        finalText: result.text,
        result,
        errorCode: status === "failed" ? result.failure?.code ?? "adapter_execution_failed" : null,
        errorMessage: status === "failed" ? result.failure?.userMessage ?? null : null,
        failure: result.failure,
        session,
        servedModelIds: status === "succeeded" ? servedModelIds : undefined,
      });
    });
    return {
      session,
      run: this.readRun(runId),
      attempt: this.readAttempt(attempt.attemptId),
      artifacts: this.readArtifacts({ runId, limit: 50 }),
      adapterSessionId: result.adapterSessionId,
      terminalStatus: status,
      text: result.text,
    };
  }

  protected inputWithManagedArtifactCwd(
    input: ExecuteAgentRunInput,
    session: AgentSession,
    runId: string,
    attemptId: string
  ): ExecuteAgentRunInput {
    if (!this.artifactStorage) {
      return input;
    }
    const requestedCwd = input.cwd ?? session.defaultCwd;
    // Leaf agents are assigned an isolated Omi artifact directory for every
    // attempt. A delegated objective or a caller-supplied cwd must not turn
    // that into a user-visible default such as Desktop.
    if (session.executionRole !== "leaf" && requestedCwd && !this.artifactStorage.isRootDirectory(requestedCwd)) {
      return input;
    }
    const cwd = this.artifactStorage.prepareRunDirectory({
      ownerId: session.ownerId,
      sessionId: session.sessionId,
      runId,
      attemptId,
    });
    return { ...input, cwd };
  }

  protected finishAttemptAndRun(input: {
    sessionId: string;
    runId: string;
    attemptId: string;
    status: AttemptStatus;
    finalText: string | null;
    result?: AdapterAttemptResult;
    errorCode?: string | null;
    errorMessage?: string | null;
    failure?: RuntimeFailure | null;
    session?: AgentSession;
    servedModelIds?: string[];
  }): void {
    const now = Date.now();
    const completedStatus = input.status;
    this.updateAttempt(input.attemptId, {
      status: completedStatus,
      completedAtMs: now,
      errorCode: input.errorCode ?? null,
      errorMessage: input.errorMessage ?? null,
      updatedAtMs: now,
    });
    const runPatch: Partial<AgentRun> = {
      status: completedStatus,
      finalText: input.finalText,
      resultJson: input.result ? JSON.stringify(input.result) : input.failure ? JSON.stringify({ failure: input.failure }) : null,
      errorCode: input.errorCode ?? null,
      errorMessage: input.errorMessage ?? null,
      inputTokens: input.result?.inputTokens ?? null,
      outputTokens: input.result?.outputTokens ?? null,
      cacheReadTokens: input.result?.cacheReadTokens ?? null,
      cacheWriteTokens: input.result?.cacheWriteTokens ?? null,
      costUsd: input.result?.costUsd ?? null,
      completedAtMs: now,
      updatedAtMs: now,
    };
    if (
      input.session
      && input.servedModelIds
      && input.servedModelIds.length > 0
      && shouldRecordServedModelAsRunRequestedId(input.session)
    ) {
      runPatch.requestedModelId = input.servedModelIds[0] ?? null;
    }
    this.updateRun(input.runId, runPatch);
    if (completedStatus === "failed" || completedStatus === "cancelled" || completedStatus === "timed_out") {
      this.appendEvent({
        sessionId: input.sessionId,
        runId: input.runId,
        attemptId: input.attemptId,
        type: completedStatus === "failed"
          ? "attempt.failed"
          : completedStatus === "cancelled"
            ? "attempt.cancelled"
            : "attempt.timed_out",
        payload: { attemptId: input.attemptId, status: completedStatus, failure: input.failure ?? input.result?.failure },
      });
    }
    if (completedStatus === "succeeded") {
      this.appendEvent({
        sessionId: input.sessionId,
        runId: input.runId,
        attemptId: input.attemptId,
        type: "message.completed",
        payload: { text: input.finalText ?? "" },
      });
      this.appendEvent({
        sessionId: input.sessionId,
        runId: input.runId,
        attemptId: input.attemptId,
        type: "usage.updated",
        payload: {
          inputTokens: input.result?.inputTokens ?? null,
          outputTokens: input.result?.outputTokens ?? null,
          cacheReadTokens: input.result?.cacheReadTokens ?? null,
          cacheWriteTokens: input.result?.cacheWriteTokens ?? null,
          costUsd: input.result?.costUsd ?? null,
        },
      });
    }
    this.appendEvent({
      sessionId: input.sessionId,
      runId: input.runId,
      attemptId: input.attemptId,
      type: `run.${completedStatus}`,
      payload: { runId: input.runId, status: completedStatus, failure: input.failure ?? input.result?.failure },
    });
  }

  protected failAttemptBeforeExecution(
    attempt: RunAttempt,
    errorCode: string,
    errorMessage: string,
    retryable: boolean,
    failure?: RuntimeFailure
  ): void {
    const run = this.readRun(attempt.runId);
    this.withTransaction(() => {
      this.updateAttempt(attempt.attemptId, {
        status: "failed",
        retryable: retryable ? 1 : 0,
        completedAtMs: Date.now(),
        errorCode,
        errorMessage,
        updatedAtMs: Date.now(),
      });
      if (!retryable) {
        this.updateRun(attempt.runId, {
          status: "failed",
          errorCode,
          errorMessage,
          resultJson: failure ? JSON.stringify({ failure }) : null,
          completedAtMs: Date.now(),
          updatedAtMs: Date.now(),
        });
        this.appendEvent({
          sessionId: run.sessionId,
          runId: attempt.runId,
          attemptId: attempt.attemptId,
          type: "run.failed",
          payload: { runId: attempt.runId, errorCode, errorMessage, failure },
        });
      }
      this.appendEvent({
        sessionId: run.sessionId,
        runId: attempt.runId,
        attemptId: attempt.attemptId,
        type: "attempt.failed",
        payload: { attemptId: attempt.attemptId, errorCode, errorMessage, retryable, failure },
      });
    });
  }

  protected async tryRecoverAttempt(
    input: ExecuteAgentRunInput,
    attempt: RunAttempt,
    error: unknown,
    errorCode: string,
    canRetry: boolean
  ): Promise<boolean> {
    if (!canRetry || !input.recoverAfterError) {
      return false;
    }
    let recovered = false;
    try {
      recovered = await input.recoverAfterError(error);
    } catch {
      return false;
    }
    if (!recovered) {
      return false;
    }
    const failure = failureFromError(error, {
      code: errorCode,
      source: "adapter_process",
      adapterId: attempt.adapterId,
      retryable: true,
    });
    this.failAttemptBeforeExecution(attempt, errorCode, failure.userMessage, true, failure);
    return true;
  }

  protected persistAdapterEvent(sessionId: string, runId: string, attemptId: string, event: OutboundMessageDraft): void {
    if (this.isTerminalAttempt(attemptId) || this.isTerminalRun(runId)) {
      return;
    }
    const eventType = canonicalAdapterEventType(event);
    if (!eventType) {
      return;
    }
    this.withTransaction(() => {
      if (this.isTerminalAttempt(attemptId) || this.isTerminalRun(runId)) {
        return;
      }
      this.appendEvent({
        sessionId,
        runId,
        attemptId,
        type: eventType,
        retentionClass: event.type === "text_delta" || event.type === "thinking_delta" ? "transient" : "core",
        payload: event,
      });
    });
  }

  protected closeConflictingNativeBinding(
    adapterId: string,
    adapterNativeSessionId: string | null | undefined,
    attempt: RunAttempt,
    reason: string
  ): void {
    if (!adapterNativeSessionId) {
      return;
    }
    const row = this.store.getOptionalRow(
      `SELECT binding_id, session_id, status
       FROM adapter_bindings
       WHERE adapter_id = ? AND adapter_native_session_id = ? AND status NOT IN ('active', 'closed')
       ORDER BY updated_at_ms DESC
       LIMIT 1`,
      [adapterId, adapterNativeSessionId]
    );
    if (!row) {
      return;
    }
    const now = Date.now();
    const bindingId = String(row.binding_id);
    this.updateBinding(bindingId, {
      status: "closed",
      invalidatedAtMs: now,
      updatedAtMs: now,
    });
    this.appendEvent({
      sessionId: String(row.session_id),
      runId: attempt.runId,
      attemptId: attempt.attemptId,
      type: "binding.stale",
      payload: { bindingId, adapterId, adapterNativeSessionId, reason },
    });
  }

  protected markBindingStale(binding: AdapterBinding, attempt: RunAttempt, reason: string): void {
    this.contextDeliveryByBinding.delete(binding.bindingId);
    const run = this.readRun(attempt.runId);
    this.withTransaction(() => {
      this.updateBinding(binding.bindingId, {
        status: "stale",
        invalidatedAtMs: Date.now(),
        updatedAtMs: Date.now(),
      });
      this.appendEvent({
        sessionId: run.sessionId,
        runId: attempt.runId,
        attemptId: attempt.attemptId,
        type: "binding.stale",
        payload: { bindingId: binding.bindingId, reason },
      });
    });
  }

  protected markEvictedBindingStale(bindingId: string, reason: string): void {
    this.contextDeliveryByBinding.delete(bindingId);
    const binding = this.readBinding(bindingId);
    this.withTransaction(() => {
      this.updateBinding(binding.bindingId, {
        status: "stale",
        invalidatedAtMs: Date.now(),
        updatedAtMs: Date.now(),
      });
      this.appendEvent({
        sessionId: binding.sessionId,
        runId: null,
        attemptId: null,
        type: "binding.stale",
        payload: { bindingId: binding.bindingId, reason },
      });
    });
  }

  protected persistArtifactInTransaction(input: PersistArtifactInput): AgentArtifact {
    const scope = this.resolveArtifactScope(input);
    const artifactInput: NewAgentArtifact = {
      artifactId: input.artifactId,
      sessionId: scope.sessionId,
      runId: scope.runId,
      attemptId: scope.attemptId,
      kind: input.kind,
      role: input.role,
      uri: input.uri,
      displayName: input.displayName ?? null,
      mimeType: input.mimeType ?? null,
      contentHash: input.contentHash ?? null,
      sizeBytes: input.sizeBytes ?? null,
      metadataJson: input.metadataJson ?? JSON.stringify(input.metadata ?? {}),
      createdAtMs: input.createdAtMs,
    };
    const artifact = this.store.insertArtifact(artifactInput);
    this.appendEvent({
      sessionId: artifact.sessionId,
      runId: artifact.runId,
      attemptId: artifact.attemptId,
      type: "artifact.created",
      payload: {
        artifactId: artifact.artifactId,
        kind: artifact.kind,
        role: artifact.role,
        uri: artifact.uri,
        displayName: artifact.displayName,
        mimeType: artifact.mimeType,
        contentHash: artifact.contentHash,
        sizeBytes: artifact.sizeBytes,
        lifecycleState: artifact.lifecycleState,
      },
    });
    return artifact;
  }

  protected resolveArtifactScope(input: PersistArtifactInput): {
    sessionId: string;
    runId: string | null;
    attemptId: string | null;
  } {
    let sessionId = input.sessionId ?? null;
    let runId = input.runId ?? null;
    const attemptId = input.attemptId ?? null;

    if (attemptId) {
      const attempt = this.readAttempt(attemptId);
      if (runId && runId !== attempt.runId) {
        throw new Error(`Artifact attempt ${attemptId} belongs to run ${attempt.runId}, not ${runId}`);
      }
      runId = attempt.runId;
    }

    if (runId) {
      const run = this.readRun(runId);
      if (sessionId && sessionId !== run.sessionId) {
        throw new Error(`Artifact run ${runId} belongs to session ${run.sessionId}, not ${sessionId}`);
      }
      sessionId = run.sessionId;
    }

    if (!sessionId) {
      throw new Error("Artifact persistence requires sessionId, runId, or attemptId");
    }

    return { sessionId, runId, attemptId };
  }
  protected appendEvent(input: {
    sessionId: string;
    type: string;
    runId?: string | null;
    attemptId?: string | null;
    retentionClass?: "core" | "transient";
    visibility?: "ui" | "internal";
    payload?: unknown;
  }): AgentEvent {
    const event = this.store.appendEvent({
      sessionId: input.sessionId,
      runId: input.runId ?? null,
      attemptId: input.attemptId ?? null,
      type: input.type,
      retentionClass: input.retentionClass ?? "core",
      visibility: input.visibility ?? "ui",
      payloadJson: JSON.stringify(input.payload ?? {}),
    });
    this.toolCapabilities.handleKernelEvent(event);
    if (this.transactionDepth > 0) {
      this.pendingSubscriberEvents.push(event);
      return event;
    }
    this.notifySubscribers(event);
    return event;
  }

  protected withTransaction<T>(work: () => T): T {
    const pendingStart = this.pendingSubscriberEvents.length;
    this.transactionDepth += 1;
    let committed = false;
    try {
      const result = this.store.withTransaction(work);
      committed = true;
      return result;
    } finally {
      this.transactionDepth -= 1;
      if (!committed) {
        this.pendingSubscriberEvents.splice(pendingStart);
      }
      if (this.transactionDepth === 0) {
        const events = this.pendingSubscriberEvents;
        this.pendingSubscriberEvents = [];
        for (const event of events) {
          this.notifySubscribers(event);
        }
      }
    }
  }

  protected notifySubscribers(event: AgentEvent): void {
    for (const subscriber of this.subscribers) {
      try {
        subscriber(event);
      } catch {
        // Subscribers are observers; event persistence must not be rolled back
        // by UI/projection listener failures.
      }
    }
  }

  protected async withBindingResolutionLock<T>(
    sessionId: string,
    adapterId: string,
    work: () => Promise<T>
  ): Promise<T> {
    const key = `${sessionId}:${adapterId}`;
    const previous = this.bindingResolutionLocks.get(key);
    let release!: () => void;
    const current = new Promise<void>((resolve) => {
      release = resolve;
    });
    const tail = previous ? previous.then(() => current, () => current) : current;
    this.bindingResolutionLocks.set(key, tail);
    try {
      if (previous) {
        await previous.catch(() => undefined);
      }
      return await work();
    } finally {
      release();
      if (this.bindingResolutionLocks.get(key) === tail) {
        this.bindingResolutionLocks.delete(key);
      }
    }
  }

  protected readSession(sessionId: string): AgentSession {
    const session = sessionFromRow(this.store.getRow("SELECT * FROM sessions WHERE session_id = ?", [sessionId]));
    return applyExecutionProfileToSession(session, readSessionExecutionProfile(this.store, sessionId));
  }

  protected readRun(runId: string): AgentRun {
    return runFromRow(this.store.getRow("SELECT * FROM runs WHERE run_id = ?", [runId]));
  }

  protected assertSessionOwner(session: AgentSession, ownerId: string): void {
    if (session.ownerId !== ownerId) {
      throw new Error("Agent session is not visible to the active owner");
    }
  }

  protected assertRunOwner(run: AgentRun, ownerId: string): void {
    this.assertSessionOwner(this.readSession(run.sessionId), ownerId);
  }

  protected assertAttemptOwner(attempt: RunAttempt, ownerId: string): void {
    this.assertRunOwner(this.readRun(attempt.runId), ownerId);
  }

  protected assertArtifactSelectorOwner(input: InspectArtifactsInput, ownerId: string): void {
    if (input.artifactId) {
      this.assertSessionOwner(this.readSession(this.readArtifact(input.artifactId).sessionId), ownerId);
    }
    if (input.sessionId) {
      this.assertSessionOwner(this.readSession(input.sessionId), ownerId);
    }
    if (input.runId) {
      this.assertRunOwner(this.readRun(input.runId), ownerId);
    }
    if (input.attemptId) {
      this.assertAttemptOwner(this.readAttempt(input.attemptId), ownerId);
    }
  }

  protected readLatestRunForSession(sessionId: string): AgentRun | undefined {
    const row = this.store.getOptionalRow("SELECT * FROM runs WHERE session_id = ? ORDER BY created_at_ms DESC LIMIT 1", [sessionId]);
    return row ? runFromRow(row) : undefined;
  }

  protected readActiveRunForSession(sessionId: string): AgentRun | undefined {
    const row = this.store.getOptionalRow(
      `SELECT * FROM runs WHERE session_id = ? AND status IN (${placeholders(ACTIVE_STATUSES.length)}) ORDER BY created_at_ms DESC LIMIT 1`,
      [sessionId, ...ACTIVE_STATUSES],
    );
    return row ? runFromRow(row) : undefined;
  }

  protected readAttempt(attemptId: string): RunAttempt {
    return attemptFromRow(this.store.getRow("SELECT * FROM run_attempts WHERE attempt_id = ?", [attemptId]));
  }

  protected readLatestAttempt(runId: string): RunAttempt {
    return attemptFromRow(this.store.getRow("SELECT * FROM run_attempts WHERE run_id = ? ORDER BY attempt_no DESC LIMIT 1", [runId]));
  }

  protected readAttemptsForRun(runId: string): RunAttempt[] {
    return this.store.allRows("SELECT * FROM run_attempts WHERE run_id = ? ORDER BY attempt_no ASC", [runId]).map(attemptFromRow);
  }

  protected readActiveAttempt(runId: string): RunAttempt | undefined {
    const row = this.store.getOptionalRow(
      `SELECT * FROM run_attempts WHERE run_id = ? AND status IN (${placeholders(ACTIVE_STATUSES.length)}) ORDER BY attempt_no DESC LIMIT 1`,
      [runId, ...ACTIVE_STATUSES],
    );
    return row ? attemptFromRow(row) : undefined;
  }

  protected readBinding(bindingId: string): AdapterBinding {
    return bindingFromRow(this.store.getRow("SELECT * FROM adapter_bindings WHERE binding_id = ?", [bindingId]));
  }

  protected readActiveBinding(sessionId: string, adapterId: string): AdapterBinding | undefined {
    const row = this.store.getOptionalRow(
      "SELECT * FROM adapter_bindings WHERE session_id = ? AND adapter_id = ? AND status = ?",
      [sessionId, adapterId, "active"],
    );
    return row ? bindingFromRow(row) : undefined;
  }

  protected readLatestBinding(sessionId: string, adapterId: string): AdapterBinding | undefined {
    const row = this.store.getOptionalRow(
      "SELECT * FROM adapter_bindings WHERE session_id = ? AND adapter_id = ? ORDER BY binding_generation DESC LIMIT 1",
      [sessionId, adapterId],
    );
    return row ? bindingFromRow(row) : undefined;
  }

  protected readBindingsForSession(sessionId: string): AdapterBinding[] {
    return this.store
      .allRows("SELECT * FROM adapter_bindings WHERE session_id = ? ORDER BY adapter_id ASC, binding_generation DESC", [sessionId])
      .map(bindingFromRow);
  }

  protected readEventsForRun(runId: string, limit: number): AgentEvent[] {
    return this.store
      .allRows("SELECT * FROM events WHERE run_id = ? ORDER BY event_seq ASC LIMIT ?", [runId, limit])
      .map(eventFromRow);
  }

  protected readArtifacts(input: InspectArtifactsInput): AgentArtifact[] {
    const where: string[] = [];
    const values: unknown[] = [];
    if (input.artifactId) {
      where.push("artifact_id = ?");
      values.push(input.artifactId);
    }
    if (input.sessionId) {
      where.push("session_id = ?");
      values.push(input.sessionId);
    }
    if (input.runId) {
      where.push("run_id = ?");
      values.push(input.runId);
    }
    if (input.attemptId) {
      where.push("attempt_id = ?");
      values.push(input.attemptId);
    }
    if (input.role) {
      where.push("role = ?");
      values.push(input.role);
    }
    const limit = boundedLimit(input.limit, 50, 200);
    return this.store
      .allRows(
        `SELECT * FROM artifacts
         ${where.length ? `WHERE ${where.join(" AND ")}` : ""}
         ORDER BY created_at_ms DESC
         LIMIT ?`,
        [...values, limit],
      )
      .map(artifactFromRow);
  }

  protected readArtifact(artifactId: string): AgentArtifact {
    return artifactFromRow(this.store.getRow("SELECT * FROM artifacts WHERE artifact_id = ?", [artifactId]));
  }

  protected assertArtifactScope(
    artifact: AgentArtifact,
    input: Pick<UpdateArtifactLifecycleInput, "sessionId" | "runId" | "attemptId">
  ): void {
    if (input.sessionId && input.sessionId !== artifact.sessionId) {
      throw new Error(`Artifact ${artifact.artifactId} belongs to session ${artifact.sessionId}, not ${input.sessionId}`);
    }
    if (input.runId && input.runId !== artifact.runId) {
      throw new Error(`Artifact ${artifact.artifactId} belongs to run ${artifact.runId ?? "none"}, not ${input.runId}`);
    }
    if (input.attemptId && input.attemptId !== artifact.attemptId) {
      throw new Error(`Artifact ${artifact.artifactId} belongs to attempt ${artifact.attemptId ?? "none"}, not ${input.attemptId}`);
    }
  }

  protected readDelegation(delegationId: string): AgentDelegation {
    return delegationFromRow(this.store.getRow("SELECT * FROM delegations WHERE delegation_id = ?", [delegationId]));
  }

  protected readParentDelegationsForRun(runId: string): AgentDelegation[] {
    return this.store
      .allRows("SELECT * FROM delegations WHERE parent_run_id = ? ORDER BY created_at_ms ASC", [runId])
      .map(delegationFromRow);
  }

  protected readChildDelegationsForRun(runId: string): AgentDelegation[] {
    return this.store
      .allRows("SELECT * FROM delegations WHERE child_run_id = ? ORDER BY created_at_ms ASC", [runId])
      .map(delegationFromRow);
  }

  protected readDesktopDispatches(ownerId: string, limit: number): DesktopCoordinatorDispatch[] {
    return this.store
      .allRows(
        `SELECT * FROM desktop_dispatches
         WHERE owner_id = ?
         ORDER BY status = 'pending' DESC, priority DESC, created_at_ms DESC
         LIMIT ?`,
        [ownerId, limit],
      )
      .map(desktopDispatchFromRow);
  }

  protected readDesktopArtifactDeliveries(ownerId: string, limit: number): DesktopArtifactDelivery[] {
    return this.store
      .allRows(
        `SELECT * FROM desktop_artifact_deliveries
         WHERE owner_id = ?
         ORDER BY updated_at_ms DESC
         LIMIT ?`,
        [ownerId, limit],
      )
      .map(desktopArtifactDeliveryFromRow);
  }

  protected readDesktopMemoryCandidates(ownerId: string, limit: number): DesktopMemoryCandidate[] {
    return this.store
      .allRows(
        `SELECT * FROM desktop_memory_candidates
         WHERE owner_id = ?
         ORDER BY status = 'pending' DESC, created_at_ms DESC
         LIMIT ?`,
        [ownerId, limit],
      )
      .map(desktopMemoryCandidateFromRow);
  }

  protected readDesktopTaskCandidates(ownerId: string, limit: number): DesktopTaskCandidate[] {
    return this.store
      .allRows(
        `SELECT * FROM desktop_task_candidates
         WHERE owner_id = ?
         ORDER BY status = 'pending' DESC, created_at_ms DESC
         LIMIT ?`,
        [ownerId, limit],
      )
      .map(desktopTaskCandidateFromRow);
  }

  protected readDesktopAttentionOverrides(ownerId: string): DesktopAttentionOverride[] {
    return this.store
      .allRows("SELECT * FROM desktop_attention_overrides WHERE owner_id = ?", [ownerId])
      .map(desktopAttentionOverrideFromRow);
  }

  protected readDesktopQueueRuns(ownerId: string, limit: number): QueueRunInput[] {
    return this.store
      .allRows(
        `SELECT r.*, s.owner_id, s.title, s.external_ref_kind, s.external_ref_id
         FROM runs r
         JOIN sessions s ON s.session_id = r.session_id
         WHERE s.owner_id = ?
         ORDER BY r.updated_at_ms DESC
         LIMIT ?`,
        [ownerId, limit],
      )
      .map((row) => ({
        runId: stringValue(row.run_id),
        sessionId: stringValue(row.session_id),
        ownerId: stringValue(row.owner_id),
        status: stringValue(row.status) as RunStatus,
        title: nullableString(row.title),
        goalText: queueRunGoalText(row),
        completedAtMs: nullableNumber(row.completed_at_ms),
        updatedAtMs: numberValue(row.updated_at_ms),
        createdAtMs: numberValue(row.created_at_ms),
        visibleUserGoal: true,
        reusable: stringValue(row.status) === "succeeded" || stringValue(row.status) === "cancelled",
      }));
  }

  protected desktopIntentSessionCandidates(ownerId: string, surfaceKind: string, taskId: string | null): DesktopIntentSessionCandidate[] {
    const rows = this.store.allRows(
      `SELECT s.*, r.run_id, r.status AS run_status, r.updated_at_ms AS run_updated_at_ms
       FROM sessions s
       LEFT JOIN runs r ON r.run_id = (
         SELECT run_id FROM runs latest
         WHERE latest.session_id = s.session_id
         ORDER BY latest.updated_at_ms DESC
         LIMIT 1
       )
       WHERE s.owner_id = ?
       ORDER BY s.last_activity_at_ms DESC
       LIMIT 50`,
      [ownerId],
    );
    return rows.map((row) => {
      const candidateTaskId = nullableString(row.external_ref_kind) === "task" ? nullableString(row.external_ref_id) : null;
      const runStatus = nullableString(row.run_status);
      const runUpdatedAtMs = numberValue(row.run_updated_at_ms);
      const staleAfterMs = 30 * 60 * 1000;
      const relevance =
        taskId && candidateTaskId === taskId
          ? 1
          : stringValue(row.surface_kind) === surfaceKind
            ? 0.7
            : 0.2;
      return {
        sessionId: stringValue(row.session_id),
        runId: nullableString(row.run_id),
        surfaceKind: stringValue(row.surface_kind),
        taskId: candidateTaskId,
        title: nullableString(row.title),
        status: intentCandidateStatus(runStatus, runUpdatedAtMs, Date.now(), staleAfterMs),
        relevance,
        lastActivityAtMs: numberValue(row.last_activity_at_ms),
      };
    });
  }

  protected delegationDepth(parentRunId: string): number {
    const row = this.store.getRow(
      `WITH RECURSIVE ancestors(run_id, depth) AS (
         SELECT ?, 0
         UNION ALL
         SELECT r.parent_run_id, ancestors.depth + 1
         FROM runs r
         JOIN ancestors ON r.run_id = ancestors.run_id
         WHERE r.parent_run_id IS NOT NULL
       )
       SELECT COALESCE(MAX(depth), 0) AS depth FROM ancestors`,
      [parentRunId],
    );
    return Number(row.depth);
  }

  protected nextBindingGeneration(sessionId: string, adapterId: string): number {
    const row = this.store.getRow(
      "SELECT COALESCE(MAX(binding_generation), 0) AS max_generation FROM adapter_bindings WHERE session_id = ? AND adapter_id = ?",
      [sessionId, adapterId],
    );
    return Number(row.max_generation) + 1;
  }

  protected runStatus(runId: string): RunStatus {
    return String(this.store.getRow("SELECT status FROM runs WHERE run_id = ?", [runId]).status) as RunStatus;
  }

  protected isTerminalRun(runId: string): boolean {
    return TERMINAL_STATUSES.includes(this.runStatus(runId));
  }

  protected isTerminalAttempt(attemptId: string): boolean {
    const status = String(this.store.getRow("SELECT status FROM run_attempts WHERE attempt_id = ?", [attemptId]).status) as AttemptStatus;
    return TERMINAL_STATUSES.includes(status);
  }

  protected touchSession(sessionId: string): void {
    this.store.execute("UPDATE sessions SET updated_at_ms = ?, last_activity_at_ms = ? WHERE session_id = ?", [Date.now(), Date.now(), sessionId]);
    this.appendEvent({
      sessionId,
      type: "session.updated",
      payload: { sessionId },
    });
  }

  protected updateRun(runId: string, patch: Partial<AgentRun>): void {
    updateByColumns(this.store, "runs", "run_id", runId, runColumnMap, patch);
  }

  protected updateAttempt(attemptId: string, patch: Partial<RunAttempt>): void {
    updateByColumns(this.store, "run_attempts", "attempt_id", attemptId, attemptColumnMap, patch);
  }

  protected updateBinding(bindingId: string, patch: Partial<AdapterBinding>): void {
    updateByColumns(this.store, "adapter_bindings", "binding_id", bindingId, bindingColumnMap, patch);
  }
}

function requiredExternalIdentity(value: string, field: string): string {
  const normalized = value?.trim();
  if (!normalized) {
    throw new ExternalSurfaceAuthorityError("invalid_external_request", `External surface ${field} is required`);
  }
  return normalized;
}

function chatHistorySearchToolInput(input: Record<string, unknown>): {
  query: string;
  startDate?: string;
  endDate?: string;
  limit?: number;
} {
  if (typeof input.query !== "string") {
    throw new Error("search_chat_history requires a query string");
  }
  const readOptionalString = (value: unknown, field: string): string | undefined => {
    if (value === undefined) return undefined;
    if (typeof value !== "string") throw new Error(`search_chat_history ${field} must be a string`);
    return value;
  };
  if (input.limit !== undefined && (typeof input.limit !== "number" || !Number.isSafeInteger(input.limit))) {
    throw new Error("search_chat_history limit must be an integer");
  }
  return {
    query: input.query,
    startDate: readOptionalString(input.start_date, "start_date"),
    endDate: readOptionalString(input.end_date, "end_date"),
    ...(typeof input.limit === "number" ? { limit: input.limit } : {}),
  };
}

function conversationEvidenceReadToolInput(input: Record<string, unknown>): {
  evidenceId: string;
  turnId: string;
  offset: number;
  maxChars: number;
} {
  const required = (value: unknown, field: string): string => {
    if (typeof value !== "string" || !value.trim() || value.length > 160) {
      throw new Error(`read_conversation_evidence ${field} must be a bounded string`);
    }
    return value.trim();
  };
  const boundedInteger = (value: unknown, field: string, fallback: number, min: number, max: number): number => {
    if (value === undefined) return fallback;
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min || value > max) {
      throw new Error(`read_conversation_evidence ${field} is out of bounds`);
    }
    return value;
  };
  return {
    evidenceId: required(input.evidence_id, "evidence_id"),
    turnId: required(input.turn_id, "turn_id"),
    offset: boundedInteger(input.offset, "offset", 0, 0, 64 * 1024),
    maxChars: boundedInteger(input.max_chars, "max_chars", 5_000, 128, 12_000),
  };
}

function conversationEvidenceSearchToolInput(input: Record<string, unknown>): {
  query: string;
  offset: number;
  limit: number;
} {
  if (typeof input.query !== "string" || !input.query.trim() || input.query.length > 512) {
    throw new Error("search_conversation_evidence query must be a bounded non-empty string");
  }
  const boundedInteger = (value: unknown, field: string, fallback: number, min: number, max: number): number => {
    if (value === undefined) return fallback;
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min || value > max) {
      throw new Error(`search_conversation_evidence ${field} is out of bounds`);
    }
    return value;
  };
  return {
    query: input.query.trim(),
    offset: boundedInteger(input.offset, "offset", 0, 0, 1_000_000_000),
    limit: boundedInteger(input.limit, "limit", 10, 1, 20),
  };
}

function stableExternalSpawnPillId(invocationId: string): string {
  const digest = stableHash(`external-spawn:${invocationId}`).replace(/^sha256:/, "").slice(0, 32);
  return `${digest.slice(0, 8)}-${digest.slice(8, 12)}-${digest.slice(12, 16)}-${digest.slice(16, 20)}-${digest.slice(20)}`;
}
