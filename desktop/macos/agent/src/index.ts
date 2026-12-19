import { AcpAdapterOwner } from "./runtime/acp-adapter-owner.js";
import { ModelCredentialRelay } from "./runtime/model-credentials.js";
/**
 * ACP Bridge — translates between OMI's JSON-lines protocol and the
 * Agent Client Protocol (ACP) used by claude-code-acp.
 *
 * THIS IS THE DESKTOP APP FLOW. It is unrelated to the VM agent flow, which
 * runs the Claude Agent SDK on a remote VM for
 * the Omi Agent feature. This bridge runs locally on the user's Mac.
 *
 * Session lifecycle:
 * 1. resolve_surface_session pins an immutable kernel-owned execution profile.
 * 2. warmup validates that session/profile generation without configuring it.
 * 3. query names only the session and user input; the kernel supplies provider,
 *    model, working directory, system policy, and the admitted context snapshot.
 *
 * Token counts:
 * session/prompt drives one or more internal Anthropic API calls (initial
 * response + one per tool-use round). The usage returned in the result is
 * the AGGREGATE across all those rounds. There are no separate sub-agents.
 *
 * Implementation flow:
 * 1. Create Unix socket server for omi-tools relay
 * 2. Spawn claude-code-acp as subprocess (JSON-RPC over stdio)
 * 3. Initialize ACP connection
 * 4. Handle auth if required (forward to Swift; never await OAuth inside a query/run)
 * 5. On query: reuse or create session, send prompt, translate notifications → JSON-lines
 * 6. On interrupt: cancel the session
 */

import { createInterface } from "readline";
import packageMetadata from "../package.json" with { type: "json" };
import { dirname, join } from "path";
import { fileURLToPath } from "url";
import { createServer as createNetServer, type Socket } from "net";
import { homedir, tmpdir } from "os";
import { unlinkSync, appendFileSync } from "fs";
import type {
  InboundMessage,
  ControlToolRequestMessage,
  DirectControlToolRequestMessage,
  ExternalSurfaceRunBeginMessage,
  ExternalSurfaceToolInvokeMessage,
  ExternalSurfaceRunCompleteMessage,
  OutboundMessage,
  OutboundMessageDraft,
  QueryMessage,
  WarmupMessage,
  AuthorizedToolExecutionResultMessage,
  ConfigureDefaultExecutionProfileMessage,
  ResolveSurfaceSessionMessage,
  MigrateSessionExecutionProfileMessage,
  ContextSourceUpdateMessage,
  ImportLegacyMainChatSessionsMessage,
  InvalidateSessionMessage,
  JournalRecordTurnMessage,
  JournalRecordExchangeMessage,
  JournalImportRemoteTurnMessage,
  JournalUpdateTurnMessage,
  JournalTerminalizeTurnMessage,
  JournalRepairTurnsMessage,
  JournalListTurnsMessage,
  JournalClearTurnsMessage,
  AppendChatFirstBlocksMessage,
  AppendChatFirstEvidenceMessage,
  RecordQuestionInteractionReplyMessage,
  MaterializeChatFirstIntentsMessage,
  ListChatFirstMaterializationReceiptsMessage,
  AcknowledgeChatFirstMaterializationReceiptsMessage,
  EnsureAgentSpawnJournalMessage,
  JournalBackendSyncResultMessage,
  JournalBackendDeleteResultMessage,
  JournalBackendReconcileResultMessage,
  ChatFirstDeferralDeliveryResultMessage,
  ChatFirstHarnessExecutorBeginMessage,
  RefreshOwnerMessage,
  RevokeOwnerRuntimeMessage,
  ModelHeadersResultMessage,
  AuthMethod,
} from "./protocol.js";
import {
  PROTOCOL_VERSION,
  RUNTIME_CAPABILITIES,
  assertJournalRemoteTurnInput,
  assertPublicJournalRecordAuthority,
  assertPublicJournalUpdateAuthority,
  ensureOutboundProtocolVersion,
  isInboundResponseMessage,
  journalTerminalizationDisposition,
} from "./protocol.js";
import { startOAuthFlow, type OAuthFlowHandle } from "./oauth-flow.js";
import { isProductionAdapterId, type PromptBlock, type RuntimeAdapter } from "./adapters/interface.js";
import { detectImageMimeType } from "./mime-detect.js";
import {
  AcpError,
  AcpRuntimeAdapter,
  beginProviderAuthWithoutBlocking,
  requestProviderAuthFromHost,
  isAcpProviderAuthFailure,
} from "./adapters/acp.js";
import { AdapterRegistry } from "./runtime/adapter-registry.js";
import { backendOutboxRetryAtMs } from "./runtime/durable-queue.js";
import { nextJournalPumpDelayMs } from "./runtime/journal-pump-backoff.js";
import { pumpJournalOutboxDeliveries } from "./runtime/journal-outbox-pump.js";
import { JsonlTransport, type McpServerBuildContext } from "./runtime/jsonl-transport.js";
import { AgentRuntimeKernel } from "./runtime/kernel.js";
import { OMI_TOOLS_MCP_SERVER_NAME, configuredRunTimeoutMs } from "./runtime/kernel-support.js";
import {
  adapterActivationError,
  adapterIdForHarnessMode,
  ensureRegisteredAdapter,
} from "./runtime/adapter-selection.js";
import { createAgentFallbackSupervisor } from "./runtime/agent-fallback.js";
import {
  SWIFT_ADVERTISED_AGENT_CONTROL_TOOL_NAMES,
  buildControlRunMcpServers,
  handleAgentControlToolCall,
  isAgentControlToolName,
  DEFAULT_LOCAL_OWNER_ID,
  type AgentControlToolContext,
} from "./runtime/control-tools.js";
import { SqliteAgentStore } from "./runtime/sqlite-store.js";
import { OmiArtifactStorage, defaultArtifactRoot } from "./runtime/artifact-storage.js";
import { configuredPiMonoMaxWorkers } from "./runtime/worker-pool.js";
import {
  failureFromError,
  sanitizeProcessDiagnostic,
  unexpectedQueryErrorDiagnostic,
} from "./runtime/failures.js";
import { providerBoundaryForAdapter } from "./runtime/execution-policy.js";
import { executionRoleForSurface } from "./runtime/execution-policy.js";
import type { AuthorizedRunToolInvocation, RunToolExecutionLease } from "./runtime/run-tool-capability.js";
import {
  compactRealtimeSpawnToolResult,
  parseAgentSpawnProducerJournalDescriptor,
} from "./runtime/agent-spawn-journal.js";
import {
  finalizeRelayToolResult,
  finalizedToolResultOutcome,
  type RelayToolResultIdentity,
} from "./runtime/relay-tool-result.js";
import { LEGACY_MAIN_CHAT_SESSION_COMPATIBILITY } from "./runtime/surface-session.js";
import {
  ackBackendConversationDeleteOutbox,
  ackBackendTurnOutboxWithWakes,
  appendChatFirstBlocksToProducingTurn,
  appendChatFirstEvidenceToProducingTurn,
  applyBackendReconcilePage,
  beginBackendReconcilesForOwner,
  clearJournalConversation,
  chatFirstMaterializationDeferrals,
  classifyBackendTurnResultDisposition,
  failBackendConversationDeleteOutbox,
  failBackendReconcile,
  failBackendTurnOutbox,
  journalTurnForSurfaceProjection,
  journalTurnChangedWakes,
  importRemoteJournalTurn,
  listJournalTurns,
  listChatFirstMaterializationReceipts,
  acknowledgeChatFirstMaterializationReceipts,
  materializeChatFirstIntents,
  recordJournalExchange,
  recordQuestionInteractionReply,
  recordJournalTurn,
  repairOrphanedJournalTurns,
  settleClearedBackendTurnClaim,
  assertPublicJournalUpdatePolicy,
  terminalizeJournalTurn,
  settleChatFirstDeferralOutbox,
  updateJournalTurn,
} from "./runtime/conversation-journal.js";
import { DirectControlExecutionBroker } from "./runtime/direct-control-execution.js";
import {
  establishRuntimeOwner,
  requireActiveRuntimeOwner,
  runRuntimeOwnerRevocationBarrier,
  runtimeOwnerForEffects,
} from "./runtime/runtime-owner-authority.js";
import type {
  ConversationContentBlock,
  AgentEvent,
  ConversationResource,
  ConversationTurn,
  ConversationTurnOrigin,
  ConversationTurnStatus,
} from "./runtime/types.js";
import {
  conversationEvidenceRelayDiagnostic,
  type ConversationEvidence,
} from "./runtime/conversation-evidence.js";
import { createStdoutLineSender } from "./stdout-line-sender.js";
import { loadLocalMcpConfig, type UserMcpServer } from "./runtime/user-extensions.js";

const __dirname = dirname(fileURLToPath(import.meta.url));

// Resolve paths to bundled tools
const playwrightCli = join(
  __dirname,
  "..",
  "node_modules",
  "@playwright",
  "mcp",
  "cli.js"
);

const omiToolsStdioScript = join(__dirname, "omi-tools-stdio.js");

// --- Helpers ---

function logErr(msg: string): void {
  // Wrap to swallow EPIPE/ERR_STREAM_DESTROYED so a closed parent pipe
  // doesn't bubble out as an uncaughtException and re-enter our handlers.
  try {
    process.stderr.write(`[agent] ${msg}\n`);
  } catch {
    // ignore — parent pipe is gone; we'll exit shortly anyway
  }
}

// Queue stdout lines so a full parent pipe waits on `drain` instead of
// blocking the event loop inside kernel subscribers / query completion.
const writeStdoutLine = createStdoutLineSender(
  (chunk) => process.stdout.write(chunk),
  (listener) => {
    process.stdout.once("drain", listener);
  },
  (err) => {
    logErr(`Failed to write to stdout: ${err}`);
  }
);

function send(msg: OutboundMessageDraft): void {
  writeStdoutLine(JSON.stringify(ensureOutboundProtocolVersion(msg)) + "\n");
}

function runtimeErrorEnvelope(error: unknown): { message: string; failure: ReturnType<typeof failureFromError> } {
  const message = sanitizeProcessDiagnostic(error instanceof Error ? error.message : String(error))
    || "Runtime request rejected";
  const failure = {
    code: "runtime_error",
    source: "runtime" as const,
    retryable: false,
    userMessage: message,
  };
  return { message: failure.userMessage, failure };
}

function agentStateDir(): string {
  return process.env.OMI_AGENT_STATE_DIR ?? join(homedir(), "Library", "Application Support", "Omi", "agent");
}

function agentArtifactsDir(): string {
  return defaultArtifactRoot(process.env);
}

// --- OMI tools relay via Unix socket ---

let omiToolsPipePath = "";
let omiToolsClients: Socket[] = [];
let agentControlToolContext: AgentControlToolContext | undefined;
let runtimeKernel: AgentRuntimeKernel | undefined;
let currentOwnerId = DEFAULT_LOCAL_OWNER_ID;
let ownerAuthorityEstablished = false;
interface OwnerRuntimeRevocationReceipt {
  ownerId: string;
  revokedRunIds: string[];
  invalidatedBindingIds: string[];
}
let lastOwnerRuntimeRevocation: OwnerRuntimeRevocationReceipt | null = null;
const establishedOwnerId = () => runtimeOwnerForEffects({
  ownerId: currentOwnerId,
  established: ownerAuthorityEstablished,
});
const directControlExecutions = new DirectControlExecutionBroker({
  activeOwnerId: establishedOwnerId,
});
const capabilityRejectionCounts = new Map<string, number>();

function resolveActiveOwner(requestedOwnerId: string | undefined): string {
  return requireActiveRuntimeOwner(
    { ownerId: currentOwnerId, established: ownerAuthorityEstablished },
    requestedOwnerId,
  );
}

function journalOrigin(raw: unknown): ConversationTurnOrigin {
  switch (raw) {
    case "typed_chat":
    case "floating_chat":
    case "realtime_voice":
    case "agent_runtime":
    case "notification":
    case "tool_runtime":
    case "task_chat":
    case "workstream":
    case "swift_backfill":
    case "legacy":
      return raw;
    case "proactive_notification":
      return "notification";
    case "floating_spawn":
      return "agent_runtime";
    case "floating_provider_unavailable":
    case "floating_invalid_brief":
      return "floating_chat";
    default:
      throw new Error("Unknown journal turn origin");
  }
}

// Pending Swift execution is keyed only by the canonical run capability tuple.
const pendingToolCalls = new Map<
  string,
  {
    client: Socket;
    callId: string;
    invocation: AuthorizedRunToolInvocation;
    timeout: ReturnType<typeof setTimeout>;
  }
>();

const pendingExternalToolCalls = new Map<
  string,
  {
    request: ExternalSurfaceToolInvokeMessage;
    invocation: AuthorizedRunToolInvocation;
    timeout: ReturnType<typeof setTimeout>;
  }
>();

/**
 * This exists solely for the local/offline desktop E2E fixture. Unlike the
 * external-surface bridge, it cannot accept a user/model-selected tool or
 * capability: the kernel derives the one permitted capability from an
 * already-mounted Main Chat session.
 */
const pendingChatFirstHarnessExecutors = new Map<
  string,
  {
    requestId: string;
    clientId: string;
    invocation: AuthorizedRunToolInvocation;
    timeout: ReturnType<typeof setTimeout>;
  }
>();

const CHAT_FIRST_HARNESS_TASK_ID = "chat-first-e2e-task-v1";

function isLocalChatFirstExecutorHarnessEnabled(): boolean {
  return (process.env.OMI_ENV_STAGE === "local" || process.env.OMI_ENV_STAGE === "offline")
    && process.env.OMI_AGENT_ALLOW_CONTROL_ONLY === "1";
}

function isBoundedChatFirstHarnessInput(input: unknown): input is Record<string, unknown> {
  if (!input || typeof input !== "object" || Array.isArray(input)) return false;
  const outer = input as Record<string, unknown>;
  if (Object.keys(outer).length !== 1 || !Array.isArray(outer.blocks) || outer.blocks.length !== 1) return false;
  const block = outer.blocks[0];
  if (!block || typeof block !== "object" || Array.isArray(block)) return false;
  const taskCard = block as Record<string, unknown>;
  return Object.keys(taskCard).length === 2
    && taskCard.type === "taskCard"
    && taskCard.taskId === CHAT_FIRST_HARNESS_TASK_ID;
}

const TERMINAL_RUN_TOOL_EVENTS = new Set([
  "run.succeeded",
  "run.failed",
  "run.cancelled",
  "run.timed_out",
  "run.orphaned",
  "attempt.succeeded",
  "attempt.failed",
  "attempt.cancelled",
  "attempt.timed_out",
  "attempt.orphaned",
]);

function toolCallPendingKey(input: {
  invocationId: string;
}): string {
  return input.invocationId;
}

function relayResultIdentity(
  callId: string,
  invocation?: AuthorizedRunToolInvocation,
): RelayToolResultIdentity {
  if (invocation) {
    return {
      invocationId: invocation.invocationId,
      ownerId: invocation.ownerId,
      sessionId: invocation.sessionId,
      runId: invocation.runId,
      attemptId: invocation.attemptId,
      toolName: invocation.canonicalToolName,
      surfaceKind: invocation.surfaceKind,
      purpose: invocation.originatingUserText,
    };
  }
  // Capability rejection occurs before a kernel-owned invocation exists. It
  // still receives a canonical envelope, but cannot claim a fabricated run.
  return {
    invocationId: `relay:${callId}`,
    ownerId: currentOwnerId,
    sessionId: "unknown",
    runId: "unknown",
    attemptId: "unknown",
    toolName: "unknown_relay_tool",
  };
}

function finalizeRelayResult(
  callId: string,
  result: string,
  invocation?: AuthorizedRunToolInvocation,
  outcome?: "succeeded" | "failed",
): string {
  return finalizeRelayToolResult({
    identity: relayResultIdentity(callId, invocation),
    result,
    outcome,
    kernel: runtimeKernel,
    artifactRoot: agentArtifactsDir(),
    onDegraded: (record) => {
      // Projecting a large-but-successful result down to its model budget is
      // the intended path here, not an error. logErr keeps the write pipe-safe
      // (a destroyed stderr during shutdown must not throw) and off the
      // error-level stream.
      logErr(`fallback area=tool_result_projection outcome=degraded ${JSON.stringify(record)}`);
    },
  });
}

/** Resolve a pending tool call with a result from Swift */
function resolveToolCall(msg: AuthorizedToolExecutionResultMessage): void {
  const key = toolCallPendingKey(msg);
  const chatFirstHarness = pendingChatFirstHarnessExecutors.get(key);
  if (chatFirstHarness) {
    pendingChatFirstHarnessExecutors.delete(key);
    clearTimeout(chatFirstHarness.timeout);
    const invocation = chatFirstHarness.invocation;
    const identityMatches = msg.ownerId === invocation.ownerId
      && msg.sessionId === invocation.sessionId
      && msg.runId === invocation.runId
      && msg.attemptId === invocation.attemptId
      && msg.profileGeneration === invocation.profileGeneration
      && msg.manifestVersion === invocation.manifestVersion
      && msg.manifestDigest === invocation.manifestDigest
      && msg.daemonBootEpoch === invocation.daemonBootEpoch
      && msg.executionGeneration === invocation.executionGeneration
      && msg.inputHash === invocation.inputHash;
    let validated = false;
    try {
      if (!runtimeKernel) throw new Error("Agent runtime kernel is not ready");
      if (!identityMatches) {
        runtimeKernel.markRunToolInvocationOutcomeUnknown(invocation, "chat_first_e2e_result_mismatch");
      } else {
        runtimeKernel.completeRunToolInvocation({
          invocationId: invocation.invocationId,
          ownerId: invocation.ownerId,
          sessionId: invocation.sessionId,
          runId: invocation.runId,
          attemptId: invocation.attemptId,
          profileGeneration: invocation.profileGeneration,
          manifestVersion: invocation.manifestVersion,
          manifestDigest: invocation.manifestDigest,
          daemonBootEpoch: invocation.daemonBootEpoch,
          executionGeneration: invocation.executionGeneration,
          inputHash: invocation.inputHash,
          capabilityRef: invocation.capabilityRef,
          activeOwnerId: currentOwnerId,
          outcome: msg.outcome,
          result: msg.result,
        });
        const result = JSON.parse(msg.result) as Record<string, unknown>;
        validated = msg.outcome === "succeeded" && result.ok === true && result.rendered === 1;
      }
      runtimeKernel.completeChatFirstHarnessExecutor({
        ownerId: invocation.ownerId,
        sessionId: invocation.sessionId,
        runId: invocation.runId,
        attemptId: invocation.attemptId,
        succeeded: validated,
      });
      send({
        type: "chat_first_harness_executor_result",
        requestId: chatFirstHarness.requestId,
        clientId: chatFirstHarness.clientId,
        ownerId: invocation.ownerId,
        sessionId: invocation.sessionId,
        runId: invocation.runId,
        attemptId: invocation.attemptId,
        ok: validated,
        executorInvoked: true,
        validated,
        journalBlockRendered: validated,
        ...(validated ? {} : { error: { code: "chat_first_e2e_executor_failed", message: "The executor did not render the fixture block" } }),
      });
    } catch (error) {
      logErr(`Rejected Chat-first E2E executor result invocation=${msg.invocationId}: ${error}`);
      try {
        runtimeKernel?.markRunToolInvocationOutcomeUnknown(invocation, "chat_first_e2e_result_rejected");
        runtimeKernel?.completeChatFirstHarnessExecutor({
          ownerId: invocation.ownerId,
          sessionId: invocation.sessionId,
          runId: invocation.runId,
          attemptId: invocation.attemptId,
          succeeded: false,
        });
      } catch (terminalizeError) {
        logErr(`Failed to terminalize rejected Chat-first E2E executor: ${terminalizeError}`);
      }
      send({
        type: "chat_first_harness_executor_result",
        requestId: chatFirstHarness.requestId,
        clientId: chatFirstHarness.clientId,
        ownerId: invocation.ownerId,
        sessionId: invocation.sessionId,
        runId: invocation.runId,
        attemptId: invocation.attemptId,
        ok: false,
        executorInvoked: true,
        validated: false,
        journalBlockRendered: false,
        error: externalAuthorityError(error, "chat_first_e2e_result_rejected"),
      });
    }
    return;
  }
  const pending = pendingToolCalls.get(key);
  if (pending) {
    try {
      const result = finalizeRelayResult(pending.callId, msg.result, pending.invocation, msg.outcome);
      const finalizedOutcome = controlToolInvocationOutcome(result);
      runtimeKernel?.completeRunToolInvocation({
        invocationId: msg.invocationId,
        ownerId: msg.ownerId,
        sessionId: msg.sessionId,
        runId: msg.runId,
        attemptId: msg.attemptId,
        profileGeneration: msg.profileGeneration,
        manifestVersion: msg.manifestVersion,
        manifestDigest: msg.manifestDigest,
        daemonBootEpoch: msg.daemonBootEpoch,
        executionGeneration: msg.executionGeneration,
        inputHash: msg.inputHash,
        capabilityRef: pending.invocation.capabilityRef,
        activeOwnerId: currentOwnerId,
        outcome: finalizedOutcome,
        result,
      });
      pendingToolCalls.delete(key);
      clearTimeout(pending.timeout);
      writeFinalizedRelayToolResult(pending.client, pending.callId, result);
    } catch (error) {
      logErr(`Rejected authorized tool execution result invocation=${msg.invocationId}: ${error}`);
      pendingToolCalls.delete(key);
      clearTimeout(pending.timeout);
      const failure = finalizeRelayResult(
        pending.callId,
        JSON.stringify({
          ok: false,
          error: {
            code: "tool_result_finalization_failed",
            message: "The authorized tool result could not be finalized.",
          },
        }),
        pending.invocation,
        "failed",
      );
      writeFinalizedRelayToolResult(pending.client, pending.callId, failure);
    }
    return;
  }
  const external = pendingExternalToolCalls.get(key);
  if (external) {
    try {
      const result = finalizeRelayResult(external.request.requestId, msg.result, external.invocation, msg.outcome);
      const finalizedOutcome = controlToolInvocationOutcome(result);
      runtimeKernel?.completeRunToolInvocation({
        invocationId: msg.invocationId,
        ownerId: msg.ownerId,
        sessionId: msg.sessionId,
        runId: msg.runId,
        attemptId: msg.attemptId,
        profileGeneration: msg.profileGeneration,
        manifestVersion: msg.manifestVersion,
        manifestDigest: msg.manifestDigest,
        daemonBootEpoch: msg.daemonBootEpoch,
        executionGeneration: msg.executionGeneration,
        inputHash: msg.inputHash,
        capabilityRef: external.invocation.capabilityRef,
        activeOwnerId: currentOwnerId,
        outcome: finalizedOutcome,
        result,
      });
      pendingExternalToolCalls.delete(key);
      clearTimeout(external.timeout);
      send({
        type: "external_surface_tool_result",
        requestId: external.request.requestId,
        clientId: external.request.clientId,
        ownerId: external.invocation.ownerId,
        sessionId: external.invocation.sessionId,
        runId: external.invocation.runId,
        attemptId: external.invocation.attemptId,
        invocationId: external.invocation.invocationId,
        // This acknowledges the correlated protocol request. The model-facing
        // tool outcome remains in the canonical `result` envelope; Swift
        // requires this transport acknowledgement to read that typed failure.
        ok: true,
        result,
      });
    } catch (error) {
      logErr(`Rejected external authorized tool result invocation=${msg.invocationId}: ${error}`);
      pendingExternalToolCalls.delete(key);
      clearTimeout(external.timeout);
      const failure = finalizeRelayResult(
        external.request.requestId,
        JSON.stringify({
          ok: false,
          error: {
            code: "tool_result_finalization_failed",
            message: "The authorized tool result could not be finalized.",
          },
        }),
        external.invocation,
        "failed",
      );
      send({
        type: "external_surface_tool_result",
        requestId: external.request.requestId,
        clientId: external.request.clientId,
        ownerId: external.invocation.ownerId,
        sessionId: external.invocation.sessionId,
        runId: external.invocation.runId,
        attemptId: external.invocation.attemptId,
        invocationId: external.invocation.invocationId,
        ok: true,
        result: failure,
      });
    }
    return;
  }
  logErr(`Warning: no pending tool invocation for invocation=${msg.invocationId}`);
}

function externalAuthorityError(error: unknown, fallbackCode: string): { code: string; message: string } {
  const rawCode = error && typeof error === "object" && "code" in error
    ? String((error as { code: unknown }).code)
    : fallbackCode;
  const code = /^[a-z0-9_]{1,64}$/.test(rawCode) ? rawCode : fallbackCode;
  return {
    code,
    message: error instanceof Error ? error.message : "External surface authority rejected the request",
  };
}

function registerPendingExternalToolCall(
  request: ExternalSurfaceToolInvokeMessage,
  invocation: AuthorizedRunToolInvocation,
): { request: ExternalSurfaceToolInvokeMessage; invocation: AuthorizedRunToolInvocation; timeout: ReturnType<typeof setTimeout> } {
  const key = toolCallPendingKey(invocation);
  if (pendingExternalToolCalls.has(key) || pendingToolCalls.has(key)) {
    throw Object.assign(new Error("Duplicate tool invocation"), { code: "invocation_replayed" });
  }
  const pending = {
    request,
    invocation,
    timeout: setTimeout(() => {
      const active = pendingExternalToolCalls.get(key);
      if (!active) return;
      pendingExternalToolCalls.delete(key);
      try {
        runtimeKernel?.markRunToolInvocationOutcomeUnknown(active.invocation, "swift_tool_timeout");
      } catch (error) {
        logErr(`Failed to mark external invocation outcome unknown: ${error}`);
      }
      send({
        type: "external_surface_tool_result",
        requestId: active.request.requestId,
        clientId: active.request.clientId,
        ownerId: active.invocation.ownerId,
        sessionId: active.invocation.sessionId,
        runId: active.invocation.runId,
        attemptId: active.invocation.attemptId,
        invocationId: active.invocation.invocationId,
        ok: false,
        error: { code: "swift_tool_timeout", message: "Timed out waiting for the authorized tool executor" },
      });
    }, 120_000),
  };
  pendingExternalToolCalls.set(key, pending);
  return pending;
}

function finishPendingChatFirstHarnessExecutor(
  pending: {
    requestId: string;
    clientId: string;
    invocation: AuthorizedRunToolInvocation;
    timeout: ReturnType<typeof setTimeout>;
  },
  errorCode: string,
  message: string,
): void {
  try {
    runtimeKernel?.markRunToolInvocationOutcomeUnknown(pending.invocation, errorCode);
    runtimeKernel?.completeChatFirstHarnessExecutor({
      ownerId: pending.invocation.ownerId,
      sessionId: pending.invocation.sessionId,
      runId: pending.invocation.runId,
      attemptId: pending.invocation.attemptId,
      succeeded: false,
    });
  } catch (error) {
    logErr(`Failed to terminalize Chat-first E2E executor: ${error}`);
  }
  send({
    type: "chat_first_harness_executor_result",
    requestId: pending.requestId,
    clientId: pending.clientId,
    ownerId: pending.invocation.ownerId,
    sessionId: pending.invocation.sessionId,
    runId: pending.invocation.runId,
    attemptId: pending.invocation.attemptId,
    ok: false,
    executorInvoked: true,
    validated: false,
    journalBlockRendered: false,
    error: { code: errorCode, message },
  });
}

function registerPendingChatFirstHarnessExecutor(input: {
  requestId: string;
  clientId: string;
  invocation: AuthorizedRunToolInvocation;
}): void {
  const key = toolCallPendingKey(input.invocation);
  if (pendingChatFirstHarnessExecutors.has(key) || pendingExternalToolCalls.has(key) || pendingToolCalls.has(key)) {
    throw Object.assign(new Error("Duplicate tool invocation"), { code: "invocation_replayed" });
  }
  const pending = {
    ...input,
    timeout: setTimeout(() => {
      const active = pendingChatFirstHarnessExecutors.get(key);
      if (!active) return;
      pendingChatFirstHarnessExecutors.delete(key);
      finishPendingChatFirstHarnessExecutor(
        active,
        "swift_tool_timeout",
        "Timed out waiting for the authorized Chat-first block executor",
      );
    }, 120_000),
  };
  pendingChatFirstHarnessExecutors.set(key, pending);
}

function cancelPendingExternalToolCallsForAttempt(input: {
  ownerId: string;
  runId: string;
  attemptId: string;
  errorCode: string;
}): void {
  for (const [key, pending] of pendingExternalToolCalls) {
    if (
      pending.invocation.ownerId !== input.ownerId
      || pending.invocation.runId !== input.runId
      || pending.invocation.attemptId !== input.attemptId
    ) continue;
    pendingExternalToolCalls.delete(key);
    clearTimeout(pending.timeout);
    try {
      runtimeKernel?.markRunToolInvocationOutcomeUnknown(pending.invocation, input.errorCode);
    } catch (error) {
      logErr(`Failed to terminalize external invocation: ${error}`);
    }
    send({
      type: "external_surface_tool_result",
      requestId: pending.request.requestId,
      clientId: pending.request.clientId,
      ownerId: pending.invocation.ownerId,
      sessionId: pending.invocation.sessionId,
      runId: pending.invocation.runId,
      attemptId: pending.invocation.attemptId,
      invocationId: pending.invocation.invocationId,
      ok: false,
      error: { code: input.errorCode, message: "External surface run terminated during tool execution" },
    });
  }
}

function rejectPendingToolCallsForOwner(
  ownerId: string,
  errorCode = "owner_changed",
  message = "Active owner changed during tool execution",
): void {
  for (const [key, pending] of pendingToolCalls) {
    if (pending.invocation.ownerId !== ownerId) continue;
    pendingToolCalls.delete(key);
    clearTimeout(pending.timeout);
    writeRelayToolResult(
      pending.client,
      pending.callId,
      relayError(errorCode, message),
      pending.invocation,
      "failed",
    );
  }
  for (const [key, pending] of pendingExternalToolCalls) {
    if (pending.invocation.ownerId !== ownerId) continue;
    pendingExternalToolCalls.delete(key);
    clearTimeout(pending.timeout);
    send({
      type: "external_surface_tool_result",
      requestId: pending.request.requestId,
      clientId: pending.request.clientId,
      ownerId: pending.invocation.ownerId,
      sessionId: pending.invocation.sessionId,
      runId: pending.invocation.runId,
      attemptId: pending.invocation.attemptId,
      invocationId: pending.invocation.invocationId,
      ok: false,
      error: { code: errorCode, message },
    });
  }
  for (const [key, pending] of pendingChatFirstHarnessExecutors) {
    if (pending.invocation.ownerId !== ownerId) continue;
    pendingChatFirstHarnessExecutors.delete(key);
    clearTimeout(pending.timeout);
    finishPendingChatFirstHarnessExecutor(pending, errorCode, message);
  }
}

/** The broker terminalizes the ledger before subscribers see terminal events. */
function rejectPendingToolCallsForKernelEvent(event: AgentEvent): void {
  if (!TERMINAL_RUN_TOOL_EVENTS.has(event.type)) return;
  const matches = (invocation: AuthorizedRunToolInvocation): boolean =>
    !!event.runId
    && invocation.runId === event.runId
    && (!event.attemptId || invocation.attemptId === event.attemptId);
  const errorCode = event.type.startsWith("attempt.") ? "attempt_terminal" : "run_terminal";
  for (const [key, pending] of pendingToolCalls) {
    if (!matches(pending.invocation)) continue;
    pendingToolCalls.delete(key);
    clearTimeout(pending.timeout);
    writeRelayToolResult(
      pending.client,
      pending.callId,
      relayError(errorCode, "Run tool authority ended before Swift returned a result"),
      pending.invocation,
      "failed",
    );
  }
  for (const [key, pending] of pendingExternalToolCalls) {
    if (!matches(pending.invocation)) continue;
    pendingExternalToolCalls.delete(key);
    clearTimeout(pending.timeout);
    send({
      type: "external_surface_tool_result",
      requestId: pending.request.requestId,
      clientId: pending.request.clientId,
      ownerId: pending.invocation.ownerId,
      sessionId: pending.invocation.sessionId,
      runId: pending.invocation.runId,
      attemptId: pending.invocation.attemptId,
      invocationId: pending.invocation.invocationId,
      ok: false,
      error: { code: errorCode, message: "Run tool authority ended before Swift returned a result" },
    });
  }
  for (const [key, pending] of pendingChatFirstHarnessExecutors) {
    if (!matches(pending.invocation)) continue;
    pendingChatFirstHarnessExecutors.delete(key);
    clearTimeout(pending.timeout);
    finishPendingChatFirstHarnessExecutor(
      pending,
      errorCode,
      "Run tool authority ended before Swift returned a result",
    );
  }
}

function resolveClientToolCalls(client: Socket, result: string): void {
  for (const [key, pending] of pendingToolCalls) {
    if (pending.client !== client) continue;
    pendingToolCalls.delete(key);
    clearTimeout(pending.timeout);
    try {
      runtimeKernel?.markRunToolInvocationOutcomeUnknown(pending.invocation, "relay_client_disconnected");
    } catch (error) {
      logErr(`Failed to mark disconnected tool invocation outcome unknown: ${error}`);
    }
    writeRelayToolResult(client, pending.callId, result, pending.invocation, "failed");
  }
}

function relayError(code: string, message: string): string {
  return JSON.stringify({ ok: false, error: { code, message } });
}

function journalLocalReadToolRelayFailure(
  canonicalToolName: string,
): { code: string; message: string } {
  if (canonicalToolName === "search_chat_history") {
    return { code: "chat_history_search_failed", message: "Chat history search could not be completed" };
  }
  if (canonicalToolName === "read_conversation_evidence") {
    return conversationEvidenceRelayDiagnostic("read_conversation_evidence");
  }
  return conversationEvidenceRelayDiagnostic("search_conversation_evidence");
}

function controlToolInvocationOutcome(result: string): "succeeded" | "failed" {
  return finalizedToolResultOutcome(result);
}

function writeRelayToolResult(
  client: Socket,
  callId: string,
  result: string,
  invocation?: AuthorizedRunToolInvocation,
  outcome?: "succeeded" | "failed",
): string {
  const finalized = finalizeRelayResult(callId, result, invocation, outcome);
  writeFinalizedRelayToolResult(client, callId, finalized);
  return finalized;
}

function writeFinalizedRelayToolResult(client: Socket, callId: string, result: string): void {
  try {
    client.write(JSON.stringify({ type: "tool_result", callId, result }) + "\n");
  } catch (error) {
    logErr(`Failed to write relay tool result: ${error}`);
  }
}

const modelCredentialRelay = new ModelCredentialRelay(
  (capabilityRef, ownerId) => {
    if (!runtimeKernel) throw new Error("runtime unavailable");
    const capability = runtimeKernel.assertLiveRunToolCapability({ capabilityRef, activeOwnerId: ownerId });
    if (capability.adapterId !== "pi-mono") throw new Error("model credentials require pi-mono");
  },
  request => send(request),
);

/** Start Unix socket server for omi-tools stdio processes to connect to */
function startOmiToolsRelay(): Promise<string> {
  const pipePath = join(tmpdir(), `omi-tools-${process.pid}.sock`);

  // Clean up any stale socket
  try {
    unlinkSync(pipePath);
  } catch {
    // ignore
  }

  return new Promise((resolve, reject) => {
    const server = createNetServer((client: Socket) => {
      omiToolsClients.push(client);
      let buffer = "";

      client.on("data", (data: Buffer) => {
        buffer += data.toString();
        let newlineIdx;
        while ((newlineIdx = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, newlineIdx);
          buffer = buffer.slice(newlineIdx + 1);
          if (!line.trim()) continue;

          try {
            const msg = JSON.parse(line) as {
              type: string;
              callId: string;
              invocationId?: string;
              name: string;
              input: Record<string, unknown>;
              capabilityRef?: string;
              forceRefresh?: boolean;
            };

            if (msg.type === "model_headers") {
              modelCredentialRelay.request(client, msg.callId, msg.capabilityRef ?? "", currentOwnerId, msg.forceRefresh === true);
              continue;
            }
            if (msg.type === "tool_use") {
              const capabilityRef = msg.capabilityRef?.trim();
              const invocationId = msg.invocationId?.trim() || msg.callId?.trim();
              if (!runtimeKernel || !capabilityRef || !invocationId) {
                writeRelayToolResult(
                  client,
                  msg.callId,
                  relayError("missing_run_capability", "Tool relay requires an active run capability"),
                );
                continue;
              }
              let authorized;
              let routedProposal;
              try {
                routedProposal = runtimeKernel.routeRelayedRunToolProposal({
                  capabilityRef,
                  toolName: msg.name,
                  toolInput: msg.input ?? {},
                  activeOwnerId: currentOwnerId,
                });
                authorized = runtimeKernel.authorizeRelayedRunToolInvocation({
                  capabilityRef,
                  invocationId,
                  toolName: routedProposal.toolName,
                  toolInput: routedProposal.toolInput,
                  activeOwnerId: currentOwnerId,
                });
              } catch (error) {
                const code = error && typeof error === "object" && "code" in error
                  ? String((error as { code: unknown }).code)
                  : "capability_rejected";
                writeRelayToolResult(
                  client,
                  msg.callId,
                  relayError(code, error instanceof Error ? error.message : "Tool capability rejected"),
                );
                continue;
              }

              if (isAgentControlToolName(authorized.canonicalToolName)) {
                void (async () => {
                  let result: string;
                  let outcome: "succeeded" | "failed" = "succeeded";
                  let executionLease: RunToolExecutionLease | undefined;
                  try {
                    runtimeKernel?.markRunToolInvocationDispatched(authorized);
                    executionLease = runtimeKernel?.acquireRunToolExecutionLease(
                      authorized,
                      establishedOwnerId,
                    );
                    if (!agentControlToolContext) {
                      throw new Error("Agent runtime kernel is not ready");
                    }
                    const activeSession = requireControlSessionPolicy(
                      authorized.sessionId,
                      authorized.ownerId,
                    );
                    const preparedSpawn = authorized.canonicalToolName === "spawn_agent"
                      ? runtimeKernel?.prepareAuthorizedSpawnAgentControlInvocation({
                          ownerId: authorized.ownerId,
                          sessionId: authorized.sessionId,
                          runId: authorized.runId,
                          attemptId: authorized.attemptId,
                          invocationId: authorized.invocationId,
                          surfaceKind: authorized.surfaceKind,
                          toolInput: routedProposal.toolInput,
                        })
                      : undefined;
                    result = await handleAgentControlToolCall(
                      {
                        ...agentControlToolContext,
                        callerSessionId: authorized.sessionId,
                        executionRole: activeSession.executionRole,
                        providerBoundary: activeSession.providerBoundary,
                        defaultAdapterId: activeSession.defaultAdapterId,
                        authorizedProducerJournal: preparedSpawn?.producerJournal,
                        authorizedCallerRunId: preparedSpawn?.parentRunId,
                        authorizedToolInvocation: {
                          invocationId: authorized.invocationId,
                          runId: authorized.runId,
                          attemptId: authorized.attemptId,
                          toolName: authorized.canonicalToolName,
                          surfaceKind: authorized.surfaceKind,
                          purpose: authorized.originatingUserText,
                        },
                        getOwnerId: establishedOwnerId,
                        executionLease,
                      },
                      authorized.canonicalToolName,
                      preparedSpawn?.toolInput ?? routedProposal.toolInput,
                    );
                    outcome = controlToolInvocationOutcome(result);
                  } catch (error) {
                    outcome = "failed";
                    const authorityError = externalAuthorityError(error, "control_tool_failed");
                    result = relayError(
                      error instanceof Error && error.message === "Agent runtime kernel is not ready"
                        ? "runtime_not_ready"
                        : authorityError.code,
                      authorityError.message,
                    );
                  }
                  executionLease?.release();
                  const finalizedResult = finalizeRelayResult(msg.callId, result, authorized, outcome);
                  const finalizedOutcome = controlToolInvocationOutcome(finalizedResult);
                  try {
                    runtimeKernel?.completeRunToolInvocation({
                      invocationId: authorized.invocationId,
                      ownerId: authorized.ownerId,
                      sessionId: authorized.sessionId,
                      runId: authorized.runId,
                      attemptId: authorized.attemptId,
                      profileGeneration: authorized.profileGeneration,
                      manifestVersion: authorized.manifestVersion,
                      manifestDigest: authorized.manifestDigest,
                      daemonBootEpoch: authorized.daemonBootEpoch,
                      executionGeneration: authorized.executionGeneration,
                      inputHash: authorized.inputHash,
                      capabilityRef: authorized.capabilityRef,
                      activeOwnerId: currentOwnerId,
                      outcome: finalizedOutcome,
                      result: finalizedResult,
                    });
                  } catch (error) {
                    logErr(`Failed to complete runtime control invocation ${authorized.invocationId}: ${error}`);
                  }
                  writeFinalizedRelayToolResult(client, msg.callId, finalizedResult);
                })();
                continue;
              }

              if (
                authorized.canonicalToolName === "search_chat_history" ||
                authorized.canonicalToolName === "read_conversation_evidence" ||
                authorized.canonicalToolName === "search_conversation_evidence"
              ) {
                void (async () => {
                  let result: string;
                  let outcome: "succeeded" | "failed" = "succeeded";
                  try {
                    if (!runtimeKernel) throw new Error("Agent runtime kernel is not ready");
                    runtimeKernel.markRunToolInvocationDispatched(authorized);
                    const value = authorized.canonicalToolName === "search_chat_history"
                      ? runtimeKernel.searchAuthorizedChatHistory({
                        invocation: authorized,
                        toolInput: routedProposal.toolInput,
                        activeOwnerId: () => currentOwnerId,
                      })
                      : authorized.canonicalToolName === "read_conversation_evidence"
                        ? runtimeKernel.readAuthorizedConversationEvidence({
                          invocation: authorized,
                          toolInput: routedProposal.toolInput,
                          activeOwnerId: () => currentOwnerId,
                        })
                        : runtimeKernel.searchAuthorizedConversationEvidence({
                          invocation: authorized,
                          toolInput: routedProposal.toolInput,
                          activeOwnerId: () => currentOwnerId,
                        });
                    result = JSON.stringify(value);
                  } catch {
                    outcome = "failed";
                    // Search results and journal details are transcript data.
                    // Keep relay diagnostics shape-only even on malformed input.
                    const failure = journalLocalReadToolRelayFailure(authorized.canonicalToolName);
                    result = relayError(failure.code, failure.message);
                  }
                  const finalizedResult = finalizeRelayResult(msg.callId, result, authorized, outcome);
                  const finalizedOutcome = controlToolInvocationOutcome(finalizedResult);
                  try {
                    runtimeKernel?.completeRunToolInvocation({
                      invocationId: authorized.invocationId,
                      ownerId: authorized.ownerId,
                      sessionId: authorized.sessionId,
                      runId: authorized.runId,
                      attemptId: authorized.attemptId,
                      profileGeneration: authorized.profileGeneration,
                      manifestVersion: authorized.manifestVersion,
                      manifestDigest: authorized.manifestDigest,
                      daemonBootEpoch: authorized.daemonBootEpoch,
                      executionGeneration: authorized.executionGeneration,
                      inputHash: authorized.inputHash,
                      capabilityRef: authorized.capabilityRef,
                      activeOwnerId: currentOwnerId,
                      outcome: finalizedOutcome,
                      result: finalizedResult,
                    });
                  } catch (error) {
                    logErr(`Failed to complete chat-history invocation ${authorized.invocationId}: ${error}`);
                  }
                  writeFinalizedRelayToolResult(client, msg.callId, finalizedResult);
                })();
                continue;
              }

              const callId = msg.callId;
              const pendingKey = toolCallPendingKey({
                invocationId,
              });
              if (pendingToolCalls.has(pendingKey)) {
                writeRelayToolResult(
                  client,
                  callId,
                  relayError("invocation_replayed", "Duplicate tool invocation"),
                  authorized,
                  "failed",
                );
                continue;
              }

              const timeout = setTimeout(() => {
                const pending = pendingToolCalls.get(pendingKey);
                if (!pending) return;
                pendingToolCalls.delete(pendingKey);
                try {
                  runtimeKernel?.markRunToolInvocationOutcomeUnknown(pending.invocation, "swift_tool_timeout");
                } catch (error) {
                  logErr(`Failed to mark timed-out tool invocation outcome unknown: ${error}`);
                }
                writeRelayToolResult(
                  pending.client,
                  pending.callId,
                  relayError("swift_tool_timeout", "Timed out waiting for the Swift tool executor"),
                  pending.invocation,
                  "failed",
                );
              }, 120_000);
              pendingToolCalls.set(pendingKey, {
                client,
                callId,
                invocation: authorized,
                timeout,
              });
              runtimeKernel.markRunToolInvocationDispatched(authorized);
              send({
                type: "authorized_tool_execution",
                invocationId,
                ownerId: authorized.ownerId,
                sessionId: authorized.sessionId,
                runId: authorized.runId,
                attemptId: authorized.attemptId,
                profileGeneration: authorized.profileGeneration,
                manifestVersion: authorized.manifestVersion,
                manifestDigest: authorized.manifestDigest,
                daemonBootEpoch: authorized.daemonBootEpoch,
                executionGeneration: authorized.executionGeneration,
                capabilityRef: authorized.capabilityRef,
                toolName: authorized.canonicalToolName,
                input: routedProposal.toolInput,
                inputHash: authorized.inputHash,
                effectClass: authorized.effectClass,
                retryPolicy: authorized.retryPolicy,
                surfaceKind: authorized.surfaceKind,
                externalRefKind: authorized.externalRefKind,
                externalRefId: authorized.externalRefId,
                originatingUserText: authorized.originatingUserText,
                precedingAssistantText: authorized.precedingAssistantText,
                runMode: authorized.runMode,
                chatMode: authorized.chatMode,
                ...(authorized.chatFirstControlGeneration !== null
                  ? { chatFirstControlGeneration: authorized.chatFirstControlGeneration }
                  : {}),
              });
            }
          } catch {
            logErr(`Failed to parse omi-tools message: ${line.slice(0, 200)}`);
          }
        }
      });

      client.on("close", () => {
        modelCredentialRelay.disconnect(client);
        omiToolsClients = omiToolsClients.filter((c) => c !== client);
        resolveClientToolCalls(client, "Error: omi-tools relay client disconnected");
      });

      client.on("error", (err) => {
        logErr(`omi-tools client error: ${err.message}`);
        resolveClientToolCalls(client, "Error: omi-tools relay client error");
      });
    });

    server.listen(pipePath, () => {
      logErr(`omi-tools relay socket: ${pipePath}`);
      resolve(pipePath);
    });

    server.on("error", reject);

    // Clean up on exit
    process.on("exit", () => {
      server.close();
      try {
        unlinkSync(pipePath);
      } catch {
        // ignore
      }
    });
  });
}

// --- ACP subprocess management ---

/** Retire the bridge singleton synchronously before the pool admits another run. */
const acpAdapterOwner = new AcpAdapterOwner(
  () => new AcpRuntimeAdapter({ log: logErr }),
  () => { isInitialized = false; },
  logErr,
);

/** Send a JSON-RPC request to the ACP subprocess and wait for the response */
async function acpRequest(
  method: string,
  params: Record<string, unknown> = {}
): Promise<unknown> {
  return acpAdapterOwner.current.request(method, params);
}

/** Send a JSON-RPC notification (no response expected) to ACP */
function acpNotify(
  method: string,
  params: Record<string, unknown> = {}
): void {
  acpAdapterOwner.current.notify(method, params);
}

/** Start the ACP subprocess */
async function startAcpProcess(): Promise<void> {
  await acpAdapterOwner.current.start();
}

// --- State ---

let isInitialized = false;
let authMethods: AuthMethod[] = [];
let activeAuthPromise: Promise<void> | null = null;
let activeOAuthFlow: OAuthFlowHandle | null = null;

// --- Auth flow (OAuth) ---

/** Restart the ACP subprocess so it picks up freshly-stored credentials */
async function restartAcpProcess(): Promise<void> {
  logErr("Restarting ACP subprocess to pick up new credentials...");
  // State is cleaned up by the exit handler (sessions, handlers, etc.)
  await acpAdapterOwner.current.restart();
}

/**
 * Start the OAuth flow: spin up a local callback server, send the auth URL
 * to Swift (so it can open the browser), wait for the user to complete auth,
 * store credentials in Keychain, and restart the ACP subprocess.
 *
 * Idempotent: if a flow is already running, returns the same promise.
 */
/** Notify Swift that provider auth is required without blocking the active turn. */
function signalProviderAuthRequired(): void {
  logErr("ACP provider auth required; signaling Swift without in-band OAuth");
  send({ type: "auth_required", methods: authMethods });
}

async function startAuthFlow(): Promise<void> {
  if (activeAuthPromise) {
    logErr("Auth flow already in progress, waiting for it...");
    return activeAuthPromise;
  }

  activeAuthPromise = (async () => {
    try {
      logErr("Starting OAuth flow...");
      const flow = await startOAuthFlow(logErr);
      activeOAuthFlow = flow;

      // Send auth URL to Swift so it can open the browser
      send({ type: "auth_required", methods: authMethods, authUrl: flow.authUrl });

      // Wait for OAuth callback + token exchange + credential storage
      await flow.complete;
      logErr("OAuth flow completed successfully");

      // Restart ACP subprocess so it picks up new credentials from Keychain
      await restartAcpProcess();

      // Notify Swift
      send({ type: "auth_success" });
    } catch (err) {
      logErr(`OAuth flow failed: ${err}`);
      throw err;
    } finally {
      activeOAuthFlow = null;
      activeAuthPromise = null;
    }
  })();

  return activeAuthPromise;
}

// --- ACP initialization ---

async function initializeAcp(): Promise<void> {
  if (isInitialized) return;

  try {
    const result = (await acpRequest("initialize", {
      protocolVersion: 1,
    })) as {
      protocolVersion: number;
      agentCapabilities?: Record<string, unknown>;
      agentInfo?: { name: string; version: string };
      authMethods?: Array<{
        id: string;
        name: string;
        description?: string;
        type?: string;
        args?: string[];
        env?: Record<string, string>;
      }>;
    };

    logErr(
      `ACP initialized: protocol=${result.protocolVersion}, capabilities=${JSON.stringify(result.agentCapabilities)}`
    );

    // Store auth methods for potential later use
    if (result.authMethods && result.authMethods.length > 0) {
      authMethods = result.authMethods.map((m) => ({
        id: m.id,
        type: (m.type ?? "agent_auth") as AuthMethod["type"],
        displayName: m.name || m.description || m.id,
        args: m.args,
        env: m.env,
      }));
      logErr(
        `Auth methods: ${authMethods.map((m) => `${m.id}(${m.displayName})`).join(", ")}`
      );
    }

    isInitialized = true;
  } catch (err) {
    if (err instanceof AcpError && err.code === -32000) {
      // AUTH_REQUIRED
      const data = err.data as {
        authMethods?: Array<{
          id: string;
          name: string;
          description?: string;
          type?: string;
        }>;
      };
      if (data?.authMethods) {
        authMethods = data.authMethods.map((m) => ({
          id: m.id,
          type: (m.type ?? "agent_auth") as AuthMethod["type"],
          displayName: m.name || m.description || m.id,
        }));
      }
      logErr(`ACP requires authentication: ${JSON.stringify(authMethods)}`);
      // Terminalize-first, same contract the active turn already follows: signal
      // Swift and return instead of awaiting OAuth in-band. `isInitialized` stays
      // false, so the pending send reaches the ACP request, hits the same -32000,
      // and terminalizes as `authentication` via the kernel's recoverable-error
      // path rather than hanging behind this init (#10407).
      beginProviderAuthWithoutBlocking({
        signalAuthRequired: signalProviderAuthRequired,
        startAuthFlow,
        logErr,
      });
      return;
    }
    throw err;
  }
}

// --- MCP server config builder ---

type McpServerConfig = {
  name: string;
  command: string;
  args: string[];
  env: Array<{ name: string; value: string }>;
};

function buildMcpServers(
  mode: string,
  cwd?: string,
  sessionKey?: string,
  context?: McpServerBuildContext
): Array<McpServerConfig | UserMcpServer> {
  const servers: McpServerConfig[] = [];

  if (context?.includeSwiftBackedTools !== false) {
    // omi-tools (stdio, connects back via Unix socket)
    const omiToolsEnv: Array<{ name: string; value: string }> = [
      { name: "OMI_BRIDGE_PIPE", value: omiToolsPipePath },
      { name: "OMI_QUERY_MODE", value: mode },
      { name: "OMI_ADAPTER_ID", value: context?.adapterId ?? "acp" },
    ];
    if (cwd) {
      omiToolsEnv.push({ name: "OMI_WORKSPACE", value: cwd });
    }
    if (sessionKey === "onboarding") {
      omiToolsEnv.push({ name: "OMI_ONBOARDING", value: "true" });
    }
    if (context?.screenContext === true) {
      omiToolsEnv.push({ name: "OMI_SCREEN_CONTEXT", value: "true" });
    }
    // Keep the exact surface marker for every typed chat run. Legacy typed
    // chat uses it to project coordinator-only writes (such as create_memory),
    // while the optional chat-first flags remain main-chat rollout-gated below.
    if (context?.surfaceKind === "main_chat" || context?.surfaceKind === "floating_chat") {
      omiToolsEnv.push({ name: "OMI_SURFACE_KIND", value: context.surfaceKind });
      if (context.surfaceKind === "main_chat" && context.chatFirstUi === true) {
        omiToolsEnv.push({ name: "OMI_CHAT_FIRST_UI", value: "true" });
        if (context.chatFirstControlGeneration !== undefined && context.chatFirstControlGeneration !== null) {
          omiToolsEnv.push({ name: "OMI_CHAT_FIRST_CONTROL_GENERATION", value: String(context.chatFirstControlGeneration) });
        }
      }
    }
    omiToolsEnv.push({
      name: "OMI_EXECUTION_ROLE",
      value: context?.executionRole === "leaf" ? "leaf" : "coordinator",
    });
    servers.push({
      name: OMI_TOOLS_MCP_SERVER_NAME,
      command: process.execPath,
      args: [omiToolsStdioScript],
      env: omiToolsEnv,
    });
  }

  // Playwright MCP server. Only expose it when the desktop app has verified
  // the user already configured the Playwright bridge; otherwise the agent
  // must use app-native tools instead of opening a fresh Playwright browser.
  if (process.env.PLAYWRIGHT_MCP_ENABLED === "true") {
    const playwrightArgs = [playwrightCli];
    if (process.env.PLAYWRIGHT_USE_EXTENSION === "true") {
      playwrightArgs.push("--extension");
    }
    const playwrightEnv: Array<{ name: string; value: string }> = [];
    if (process.env.PLAYWRIGHT_MCP_EXTENSION_TOKEN) {
      playwrightEnv.push({
        name: "PLAYWRIGHT_MCP_EXTENSION_TOKEN",
        value: process.env.PLAYWRIGHT_MCP_EXTENSION_TOKEN,
      });
    }
    servers.push({
      name: "playwright",
      command: process.execPath,
      args: playwrightArgs,
      env: playwrightEnv,
    });
  }

  // User-added MCP servers from ~/.omi/mcp.json (standard Claude Desktop
  // format: stdio commands, plain URLs, API keys, and OAuth tokens the app
  // keeps fresh). Read per session so changes apply without a restart.
  const localServers = loadLocalMcpConfig(
    process.env.OMI_LOCAL_MCP_FILE,
    new Set(servers.map((s) => s.name)),
    logErr,
  );

  return [...servers, ...localServers];
}

function requireControlSessionPolicy(sessionId: string | undefined, ownerId: string | undefined) {
  if (!sessionId || !ownerId || !agentControlToolContext) {
    throw new Error("missing active control session policy");
  }
  return agentControlToolContext.kernel.executionPolicyForOwnedSession(sessionId, ownerId);
}

// --- Error handling ---

/**
 * Write to /tmp/agent-crash.log as fallback when stderr might be lost.
 * Hard-capped at CRASH_LOG_MAX_LINES per process to prevent runaway disk
 * fill (we shipped a build that wrote 100s of GBs into this file in a tight
 * EPIPE re-entry loop).
 */
const CRASH_LOG_MAX_LINES = 100;
let crashLogLineCount = 0;
function logCrash(msg: string): void {
  if (crashLogLineCount >= CRASH_LOG_MAX_LINES) return;
  crashLogLineCount += 1;
  try {
    const ts = new Date().toISOString();
    appendFileSync("/tmp/agent-crash.log", `[${ts}] ${msg}\n`);
  } catch {
    // ignore
  }
}

// Once we've decided to bail because the parent pipe is gone, suppress all
// further error handling so logErr/logCrash don't keep re-entering on
// every subsequent failed write while the runtime tears down.
let shuttingDown = false;
function bailOnBrokenPipe(reason: string): void {
  if (shuttingDown) return;
  shuttingDown = true;
  logErr(reason);
  logCrash(reason);
  process.exit(0);
}

process.on("unhandledRejection", (reason) => {
  if (shuttingDown) return;
  const code = (reason as NodeJS.ErrnoException | undefined)?.code;
  if (code === "EPIPE" || code === "ERR_STREAM_DESTROYED") {
    bailOnBrokenPipe(`Unhandled rejection (${code}, pipe closed)`);
    return;
  }
  logErr(`Unhandled rejection: ${reason}`);
  logCrash(`Unhandled rejection: ${reason}`);
});

process.on("uncaughtException", (err) => {
  if (shuttingDown) return;
  const code = (err as NodeJS.ErrnoException).code;
  if (code === "EPIPE" || code === "ERR_STREAM_DESTROYED") {
    // Parent has gone away; staying alive without a pipe just produces
    // more EPIPEs. Exit cleanly instead of returning (the previous
    // `return` left the process running and looping on every retry).
    bailOnBrokenPipe(`Caught ${code} in uncaughtException (pipe closed)`);
    return;
  }
  logErr(`Uncaught exception: ${err.message}\n${err.stack ?? ""}`);
  logCrash(`Uncaught exception: ${err.message}\n${err.stack ?? ""}`);
  try {
    const envelope = runtimeErrorEnvelope(err);
    send({ type: "error", message: envelope.message, failure: envelope.failure });
  } catch {
    // already broken
  }
  process.exit(1);
});

process.stdout.on("error", (err) => {
  if ((err as NodeJS.ErrnoException).code === "EPIPE") {
    bailOnBrokenPipe("stdout EPIPE — parent disconnected");
    return;
  }
  logErr(`stdout error: ${err.message}`);
  logCrash(`stdout error: ${err.message}`);
});

process.stderr.on("error", (err) => {
  // If stderr is also gone, we have nothing to write to. Bail silently.
  const code = (err as NodeJS.ErrnoException).code;
  if (code === "EPIPE" || code === "ERR_STREAM_DESTROYED") {
    if (!shuttingDown) {
      shuttingDown = true;
      logCrash("stderr EPIPE — parent disconnected");
      process.exit(0);
    }
  }
});

// --- Main ---

async function main(): Promise<void> {
  logErr(`Bridge main() starting (pid=${process.pid}, node=${process.version}, execPath=${process.execPath})`);

  const defaultHarnessMode = process.env.HARNESS_MODE || "acp";
  const defaultAdapterId = adapterIdForHarnessMode(defaultHarnessMode);
  logErr(`Default harness mode: ${defaultHarnessMode}`);

  // 1. Start Unix socket for omi-tools relay
  omiToolsPipePath = await startOmiToolsRelay();
  logErr("omi-tools relay started");
  process.env.OMI_BRIDGE_PIPE = omiToolsPipePath;

  // 2. Start ACP only when selected or lazily needed by an ACP query.
  if (defaultAdapterId === "acp") {
    await startAcpProcess();
    logErr("ACP subprocess spawned");
  }

  const store = new SqliteAgentStore({ stateDir: agentStateDir() });
  const registry = new AdapterRegistry();
  // Adapter registration is availability, not execution authority. Immutable
  // session profiles decide which registered adapter a run may use.
  registry.register("acp", () => acpAdapterOwner.current, 1, {
    // ACP is a process-wide singleton, so removing the worker slot alone would
    // let a follow-up worker reuse a process the pool could not prove stopped.
    // Swap the instance when a worker is recycled; the replacement starts its
    // own process on demand.
    onAdapterRetired: () => {
      logErr("Retiring ACP adapter instance after worker recycle");
      acpAdapterOwner.retire();
    },
  });
  const artifactStorage = new OmiArtifactStorage({ rootDir: agentArtifactsDir() });
  logErr(`Omi artifact root: ${artifactStorage.rootDir}`);
  const prunedToolOutputs = artifactStorage.pruneExpiredToolOutputs();
  if (prunedToolOutputs.deletedFiles > 0) {
    logErr(
      `Pruned ${prunedToolOutputs.deletedFiles} expired tool-output files (${prunedToolOutputs.freedBytes} bytes)`,
    );
  }
  const recoverRunInput = (adapterId: string) => {
    if (adapterId !== "acp") return {};
    return {
      recoverAfterError: async (error: unknown) => {
        if (!isAcpProviderAuthFailure(error)) return false;
        signalProviderAuthRequired();
        return false;
      },
    };
  };
  const kernel = new AgentRuntimeKernel({
    store,
    registry,
    artifactStorage,
    recoverRunInput,
    runTimeoutMs: configuredRunTimeoutMs(),
    onToolCapabilityRejected: (code) => {
      const count = (capabilityRejectionCounts.get(code) ?? 0) + 1;
      capabilityRejectionCounts.set(code, count);
      logErr(`run_tool_capability_rejected code=${code} count=${count}`);
    },
  });
  kernel.subscribe(rejectPendingToolCallsForKernelEvent);
  // Cross-agent fallback. A spawn returns before its adapter runs, so the only
  // place a dead agent can be observed is the terminal run event; the supervisor
  // retries the task on the next agent the router ranked.
  //
  // The retry runs on daemon authority by design: the caller's execution lease
  // has ended by the time a run fails. It is bounded instead by the originating
  // caller's persisted allowed set (agentFallbackPlanForRun), by the owner still
  // holding the runtime, and it gets the same recovery inputs a control-tool
  // spawn of that agent would (controlRunRecovery).
  kernel.subscribe(createAgentFallbackSupervisor({
    planForRun: (runId) => kernel.agentFallbackPlanForRun(runId),
    spawn: (input) => kernel.spawnBackgroundAgent(input),
    recoverRunInput,
    isOwnerActive: (ownerId) => ownerId !== "" && establishedOwnerId() === ownerId,
    // Built when the retry fires, not now: the control context is assigned
    // further down, and the servers belong to the retry's own request id.
    buildMcpServers: (input) => agentControlToolContext
      ? buildControlRunMcpServers(agentControlToolContext, {
          ...input,
          screenContext: true,
          executionRole: "leaf",
        })
      : undefined,
    log: logErr,
  }));
  runtimeKernel = kernel;
  let piMonoClasses: typeof import("./adapters/pi-mono.js") | undefined;
  const piMonoAdapters = new Set<import("./adapters/pi-mono.js").PiMonoAdapter>();
  const localAcpAdapters = new Set<RuntimeAdapter>();
  const stopLocalAcpAdapters = async (): Promise<void> => {
    await Promise.all([...localAcpAdapters].map((adapter) => adapter.stop()));
  };
  const ensurePiMonoAdapter = async (): Promise<boolean> => {
    if (process.env.OMI_MODEL_CREDENTIALS !== "on_demand") return false;
    piMonoClasses ??= await import("./adapters/pi-mono.js");
    if (!registry.has("pi-mono")) {
      registry.register("pi-mono", () => {
        const harness = new piMonoClasses!.PiMonoAdapter({
          omiApiBaseUrl: process.env.OMI_API_BASE_URL,
          onDisposed: () => piMonoAdapters.delete(harness),
        });
        piMonoAdapters.add(harness);
        return new piMonoClasses!.PiMonoRuntimeAdapter(harness);
      }, configuredPiMonoMaxWorkers());
      logErr(`Pi-mono adapter registered (maxWorkers=${configuredPiMonoMaxWorkers()})`);
    }
    return true;
  };

  const piMonoAvailable = await ensurePiMonoAdapter();
  const ensureHermesAdapter = async (): Promise<boolean> => {
    return ensureRegisteredAdapter(registry, "hermes", {
      log: logErr,
      maxWorkers: 1,
      onCreate: (adapter) => localAcpAdapters.add(adapter),
    });
  };
  const ensureOpenClawAdapter = async (): Promise<boolean> => {
    return ensureRegisteredAdapter(registry, "openclaw", {
      log: logErr,
      maxWorkers: configuredPiMonoMaxWorkers(),
      onCreate: (adapter) => localAcpAdapters.add(adapter),
    });
  };
  const ensureCodexAdapter = async (): Promise<boolean> => {
    return ensureRegisteredAdapter(registry, "codex", {
      log: logErr,
      maxWorkers: 1,
      onCreate: (adapter) => localAcpAdapters.add(adapter),
    });
  };
  const hermesAvailable = await ensureHermesAdapter();
  const openClawAvailable = await ensureOpenClawAdapter();
  const codexAvailable = await ensureCodexAdapter();
  if (!piMonoAvailable && defaultAdapterId === "pi-mono" && process.env.OMI_AGENT_ALLOW_CONTROL_ONLY !== "1") {
    const msg = "pi-mono mode requires on-demand model credentials; refusing to start";
    logErr(msg);
    send({ type: "error", message: msg });
    process.exit(1);
  } else if (!piMonoAvailable && defaultAdapterId === "pi-mono") {
    logErr("Pi-mono adapter unavailable; starting the non-production control-only runtime");
  }
  if (!hermesAvailable && defaultAdapterId === "hermes") {
    const msg = adapterActivationError("hermes") ?? "Hermes adapter is unavailable.";
    logErr(msg);
    send({ type: "error", message: msg });
    process.exit(1);
  }
  if (!openClawAvailable && defaultAdapterId === "openclaw") {
    const msg = adapterActivationError("openclaw") ?? "OpenClaw adapter is unavailable.";
    logErr(msg);
    send({ type: "error", message: msg });
    process.exit(1);
  }
  if (!codexAvailable && defaultAdapterId === "codex") {
    const msg = adapterActivationError("codex") ?? "Codex adapter is unavailable.";
    logErr(msg);
    send({ type: "error", message: msg });
    process.exit(1);
  }
  agentControlToolContext = {
    kernel,
    defaultAdapterId,
    providerBoundary: providerBoundaryForAdapter(defaultAdapterId),
    executionRole: "coordinator",
    getOwnerId: establishedOwnerId,
    buildMcpServers,
    recoverRunInput,
  };
  const transport = new JsonlTransport({
    kernel,
    send,
    log: logErr,
    defaultAdapterId,
    buildMcpServers,
    isRecoverableError: (error, adapterId) => adapterId === "acp" && isAcpProviderAuthFailure(error),
    onRecoverableError: async (_error, adapterId) => {
      if (adapterId !== "acp") return;
      signalProviderAuthRequired();
    },
    maxRecoverableRetries: 2,
    activeOwnerId: establishedOwnerId,
  });
  const revokeOwnerRuntimeWork = (
    ownerId: string,
    reason: "owner_changed" | "owner_state_cleared",
  ): { errors: unknown[]; revokedRunIds: string[] } => {
    const errors: unknown[] = [];
    let revokedRunIds: string[] = [];
    const attempt = (work: () => void): void => {
      try {
        work();
      } catch (error) {
        errors.push(error);
      }
    };
    attempt(() => { directControlExecutions.abortOwner(ownerId, reason); });
    attempt(() => { revokedRunIds = transport.revokeOwner(ownerId, reason); });
    attempt(() => { kernel.revokeRunToolCapabilitiesForOwner(ownerId, "owner_changed"); });
    attempt(() => {
      rejectPendingToolCallsForOwner(
        ownerId,
        reason,
        reason === "owner_changed"
          ? "Active owner changed during tool execution"
          : "Owner runtime state was cleared during tool execution",
      );
    });
    return { errors, revokedRunIds };
  };
  const throwOwnerRevocationErrors = (errors: readonly unknown[]): void => {
    if (errors.length === 0) return;
    const first = errors[0];
    throw new Error(
      `Owner runtime revocation failed at ${errors.length} boundary(s): ${first instanceof Error ? first.message : String(first)}`,
      { cause: first },
    );
  };
  const terminalizeAndClearOwnerRuntime = (
    ownerId: string,
    reason: "owner_changed" | "owner_state_cleared",
  ): OwnerRuntimeRevocationReceipt => {
    lastOwnerRuntimeRevocation = null;
    const revocation = revokeOwnerRuntimeWork(ownerId, reason);
    let result: ReturnType<AgentRuntimeKernel["clearOwnerState"]> | undefined;
    try {
      result = kernel.clearOwnerState(ownerId);
    } catch (error) {
      revocation.errors.push(error);
    }
    throwOwnerRevocationErrors(revocation.errors);
    const receipt = {
      ownerId,
      revokedRunIds: revocation.revokedRunIds,
      invalidatedBindingIds: result!.invalidatedBindingIds,
    };
    lastOwnerRuntimeRevocation = receipt;
    return receipt;
  };
  const preferenceForOwner = (ownerId: string) => kernel.defaultExecutionProfilePreference(ownerId)
    ?? kernel.configureDefaultExecutionProfile({
      ownerId,
      adapterId: defaultAdapterId,
      modelProfile: defaultAdapterId === "pi-mono"
        ? "omi-sonnet"
        : defaultAdapterId === "acp" ? "claude-sonnet-4-6" : null,
      workingDirectory: agentArtifactsDir(),
    });
  const resolveJournalSurface = (input: {
    ownerId: string;
    surfaceKind: string;
    externalRefKind: string;
    externalRefId: string;
  }) => {
    const preference = preferenceForOwner(input.ownerId);
    return kernel.resolveSurfaceSession({
      ownerId: input.ownerId,
      surfaceRef: {
        surfaceKind: input.surfaceKind,
        externalRefKind: input.externalRefKind,
        externalRefId: input.externalRefId,
      },
      defaultAdapterId: preference.adapterId,
      providerBoundary: providerBoundaryForAdapter(preference.adapterId),
      modelProfile: preference.modelProfile,
      defaultCwd: preference.workingDirectory,
      executionRole: executionRoleForSurface(input),
    });
  };
  const journalTurnProjection = (turn: ConversationTurn) => ({ ...turn });
  const sendBackendReconcile = (request: ReturnType<typeof beginBackendReconcilesForOwner>[number]) => {
    send({
      type: "journal_backend_reconcile",
      requestId: request.reconcileId,
      clientId: "kernel-journal",
      ...request,
    });
  };
  const triggerBackendReconcile = (input: { ownerId: string; conversationId?: string }) => {
    for (const reconcile of beginBackendReconcilesForOwner(store, {
      ownerId: input.ownerId,
      conversationId: input.conversationId,
      limit: input.conversationId ? 1 : 5,
    })) {
      sendBackendReconcile(reconcile);
    }
  };
  let pumpingJournalOutbox = false;
  // Returns true when the pump ran (or was safely skipped) without throwing, so
  // the timer can back off while it keeps failing instead of hot-looping.
  const pumpJournalOutbox = (): boolean => {
    if (!ownerAuthorityEstablished || pumpingJournalOutbox) return true;
    pumpingJournalOutbox = true;
    try {
      const activeOwnerId = currentOwnerId;
      pumpJournalOutboxDeliveries({
        store,
        ownerId: activeOwnerId,
        hasChatFirstMainCapability: kernel.hasChatFirstMainCapability(activeOwnerId),
        send,
        onQuarantine: (turnId) =>
          logErr(`Journal outbox parked turn ${turnId}: canonical payload hash mismatch (not re-delivered)`),
      });
      return true;
    } catch (error) {
      logErr(`Journal outbox pump failed: ${error}`);
      return false;
    } finally {
      pumpingJournalOutbox = false;
    }
  };
  // Self-rescheduling timer with exponential backoff: a poisoned outbox row can
  // make the pump throw indefinitely, so a fixed interval would re-throw every
  // second forever. Back off on consecutive failures (capped at ~1/min) and snap
  // back to base cadence the moment a pump completes cleanly.
  let journalPumpTimer: ReturnType<typeof setTimeout> | undefined;
  let journalPumpFailureStreak = 0;
  const scheduleJournalPumpTick = (delayMs: number): void => {
    journalPumpTimer = setTimeout(runJournalPumpTick, delayMs);
    journalPumpTimer.unref();
  };
  const runJournalPumpTick = (): void => {
    const clean = pumpJournalOutbox();
    if (clean) {
      if (journalPumpFailureStreak > 0) {
        logErr(`Journal outbox pump recovered after ${journalPumpFailureStreak} consecutive failure(s)`);
        journalPumpFailureStreak = 0;
      }
    } else {
      journalPumpFailureStreak += 1;
    }
    scheduleJournalPumpTick(nextJournalPumpDelayMs(journalPumpFailureStreak));
  };
  scheduleJournalPumpTick(nextJournalPumpDelayMs(0));
  // 3. Signal readiness
  send({
    type: "init",
    sessionId: "",
    agentControlTools: SWIFT_ADVERTISED_AGENT_CONTROL_TOOL_NAMES,
    runtimeVersion: packageMetadata.version,
    runtimeCapabilities: [...RUNTIME_CAPABILITIES],
    runtimeAdapterIds: registry.adapterIds(),
  });
  logErr("Agent runtime bridge started, waiting for queries...");

  // 4. Read JSON lines from Swift
  const rl = createInterface({ input: process.stdin, terminal: false });

  rl.on("line", async (line: string) => {
    if (!line.trim()) return;

    let msg: InboundMessage;
    try {
      msg = JSON.parse(line) as InboundMessage;
    } catch {
      logErr(`Invalid JSON: ${line}`);
      return;
    }

    try {
      switch (msg.type) {
      case "query":
        (async () => {
          const query = msg as QueryMessage;
          if (!query.clientId?.trim()) {
            throw new Error("query requires clientId");
          }
          if (!query.requestId?.trim()) {
            throw new Error("query requires requestId");
          }
          const queryOwnerId = resolveActiveOwner(query.ownerId);
          query.ownerId = queryOwnerId;
          query.requestId = query.requestId.trim();
          const adapterId = kernel.sessionExecutionProfile(query.sessionId, queryOwnerId).adapterId;
          if (adapterId === "acp") {
            await startAcpProcess();
            await initializeAcp();
          } else if (adapterId === "pi-mono") {
            if (!(await ensurePiMonoAdapter())) {
              throw new Error(adapterActivationError("pi-mono"));
            }
          } else if (adapterId === "hermes") {
            if (!(await ensureHermesAdapter())) {
              throw new Error(adapterActivationError("hermes"));
            }
          } else if (adapterId === "openclaw") {
            if (!(await ensureOpenClawAdapter())) {
              throw new Error(adapterActivationError("openclaw"));
            }
          }
          await transport.handleQuery(query);
        })().catch((err) => {
          const diagnostic = unexpectedQueryErrorDiagnostic(err);
          if (diagnostic) logErr(diagnostic);
          const query = msg as QueryMessage;
          const envelope = runtimeErrorEnvelope(err);
          send({
            type: "error",
            message: envelope.message,
            failure: envelope.failure,
            protocolVersion: PROTOCOL_VERSION,
            requestId: query.requestId,
            clientId: query.clientId,
          });
        });
        break;

      case "warmup": {
        const wm = msg as WarmupMessage;
        wm.ownerId = resolveActiveOwner(wm.ownerId);
        transport.handleWarmup(wm);
        break;
      }

      case "configure_default_execution_profile": {
        const config = msg as ConfigureDefaultExecutionProfileMessage;
        const ownerId = resolveActiveOwner(config.ownerId);
        const preference = kernel.configureDefaultExecutionProfile({
          ownerId,
          adapterId: config.adapterId,
          modelProfile: config.modelProfile,
          workingDirectory: config.workingDirectory,
          expectedPreferenceGeneration: config.expectedPreferenceGeneration,
        });
        send({
          type: "default_execution_profile_configured",
          protocolVersion: config.protocolVersion,
          requestId: config.requestId,
          clientId: config.clientId,
          preferenceGeneration: preference.generation,
          adapterId: preference.adapterId,
          credentialScope: preference.credentialScope,
          modelProfile: preference.modelProfile,
          workingDirectory: preference.workingDirectory,
          appliesTo: "new_sessions",
        });
        break;
      }

      case "resolve_surface_session": {
        const resolve = msg as ResolveSurfaceSessionMessage;
        const ownerId = resolveActiveOwner(resolve.ownerId);
        const existing = store.getOptionalRow(
          `SELECT agent_session_id FROM surface_conversations
           WHERE owner_id = ? AND surface_kind = ? AND external_ref_kind = ? AND external_ref_id = ?`,
          [ownerId, resolve.surfaceKind, resolve.externalRefKind, resolve.externalRefId],
        );
        const preference = kernel.defaultExecutionProfilePreference(ownerId)
          ?? kernel.configureDefaultExecutionProfile({
            ownerId,
            adapterId: defaultAdapterId,
            modelProfile: defaultAdapterId === "pi-mono"
              ? "omi-sonnet"
              : defaultAdapterId === "acp" ? "claude-sonnet-4-6" : null,
            workingDirectory: agentArtifactsDir(),
          });
        const creationProfile = existing ? undefined : resolve.creationProfile;
        if (creationProfile) {
          if (!isProductionAdapterId(creationProfile.adapterId)) {
            throw new Error(`Unknown production adapter ${creationProfile.adapterId}`);
          }
          if (!kernel.isAdapterRegistered(creationProfile.adapterId)) {
            throw new Error(`Requested creation adapter is unavailable: ${creationProfile.adapterId}`);
          }
          if (!creationProfile.workingDirectory.trim()) {
            throw new Error("Session creation profile requires workingDirectory");
          }
        }
        const selectedProfile = creationProfile ?? preference;
        const chatFirstCapability = resolve.chatFirstCapability;
        if (chatFirstCapability !== undefined) {
          if (
            typeof chatFirstCapability.chatFirstUi !== "boolean"
            || !Number.isSafeInteger(chatFirstCapability.controlGeneration)
            || chatFirstCapability.controlGeneration < 0
          ) {
            throw new Error("Invalid chat-first capability projection");
          }
          if (resolve.surfaceKind !== "main_chat" && chatFirstCapability.chatFirstUi) {
            throw new Error("Chat-first capability may only be projected to main_chat");
          }
        }
        const resolved = kernel.resolveSurfaceSession({
          ownerId,
          surfaceRef: {
            surfaceKind: resolve.surfaceKind,
            externalRefKind: resolve.externalRefKind,
            externalRefId: resolve.externalRefId,
          },
          defaultAdapterId: selectedProfile.adapterId,
          providerBoundary: providerBoundaryForAdapter(selectedProfile.adapterId),
          modelProfile: selectedProfile.modelProfile,
          defaultCwd: selectedProfile.workingDirectory,
          executionRole: executionRoleForSurface(resolve),
          title: resolve.title ?? null,
          chatFirstCapability,
        });
        const profile = kernel.sessionExecutionProfile(resolved.agentSessionId, ownerId);
        send({
          type: "surface_session_resolved",
          protocolVersion: resolve.protocolVersion,
          requestId: resolve.requestId,
          clientId: resolve.clientId,
          created: !existing,
          conversationId: resolved.conversationId,
          sessionId: resolved.agentSessionId,
          profile: {
            profileGeneration: profile.generation,
            adapterId: profile.adapterId,
            credentialScope: profile.credentialScope,
            modelProfile: profile.modelProfile,
            workingDirectory: profile.workingDirectory,
            executionRole: profile.executionRole,
          },
        });
        if (resolve.surfaceKind === "main_chat") {
          triggerBackendReconcile({ ownerId, conversationId: resolved.conversationId });
        }
        break;
      }

      case "migrate_session_execution_profile": {
        const migrate = msg as MigrateSessionExecutionProfileMessage;
        const ownerId = resolveActiveOwner(migrate.ownerId);
        const result = kernel.migrateSessionExecutionProfile({
          sessionId: migrate.sessionId,
          ownerId,
          expectedProfileGeneration: migrate.expectedProfileGeneration,
          adapterId: migrate.adapterId,
          modelProfile: migrate.modelProfile,
          workingDirectory: migrate.workingDirectory,
          reason: migrate.reason,
        });
        send({
          type: "session_execution_profile_migrated",
          protocolVersion: migrate.protocolVersion,
          requestId: migrate.requestId,
          clientId: migrate.clientId,
          sessionId: migrate.sessionId,
          previousProfileGeneration: result.previous.generation,
          profile: {
            profileGeneration: result.profile.generation,
            adapterId: result.profile.adapterId,
            credentialScope: result.profile.credentialScope,
            modelProfile: result.profile.modelProfile,
            workingDirectory: result.profile.workingDirectory,
            executionRole: result.profile.executionRole,
          },
          staleBindingIds: result.staleBindingIds,
        });
        break;
      }

      case "context_source_update": {
        const update = msg as ContextSourceUpdateMessage;
        const ownerId = resolveActiveOwner(update.ownerId);
        const result = kernel.updateContextSource({
          ownerId,
          sessionId: update.sessionId,
          surfaceKind: update.surfaceKind,
          source: update.source,
          sourceRevision: update.sourceRevision,
          outcome: update.outcome,
          capturedAtMs: update.capturedAtMs,
          expiresAtMs: update.expiresAtMs,
          payload: update.payload,
        });
        send({
          type: "context_source_updated",
          protocolVersion: update.protocolVersion,
          requestId: update.requestId,
          clientId: update.clientId,
          sessionId: update.sessionId,
          source: update.source,
          sourceRevision: update.sourceRevision,
          changed: result.changed,
          snapshotVersion: result.snapshot.version,
          snapshotGeneration: result.snapshot.snapshotGeneration,
          rendererFingerprint: result.snapshot.rendererFingerprint,
          capabilityVersion: result.snapshot.capabilityVersion,
        });
        break;
      }

      case "get_context_snapshot": {
        const ownerId = resolveActiveOwner(msg.ownerId);
        send({
          type: "context_snapshot",
          protocolVersion: msg.protocolVersion,
          requestId: msg.requestId,
          clientId: msg.clientId,
          snapshot: kernel.contextSnapshot(msg.sessionId, ownerId, msg.surfaceKind),
        });
        break;
      }

      case "chat_first_harness_executor_begin": {
        const request = msg as ChatFirstHarnessExecutorBeginMessage;
        const requestId = request.requestId?.trim();
        const clientId = request.clientId?.trim();
        try {
          if (!isLocalChatFirstExecutorHarnessEnabled()) {
            throw new Error("Chat-first executor harness is available only to local/offline debug runtime");
          }
          if (!requestId || !clientId) {
            throw new Error("Chat-first executor harness requires requestId and clientId");
          }
          if (!isBoundedChatFirstHarnessInput(request.input)) {
            throw new Error("Chat-first executor harness accepts only the static fixture task card");
          }
          const ownerId = resolveActiveOwner(request.ownerId);
          const authorized = kernel.beginChatFirstHarnessExecutor({
            ownerId,
            sessionId: request.sessionId,
            producingTurnId: request.producingTurnId,
            controlGeneration: request.controlGeneration,
            clientId,
            requestId,
            toolInput: request.input,
          });
          registerPendingChatFirstHarnessExecutor({ requestId, clientId, invocation: authorized });
          send({
            type: "authorized_tool_execution",
            invocationId: authorized.invocationId,
            ownerId: authorized.ownerId,
            sessionId: authorized.sessionId,
            runId: authorized.runId,
            attemptId: authorized.attemptId,
            profileGeneration: authorized.profileGeneration,
            manifestVersion: authorized.manifestVersion,
            manifestDigest: authorized.manifestDigest,
            daemonBootEpoch: authorized.daemonBootEpoch,
            executionGeneration: authorized.executionGeneration,
            capabilityRef: authorized.capabilityRef,
            toolName: authorized.canonicalToolName,
            input: request.input,
            inputHash: authorized.inputHash,
            effectClass: authorized.effectClass,
            retryPolicy: authorized.retryPolicy,
            surfaceKind: authorized.surfaceKind,
            externalRefKind: authorized.externalRefKind,
            externalRefId: authorized.externalRefId,
            originatingUserText: authorized.originatingUserText,
            precedingAssistantText: authorized.precedingAssistantText,
            runMode: authorized.runMode,
            chatMode: authorized.chatMode,
            ...(authorized.chatFirstControlGeneration !== null
              ? { chatFirstControlGeneration: authorized.chatFirstControlGeneration }
              : {}),
          });
        } catch (error) {
          send({
            type: "chat_first_harness_executor_result",
            requestId: requestId ?? "",
            clientId: clientId ?? "",
            ownerId: request.ownerId ?? "",
            sessionId: request.sessionId ?? "",
            runId: "",
            attemptId: "",
            ok: false,
            executorInvoked: false,
            validated: false,
            journalBlockRendered: false,
            error: externalAuthorityError(error, "chat_first_e2e_executor_rejected"),
          });
        }
        break;
      }

      case "authorized_tool_execution_result":
        resolveToolCall(msg);
        break;

      case "external_surface_run_begin": {
        const request = msg as ExternalSurfaceRunBeginMessage;
        const requestId = request.requestId?.trim();
        const clientId = request.clientId?.trim();
        try {
          if (!requestId || !clientId) throw new Error("External surface begin requires requestId and clientId");
          const ownerId = resolveActiveOwner(request.ownerId);
          const result = kernel.beginExternalSurfaceRun({
            ownerId,
            sessionId: request.sessionId,
            turnId: request.turnId,
            prompt: request.prompt,
            promptIsSynthetic: request.promptIsSynthetic === true,
            mode: request.mode,
            clientId,
            requestId,
          });
          send({
            type: "external_surface_run_begin_result",
            requestId,
            clientId,
            ownerId,
            sessionId: result.sessionId,
            surfaceKind: result.surfaceKind,
            turnId: result.turnId,
            ok: true,
            runId: result.runId,
            attemptId: result.attemptId,
            duplicate: result.duplicate,
          });
        } catch (error) {
          send({
            type: "external_surface_run_begin_result",
            requestId,
            clientId,
            ownerId: request.ownerId ?? "",
            sessionId: request.sessionId ?? "",
            turnId: request.turnId ?? "",
            ok: false,
            error: externalAuthorityError(error, "external_run_begin_rejected"),
          });
        }
        break;
      }

      case "external_surface_tool_invoke": {
        const request = msg as ExternalSurfaceToolInvokeMessage;
        const requestId = request.requestId?.trim();
        const clientId = request.clientId?.trim();
        try {
          if (!requestId || !clientId) throw new Error("External tool invocation requires requestId and clientId");
          const ownerId = resolveActiveOwner(request.ownerId);
          if (!request.input || typeof request.input !== "object" || Array.isArray(request.input)) {
            throw new Error("External tool invocation input must be an object");
          }
          const routed = kernel.routeExternalSurfaceToolInvocation({
            ownerId,
            sessionId: request.sessionId,
            runId: request.runId,
            attemptId: request.attemptId,
            invocationId: request.invocationId,
            toolName: request.toolName,
            toolInput: request.input,
          });
          const authorized = kernel.authorizeExternalSurfaceToolInvocation({
            ownerId,
            sessionId: request.sessionId,
            runId: request.runId,
            attemptId: request.attemptId,
            invocationId: request.invocationId,
            toolName: routed.toolName,
            toolInput: routed.toolInput,
            activeOwnerId: currentOwnerId,
          });
          if (isAgentControlToolName(authorized.canonicalToolName)) {
            kernel.markRunToolInvocationDispatched(authorized);
            const spawnDescriptor = routed.toolName === "spawn_agent"
              ? parseAgentSpawnProducerJournalDescriptor(
                  ((routed.toolInput.metadata as Record<string, unknown> | undefined) ?? {}).producerJournal,
                )
              : undefined;
            let result: string;
            let outcome: "succeeded" | "failed" = "succeeded";
            let executionLease: RunToolExecutionLease | undefined;
            try {
              executionLease = kernel.acquireRunToolExecutionLease(authorized, establishedOwnerId);
              if (!agentControlToolContext) throw new Error("Agent runtime kernel is not ready");
              const activeSession = requireControlSessionPolicy(authorized.sessionId, authorized.ownerId);
              result = await handleAgentControlToolCall(
                {
                  ...agentControlToolContext,
                  callerSessionId: authorized.sessionId,
                  executionRole: activeSession.executionRole,
                  providerBoundary: activeSession.providerBoundary,
                  defaultAdapterId: activeSession.defaultAdapterId,
                  authorizedProducerJournal: spawnDescriptor,
                  authorizedCallerRunId: routed.toolName === "spawn_agent" ? request.runId : undefined,
                  authorizedToolInvocation: {
                    invocationId: authorized.invocationId,
                    runId: authorized.runId,
                    attemptId: authorized.attemptId,
                    toolName: authorized.canonicalToolName,
                    surfaceKind: authorized.surfaceKind,
                    purpose: authorized.originatingUserText,
                  },
                  getOwnerId: establishedOwnerId,
                  executionLease,
                },
                authorized.canonicalToolName,
                routed.toolInput,
              );
              outcome = controlToolInvocationOutcome(result);
            } catch (error) {
              outcome = "failed";
              const authorityError = externalAuthorityError(error, "control_tool_failed");
              result = relayError(
                authorityError.code,
                authorityError.message,
              );
            }
            executionLease?.release();
            if (outcome === "succeeded" && spawnDescriptor) {
              result = compactRealtimeSpawnToolResult(result, spawnDescriptor);
              // A parent journal acknowledgement without a durable child
              // receipt is an external-spawn failure, not a successful tool
              // invocation. Keep the control ledger aligned with the exact
              // compact semantic result we return to Swift/provider.
              outcome = controlToolInvocationOutcome(result);
            }
            const finalizedResult = finalizeRelayResult(requestId, result, authorized, outcome);
            const finalizedOutcome = controlToolInvocationOutcome(finalizedResult);
            kernel.completeRunToolInvocation({
              invocationId: authorized.invocationId,
              ownerId: authorized.ownerId,
              sessionId: authorized.sessionId,
              runId: authorized.runId,
              attemptId: authorized.attemptId,
              profileGeneration: authorized.profileGeneration,
              manifestVersion: authorized.manifestVersion,
              manifestDigest: authorized.manifestDigest,
              daemonBootEpoch: authorized.daemonBootEpoch,
              executionGeneration: authorized.executionGeneration,
              inputHash: authorized.inputHash,
              capabilityRef: authorized.capabilityRef,
              activeOwnerId: currentOwnerId,
              outcome: finalizedOutcome,
              result: finalizedResult,
            });
            send({
              type: "external_surface_tool_result",
              requestId,
              clientId,
              ownerId: authorized.ownerId,
              sessionId: authorized.sessionId,
              runId: authorized.runId,
              attemptId: authorized.attemptId,
              invocationId: authorized.invocationId,
              // `ok` means the correlated external protocol request was
              // processed. A failed tool result is carried in its canonical
              // envelope so Swift can return it to the provider unchanged.
              ok: true,
              result: finalizedResult,
            });
            break;
          }

          if (
            authorized.canonicalToolName === "read_conversation_evidence" ||
            authorized.canonicalToolName === "search_conversation_evidence"
          ) {
            kernel.markRunToolInvocationDispatched(authorized);
            let result: string;
            let outcome: "succeeded" | "failed" = "succeeded";
            try {
              const value = authorized.canonicalToolName === "read_conversation_evidence"
                ? kernel.readAuthorizedConversationEvidence({
                  invocation: authorized,
                  toolInput: routed.toolInput,
                  activeOwnerId: establishedOwnerId,
                })
                : kernel.searchAuthorizedConversationEvidence({
                  invocation: authorized,
                  toolInput: routed.toolInput,
                  activeOwnerId: establishedOwnerId,
                });
              result = JSON.stringify(value);
            } catch {
              outcome = "failed";
              const failure = journalLocalReadToolRelayFailure(authorized.canonicalToolName);
              result = relayError(failure.code, failure.message);
            }
            const finalizedResult = finalizeRelayResult(requestId, result, authorized, outcome);
            const finalizedOutcome = controlToolInvocationOutcome(finalizedResult);
            kernel.completeRunToolInvocation({
              invocationId: authorized.invocationId,
              ownerId: authorized.ownerId,
              sessionId: authorized.sessionId,
              runId: authorized.runId,
              attemptId: authorized.attemptId,
              profileGeneration: authorized.profileGeneration,
              manifestVersion: authorized.manifestVersion,
              manifestDigest: authorized.manifestDigest,
              daemonBootEpoch: authorized.daemonBootEpoch,
              executionGeneration: authorized.executionGeneration,
              inputHash: authorized.inputHash,
              capabilityRef: authorized.capabilityRef,
              activeOwnerId: currentOwnerId,
              outcome: finalizedOutcome,
              result: finalizedResult,
            });
            send({
              type: "external_surface_tool_result",
              requestId,
              clientId,
              ownerId: authorized.ownerId,
              sessionId: authorized.sessionId,
              runId: authorized.runId,
              attemptId: authorized.attemptId,
              invocationId: authorized.invocationId,
              ok: true,
              result: finalizedResult,
            });
            break;
          }

          kernel.markRunToolInvocationDispatched(authorized);
          registerPendingExternalToolCall(request, authorized);
          send({
            type: "authorized_tool_execution",
            invocationId: authorized.invocationId,
            ownerId: authorized.ownerId,
            sessionId: authorized.sessionId,
            runId: authorized.runId,
            attemptId: authorized.attemptId,
            profileGeneration: authorized.profileGeneration,
            manifestVersion: authorized.manifestVersion,
            manifestDigest: authorized.manifestDigest,
            daemonBootEpoch: authorized.daemonBootEpoch,
            executionGeneration: authorized.executionGeneration,
            capabilityRef: authorized.capabilityRef,
            toolName: authorized.canonicalToolName,
            input: routed.toolInput,
            inputHash: authorized.inputHash,
            effectClass: authorized.effectClass,
            retryPolicy: authorized.retryPolicy,
            surfaceKind: authorized.surfaceKind,
            externalRefKind: authorized.externalRefKind,
            externalRefId: authorized.externalRefId,
            originatingUserText: authorized.originatingUserText,
            precedingAssistantText: authorized.precedingAssistantText,
            runMode: authorized.runMode,
            chatMode: authorized.chatMode,
            ...(authorized.chatFirstControlGeneration !== null
              ? { chatFirstControlGeneration: authorized.chatFirstControlGeneration }
              : {}),
            ...(routed.recoveredFromDelegation
              ? { policyRecovery: "permission_delegation_to_native" as const }
              : {}),
          });
        } catch (error) {
          send({
            type: "external_surface_tool_result",
            requestId,
            clientId,
            ownerId: request.ownerId ?? "",
            sessionId: request.sessionId ?? "",
            runId: request.runId ?? "",
            attemptId: request.attemptId ?? "",
            invocationId: request.invocationId ?? "",
            ok: false,
            error: externalAuthorityError(error, "external_tool_rejected"),
          });
        }
        break;
      }

      case "external_surface_run_complete": {
        const request = msg as ExternalSurfaceRunCompleteMessage;
        const requestId = request.requestId?.trim();
        const clientId = request.clientId?.trim();
        try {
          if (!requestId || !clientId) throw new Error("External surface completion requires requestId and clientId");
          const ownerId = resolveActiveOwner(request.ownerId);
          if (request.terminalStatus === "failed" || request.terminalStatus === "cancelled") {
            cancelPendingExternalToolCallsForAttempt({
              ownerId,
              runId: request.runId,
              attemptId: request.attemptId,
              errorCode: "external_run_terminal",
            });
          }
          const result = kernel.completeExternalSurfaceRun({
            ownerId,
            sessionId: request.sessionId,
            runId: request.runId,
            attemptId: request.attemptId,
            terminalStatus: request.terminalStatus,
            finalText: request.finalText,
            errorCode: request.errorCode,
          });
          send({
            type: "external_surface_run_complete_result",
            requestId,
            clientId,
            ownerId,
            sessionId: result.sessionId,
            runId: result.runId,
            attemptId: result.attemptId,
            ok: true,
            terminalStatus: result.terminalStatus,
            duplicate: result.duplicate,
            finalTextPersisted: result.finalTextPersisted,
            journalMaterialized: result.journalMaterialized,
          });
          for (const change of result.journalChanges) {
            const range = listJournalTurns(store, {
              ownerId: change.ownerId,
              conversationId: change.conversationId,
              afterTurnSeq: Math.max(0, change.turn.turnSeq - 1),
              limit: 1,
            });
            send({
              type: "journal_turn_changed",
              ownerId: change.ownerId,
              conversationGeneration: range.generation,
              generationBaseTurnSeq: range.generationBaseTurnSeq,
              surfaceKind: change.surfaceKind,
              externalRefKind: change.externalRefKind,
              externalRefId: change.externalRefId,
              turn: journalTurnProjection(change.turn),
            });
          }
          if (result.journalChanges.length > 0) pumpJournalOutbox();
        } catch (error) {
          send({
            type: "external_surface_run_complete_result",
            requestId,
            clientId,
            ownerId: request.ownerId ?? "",
            sessionId: request.sessionId ?? "",
            runId: request.runId ?? "",
            attemptId: request.attemptId ?? "",
            ok: false,
            error: externalAuthorityError(error, "external_run_complete_rejected"),
          });
        }
        break;
      }

      case "journal_record_turn": {
        const request = msg as JournalRecordTurnMessage;
        const ownerId = resolveActiveOwner(request.ownerId);
        const resolved = resolveJournalSurface({
          ownerId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
        });
        const turn = request.turn ?? {};
        assertPublicJournalRecordAuthority(turn);
        const result = recordJournalTurn(store, {
          ownerId,
          conversationId: resolved.conversationId,
          turnId: typeof turn.turnId === "string" ? turn.turnId : undefined,
          producerId: typeof turn.producerId === "string" ? turn.producerId : undefined,
          role: turn.role === "assistant" ? "assistant" : "user",
          surfaceKind: request.surfaceKind,
          origin: journalOrigin(turn.origin ?? "typed_chat"),
          status: (typeof turn.status === "string" ? turn.status : "pending") as ConversationTurnStatus,
          content: typeof turn.content === "string" ? turn.content : "",
          contentBlocks: Array.isArray(turn.contentBlocks)
            ? turn.contentBlocks as ConversationContentBlock[]
            : [],
          resources: Array.isArray(turn.resources) ? turn.resources as ConversationResource[] : [],
          metadataJson: typeof turn.metadataJson === "string" ? turn.metadataJson : "{}",
          createdAtMs: typeof turn.createdAtMs === "number" ? turn.createdAtMs : undefined,
        });
        const range = listJournalTurns(store, {
          ownerId,
          conversationId: resolved.conversationId,
          afterTurnSeq: Math.max(0, result.turn.turnSeq - 1),
          limit: 1,
        });
        send({
          type: "journal_operation_result",
          protocolVersion: request.protocolVersion,
          requestId: request.requestId,
          clientId: request.clientId,
          operation: "record",
          conversationId: resolved.conversationId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
          turn: journalTurnProjection(result.turn),
          turns: [],
          clearedCount: 0,
          highWaterTurnSeq: range.highWaterTurnSeq,
          generationBaseTurnSeq: range.generationBaseTurnSeq,
          conversationGeneration: range.generation,
        });
        if (result.created) {
          send({
            type: "journal_turn_changed",
            ownerId,
            conversationGeneration: range.generation,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
            turn: journalTurnProjection(result.turn),
          });
        }
        pumpJournalOutbox();
        break;
      }

      case "journal_record_exchange": {
        const request = msg as JournalRecordExchangeMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          const resolved = resolveJournalSurface({
            ownerId,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
          });
          const turns = Array.isArray(request.turns) ? request.turns : [];
          turns.forEach(assertPublicJournalRecordAuthority);
          const result = recordJournalExchange(store, {
            ownerId,
            conversationId: resolved.conversationId,
            turns: turns.map((turn) => ({
              turnId: typeof turn.turnId === "string" ? turn.turnId : undefined,
              producerId: typeof turn.producerId === "string" ? turn.producerId : undefined,
              role: turn.role === "assistant" ? "assistant" as const : "user" as const,
              surfaceKind: request.surfaceKind,
              origin: journalOrigin(turn.origin ?? "typed_chat"),
              status: (typeof turn.status === "string" ? turn.status : "pending") as ConversationTurnStatus,
              content: typeof turn.content === "string" ? turn.content : "",
              contentBlocks: Array.isArray(turn.contentBlocks)
                ? turn.contentBlocks as ConversationContentBlock[]
                : [],
              resources: Array.isArray(turn.resources) ? turn.resources as ConversationResource[] : [],
              metadataJson: typeof turn.metadataJson === "string" ? turn.metadataJson : "{}",
              createdAtMs: typeof turn.createdAtMs === "number" ? turn.createdAtMs : undefined,
            })),
          });
          const range = listJournalTurns(store, {
            ownerId,
            conversationId: resolved.conversationId,
            afterTurnSeq: 0,
            limit: 1,
          });
          send({
            type: "journal_operation_result",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            operation: "record_exchange",
            conversationId: resolved.conversationId,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
            turns: result.turns.map(journalTurnProjection),
            clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
          });
          // recordJournalExchange has returned, so its outer transaction is
          // committed before any observer can see either half.
          for (const turn of result.createdTurns) {
            send({
              type: "journal_turn_changed",
              ownerId,
              conversationGeneration: range.generation,
              generationBaseTurnSeq: range.generationBaseTurnSeq,
              surfaceKind: request.surfaceKind,
              externalRefKind: request.externalRefKind,
              externalRefId: request.externalRefId,
              turn: journalTurnProjection(turn),
            });
          }
          pumpJournalOutbox();
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "journal_import_remote_turn": {
        const request = msg as JournalImportRemoteTurnMessage;
        const ownerId = resolveActiveOwner(request.ownerId);
        const resolved = resolveJournalSurface({
          ownerId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
        });
        assertJournalRemoteTurnInput(request.turn);
        const imported = importRemoteJournalTurn(store, {
          ownerId,
          conversationId: resolved.conversationId,
          remoteId: request.turn.remoteId,
          canonicalTurnId: request.turn.canonicalTurnId,
          role: request.turn.role,
          surfaceKind: request.surfaceKind,
          content: request.turn.content,
          contentBlocks: request.turn.contentBlocks as ConversationContentBlock[],
          resources: request.turn.resources as ConversationResource[],
          metadataJson: request.turn.metadataJson,
          createdAtMs: request.turn.createdAtMs,
          source: "legacy_upgrade",
        });
        const range = listJournalTurns(store, {
          ownerId,
          conversationId: resolved.conversationId,
          afterTurnSeq: Math.max(0, imported.turn.turnSeq - 1),
          limit: 1,
        });
        send({
          type: "journal_operation_result",
          protocolVersion: request.protocolVersion,
          requestId: request.requestId,
          clientId: request.clientId,
          operation: "import_remote",
          conversationId: resolved.conversationId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
          turn: journalTurnProjection(imported.turn),
          turns: [],
          clearedCount: 0,
          highWaterTurnSeq: range.highWaterTurnSeq,
          generationBaseTurnSeq: range.generationBaseTurnSeq,
          conversationGeneration: range.generation,
        });
        if (imported.imported) {
          send({
            type: "journal_turn_changed",
            ownerId,
            conversationGeneration: range.generation,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
            turn: journalTurnProjection(imported.turn),
          });
        }
        break;
      }

      case "journal_update_turn": {
        const request = msg as JournalUpdateTurnMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          const resolved = resolveJournalSurface({
            ownerId,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
          });
          const update = request.update ?? {};
          assertPublicJournalUpdateAuthority(update);
          const turnId = typeof update.turnId === "string" ? update.turnId : "";
          const before = store.getRow(
            `SELECT turn_seq, producing_run_id
             FROM conversation_turns WHERE conversation_id = ? AND turn_id = ?`,
            [resolved.conversationId, turnId],
          );
          if (
            before.producing_run_id != null
            && (update.status === "completed" || update.status === "failed")
          ) {
            throw new Error("Runtime-produced journal turns require kernel-authoritative terminalization");
          }
          const parsedUpdate = {
            ownerId,
            conversationId: resolved.conversationId,
            turnId,
            status: typeof update.status === "string" ? update.status as ConversationTurnStatus : undefined,
            content: typeof update.content === "string" ? update.content : undefined,
            replaceContentBlocks: Array.isArray(update.replaceContentBlocks)
              ? update.replaceContentBlocks as ConversationContentBlock[]
              : undefined,
            appendContentBlocks: Array.isArray(update.appendContentBlocks)
              ? update.appendContentBlocks as ConversationContentBlock[]
              : undefined,
            replaceResources: Array.isArray(update.replaceResources)
              ? update.replaceResources as ConversationResource[]
              : undefined,
            appendResources: Array.isArray(update.appendResources)
              ? update.appendResources as ConversationResource[]
              : undefined,
            appendEvidence: Array.isArray(update.appendEvidence)
              ? update.appendEvidence as ConversationEvidence[]
              : undefined,
            metadataJson: typeof update.metadataJson === "string" ? update.metadataJson : undefined,
            terminalRevision: update.terminalRevision === true,
          };
          assertPublicJournalUpdatePolicy(store, parsedUpdate);
          const turn = updateJournalTurn(store, parsedUpdate);
          const range = listJournalTurns(store, {
            ownerId,
            conversationId: resolved.conversationId,
            afterTurnSeq: Math.max(0, turn.turnSeq - 1),
            limit: 1,
          });
          send({
            type: "journal_operation_result",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            operation: "update",
            conversationId: resolved.conversationId,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
            turn: journalTurnProjection(turn),
            turns: [],
            clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
          });
          if (turn.turnSeq !== Number(before.turn_seq)) {
            send({
              type: "journal_turn_changed",
              ownerId,
              conversationGeneration: range.generation,
              generationBaseTurnSeq: range.generationBaseTurnSeq,
              surfaceKind: request.surfaceKind,
              externalRefKind: request.externalRefKind,
              externalRefId: request.externalRefId,
              turn: journalTurnProjection(turn),
            });
          }
          pumpJournalOutbox();
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "append_chat_first_blocks": {
        const request = msg as AppendChatFirstBlocksMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          if (!Array.isArray(request.blocks) || request.blocks.length < 1 || request.blocks.length > 8) {
            throw new Error("Chat-first append requires one to eight blocks");
          }
          if (!Number.isSafeInteger(request.controlGeneration) || request.controlGeneration < 0) {
            throw new Error("Chat-first append requires a valid control generation");
          }
          const capability = kernel.assertLiveRunToolCapability({
            capabilityRef: request.capabilityRef,
            activeOwnerId: ownerId,
          });
          if (
            capability.ownerId !== ownerId
            || capability.sessionId !== request.sessionId
            || capability.runId !== request.runId
            || capability.attemptId !== request.attemptId
            || capability.surfaceKind !== "main_chat"
            || capability.chatFirstUi !== true
            || capability.chatFirstControlGeneration !== request.controlGeneration
            || !capability.allowedToolNames.includes("render_chat_blocks")
          ) {
            throw new Error("Chat-first append capability does not match the producing run");
          }
          const turn = appendChatFirstBlocksToProducingTurn(store, {
            ownerId,
            sessionId: request.sessionId,
            runId: request.runId,
            attemptId: request.attemptId,
            blocks: request.blocks as ConversationContentBlock[],
          });
          const range = listJournalTurns(store, {
            ownerId,
            conversationId: turn.conversationId,
            afterTurnSeq: Math.max(0, turn.turnSeq - 1),
            limit: 1,
          });
          send({
            type: "journal_operation_result",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            operation: "append_chat_first_blocks",
            conversationId: turn.conversationId,
            surfaceKind: "main_chat",
            externalRefKind: capability.externalRefKind ?? "",
            externalRefId: capability.externalRefId ?? "",
            turn: journalTurnProjection(turn),
            turns: [],
            clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
          });
          send({
            type: "journal_turn_changed",
            ownerId,
            conversationGeneration: range.generation,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            surfaceKind: "main_chat",
            externalRefKind: capability.externalRefKind ?? "",
            externalRefId: capability.externalRefId ?? "",
            turn: journalTurnProjection(turn),
          });
          pumpJournalOutbox();
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "append_chat_first_evidence": {
        const request = msg as AppendChatFirstEvidenceMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          if (!request.resource || typeof request.resource !== "object") {
            throw new Error("Chat-first evidence append requires one resource");
          }
          if (!Number.isSafeInteger(request.controlGeneration) || request.controlGeneration < 0) {
            throw new Error("Chat-first evidence append requires a valid control generation");
          }
          const capability = kernel.assertLiveRunToolCapability({
            capabilityRef: request.capabilityRef,
            activeOwnerId: ownerId,
          });
          if (
            capability.ownerId !== ownerId
            || capability.sessionId !== request.sessionId
            || capability.runId !== request.runId
            || capability.attemptId !== request.attemptId
            || capability.surfaceKind !== "main_chat"
            || capability.chatFirstUi !== true
            || capability.chatFirstControlGeneration !== request.controlGeneration
            || !capability.allowedToolNames.includes("show_rewind_evidence")
          ) {
            throw new Error("Chat-first evidence capability does not match the producing run");
          }
          const turn = appendChatFirstEvidenceToProducingTurn(store, {
            ownerId,
            sessionId: request.sessionId,
            runId: request.runId,
            attemptId: request.attemptId,
            resource: request.resource as ConversationResource,
          });
          const range = listJournalTurns(store, {
            ownerId,
            conversationId: turn.conversationId,
            afterTurnSeq: Math.max(0, turn.turnSeq - 1),
            limit: 1,
          });
          send({
            type: "journal_operation_result",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            operation: "append_chat_first_evidence",
            conversationId: turn.conversationId,
            surfaceKind: "main_chat",
            externalRefKind: capability.externalRefKind ?? "",
            externalRefId: capability.externalRefId ?? "",
            turn: journalTurnProjection(turn),
            turns: [],
            clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
          });
          send({
            type: "journal_turn_changed",
            ownerId,
            conversationGeneration: range.generation,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            surfaceKind: "main_chat",
            externalRefKind: capability.externalRefKind ?? "",
            externalRefId: capability.externalRefId ?? "",
            turn: journalTurnProjection(turn),
          });
          pumpJournalOutbox();
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "record_question_interaction_reply": {
        const request = msg as RecordQuestionInteractionReplyMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          if (
            request.surfaceKind !== "main_chat"
            || typeof request.sessionId !== "string" || !request.sessionId.trim()
            || typeof request.questionId !== "string" || !request.questionId.trim()
            || typeof request.optionId !== "string" || !request.optionId.trim()
            || !Number.isSafeInteger(request.controlGeneration) || request.controlGeneration < 0
          ) {
            throw new Error("Question interaction request is invalid");
          }
          kernel.assertChatFirstMainCapability(request.sessionId, ownerId, request.controlGeneration);
          const receipt = recordQuestionInteractionReply(store, {
            ownerId,
            sessionId: request.sessionId,
            questionId: request.questionId,
            optionId: request.optionId,
            controlGeneration: request.controlGeneration,
          });
          const conversationId = receipt.parentTurn?.conversationId
            ?? store.getOptionalRow(
              `SELECT conversation_id FROM surface_conversations
               WHERE owner_id = ? AND agent_session_id = ? AND surface_kind = 'main_chat'
               ORDER BY last_active_at_ms DESC LIMIT 1`,
              [ownerId, request.sessionId],
            )?.conversation_id;
          if (typeof conversationId !== "string" || !conversationId) {
            throw new Error("Question interaction has no canonical main Chat conversation");
          }
          const surface = store.getRow(
            `SELECT external_ref_kind, external_ref_id FROM surface_conversations
             WHERE owner_id = ? AND agent_session_id = ? AND surface_kind = 'main_chat'
             ORDER BY last_active_at_ms DESC LIMIT 1`,
            [ownerId, request.sessionId],
          );
          const range = listJournalTurns(store, {
            ownerId,
            conversationId,
            afterTurnSeq: 0,
            limit: 1,
          });
          send({
            type: "journal_operation_result",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            operation: "record_question_interaction_reply",
            conversationId,
            surfaceKind: "main_chat",
            externalRefKind: String(surface.external_ref_kind),
            externalRefId: String(surface.external_ref_id),
            turn: receipt.parentTurn ? journalTurnProjection(receipt.parentTurn) : undefined,
            turns: [receipt.userTurn, receipt.assistantTurn]
              .filter((turn): turn is ConversationTurn => turn !== null)
              .map(journalTurnProjection),
            clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
            accepted: receipt.accepted,
            duplicate: receipt.duplicate,
            continuityKey: receipt.continuityKey,
          });
          if (receipt.accepted && !receipt.duplicate) {
            for (const turn of [receipt.parentTurn, receipt.userTurn, receipt.assistantTurn]) {
              if (!turn) continue;
              for (const wake of journalTurnChangedWakes(store, ownerId, turn)) {
                send({ type: "journal_turn_changed", ...wake, turn: journalTurnProjection(wake.turn) });
              }
            }
            pumpJournalOutbox();
          }
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "materialize_chat_first_intents": {
        const request = msg as MaterializeChatFirstIntentsMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          if (
            request.surfaceKind !== "main_chat"
            || typeof request.sessionId !== "string" || !request.sessionId.trim()
            || !Array.isArray(request.intents) || request.intents.length < 1 || request.intents.length > 8
            || !Number.isSafeInteger(request.controlGeneration) || request.controlGeneration < 0
          ) throw new Error("Chat-first materialization request is invalid");
          kernel.assertChatFirstMainCapability(request.sessionId, ownerId, request.controlGeneration);
          const resolved = resolveJournalSurface({
            ownerId, surfaceKind: "main_chat",
            externalRefKind: request.externalRefKind, externalRefId: request.externalRefId,
          });
          if (resolved.agentSessionId !== request.sessionId) throw new Error("Chat-first materialization session is stale");
          const intents = request.intents.map((intent) => {
            if (
              !intent || typeof intent.intentId !== "string" || !intent.intentId.trim()
              || typeof intent.continuityKey !== "string" || !intent.continuityKey.trim()
              || !Array.isArray(intent.blocks)
            ) throw new Error("Chat-first materialization intent is invalid");
            return {
              ownerId, conversationId: resolved.conversationId, controlGeneration: request.controlGeneration,
              intentId: intent.intentId, continuityKey: intent.continuityKey,
              source: intent.source, blocks: intent.blocks,
            };
          });
          const result = materializeChatFirstIntents(store, intents);
          const committedTurns = result.results
            .filter((candidate) => candidate.accepted && !candidate.duplicate && candidate.turn)
            .map((candidate) => candidate.turn!);
          const range = listJournalTurns(store, {
            ownerId, conversationId: resolved.conversationId,
            afterTurnSeq: 0, limit: 1,
          });
          send({
            type: "journal_operation_result", protocolVersion: request.protocolVersion,
            requestId: request.requestId, clientId: request.clientId,
            operation: "materialize_chat_first_intents", conversationId: resolved.conversationId,
            surfaceKind: "main_chat", externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
            turn: committedTurns.at(-1) ? journalTurnProjection(committedTurns.at(-1)!) : undefined,
            turns: committedTurns.map(journalTurnProjection), clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq, generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
            accepted: result.results.some((candidate) => candidate.accepted),
            duplicate: result.results.every((candidate) => candidate.duplicate),
            suppressedByTailQuestion: result.results.some((candidate) => candidate.suppressedByTailQuestion),
            suppressedByStreamingTail: result.results.some((candidate) => candidate.suppressedByStreamingTail),
            materializationStoppedByTail: result.stoppedByTail,
            materializationReceipts: result.results.flatMap((candidate) => candidate.receipt ? [candidate.receipt] : []),
            materializationRejections: result.results.flatMap((candidate, index) => candidate.rejected ? [{
              intentId: intents[index]!.intentId,
              code: candidate.rejectionCode ?? "kernel_materialization_failed",
              message: candidate.rejectionMessage ?? "Chat-first intent materialization failed",
            }] : []),
            materializationDeferrals: chatFirstMaterializationDeferrals(intents, result),
          });
          if (committedTurns.length > 0) {
            for (const turn of committedTurns) for (const wake of journalTurnChangedWakes(store, ownerId, turn)) {
              send({ type: "journal_turn_changed", ...wake, turn: journalTurnProjection(wake.turn) });
            }
            pumpJournalOutbox();
          }
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error", protocolVersion: request.protocolVersion, requestId: request.requestId,
            clientId: request.clientId, message: envelope.message, failure: envelope.failure,
          });
        }
        break;
      }

      case "list_chat_first_materialization_receipts": {
        const request = msg as ListChatFirstMaterializationReceiptsMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          if (
            request.surfaceKind !== "main_chat"
            || typeof request.sessionId !== "string" || !request.sessionId.trim()
            || !Number.isSafeInteger(request.controlGeneration) || request.controlGeneration < 0
          ) throw new Error("Chat-first receipt listing request is invalid");
          kernel.assertChatFirstMainCapability(request.sessionId, ownerId, request.controlGeneration);
          const resolved = resolveJournalSurface({
            ownerId, surfaceKind: "main_chat",
            externalRefKind: request.externalRefKind, externalRefId: request.externalRefId,
          });
          if (resolved.agentSessionId !== request.sessionId) throw new Error("Chat-first receipt session is stale");
          const range = listJournalTurns(store, {
            ownerId, conversationId: resolved.conversationId, afterTurnSeq: 0, limit: 1,
          });
          send({
            type: "journal_operation_result", protocolVersion: request.protocolVersion,
            requestId: request.requestId, clientId: request.clientId,
            operation: "list_chat_first_materialization_receipts", conversationId: resolved.conversationId,
            surfaceKind: "main_chat", externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId, turns: [], clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq, generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
            ...listChatFirstMaterializationReceipts(store, {
              ownerId, controlGeneration: request.controlGeneration, limit: request.limit,
            }),
          });
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error", protocolVersion: request.protocolVersion, requestId: request.requestId,
            clientId: request.clientId, message: envelope.message, failure: envelope.failure,
          });
        }
        break;
      }

      case "acknowledge_chat_first_materialization_receipts": {
        const request = msg as AcknowledgeChatFirstMaterializationReceiptsMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          if (
            request.surfaceKind !== "main_chat"
            || typeof request.sessionId !== "string" || !request.sessionId.trim()
            || !Number.isSafeInteger(request.controlGeneration) || request.controlGeneration < 0
            || !Array.isArray(request.receipts) || request.receipts.length > 16
            || !Array.isArray(request.coldStartSequenceTerminalReceipts)
            || request.coldStartSequenceTerminalReceipts.length > 16
          ) throw new Error("Chat-first receipt acknowledgement request is invalid");
          kernel.assertChatFirstMainCapability(request.sessionId, ownerId, request.controlGeneration);
          const resolved = resolveJournalSurface({
            ownerId, surfaceKind: "main_chat",
            externalRefKind: request.externalRefKind, externalRefId: request.externalRefId,
          });
          if (resolved.agentSessionId !== request.sessionId) throw new Error("Chat-first receipt session is stale");
          const receipts = request.receipts.map((receipt) => ({
            intentId: typeof receipt?.intentId === "string" ? receipt.intentId : "",
            receiptId: typeof receipt?.receiptId === "string" ? receipt.receiptId : "",
          }));
          const coldStartSequenceTerminalReceipts = request.coldStartSequenceTerminalReceipts.map((receipt) => {
            if (receipt?.terminalState !== "completed" && receipt?.terminalState !== "abandoned") {
              throw new Error("Cold-start terminal receipt is invalid");
            }
            return {
              sequenceId: typeof receipt.sequenceId === "string" ? receipt.sequenceId : "",
              receiptId: typeof receipt.receiptId === "string" ? receipt.receiptId : "",
              terminalState: receipt.terminalState,
            };
          });
          const acknowledgedReceiptCount = acknowledgeChatFirstMaterializationReceipts(store, {
            ownerId,
            controlGeneration: request.controlGeneration,
            receipts,
            coldStartSequenceTerminalReceipts,
          });
          const range = listJournalTurns(store, {
            ownerId, conversationId: resolved.conversationId, afterTurnSeq: 0, limit: 1,
          });
          send({
            type: "journal_operation_result", protocolVersion: request.protocolVersion,
            requestId: request.requestId, clientId: request.clientId,
            operation: "acknowledge_chat_first_materialization_receipts", conversationId: resolved.conversationId,
            surfaceKind: "main_chat", externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId, turns: [], clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq, generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation, acknowledgedReceiptCount,
          });
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error", protocolVersion: request.protocolVersion, requestId: request.requestId,
            clientId: request.clientId, message: envelope.message, failure: envelope.failure,
          });
        }
        break;
      }

      case "journal_terminalize_turn": {
        const request = msg as JournalTerminalizeTurnMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          const resolved = resolveJournalSurface({
            ownerId,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
          });
          const terminalization = request.terminalization;
          const disposition = journalTerminalizationDisposition(terminalization);
          const turnId = typeof terminalization?.turnId === "string" ? terminalization.turnId : "";
          const before = store.getRow(
            "SELECT turn_seq FROM conversation_turns WHERE conversation_id = ? AND turn_id = ?",
            [resolved.conversationId, turnId],
          );
          const turn = terminalizeJournalTurn(store, {
            ownerId,
            conversationId: resolved.conversationId,
            turnId,
            producingRunId: typeof terminalization?.producingRunId === "string"
              ? terminalization.producingRunId
              : "",
            producingAttemptId: typeof terminalization?.producingAttemptId === "string"
              ? terminalization.producingAttemptId
              : "",
            disposition,
            content: typeof terminalization?.content === "string" ? terminalization.content : undefined,
            replaceContentBlocks: Array.isArray(terminalization?.replaceContentBlocks)
              ? terminalization.replaceContentBlocks as ConversationContentBlock[]
              : undefined,
            replaceResources: Array.isArray(terminalization?.replaceResources)
              ? terminalization.replaceResources as ConversationResource[]
              : undefined,
          });
          const range = listJournalTurns(store, {
            ownerId,
            conversationId: resolved.conversationId,
            afterTurnSeq: Math.max(0, turn.turnSeq - 1),
            limit: 1,
          });
          send({
            type: "journal_operation_result",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            operation: "update",
            conversationId: resolved.conversationId,
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
            turn: journalTurnProjection(turn),
            turns: [],
            clearedCount: 0,
            highWaterTurnSeq: range.highWaterTurnSeq,
            generationBaseTurnSeq: range.generationBaseTurnSeq,
            conversationGeneration: range.generation,
          });
          if (turn.turnSeq !== Number(before.turn_seq)) {
            send({
              type: "journal_turn_changed",
              ownerId,
              conversationGeneration: range.generation,
              generationBaseTurnSeq: range.generationBaseTurnSeq,
              surfaceKind: request.surfaceKind,
              externalRefKind: request.externalRefKind,
              externalRefId: request.externalRefId,
              turn: journalTurnProjection(turn),
            });
          }
          pumpJournalOutbox();
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "journal_repair_turns": {
        const request = msg as JournalRepairTurnsMessage;
        try {
          const ownerId = resolveActiveOwner(request.ownerId);
          const turns = repairOrphanedJournalTurns(store, {
            ownerId,
            turnIds: Array.isArray(request.turnIds)
              ? request.turnIds.filter((turnId): turnId is string => typeof turnId === "string")
              : [],
          });
          send({
            type: "journal_operation_result",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            operation: "repair",
            conversationId: turns[0]?.conversationId ?? "",
            surfaceKind: request.surfaceKind,
            externalRefKind: request.externalRefKind,
            externalRefId: request.externalRefId,
            turns: turns.map(journalTurnProjection),
            clearedCount: 0,
            highWaterTurnSeq: 0,
            generationBaseTurnSeq: 0,
            conversationGeneration: 1,
          });
          for (const turn of turns) {
            for (const wake of journalTurnChangedWakes(store, ownerId, turn)) {
              send({
                type: "journal_turn_changed",
                ...wake,
              });
            }
          }
          pumpJournalOutbox();
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "journal_list_turns": {
        const request = msg as JournalListTurnsMessage;
        const ownerId = resolveActiveOwner(request.ownerId);
        const resolved = resolveJournalSurface({
          ownerId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
        });
        const range = listJournalTurns(store, {
          ownerId,
          conversationId: resolved.conversationId,
          afterTurnSeq: request.afterTurnSeq,
          limit: request.limit,
        });
        send({
          type: "journal_operation_result",
          protocolVersion: request.protocolVersion,
          requestId: request.requestId,
          clientId: request.clientId,
          operation: "list",
          conversationId: resolved.conversationId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
          turns: range.turns.map((turn) => journalTurnProjection(
            journalTurnForSurfaceProjection(turn, request.surfaceKind),
          )),
          clearedCount: 0,
          highWaterTurnSeq: range.highWaterTurnSeq,
          generationBaseTurnSeq: range.generationBaseTurnSeq,
          conversationGeneration: range.generation,
        });
        if (request.surfaceKind === "main_chat") {
          triggerBackendReconcile({ ownerId, conversationId: resolved.conversationId });
        }
        break;
      }

      case "journal_clear_turns": {
        const request = msg as JournalClearTurnsMessage;
        const ownerId = resolveActiveOwner(request.ownerId);
        const resolved = resolveJournalSurface({
          ownerId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
        });
        const result = clearJournalConversation(store, {
          ownerId,
          conversationId: resolved.conversationId,
          expectedGeneration: request.expectedGeneration,
          deleteBackend: request.deleteBackend,
        });
        send({
          type: "journal_operation_result",
          protocolVersion: request.protocolVersion,
          requestId: request.requestId,
          clientId: request.clientId,
          operation: "clear",
          conversationId: resolved.conversationId,
          surfaceKind: request.surfaceKind,
          externalRefKind: request.externalRefKind,
          externalRefId: request.externalRefId,
          turns: [],
          clearedCount: result.deletedTurns,
          highWaterTurnSeq: result.highWaterTurnSeq,
          generationBaseTurnSeq: result.generationBaseTurnSeq,
          conversationGeneration: result.generation,
          backendDeleteOperationId: result.backendDeleteOperationId ?? undefined,
        });
        pumpJournalOutbox();
        break;
      }

      case "ensure_agent_spawn_journal": {
        const request = msg as EnsureAgentSpawnJournalMessage;
        const ownerId = resolveActiveOwner(request.ownerId);
        const result = kernel.ensureAgentSpawnJournal({
          ownerId,
          sessionId: request.sessionId,
          runId: request.runId,
        });
        send({
          type: "agent_spawn_journal_ensured",
          protocolVersion: request.protocolVersion,
          requestId: request.requestId,
          clientId: request.clientId,
          ownerId,
          sessionId: result.sessionId,
          runId: result.runId,
          conversationId: result.conversationId,
          userTurn: result.userTurn ? journalTurnProjection(result.userTurn) : null,
          assistantTurn: journalTurnProjection(result.assistantTurn),
        });
        for (const turn of [result.userTurn, result.assistantTurn]) {
          if (!turn) continue;
          for (const wake of journalTurnChangedWakes(store, ownerId, turn)) {
            send({ type: "journal_turn_changed", ...wake, turn: journalTurnProjection(wake.turn) });
          }
        }
        pumpJournalOutbox();
        break;
      }

      case "journal_backend_sync_result": {
        const result = msg as JournalBackendSyncResultMessage;
        resolveActiveOwner(result.ownerId);
        const claimOwner = store.getOptionalRow(
          "SELECT owner_id, conversation_id FROM backend_turn_outbox WHERE turn_id = ?",
          [result.turnId],
        );
        if (!claimOwner) {
          const settled = settleClearedBackendTurnClaim(store, {
            ownerId: result.ownerId,
            turnId: result.turnId,
            conversationId: result.conversationId,
            attemptCount: result.attemptCount,
            deliveryGeneration: result.deliveryGeneration,
            conversationGeneration: result.conversationGeneration,
            payloadHash: result.payloadHash,
            ok: result.ok,
          });
          if (!settled) throw new Error("Backend sync result has no active or preserved claim");
          pumpJournalOutbox();
          break;
        }
        if (String(claimOwner.conversation_id) !== result.conversationId) {
          throw new Error("Backend sync result conversation does not match the active claim");
        }
        const ownerId = String(claimOwner.owner_id);
        if (result.ownerId !== ownerId) throw new Error("Backend sync result owner does not match the claim owner");
        const disposition = classifyBackendTurnResultDisposition(store, {
          ownerId,
          turnId: result.turnId,
          conversationId: result.conversationId,
          attemptCount: result.attemptCount,
          deliveryGeneration: result.deliveryGeneration,
          conversationGeneration: result.conversationGeneration,
          payloadHash: result.payloadHash,
          ok: result.ok,
          remoteId: result.remoteId,
          errorCode: result.errorCode,
        });
        if (disposition !== "active") {
          logErr(
            `Ignoring ${disposition} backend sync result turn=${result.turnId} delivery=${result.deliveryGeneration}`,
          );
          pumpJournalOutbox();
          break;
        }
        if (result.ok && result.remoteId) {
          if (ownerId !== currentOwnerId) throw new Error("Backend sync success is outside the active owner");
          const acknowledged = ackBackendTurnOutboxWithWakes(store, {
            ownerId,
            turnId: result.turnId,
            remoteId: result.remoteId,
            attemptCount: result.attemptCount,
            deliveryGeneration: result.deliveryGeneration,
            conversationGeneration: result.conversationGeneration,
            payloadHash: result.payloadHash,
          });
          for (const wake of acknowledged.wakes) {
            send({ type: "journal_turn_changed", ...wake });
          }
        } else {
          failBackendTurnOutbox(store, {
            ownerId,
            turnId: result.turnId,
            attemptCount: result.attemptCount,
            deliveryGeneration: result.deliveryGeneration,
            conversationGeneration: result.conversationGeneration,
            payloadHash: result.payloadHash,
            errorCode: result.errorCode ?? "backend_sync_failed",
            retryAtMs: backendOutboxRetryAtMs({
              attemptCount: result.attemptCount,
              errorCode: result.errorCode ?? "backend_sync_failed",
              nowMs: Date.now(),
            }),
          });
        }
        pumpJournalOutbox();
        break;
      }

      case "journal_backend_delete_result": {
        const result = msg as JournalBackendDeleteResultMessage;
        resolveActiveOwner(result.ownerId);
        const claim = store.getRow(
          `SELECT owner_id, conversation_id
           FROM backend_conversation_delete_outbox WHERE operation_id = ?`,
          [result.operationId],
        );
        const claimOwnerId = String(claim.owner_id);
        if (result.ownerId !== claimOwnerId || String(claim.conversation_id) !== result.conversationId) {
          throw new Error("Backend conversation delete result does not match the active owner or conversation");
        }
        if (result.ok) {
          if (claimOwnerId !== currentOwnerId) throw new Error("Backend delete success is outside the active owner");
          ackBackendConversationDeleteOutbox(store, {
            ownerId: claimOwnerId,
            operationId: result.operationId,
            conversationGeneration: result.conversationGeneration,
            attemptCount: result.attemptCount,
            deliveryGeneration: result.deliveryGeneration,
            payloadHash: result.payloadHash,
          });
        } else {
          const errorCode = result.errorCode ?? "backend_delete_failed";
          failBackendConversationDeleteOutbox(store, {
            ownerId: claimOwnerId,
            operationId: result.operationId,
            conversationGeneration: result.conversationGeneration,
            attemptCount: result.attemptCount,
            deliveryGeneration: result.deliveryGeneration,
            payloadHash: result.payloadHash,
            errorCode,
            retryAtMs: backendOutboxRetryAtMs({
              attemptCount: result.attemptCount,
              errorCode,
              nowMs: Date.now(),
            }),
          });
        }
        pumpJournalOutbox();
        if (result.ok && claimOwnerId === currentOwnerId) {
          triggerBackendReconcile({ ownerId: claimOwnerId, conversationId: result.conversationId });
        }
        break;
      }

      case "journal_backend_reconcile_result": {
        const result = msg as JournalBackendReconcileResultMessage;
        resolveActiveOwner(result.ownerId);
        const claim = store.getOptionalRow(
          `SELECT owner_id, in_flight_id, status FROM backend_reconcile_state
           WHERE conversation_id = ?`,
          [result.conversationId],
        );
        if (
          !claim
          || String(claim.owner_id) !== result.ownerId
          || String(claim.status) !== "fetching"
          || String(claim.in_flight_id) !== result.reconcileId
        ) {
          logErr(`Dropping stale backend reconcile result reconcile=${result.reconcileId}`);
          break;
        }
        if (!result.ok) {
          failBackendReconcile(store, {
            ownerId: result.ownerId,
            reconcileId: result.reconcileId,
            conversationId: result.conversationId,
            errorCode: result.errorCode ?? "backend_reconcile_failed",
          });
          pumpJournalOutbox();
          break;
        }
        if (result.ownerId !== currentOwnerId) {
          throw new Error("Backend reconcile success is outside the active owner");
        }
        const page = applyBackendReconcilePage(store, {
          ownerId: result.ownerId,
          reconcileId: result.reconcileId,
          conversationId: result.conversationId,
          pageCursor: result.pageCursor,
          nextCursor: result.nextCursor,
          turns: (result.turns ?? []).map((turn) => ({
            remoteId: typeof turn.remoteId === "string" ? turn.remoteId : "",
            canonicalTurnId: typeof turn.canonicalTurnId === "string" ? turn.canonicalTurnId : null,
            role: turn.role === "assistant" ? "assistant" : "user",
            content: typeof turn.content === "string" ? turn.content : "",
            contentBlocks: Array.isArray(turn.contentBlocks)
              ? turn.contentBlocks as ConversationContentBlock[]
              : [],
            resources: Array.isArray(turn.resources) ? turn.resources as ConversationResource[] : [],
            metadataJson: typeof turn.metadataJson === "string" ? turn.metadataJson : "{}",
            createdAtMs: typeof turn.createdAtMs === "number" ? turn.createdAtMs : Date.now(),
          })),
          hasMore: result.hasMore === true,
        });
        for (const turn of page.importedTurns) {
          for (const wake of journalTurnChangedWakes(store, result.ownerId, turn)) {
            send({ type: "journal_turn_changed", ...wake, turn: journalTurnProjection(wake.turn) });
          }
        }
        if (page.nextRequest) sendBackendReconcile(page.nextRequest);
        break;
      }

      case "control_tool": {
        const control = msg as ControlToolRequestMessage;
        send({
          type: "control_tool_result",
          protocolVersion: control.protocolVersion,
          requestId: control.requestId?.trim(),
          clientId: control.clientId,
          name: control.name,
          result: relayError(
            "legacy_control_tool_removed",
            "Agent-originated control tools require a registered run capability",
          ),
        });
        break;
      }

      case "direct_control_tool": {
        const control = msg as DirectControlToolRequestMessage;
        const requestId = control.requestId?.trim();
        const clientId = control.clientId?.trim();
        const ownerGuard = control.ownerId?.trim() ?? "";
        if (!requestId || !clientId) {
          send({
            type: "control_tool_result",
            protocolVersion: PROTOCOL_VERSION,
            requestId,
            clientId,
            ownerId: ownerGuard,
            name: control.name,
            result: relayError("invalid_request", "Direct control requires tracing requestId and clientId"),
          });
          break;
        }
        const execution = agentControlToolContext
          ? await directControlExecutions.execute({
              ownerId: ownerGuard,
              clientId,
              requestId,
              name: control.name,
              input: control.input ?? {},
            }, agentControlToolContext)
          : {
              ownerId: ownerGuard,
              name: control.name,
              result: relayError("runtime_not_ready", "Agent runtime kernel is not ready"),
            };
        send({
          type: "control_tool_result",
          protocolVersion: control.protocolVersion,
          requestId,
          clientId,
          ownerId: execution.ownerId,
          name: execution.name,
          result: execution.result,
        });
        break;
      }

      case "interrupt":
        logErr("Interrupt requested by user");
        transport.handleInterrupt({ ...msg, ownerId: resolveActiveOwner(msg.ownerId) }).catch((err) => {
          logErr(`Interrupt error: ${err}`);
        });
        break;

      case "revoke_owner_runtime": {
        const request = msg as RevokeOwnerRuntimeMessage;
        const requestId = request.requestId?.trim();
        const clientId = request.clientId?.trim();
        const requestedOwnerId = request.ownerId?.trim() ?? "";
        try {
          if (!requestId || !clientId) {
            throw new Error("Owner runtime revocation requires requestId and clientId");
          }
          const barrier = runRuntimeOwnerRevocationBarrier({
            state: { ownerId: currentOwnerId, established: ownerAuthorityEstablished },
            requestedOwnerId,
            inertOwnerId: DEFAULT_LOCAL_OWNER_ID,
            lastReceipt: lastOwnerRuntimeRevocation,
            // Authority is made inert before any abort/terminalization boundary.
            // No new A or B work can be admitted while the correlated barrier runs.
            commitAuthority: (state) => {
              currentOwnerId = state.ownerId;
              ownerAuthorityEstablished = state.established;
            },
            revokeAndClear: (previousOwnerId) => terminalizeAndClearOwnerRuntime(
              previousOwnerId,
              "owner_state_cleared",
            ),
          });
          const receipt = barrier.receipt;
          send({
            type: "owner_runtime_revoked",
            protocolVersion: request.protocolVersion,
            requestId,
            clientId,
            ownerId: receipt.ownerId,
            ok: true,
            duplicate: barrier.duplicate,
            revokedRunIds: receipt.revokedRunIds,
            invalidatedBindingIds: receipt.invalidatedBindingIds,
          });
        } catch (error) {
          send({
            type: "owner_runtime_revoked",
            protocolVersion: request.protocolVersion,
            requestId,
            clientId,
            ownerId: requestedOwnerId,
            ok: false,
            duplicate: false,
            revokedRunIds: [],
            invalidatedBindingIds: [],
            error: externalAuthorityError(error, "owner_runtime_revoke_failed"),
          });
        }
        break;
      }

      case "import_legacy_main_chat_sessions": {
        // Compatibility contract is owner-scoped and removal-bounded in
        // LEGACY_MAIN_CHAT_SESSION_COMPATIBILITY; this handler owns no fallback authority.
        const request = msg as ImportLegacyMainChatSessionsMessage;
        try {
          if (!request.requestId?.trim() || !request.clientId?.trim()) {
            throw new Error("legacy_main_chat_session_import_requires_correlation");
          }
          if (!Array.isArray(request.entries) || request.entries.length === 0) {
            throw new Error("legacy_main_chat_session_import_requires_entries");
          }
          const ownerId = resolveActiveOwner(request.ownerId);
          const receipt = kernel.importLegacyMainChatSessions({ ownerId, entries: request.entries });
          send({
            type: "legacy_main_chat_sessions_imported",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            ownerId,
            acceptedEntries: receipt.acceptedEntries,
            acceptedCount: receipt.acceptedEntries.length,
            importedCount: receipt.importedCount,
          });
          logErr(
            `Accepted ${receipt.acceptedEntries.length} legacy main-chat alias(es); `
            + `imported ${receipt.importedCount} (compat-owner=${LEGACY_MAIN_CHAT_SESSION_COMPATIBILITY.owner})`,
          );
        } catch (error) {
          const envelope = runtimeErrorEnvelope(error);
          send({
            type: "error",
            protocolVersion: request.protocolVersion,
            requestId: request.requestId,
            clientId: request.clientId,
            message: envelope.message,
            failure: envelope.failure,
          });
        }
        break;
      }

      case "invalidate_session": {
        const invalidate = msg as InvalidateSessionMessage;
        invalidate.ownerId = resolveActiveOwner(invalidate.ownerId);
        transport.handleInvalidateSession(invalidate);
        break;
      }

      case "start_provider_auth": {
        requestProviderAuthFromHost({
          activeAuthUrl: () => activeOAuthFlow?.authUrl,
          announceAuthUrl: (authUrl) => send({ type: "auth_required", methods: authMethods, authUrl }),
          startAuthFlow,
          logErr,
        });
        break;
      }

      case "refresh_owner": {
        const owner = msg as RefreshOwnerMessage;
        const transition = establishRuntimeOwner(
          { ownerId: currentOwnerId, established: ownerAuthorityEstablished },
          owner.ownerId,
        );
        if (transition.changed && !transition.firstEstablishment) {
          currentOwnerId = DEFAULT_LOCAL_OWNER_ID;
          ownerAuthorityEstablished = false;
          terminalizeAndClearOwnerRuntime(transition.previousOwnerId, "owner_changed");
        }
        currentOwnerId = transition.ownerId;
        ownerAuthorityEstablished = true;
        lastOwnerRuntimeRevocation = null;
        if (transition.changed || transition.firstEstablishment) {
          triggerBackendReconcile({ ownerId: currentOwnerId });
          pumpJournalOutbox();
        }
        break;
      }

      case "chat_first_deferral_delivery_result": {
        const result = msg as ChatFirstDeferralDeliveryResultMessage;
        const ownerId = resolveActiveOwner(result.ownerId);
        if (
          typeof result.continuityKey !== "string" || !result.continuityKey
          || !Number.isSafeInteger(result.deliveryGeneration) || result.deliveryGeneration <= 0
          || typeof result.payloadHash !== "string" || !result.payloadHash
          || typeof result.ok !== "boolean"
        ) {
          throw new Error("Chat-first deferral delivery result is invalid");
        }
        const settled = settleChatFirstDeferralOutbox(store, {
          ownerId,
          continuityKey: result.continuityKey,
          deliveryGeneration: result.deliveryGeneration,
          payloadHash: result.payloadHash,
          ok: result.ok,
          errorCode: result.errorCode,
        });
        if (!settled) {
          logErr(`Ignoring stale chat-first deferral delivery result key=${result.continuityKey}`);
        }
        pumpJournalOutbox();
        break;
      }

      case "model_headers_result": {
        const result = msg as ModelHeadersResultMessage;
        modelCredentialRelay.receive(result.requestId, result.result, currentOwnerId);
        break;
      }

      case "stop":
        logErr("Received stop signal, exiting");
        directControlExecutions.abortAll();
        kernel.revokeRunToolCapabilities("runtime_stopped");
        rejectPendingToolCallsForOwner(
          currentOwnerId,
          "runtime_stopped",
          "Agent runtime stopped during tool execution",
        );
        if (journalPumpTimer) clearTimeout(journalPumpTimer);
        store.close();
        await acpAdapterOwner.stop();
        await Promise.all([...piMonoAdapters].map((adapter) => adapter.stop()));
        await stopLocalAcpAdapters();
        process.exit(0);
        break;

      default:
        logErr(`Unknown message type: ${(msg as any).type}`);
      }
    } catch (error) {
      const request = msg as { protocolVersion?: unknown; requestId?: unknown; clientId?: unknown };
      const requestId = typeof request.requestId === "string" ? request.requestId : undefined;
      const clientId = typeof request.clientId === "string" ? request.clientId : undefined;
      const envelope = runtimeErrorEnvelope(error);
      if (isInboundResponseMessage(msg)) {
        logErr(`Unhandled runtime response error type=${msg.type}: ${envelope.message}`);
        return;
      }
      if (requestId && clientId) {
        send({
          type: "error",
          protocolVersion: PROTOCOL_VERSION,
          requestId,
          clientId,
          message: envelope.message,
          failure: envelope.failure,
        });
      } else {
        logErr(`Unhandled uncorrelated runtime request error: ${envelope.message}`);
      }
    }
  });

  rl.on("close", () => {
    logErr("stdin closed, exiting");
    logCrash("stdin closed, exiting");
    directControlExecutions.abortAll();
    kernel.revokeRunToolCapabilities("runtime_stopped");
    rejectPendingToolCallsForOwner(
      currentOwnerId,
      "runtime_stopped",
      "Agent runtime stopped during tool execution",
    );
    store.close();
    void acpAdapterOwner.stop();
    void Promise.all([...piMonoAdapters].map((adapter) => adapter.stop()));
    void stopLocalAcpAdapters();
    process.exit(0);
  });
}

main().catch((err) => {
  logErr(`Fatal error: ${err}`);
  logCrash(`Fatal error: ${err}`);
  const envelope = runtimeErrorEnvelope(err);
  send({ type: "error", message: envelope.message, failure: envelope.failure });
  process.exit(1);
});
