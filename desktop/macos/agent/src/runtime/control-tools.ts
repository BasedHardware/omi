import { createHash, randomUUID } from "node:crypto";
import { AsyncLocalStorage } from "node:async_hooks";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { z } from "zod";
import { isProductionAdapterId, PRODUCTION_ADAPTER_IDS } from "../adapters/interface.js";
import type {
  AgentArtifact,
  AgentDelegation,
  AgentEvent,
  AgentRun,
  AgentSession,
  AdapterBinding,
  RunAttempt,
} from "./types.js";
import { AgentRuntimeKernel, type DesktopAwarenessSnapshot, type ExecuteAgentRunInput } from "./kernel.js";
import { withoutAgentFallbackMetadata } from "./agent-fallback.js";
import { agentSubstitutionNotice, sessionAgentExclusionNotice } from "./agent-routing.js";
import { negatedAgentsFrom } from "./agent-mention.js";
import { serializeArtifact } from "./artifact-serialization.js";
import { defaultArtifactRoot, maybePruneExpiredToolOutputs, TOOL_OUTPUT_DIRECTORY_NAME } from "./artifact-storage.js";
import { assertToolResultEnvelope, makeToolResultEnvelope, type ToolResultEnvelope } from "./tool-result-envelope.js";
import {
  projectionIsComplete,
  projectToolResultPayload,
  toolResultBudgetBytes,
} from "./tool-result-projector.js";
import { agentControlCapabilityManifest, agentControlInputSchema } from "./control-tool-manifest.js";
import type { McpServerBuildContext } from "./jsonl-transport.js";
import {
  parseAgentSpawnProducerJournalDescriptor,
  type AgentSpawnProducerJournalDescriptor,
} from "./agent-spawn-journal.js";
import { evaluateDesktopToolPolicy } from "./desktop-tool-policy.js";
import type { DesktopCoordinatorBundle } from "./desktop-tool-policy.js";
import type {
  EvidenceRef,
  WorkstreamContinuationCheckpoint,
  WorkstreamProductContext,
} from "./workstream-continuity.js";

import {
  credentialScopeForBoundary,
  executionRoleAllowsTool,
  LEAF_AGENT_CONTROL_TOOLS,
  providerBoundaryForAdapter,
  resolveAdapterWithinBoundary,
  type AgentExecutionRole,
  type ProviderBoundary,
} from "./execution-policy.js";

const PROVIDER_TOOL_RESULT_BUDGET_BYTES = toolResultBudgetBytes("list_agent_sessions", "realtime_voice");
const PROVIDER_RESULT_ENVELOPE_RESERVE_BYTES = PROVIDER_TOOL_RESULT_BUDGET_BYTES / 4;
const PROVIDER_DETAIL_PROJECTION_RESERVE_BYTES = PROVIDER_RESULT_ENVELOPE_RESERVE_BYTES * 1.5;
const DEFAULT_READ_TOOL_OUTPUT_BYTES = PROVIDER_TOOL_RESULT_BUDGET_BYTES / 2;

const sessionStatusSchema = z.enum(["open", "archived", "closed"]);
const terminalRunStatuses = new Set(["succeeded", "failed", "cancelled", "timed_out", "orphaned"]);
const agentSurfaceKindSchema = z.enum([
  "main_chat",
  "task_chat",
  "realtime",
  "delegated_agent",
  "background_agent",
  "floating_bar",
  "floating_pill",
]);
const originSurfaceKindSchema = z.enum([
  "main_chat",
  "floating_bar",
  "realtime",
  "task_chat",
  "agent_control",
]);
const artifactRoleSchema = z.enum(["input", "result", "checkpoint", "tool_output", "log", "other"]);
const artifactLifecycleStateSchema = z.enum(["retained", "dismissed", "opened"]);
const runModeSchema = z.enum(["ask", "act"]);
const delegationModeSchema = z.enum(["call", "spawn", "continue"]);
const desktopCoordinatorBundleSchema = z.enum([
  "desktop.agent_control.read",
  "desktop.agent_control.manage",
  "desktop.context.local_read",
  "desktop.context.screen_summary",
  "desktop.context.screenshot_image",
  "desktop.tasks.readwrite",
  "desktop.memories.write",
  "desktop.artifacts.manage",
  "desktop.automation.read",
  "desktop.automation.act_dev_only",
  "desktop.automation.act",
  "desktop.contacts.read",
  "desktop.mail.read",
  "desktop.messaging.read",
  "desktop.messaging.send",
  "external.write_prepare",
  "external.write_send",
]);
const strictObject = <T extends z.ZodRawShape>(shape: T) => z.object(shape).strict();

const listAgentSessionsSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  sessionId: z.string().min(1).optional(),
  status: sessionStatusSchema.optional(),
  surfaceKind: agentSurfaceKindSchema.or(z.literal("workstream")).optional(),
  limit: z.coerce.number().int().positive().max(200).default(50),
  beforeUpdatedAtMs: z.coerce.number().int().positive().optional(),
});

const getAgentRunSchema = strictObject({
  runId: z.string().min(1),
  ownerId: z.string().min(1).optional(),
  includeEvents: z.boolean().default(true),
  eventLimit: z.coerce.number().int().positive().max(500).default(100),
});

const buildDesktopAwarenessSnapshotSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  limit: z.coerce.number().int().positive().max(200).default(50),
});

const listDesktopActionQueueSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  staleAfterMs: z.coerce.number().int().positive().optional(),
  limit: z.coerce.number().int().positive().max(200).default(50),
});

const getDesktopOpenLoopsSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  limit: z.coerce.number().int().positive().max(200).default(50),
});

const contextSnippetSchema = strictObject({
  snippetId: z.string().min(1),
  sourceKind: z.enum([
    "omi_db",
    "rewind_timeline",
    "screen_current",
    "screenshot_image",
    "local_agent_api",
    "automation_bridge",
    "chat_surface",
    "task_chat",
  ]),
  operation: z.string().min(1),
  provenance: z.record(z.string(), z.unknown()).default({}),
  content: z.string().optional(),
  redactedContent: z.string().optional(),
  metadata: z.record(z.string(), z.unknown()).default({}),
  sensitivityTier: z.string().min(1),
  policyDecision: z.enum(["allowed", "denied", "dispatch_created"]).optional(),
  dispatchId: z.string().min(1).nullable().optional(),
  selected: z.boolean().optional(),
  tokenEstimate: z.coerce.number().int().positive().optional(),
});

const buildDesktopContextPacketSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  sessionId: z.string().min(1).nullable().optional(),
  runId: z.string().min(1).nullable().optional(),
  surfaceKind: z.string().min(1),
  objective: z.string().min(1),
  packetJson: strictObject({
    snippets: z.array(contextSnippetSchema).default([]),
    selectedToolBundles: z.array(desktopCoordinatorBundleSchema).default([]),
    constraints: z.array(z.string()).default([]),
    evidenceRequired: z.array(z.string()).default([]),
    boundaryPolicy: z.record(z.string(), z.unknown()).default({}),
  }),
  ttlMs: z.coerce.number().int().positive(),
  retentionClass: z.enum(["ephemeral", "debug", "core"]),
});

const desktopIntentSyntaxFactsSchema = strictObject({
  delegationNegated: z.boolean().optional(),
  explicitSessionId: z.string().min(1).nullable().optional(),
  explicitRunId: z.string().min(1).nullable().optional(),
  parentRunId: z.string().min(1).nullable().optional(),
  explicitProvider: z.string().min(1).nullable().optional(),
  requestedAgentCount: z.coerce.number().int().positive().nullable().optional(),
});

const desktopIntentProposalSchema = z.discriminatedUnion("intent", [
  strictObject({ intent: z.literal("answer_inline") }),
  strictObject({ intent: z.literal("spawn_agent") }),
  strictObject({ intent: z.literal("continue_run") }),
  strictObject({
    intent: z.literal("clarify"),
    missing: z.array(z.string().min(1)).max(10).optional(),
  }),
]);

const routeDesktopIntentSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  utterance: z.string().min(1),
  surfaceKind: z.string().min(1),
  taskId: z.string().min(1).nullable().optional(),
  snapshotVersion: z.string().min(1).optional(),
  syntaxFacts: desktopIntentSyntaxFactsSchema.optional(),
  proposal: desktopIntentProposalSchema.optional(),
});

const evaluateDesktopToolPolicySchema = strictObject({
  // Direct app control authenticates the caller through an owner guard that is
  // merged into every strict control-tool input before dispatch.
  ownerId: z.string().min(1).optional(),
  toolName: z.string().min(1).optional(),
  selectedBundles: z.array(desktopCoordinatorBundleSchema),
  requestedBundles: z.array(desktopCoordinatorBundleSchema).optional(),
  sql: z.string().optional(),
  operation: z.string().optional(),
  resourceRef: z.string().optional(),
  includesScreenshotImageBytes: z.boolean().optional(),
  broadScreenHistory: z.boolean().optional(),
  externalSend: z.boolean().optional(),
  persistentGrant: z.boolean().optional(),
  isDevBundle: z.boolean().optional(),
});

const createDesktopDispatchSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  kind: z.enum([
    "approval",
    "routing_choice",
    "failure_recovery",
    "artifact_review",
    "memory_candidate",
    "task_candidate",
    "external_draft",
    "screen_context",
  ]),
  priority: z.coerce.number().int(),
  title: z.string().min(1),
  decisionPrompt: z.string().min(1),
  recommendedDefault: z.string().nullable().optional(),
  sourceSessionId: z.string().min(1).nullable().optional(),
  sourceRunId: z.string().min(1).nullable().optional(),
  sourceAttemptId: z.string().min(1).nullable().optional(),
  sourceArtifactId: z.string().min(1).nullable().optional(),
  capability: z.string().nullable().optional(),
  operation: z.string().nullable().optional(),
  resourceRef: z.string().nullable().optional(),
  payload: z.record(z.string(), z.unknown()).default({}),
  expiresAtMs: z.coerce.number().int().positive().nullable().optional(),
});

const resolveDesktopDispatchSchema = strictObject({
  dispatchId: z.string().min(1),
  ownerId: z.string().min(1).optional(),
  status: z.enum(["resolved", "cancelled"]),
  resolvedBy: z.string().nullable().optional(),
  resolution: z.record(z.string(), z.unknown()).default({}),
  grant: strictObject({
    sessionId: z.string().min(1).optional(),
    runId: z.string().min(1).nullable().optional(),
    capability: z.string().min(1),
    operation: z.string().min(1),
    resourcePattern: z.string().min(1),
    effect: z.enum(["allow", "deny"]).default("allow"),
    source: z.enum(["legacy_default", "policy", "user", "system"]).default("user"),
    constraintsJson: z.string().default("{}"),
    expiresAtMs: z.coerce.number().int().positive().nullable().optional(),
  }).optional(),
});

const cancelAgentRunSchema = strictObject({
  runId: z.string().min(1),
  ownerId: z.string().min(1).optional(),
});

const inspectAgentArtifactsSchema = z
  .strictObject({
    artifactId: z.string().min(1).optional(),
    sessionId: z.string().min(1).optional(),
    runId: z.string().min(1).optional(),
    attemptId: z.string().min(1).optional(),
    ownerId: z.string().min(1).optional(),
    role: artifactRoleSchema.optional(),
    limit: z.coerce.number().int().positive().max(200).default(50),
  })
  .refine((value) => value.artifactId || value.sessionId || value.runId || value.attemptId, {
    message: "Provide artifactId, sessionId, runId, or attemptId",
  });

const updateAgentArtifactLifecycleSchema = strictObject({
  artifactId: z.string().min(1),
  state: artifactLifecycleStateSchema,
  sessionId: z.string().min(1).optional(),
  runId: z.string().min(1).optional(),
  attemptId: z.string().min(1).optional(),
  ownerId: z.string().min(1).optional(),
  reason: z.string().min(1).max(500).optional(),
  metadata: z.record(z.string(), z.unknown()).default({}),
});

const readToolOutputSchema = strictObject({
  artifactId: z.string().min(1),
  ownerId: z.string().min(1).optional(),
  maxBytes: z.coerce.number().int().positive()
    .max(PROVIDER_TOOL_RESULT_BUDGET_BYTES)
    .default(DEFAULT_READ_TOOL_OUTPUT_BYTES),
});

const searchToolOutputSchema = strictObject({
  artifactId: z.string().min(1),
  ownerId: z.string().min(1).optional(),
  query: z.string().min(1).max(256),
  maxMatches: z.coerce.number().int().positive().max(20).default(5),
});

const sendAgentMessageSchema = strictObject({
  sessionId: z.string().min(1),
  originSurfaceKind: originSurfaceKindSchema,
  ownerId: z.string().min(1).optional(),
  prompt: z.string().min(1),
  mode: runModeSchema.default("ask"),
  adapterId: z.string().min(1).optional(),
  cwd: z.string().min(1).optional(),
  model: z.string().min(1).optional(),
  requestId: z.string().min(1).optional(),
  clientId: z.string().min(1).default("omi-control-tools"),
  metadata: z.record(z.string(), z.unknown()).default({}),
});

const toolPolicySchema = strictObject({
  allowedToolNames: z.array(z.string().min(1)).max(64),
});

const spawnBackgroundAgentSchema = strictObject({
  prompt: z.string().min(1),
  originSurfaceKind: originSurfaceKindSchema,
  title: z.string().min(1).optional(),
  surfaceKind: z.string().min(1).default("floating_bar"),
  externalRefKind: z.string().min(1).optional(),
  externalRefId: z.string().min(1).optional(),
  ownerId: z.string().min(1).optional(),
  adapterId: z.string().min(1).optional(),
  defaultAdapterId: z.string().min(1).optional(),
  cwd: z.string().min(1).optional(),
  model: z.string().min(1).optional(),
  mode: runModeSchema.default("act"),
  requestId: z.string().min(1).optional(),
  clientId: z.string().min(1).default("omi-control-tools"),
  metadata: z.record(z.string(), z.unknown()).default({}),
  toolPolicy: toolPolicySchema.optional(),
});

const spawnAgentPublicShape = {
  objective: z.string().min(1),
  // Gemini's realtime tool contract advertises this optional pill summary.
  // Keep it in the canonical strict parser so a valid provider tool call does
  // not fail before the child-admission boundary.
  brief: z.string().min(1).optional(),
  requestedAgentCount: z.coerce.number().int().min(1).max(8).default(1),
  provider: z.enum(["openclaw", "hermes"]).optional(),
  parentRunId: z.string().min(1).optional(),
  visible: z.boolean().default(true),
  title: z.string().min(1).optional(),
  externalRefId: z.string().min(1).optional(),
  ownerId: z.string().min(1).optional(),
  adapterId: z.string().min(1).optional(),
  cwd: z.string().min(1).optional(),
  model: z.string().min(1).optional(),
  requestId: z.string().min(1).optional(),
  clientId: z.string().min(1).default("omi-control-tools"),
  metadata: z.record(z.string(), z.unknown()).default({}),
  toolPolicy: toolPolicySchema.optional(),
} as const;

const spawnAgentSchema = strictObject(spawnAgentPublicShape);

const authorizedSpawnAgentSchema = strictObject({
  ...spawnAgentPublicShape,
  originSurfaceKind: originSurfaceKindSchema,
});

const runAgentAndWaitSchema = strictObject({
  objective: z.string().min(1),
  parentRunId: z.string().min(1),
  originSurfaceKind: originSurfaceKindSchema,
  context: z.string().max(4000).optional(),
  ownerId: z.string().min(1).optional(),
  adapterId: z.string().min(1).optional(),
  cwd: z.string().min(1).optional(),
  model: z.string().min(1).optional(),
  runMode: runModeSchema.default("ask"),
  requestId: z.string().min(1).optional(),
  clientId: z.string().min(1).default("omi-control-tools"),
  maxDepth: z.coerce.number().int().min(1).max(5).default(3),
  maxBudgetUsd: z.coerce.number().positive().max(10).default(5),
  metadata: z.record(z.string(), z.unknown()).default({}),
});

const setDesktopAttentionOverrideSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  subjectKind: z.string().min(1),
  subjectId: z.string().min(1),
  dismissed: z.boolean().default(true),
  hiddenUntilMs: z.coerce.number().int().positive().nullable().optional(),
  reason: z.string().min(1).optional(),
});

const evidenceRefSchema = strictObject({
  kind: z.enum([
    "conversation",
    "memory_item",
    "workstream_event",
    "artifact",
    "chat_message",
    "local_screen",
    "external",
  ]),
  id: z.string().min(1),
  version: z.string().min(1).optional(),
  scope: z.enum(["canonical", "device_local"]),
  device_id: z.string().min(1).optional(),
  excerpt_hash: z.string().min(1).optional(),
});

const prepareWorkstreamContinuitySchema = strictObject({
  ownerId: z.string().min(1).optional(),
  workstreamId: z.string().min(1),
  taskIds: z.array(z.string().min(1)).max(100).default([]),
  checkpoint: strictObject({
    checkpointId: z.string().min(1),
    runtimeId: z.string().min(1),
    lastEventSequence: z.coerce.number().int().nonnegative(),
    contextSummary: z.string().max(4_000),
    evidenceRefs: z.array(evidenceRefSchema).max(50).default([]),
    updatedAtMs: z.coerce.number().int().positive(),
  })
    .nullable()
    .optional(),
});

const persistWorkstreamContinuitySchema = strictObject({
  ownerId: z.string().min(1).optional(),
  workstreamId: z.string().min(1),
  context: z.record(z.string(), z.unknown()),
  artifacts: z
    .array(
      strictObject({
        logicalKey: z.string().min(1).max(256),
        evidenceRefs: z.array(evidenceRefSchema).min(1).max(20),
        kind: z.string().min(1),
        role: z.enum(["input", "result", "checkpoint", "tool_output", "log", "other"]),
        uri: z.string().min(1),
        displayName: z.string().nullable().optional(),
        mimeType: z.string().nullable().optional(),
        contentHash: z.string().nullable().optional(),
        sizeBytes: z.coerce.number().int().nonnegative().nullable().optional(),
        runId: z.string().nullable().optional(),
        attemptId: z.string().nullable().optional(),
        sourceArtifactId: z.string().min(1),
      }),
    )
    .max(50),
  ttlMs: z.coerce
    .number()
    .int()
    .positive()
    .max(7 * 24 * 60 * 60 * 1_000)
    .default(7 * 24 * 60 * 60 * 1_000),
});

const persistPreparedWorkstreamArtifactSchema = strictObject({
  ownerId: z.string().min(1).optional(),
  workstreamId: z.string().min(1),
  logicalKey: z.string().min(1).max(256),
  evidenceRefs: z.array(evidenceRefSchema).min(1).max(20),
  kind: z.string().min(1),
  uri: z.string().min(1),
  contentHash: z.string().min(16),
  sourceArtifactId: z.string().min(1),
  grantId: z.string().min(1),
});

const resolveWorkstreamContinuityDeliverySchema = strictObject({
  ownerId: z.string().min(1).optional(),
  deliveryId: z.string().min(1),
  status: z.enum(["delivered", "failed", "retrying"]),
  receipt: z.record(z.string(), z.unknown()).optional(),
  error: z.record(z.string(), z.unknown()).optional(),
});

const projectWorkstreamContinuitySchema = strictObject({
  ownerId: z.string().min(1).optional(),
  workstreamId: z.string().min(1),
});

export const agentControlToolSchemas = {
  list_agent_sessions: listAgentSessionsSchema,
  get_agent_run: getAgentRunSchema,
  build_desktop_awareness_snapshot: buildDesktopAwarenessSnapshotSchema,
  list_desktop_action_queue: listDesktopActionQueueSchema,
  get_desktop_open_loops: getDesktopOpenLoopsSchema,
  build_desktop_context_packet: buildDesktopContextPacketSchema,
  route_desktop_intent: routeDesktopIntentSchema,
  evaluate_desktop_tool_policy: evaluateDesktopToolPolicySchema,
  create_desktop_dispatch: createDesktopDispatchSchema,
  resolve_desktop_dispatch: resolveDesktopDispatchSchema,
  cancel_agent_run: cancelAgentRunSchema,
  inspect_agent_artifacts: inspectAgentArtifactsSchema,
  read_tool_output: readToolOutputSchema,
  search_tool_output: searchToolOutputSchema,
  update_agent_artifact_lifecycle: updateAgentArtifactLifecycleSchema,
  send_agent_message: sendAgentMessageSchema,
  spawn_background_agent: spawnBackgroundAgentSchema,
  spawn_agent: spawnAgentSchema,
  run_agent_and_wait: runAgentAndWaitSchema,
  set_desktop_attention_override: setDesktopAttentionOverrideSchema,
  prepare_workstream_continuity: prepareWorkstreamContinuitySchema,
  persist_workstream_continuity: persistWorkstreamContinuitySchema,
  persist_prepared_workstream_artifact: persistPreparedWorkstreamArtifactSchema,
  resolve_workstream_continuity_delivery: resolveWorkstreamContinuityDeliverySchema,
  project_workstream_continuity: projectWorkstreamContinuitySchema,
} as const;

export type AgentControlToolName = keyof typeof agentControlToolSchemas;

export const INTERNAL_AGENT_CONTROL_TOOL_NAMES = [
  "prepare_workstream_continuity",
  "persist_workstream_continuity",
  "persist_prepared_workstream_artifact",
  "resolve_workstream_continuity_delivery",
  "project_workstream_continuity",
] as const satisfies readonly AgentControlToolName[];

export const AGENT_CONTROL_TOOL_NAMES = agentControlCapabilityManifest.map(
  (tool) => tool.name,
) as AgentControlToolName[];

/** App-callable tools advertised to Swift; internal continuity RPCs stay out of model manifests. */
export const SWIFT_ADVERTISED_AGENT_CONTROL_TOOL_NAMES = [
  ...AGENT_CONTROL_TOOL_NAMES.filter((name) => name !== "spawn_background_agent"),
  ...INTERNAL_AGENT_CONTROL_TOOL_NAMES,
] as AgentControlToolName[];

const CONTROL_TOOL_NAME_SET = new Set<string>(Object.keys(agentControlToolSchemas));

/**
 * The final provider-result boundary needs the authoritative tool identity and
 * artifact owner even for early validation and catch paths. AsyncLocalStorage
 * keeps that authority with the request across awaited tool effects without
 * asking every individual switch branch to remember a serialization step.
 */
interface ControlToolOutputScope {
  context: AgentControlToolContext;
  toolName: string;
}

const controlToolOutputScope = new AsyncLocalStorage<ControlToolOutputScope>();

export interface AgentControlToolDefinition {
  name: AgentControlToolName;
  description: string;
  inputSchema: Record<string, unknown>;
}

export const agentControlToolDefinitions: AgentControlToolDefinition[] = agentControlCapabilityManifest.map((tool) => ({
  name: tool.name,
  description: tool.description,
  inputSchema: agentControlInputSchema(tool),
}));

export interface AgentControlToolContext {
  kernel: AgentRuntimeKernel;
  /**
   * The adapter selected by the owning desktop surface.  New background work
   * must inherit this route rather than silently selecting a local provider.
   */
  defaultAdapterId?: string;
  /** Kernel-owned provider and role policy for the active control caller. */
  providerBoundary?: ProviderBoundary;
  executionRole?: AgentExecutionRole;
  /** Persisted caller session used for kernel-level spawn authority checks. */
  callerSessionId?: string;
  /** Kernel-synthesized authority; never copied from adapter/model metadata. */
  authorizedProducerJournal?: AgentSpawnProducerJournalDescriptor;
  authorizedCallerRunId?: string;
  /** Exact kernel capability identity for a model-visible control-tool result. */
  authorizedToolInvocation?: {
    invocationId: string;
    runId: string;
    attemptId: string;
    toolName: string;
    surfaceKind?: string;
    purpose?: string;
  };
  trustedUserControl?: boolean;
  getOwnerId?: () => string;
  /** Broker-owned authority checked immediately around every physical effect. */
  executionLease?: {
    readonly signal: AbortSignal;
    assertCurrentAuthority(): void | Promise<void>;
    /** Direct desktop control retains admitted children through owner transition. */
    retainRun?(runId: string): void;
  };
  recoverRunInput?: (adapterId: string) => Pick<ExecuteAgentRunInput, "maxAttempts" | "recoverAfterError">;
  buildMcpServers?: (
    mode: "ask" | "act",
    cwd: string | undefined,
    sessionKey: string | undefined,
    context: McpServerBuildContext,
  ) => Record<string, unknown>[];
}

interface PartialAgentSpawnCancellation {
  runId: string;
  accepted?: boolean;
  dispatchAttempted?: boolean;
  adapterAcknowledged?: boolean;
  error?: string;
}

class PartialAgentSpawnError extends Error {
  readonly code: string;
  readonly details: {
    admittedRunIds: string[];
    cancellations: PartialAgentSpawnCancellation[];
    cause: string;
  };

  constructor(input: {
    cause: unknown;
    cancellations: PartialAgentSpawnCancellation[];
  }) {
    const causeMessage = input.cause instanceof Error ? input.cause.message : String(input.cause);
    const cleanupFailed = input.cancellations.some((cancellation) => cancellation.error !== undefined);
    const causeCode = input.cause && typeof input.cause === "object" && "code" in input.cause
      ? String((input.cause as { code: unknown }).code)
      : "";
    super(cleanupFailed
      ? `Agent spawn failed after admitting children, and compensation failed for at least one child: ${causeMessage}`
      : `Agent spawn failed after admitting children; every admitted child was cancelled: ${causeMessage}`);
    this.name = "PartialAgentSpawnError";
    this.code = /^[a-z0-9_]{1,64}$/.test(causeCode)
      ? causeCode
      : cleanupFailed ? "partial_spawn_cleanup_failed" : "partial_spawn_compensated";
    this.details = {
      admittedRunIds: input.cancellations.map((cancellation) => cancellation.runId),
      cancellations: input.cancellations,
      cause: causeMessage,
    };
  }
}

function controlRunRecovery(
  context: AgentControlToolContext,
  adapterId: string,
): Pick<ExecuteAgentRunInput, "maxAttempts" | "recoverAfterError"> {
  return context.recoverRunInput?.(adapterId) ?? {};
}

function defaultControlAdapterId(context: AgentControlToolContext): string {
  return context.defaultAdapterId ?? "acp";
}

function controlSpawnProfile(
  context: AgentControlToolContext,
  ownerId: string,
): { adapterId: string; modelProfile: string | null; workingDirectory: string | undefined } {
  if (context.callerSessionId) {
    const profile = context.kernel.sessionExecutionProfile(context.callerSessionId, ownerId);
    return {
      adapterId: profile.adapterId,
      modelProfile: profile.modelProfile,
      workingDirectory: profile.workingDirectory || undefined,
    };
  }
  if (context.trustedUserControl) {
    const preference = context.kernel.defaultExecutionProfilePreference(ownerId);
    if (preference) {
      return {
        adapterId: preference.adapterId,
        modelProfile: preference.modelProfile,
        workingDirectory: preference.workingDirectory,
      };
    }
  }
  return {
    adapterId: defaultControlAdapterId(context),
    modelProfile: null,
    workingDirectory: undefined,
  };
}

function assertAdapterAllowedForControlRun(context: AgentControlToolContext, adapterId: string): void {
  if (!context.defaultAdapterId && !context.providerBoundary) {
    return;
  }
  const owningAdapterId = defaultControlAdapterId(context);
  resolveAdapterWithinBoundary({
    providerBoundary: context.providerBoundary ?? providerBoundaryForAdapter(owningAdapterId),
    defaultAdapterId: owningAdapterId,
    requestedAdapterId: adapterId,
  });
}

/**
 * A signed desktop action, or the explicit `provider` selector on the canonical
 * top-level spawn_agent tool, may start a new local-provider session. The
 * active bridge can still be pi-mono because it is only carrying the control
 * RPC; it is not the owner of the new session's credentials.
 *
 * An adapterId alone does not get this exception, and neither does any
 * parent-linked delegation. Those must stay inside the caller's persisted
 * provider boundary.
 */
function assertAdapterAllowedForTopLevelLocalProviderSpawn(
  context: AgentControlToolContext,
  adapterId: string,
  directedProvider?: "hermes" | "openclaw",
): void {
  const hasDirectedLocalProvider = directedProvider === adapterId;
  if (!context.trustedUserControl && !hasDirectedLocalProvider) {
    assertAdapterAllowedForControlRun(context, adapterId);
    return;
  }
  if (!isProductionAdapterId(adapterId)) {
    throw new Error(`Unknown production adapter: ${adapterId}`);
  }
  resolveAdapterWithinBoundary({
    providerBoundary: providerBoundaryForAdapter(adapterId),
    defaultAdapterId: adapterId,
    requestedAdapterId: adapterId,
  });
}

/**
 * Signed direct control resumes the target session's persisted boundary. This
 * keeps a user-selected Hermes/OpenClaw pill usable while the coordinator
 * bridge itself is using Omi cloud routing, and still prevents adapter changes
 * on either local or managed sessions.
 */
function assertAdapterAllowedForDirectSessionContinuation(
  context: AgentControlToolContext,
  adapterId: string,
  targetPolicy: Pick<AgentSession, "providerBoundary" | "defaultAdapterId">,
): void {
  if (!context.trustedUserControl) {
    assertAdapterAllowedForControlRun(context, adapterId);
    return;
  }
  resolveAdapterWithinBoundary({
    providerBoundary: targetPolicy.providerBoundary,
    defaultAdapterId: targetPolicy.defaultAdapterId,
    requestedAdapterId: adapterId,
  });
}

function assertAgentSpawningAllowed(context: AgentControlToolContext): void {
  if (context.executionRole === "leaf") {
    throw new Error("Background agents are leaf workers and cannot start additional agents.");
  }
}

function assertLeafControlToolsAllowed(context: AgentControlToolContext, name: string): void {
  if (!LEAF_AGENT_CONTROL_TOOLS.has(name)) return;
  if (!executionRoleAllowsTool(context.executionRole ?? "coordinator", name)) {
    throw new Error(
      name === "send_agent_message"
        ? "Leaf workers cannot continue agent sessions."
        : "Background agents are leaf workers and cannot start additional agents.",
    );
  }
}

function backgroundSpawnAuthority(context: AgentControlToolContext): {
  callerSessionId?: string;
  trustedUserSpawn?: boolean;
} {
  if (context.callerSessionId) {
    return { callerSessionId: context.callerSessionId };
  }
  if (context.trustedUserControl === true || context.executionRole !== "leaf") {
    return { trustedUserSpawn: true };
  }
  return {};
}

export const DEFAULT_LOCAL_OWNER_ID = "desktop-local-user";

export function withDefaultOwnerGuard(input: Record<string, unknown>, ownerGuard: string): Record<string, unknown> {
  if (Object.hasOwn(input, "ownerId")) {
    return input;
  }
  return { ...input, ownerId: ownerGuard };
}

export function withMergedOwnerGuard(
  input: Record<string, unknown>,
  ownerGuard: string | undefined,
  defaultOwnerGuard: string,
): Record<string, unknown> {
  if (!ownerGuard) {
    return withDefaultOwnerGuard(input, defaultOwnerGuard);
  }
  if (!Object.hasOwn(input, "ownerId")) {
    return { ...input, ownerId: ownerGuard };
  }
  const inputOwnerId = typeof input.ownerId === "string" ? input.ownerId.trim() : undefined;
  if (inputOwnerId !== ownerGuard) {
    throw new Error("Owner guards do not match");
  }
  return { ...input, ownerId: ownerGuard };
}

export function isAgentControlToolName(name: string): name is AgentControlToolName {
  return CONTROL_TOOL_NAME_SET.has(name);
}

async function executeAuthorizedControlEffect<T>(
  context: AgentControlToolContext,
  effect: () => T | Promise<T>,
): Promise<T> {
  await context.executionLease?.assertCurrentAuthority();
  if (context.executionLease?.signal.aborted) {
    throw context.executionLease.signal.reason instanceof Error
      ? context.executionLease.signal.reason
      : new Error("Run tool execution authority was revoked");
  }
  const result = await effect();
  await context.executionLease?.assertCurrentAuthority();
  return result;
}

export async function handleAgentControlToolCall(
  context: AgentControlToolContext,
  name: string,
  input: Record<string, unknown>,
): Promise<string> {
  return controlToolOutputScope.run({ context, toolName: name }, async () => {
    if (!isAgentControlToolName(name)) {
      return stringifyToolResult({
        error: {
          code: "unknown_control_tool",
          message: `Unknown control tool: ${name}`,
        },
      }, "failed");
    }
    if (name === "resolve_desktop_dispatch" && !context.trustedUserControl) {
      return stringifyToolResult({
        error: {
          code: "policy_denied",
          message: "resolve_desktop_dispatch requires trusted user control",
        },
      }, "failed");
    }

    try {
    assertLeafControlToolsAllowed(context, name);
    switch (name) {
      case "list_agent_sessions": {
        const parsed = agentControlToolSchemas.list_agent_sessions.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        // `background_agent` and `delegated_agent` describe execution intent,
        // not persisted session surfaces. Realtime models naturally choose
        // those semantic labels when asked about a child result; passing them
        // through as exact surface filters hides valid concrete surfaces such
        // as `floating_bar`. Treat them as leaf-role discovery aliases so a
        // newer coordinator session cannot win a small result limit.
        const isChildDiscovery = parsed.surfaceKind === "background_agent"
          || parsed.surfaceKind === "delegated_agent";
        // `closed` is an archival session state, not a child-run completion
        // state. Older realtime tool schemas exposed that enum, and models
        // naturally chose `closed` while asking for a finished background
        // agent's output. Preserve that intent only for the semantic child
        // discovery aliases; concrete session-management callers keep the
        // literal archival filter.
        const legacyClosedChildDiscovery = isChildDiscovery && parsed.status === "closed";
        const discoveredSessions = context.kernel.listSessions({
          ...parsed,
          ownerId,
          status: legacyClosedChildDiscovery ? undefined : parsed.status,
          surfaceKind: isChildDiscovery ? undefined : parsed.surfaceKind,
          executionRole: isChildDiscovery ? "leaf" : undefined,
          limit: legacyClosedChildDiscovery ? 200 : parsed.limit,
        });
        const sessions = legacyClosedChildDiscovery
          ? discoveredSessions
            .filter((summary) => terminalRunStatuses.has((summary.activeRun ?? summary.latestRun)?.status ?? ""))
            .slice(0, parsed.limit)
          : discoveredSessions;
        const overrides = context.kernel.listDesktopAttentionOverrides(ownerId);
        const projected = serializeAgentSessionsList(sessions, overrides);
        return stringifyToolResult(withToolResultEnvelope(
          context,
          "list_agent_sessions",
          serializeFullSessionListing(sessions, projected),
          projected,
          ownerId,
          context.callerSessionId ?? sessions[0]?.session.sessionId,
        ));
      }
      case "get_agent_run": {
        const parsed = agentControlToolSchemas.get_agent_run.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const details = context.kernel.getRun({
          ...parsed,
          ownerId,
        });
        const full = serializeRunDetails(details);
        return stringifyToolResult(withToolResultEnvelope(
          context,
          "get_agent_run",
          full,
          projectProviderPayload(full, "get_agent_run"),
          ownerId,
          details.session.sessionId,
        ));
      }
      case "build_desktop_awareness_snapshot": {
        const parsed = agentControlToolSchemas.build_desktop_awareness_snapshot.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const snapshot = context.kernel.buildDesktopAwarenessSnapshot({
          ...parsed,
          ownerId,
        });
        const serializedSnapshot = serializeAwarenessSnapshot(snapshot);
        const full = { snapshot: serializedSnapshot };
        // The realtime provider needs an artifact-backed preview, while the
        // local Swift coordinator needs owner/session/run roots it can use to
        // reconcile visible pills. A generic depth-limited preview can omit
        // `ownerId` and turn a valid read into a false lifecycle failure.
        const providerProjection = projectProviderPayload(full, "build_desktop_awareness_snapshot");
        return stringifyToolResult(withToolResultEnvelope(
          context,
          "build_desktop_awareness_snapshot",
          full,
          providerProjection,
          ownerId,
          context.callerSessionId ?? snapshot.sessions[0]?.session.sessionId,
          undefined,
          projectDirectControlAwarenessSnapshot(snapshot),
        ));
      }
      case "list_desktop_action_queue": {
        const parsed = agentControlToolSchemas.list_desktop_action_queue.parse(input);
        const actionQueue = context.kernel.listDesktopActionQueue({
          ...parsed,
          ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
        });
        return stringifyToolResult({ actionQueue });
      }
      case "get_desktop_open_loops": {
        const parsed = agentControlToolSchemas.get_desktop_open_loops.parse(input);
        const openLoops = context.kernel.getDesktopOpenLoops({
          ...parsed,
          ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
        });
        return stringifyToolResult({ openLoops });
      }
      case "build_desktop_context_packet": {
        const parsed = agentControlToolSchemas.build_desktop_context_packet.parse(input);
        const built = await executeAuthorizedControlEffect(context, () =>
          context.kernel.persistDesktopContextPacket({
            ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
            sessionId: parsed.sessionId ?? null,
            runId: parsed.runId ?? null,
            surfaceKind: parsed.surfaceKind,
            objective: parsed.objective,
            snippets: parsed.packetJson.snippets,
            selectedToolBundles: parsed.packetJson.selectedToolBundles,
            constraints: parsed.packetJson.constraints,
            evidenceRequired: parsed.packetJson.evidenceRequired,
            boundaryPolicy: parsed.packetJson.boundaryPolicy,
            ttlMs: parsed.ttlMs,
            retentionClass: parsed.retentionClass,
          }));
        return stringifyToolResult({
          packet: {
            ...built.packet,
            packetJson: built.packet.packetJson,
            redactedPreviewJson: built.packet.redactedPreviewJson,
          },
          accessLogs: built.accessLogs,
        });
      }
      case "route_desktop_intent": {
        const parsed = agentControlToolSchemas.route_desktop_intent.parse(input);
        const route = context.kernel.routeDesktopIntent({
          ...parsed,
          ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
          callerSessionId: context.callerSessionId,
          taskId: parsed.taskId ?? null,
        });
        return stringifyToolResult({ route });
      }
      case "evaluate_desktop_tool_policy": {
        const parsed = agentControlToolSchemas.evaluate_desktop_tool_policy.parse(input);
        const policy = evaluateDesktopToolPolicy({
          ...parsed,
          selectedBundles: parsed.selectedBundles as DesktopCoordinatorBundle[],
          requestedBundles: parsed.requestedBundles as DesktopCoordinatorBundle[] | undefined,
        });
        return stringifyToolResult({ policy });
      }
      case "create_desktop_dispatch": {
        const parsed = agentControlToolSchemas.create_desktop_dispatch.parse(input);
        const dispatch = await executeAuthorizedControlEffect(context, () => context.kernel.createDesktopDispatch({
          ...parsed,
          ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
          payloadJson: JSON.stringify(parsed.payload),
        }));
        return stringifyToolResult({ dispatch });
      }
      case "resolve_desktop_dispatch": {
        const parsed = agentControlToolSchemas.resolve_desktop_dispatch.parse(input);
        const result = await executeAuthorizedControlEffect(context, () => context.kernel.resolveDesktopDispatch(parsed.dispatchId, {
          ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
          status: parsed.status,
          resolvedBy: parsed.resolvedBy ?? "user",
          resolutionJson: JSON.stringify(parsed.resolution),
          grant: parsed.grant,
        }));
        return stringifyToolResult({
          dispatch: result.dispatch,
          grant: result.grant,
          event: result.event ? serializeEvent(result.event) : null,
        });
      }
      case "cancel_agent_run": {
        const parsed = agentControlToolSchemas.cancel_agent_run.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const cancellation = await executeAuthorizedControlEffect(context, () =>
          context.kernel.cancelRun(parsed.runId, { ownerId }));
        const details = context.kernel.getRun({
          runId: parsed.runId,
          ownerId,
          includeEvents: true,
          eventLimit: 100,
        });
        return stringifyToolResult({
          cancellation,
          run: serializeRun(details.run),
          attempts: details.attempts.map(serializeAttempt),
        });
      }
      case "inspect_agent_artifacts": {
        const parsed = agentControlToolSchemas.inspect_agent_artifacts.parse(input);
        const artifacts = context.kernel.inspectArtifacts({
          ...parsed,
          ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
        });
        return stringifyToolResult({
          artifacts: artifacts.map(serializeArtifact),
        });
      }
      case "read_tool_output": {
        const parsed = agentControlToolSchemas.read_tool_output.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const artifact = readToolOutputArtifact(context, parsed.artifactId, ownerId);
        const fullText = readLocalArtifactText(artifact.uri);
        const projectedText = truncateUtf8(fullText, parsed.maxBytes);
        return stringifyToolResult(withToolResultEnvelope(
          context,
          "read_tool_output",
          { artifactId: artifact.artifactId, output: fullText, truncated: false },
          { artifactId: artifact.artifactId, output: projectedText.text, truncated: projectedText.truncated },
          ownerId,
          artifact.sessionId,
          `artifact:${artifact.artifactId}`,
        ));
      }
      case "search_tool_output": {
        const parsed = agentControlToolSchemas.search_tool_output.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const artifact = readToolOutputArtifact(context, parsed.artifactId, ownerId);
        const fullText = readLocalArtifactText(artifact.uri);
        const needle = parsed.query.toLocaleLowerCase();
        const matches = fullText.split(/\r?\n/)
          .filter((line) => line.toLocaleLowerCase().includes(needle))
          .slice(0, parsed.maxMatches)
          .map((line) => truncateUtf8(line, 512).text);
        return stringifyToolResult(withToolResultEnvelope(
          context,
          "search_tool_output",
          { artifactId: artifact.artifactId, matches, matchCount: matches.length, fullOutput: fullText },
          { artifactId: artifact.artifactId, matches, matchCount: matches.length },
          ownerId,
          artifact.sessionId,
          `artifact:${artifact.artifactId}`,
        ));
      }
      case "update_agent_artifact_lifecycle": {
        const parsed = agentControlToolSchemas.update_agent_artifact_lifecycle.parse(input);
        const result = await executeAuthorizedControlEffect(context, () => context.kernel.updateArtifactLifecycle({
          ...parsed,
          ownerId: effectiveControlToolOwnerId(context, parsed.ownerId),
        }));
        return stringifyToolResult({
          artifact: serializeArtifact(result.artifact),
          changed: result.changed,
          event: result.event ? serializeEvent(result.event) : null,
        });
      }
      case "send_agent_message": {
        const parsed = agentControlToolSchemas.send_agent_message.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const targetPolicy = context.kernel.executionPolicyForOwnedSession(parsed.sessionId, ownerId);
        // A follow-up that names an agent this runtime doesn't have should say
        // how to install it — otherwise "now try it with codex" continues
        // silently on the session's agent and the user never learns why nothing
        // changed. Unlike a spawn, it is a notice beside the normal result, not
        // a refusal: the follow-up still runs on the session's agent, because a
        // passing mention ("like codex would") must not stop the task, and on
        // macOS, where the app cannot connect Codex, a refusal would block every
        // follow-up that mentions it.
        //
        // This reports only; it never reroutes. A session's adapter is fixed for
        // its lifetime (assertAdapterAllowedForDirectSessionContinuation resolves
        // every continuation within the session's own provider boundary), so
        // switching agents mid-session is a new spawn, not a message.
        const namedRoute = parsed.adapterId
          ? null
          : context.kernel.resolveAgentRoute(parsed.prompt, { needsTools: true });
        const agentUnavailable = namedRoute?.kind === "install_required"
          ? {
              adapterId: namedRoute.adapterId,
              message: namedRoute.guidance.message,
              commands: namedRoute.guidance.commands,
              docsUrl: namedRoute.guidance.docsUrl,
            }
          : undefined;
        const adapterId = parsed.adapterId ?? targetPolicy.defaultAdapterId;
        const agentSubstituted = namedRoute ? agentSubstitutionNotice(namedRoute, adapterId) : undefined;
        const sessionAgentExcluded = parsed.adapterId
          ? undefined
          : sessionAgentExclusionNotice(parsed.prompt, adapterId);
        assertAdapterAllowedForDirectSessionContinuation(context, adapterId, targetPolicy);
        rejectSynchronousNestedRun(context, adapterId, parsed.sessionId);
        const requestId = parsed.requestId ?? `send-${Date.now()}-${Math.random().toString(16).slice(2)}`;
        const routed = await executeAuthorizedControlEffect(context, () => context.kernel.applyDesktopIntentEffect(
          {
            ownerId,
            callerSessionId: context.callerSessionId,
            restrictiveCallerExecutionRole: context.executionRole,
            surfaceKind: parsed.originSurfaceKind,
            snapshotVersion: controlRouteSnapshotVersion(parsed.metadata),
            utterance: parsed.prompt,
            effect: "continue_run",
            syntaxFacts: {
              explicitSessionId: parsed.sessionId,
              explicitProvider: adapterId,
            },
          },
          () => context.kernel.sendAgentMessage({
            ...parsed,
            ...controlRunRecovery(context, adapterId),
            ownerId,
            requestId,
            metadata: { ...(parsed.metadata ?? {}) },
            authoritySignal: context.executionLease?.signal,
            mcpServers: buildControlRunMcpServers(context, {
              mode: parsed.mode,
              cwd: parsed.cwd,
              ownerId,
              requestId,
              clientId: parsed.clientId,
              adapterId,
              screenContext: true,
              executionRole: targetPolicy.executionRole,
            }),
          }),
        ));
        const result = routed.result;
        return stringifyToolResult({
          ...(agentUnavailable ? { agentUnavailable } : {}),
          ...(agentSubstituted ? { agentSubstituted } : {}),
          ...(sessionAgentExcluded ? { sessionAgentExcluded } : {}),
          routeDecision: routed.decision,
          session: serializeSession(result.session),
          run: serializeRun(result.run),
          attempt: serializeAttempt(result.attempt),
          adapterSessionId: result.adapterSessionId,
          terminalStatus: result.terminalStatus,
          text: result.text,
          artifacts: result.artifacts.map(serializeArtifact),
        });
      }
      case "spawn_background_agent": {
        assertAgentSpawningAllowed(context);
        const parsed = agentControlToolSchemas.spawn_background_agent.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const requestId = parsed.requestId ?? `background-${Date.now()}-${Math.random().toString(16).slice(2)}`;
        const spawnProfile = controlSpawnProfile(context, ownerId);
        // When the caller names no adapter, a spoken agent name gets a say;
        // otherwise "use codex to fix this" silently ran on whatever the
        // profile pointed at. Without a name, the caller's own default runs it.
        // Routing only ever considers agents this caller may start: the same
        // authority check the spawn applies below, and, for a caller inside a
        // session, that session's agent alone, because spawnBackgroundAgent
        // pins a child to its owning session's adapter (INV-AGENT-*).
        const namedAdapterId = parsed.adapterId ?? parsed.defaultAdapterId;
        const callerMayStart = (candidate: string): boolean => {
          if (context.callerSessionId && candidate !== spawnProfile.adapterId) return false;
          try {
            assertAdapterAllowedForTopLevelLocalProviderSpawn(context, candidate);
            return true;
          } catch {
            return false;
          }
        };
        const utteranceRoute = namedAdapterId
          ? null
          : context.kernel.resolveAgentRoute(parsed.prompt, { needsTools: true }, {
              defaultAdapterId: spawnProfile.adapterId,
              isAllowed: callerMayStart,
            });
        if (utteranceRoute?.kind === "install_required") {
          return stringifyToolResult({
            agentUnavailable: {
              adapterId: utteranceRoute.adapterId,
              message: utteranceRoute.guidance.message,
              commands: utteranceRoute.guidance.commands,
              docsUrl: utteranceRoute.guidance.docsUrl,
            },
          });
        }
        if (utteranceRoute?.kind === "not_allowed") {
          return stringifyToolResult({
            agentNotAllowed: {
              adapterId: utteranceRoute.adapterId,
              message: utteranceRoute.refusal,
            },
          });
        }
        // The profile default below could be the very agent the user ruled out.
        if (utteranceRoute?.kind === "no_agent_available" && utteranceRoute.refusal) {
          return stringifyToolResult({
            noAgentAvailable: {
              message: utteranceRoute.refusal,
              reasons: utteranceRoute.reasons,
            },
          });
        }
        // The route moves the task off the caller's default only when the user
        // named an agent, or ruled the default out; otherwise the default runs
        // it, even one this runtime does not list as a routing candidate.
        const defaultRuledOut = (negatedAgentsFrom(parsed.prompt) as readonly string[]).includes(
          spawnProfile.adapterId,
        );
        const adapterId =
          namedAdapterId ??
          (utteranceRoute?.kind === "route"
            && (utteranceRoute.explicit || utteranceRoute.requestedButIneligible || defaultRuledOut)
            ? utteranceRoute.adapterId
            : spawnProfile.adapterId);
        // The agents ranked behind this one ride along on the run, as the
        // kernel-owned `agentFallback` stamp (never caller metadata). A spawn
        // returns before its adapter executes, so nothing here can see a
        // failure; the fallback supervisor reads the stamp off the terminal run
        // event and retries on the next agent. A caller that named an adapter
        // explicitly gets an empty chain — its choice is not substituted. The
        // chain never leaves the credential scope of the agent that runs first:
        // a local agent never falls back to Omi cloud, nor the reverse.
        const leadScope = credentialScopeForBoundary(providerBoundaryForAdapter(adapterId));
        const fallbackChain =
          !namedAdapterId && utteranceRoute?.kind === "route"
            ? utteranceRoute.chain.filter(
                (candidate) =>
                  candidate !== adapterId
                  && credentialScopeForBoundary(providerBoundaryForAdapter(candidate)) === leadScope,
              )
            : [];
        // This caller's authority, persisted with the chain: the plan checks
        // every retry against it, so a retry can never start an agent the
        // caller itself could not have started here.
        const allowedAdapterIds = PRODUCTION_ADAPTER_IDS.filter(callerMayStart);
        const agentSubstituted = utteranceRoute ? agentSubstitutionNotice(utteranceRoute, adapterId) : undefined;
        const cwd = parsed.cwd ?? spawnProfile.workingDirectory;
        const model = parsed.model ?? spawnProfile.modelProfile ?? undefined;
        assertAdapterAllowedForTopLevelLocalProviderSpawn(context, adapterId);
        const routed = await executeAuthorizedControlEffect(context, () => context.kernel.applyDesktopIntentEffect(
          {
            ownerId,
            callerSessionId: context.callerSessionId,
            restrictiveCallerExecutionRole: context.executionRole,
            surfaceKind: parsed.originSurfaceKind,
            snapshotVersion: controlRouteSnapshotVersion(parsed.metadata),
            utterance: parsed.prompt,
            effect: "spawn_agent",
            syntaxFacts: {
              explicitProvider: adapterId,
              requestedAgentCount: 1,
            },
          },
          () => context.kernel.spawnBackgroundAgent({
            ...parsed,
            ...controlRunRecovery(context, adapterId),
            ...backgroundSpawnAuthority(context),
            adapterId,
            defaultAdapterId: adapterId,
            cwd,
            model,
            ownerId,
            requestId,
            surfaceKind: parsed.surfaceKind ?? "floating_bar",
            // Fallback keys a caller wrote are dropped here (and again by the
            // kernel); the chain is always overwritten, empty when there is none.
            metadata: withoutAgentFallbackMetadata(parsed.metadata),
            agentFallback: { chain: fallbackChain, allowedAdapterIds },
            authoritySignal: context.executionLease?.signal,
            mcpServers: buildControlRunMcpServers(context, {
              mode: parsed.mode,
              cwd,
              ownerId,
              requestId,
              clientId: parsed.clientId,
              adapterId,
              screenContext: true,
              executionRole: "leaf",
            }),
          }),
        ));
        const result = routed.result;
        context.executionLease?.retainRun?.(result.run.runId);
        return stringifyToolResult({
          ...(agentSubstituted ? { agentSubstituted } : {}),
          routeDecision: routed.decision,
          session: serializeSession(result.session),
          run: serializeRun(result.run),
          attempt: result.attempt ? serializeAttempt(result.attempt) : null,
        });
      }
      case "spawn_agent": {
        assertAgentSpawningAllowed(context);
        const parsed = authorizedSpawnAgentSchema.parse(input);
        const callerMetadata = { ...(parsed.metadata ?? {}) };
        const proposedProducerJournal = callerMetadata.producerJournal;
        delete callerMetadata.producerJournal;
        let producerJournal = context.authorizedProducerJournal;
        if (!producerJournal && context.trustedUserControl && proposedProducerJournal !== undefined) {
          producerJournal = parseAgentSpawnProducerJournalDescriptor(proposedProducerJournal);
          if (producerJournal.producerTurnId) {
            throw new Error("producerTurnId is reserved for kernel-authorized spawn invocations");
          }
        }
        const parentRunId = context.authorizedCallerRunId ?? parsed.parentRunId;
        if (context.authorizedCallerRunId && parsed.parentRunId && parsed.parentRunId !== context.authorizedCallerRunId) {
          throw new Error("Agent spawn parent run does not match authorized caller run");
        }
        if (parentRunId) {
          assertCanonicalRunId(parentRunId, "parentRunId");
        }
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const spawnProfile = controlSpawnProfile(context, ownerId);
        const requestId = parsed.requestId ?? `spawn-agent-${Date.now()}-${Math.random().toString(16).slice(2)}`;
        if (parsed.provider && parsed.adapterId && parsed.provider !== parsed.adapterId) {
          throw new Error("provider and adapterId must match when both are supplied");
        }
        const inheritedAdapterId = parentRunId
          ? context.kernel.defaultAdapterIdForRun(parentRunId)
          : spawnProfile.adapterId;
        // Older/retrained coordinator models sometimes emit the provider name
        // (`codex` or `openai-codex`) through the legacy adapterId escape hatch.
        // Two different things share that name. `openai-codex` is a provider
        // target inside the managed pi-mono boundary (Omi cloud running OpenAI's
        // models). `codex` is also a local adapter (adapters/codex.ts: the
        // user's own Codex CLI over ACP, local_user credential scope). From a
        // managed pi-mono parent, either alias can only mean the managed
        // provider, because a child may not leave its parent's boundary, so it
        // normalizes to pi-mono for the exact kernel-authorized primary-model
        // invocation which inherits an existing managed pi-mono run. Everywhere
        // else `codex` is taken literally as the local adapter, and
        // `openai-codex` (not an adapter) fails closed, as do direct/signed
        // control, unknown aliases and explicit providers.
        const isAuthorizedManagedPiAlias = Boolean(
          (parsed.adapterId === "codex" || parsed.adapterId === "openai-codex")
          && !parsed.provider
          && parentRunId
          && context.authorizedCallerRunId === parentRunId
          && context.authorizedProducerJournal
          && context.authorizedToolInvocation?.toolName === "spawn_agent"
          && context.executionRole === "coordinator"
          && context.providerBoundary === "managed_cloud"
          && inheritedAdapterId === "pi-mono"
        );
        const adapterId =
          (isAuthorizedManagedPiAlias ? "pi-mono" : parsed.adapterId) ??
          (parsed.provider === "openclaw" ? "openclaw" : parsed.provider === "hermes" ? "hermes" : undefined) ??
          inheritedAdapterId;
        /**
         * A kernel-authorized primary model tool carries its producing run so
         * the journal can attach the child to the exact assistant turn. That
         * applies to typed main chat as well as realtime, and a typed turn has
         * a producerTurnId. The journal link is provenance, not delegation:
         * an explicitly user-selected local provider must start as an
         * independent local-provider run rather than inherit pi-mono's
         * managed credential boundary.
         *
         * The exception remains narrow: the tool invocation, parent run, and
         * producer journal must all be kernel-authorized, the caller must be
         * the primary coordinator, and the provider must be explicit. Leaf
         * workers never receive this tool and ordinary parent-linked children
         * still stay inside their parent's provider boundary.
         */
        const isAuthorizedIndependentLocalProviderSpawn = Boolean(
          parentRunId
          && context.authorizedCallerRunId === parentRunId
          && context.authorizedProducerJournal
          && context.authorizedToolInvocation?.toolName === "spawn_agent"
          && context.executionRole === "coordinator"
          && parsed.provider
          && parsed.provider === adapterId
        );
        const inheritsParentExecutionProfile = Boolean(parentRunId) && !isAuthorizedIndependentLocalProviderSpawn;
        const cwd = parsed.cwd ?? (inheritsParentExecutionProfile ? undefined : spawnProfile.workingDirectory);
        // An explicitly selected local provider is a new credential/model
        // boundary.  Its adapter owns model selection, so it must not inherit
        // the managed Omi model profile from the realtime coordinator (for
        // example `omi-sonnet`, which Hermes/OpenClaw cannot use with a Codex
        // ChatGPT account).  An explicitly supplied model remains intentional
        // user/provider input; ordinary parent-linked children still inherit.
        const model = parsed.model ?? (
          inheritsParentExecutionProfile || parsed.provider
            ? undefined
            : spawnProfile.modelProfile ?? undefined
        );
        if (inheritsParentExecutionProfile) {
          assertAdapterAllowedForControlRun(context, adapterId);
        } else {
          assertAdapterAllowedForTopLevelLocalProviderSpawn(context, adapterId, parsed.provider);
        }
        const childSurfaceKind = parsed.visible ? "floating_bar" : "delegated_agent";
        const childExternalRefKind = parsed.visible ? "pill" : undefined;
        const producerContextSnapshot = (!parentRunId || isAuthorizedIndependentLocalProviderSpawn) && producerJournal
          ? context.kernel.contextSnapshotForExactSurface(ownerId, producerJournal.surface)
          : undefined;
        const routed = await context.kernel.applyDesktopIntentEffect(
          {
            ownerId,
            callerSessionId: context.callerSessionId,
            restrictiveCallerExecutionRole: context.executionRole,
            surfaceKind: parsed.originSurfaceKind,
            snapshotVersion: controlRouteSnapshotVersion(parsed.metadata),
            utterance: parsed.objective,
            effect: "spawn_agent",
            syntaxFacts: {
              parentRunId,
              explicitProvider: parsed.provider ?? null,
              requestedAgentCount: parsed.requestedAgentCount,
            },
          },
          async () => {
            const siblings: Array<
              | { kind: "delegated"; result: Awaited<ReturnType<AgentRuntimeKernel["delegateAgent"]>> }
              | { kind: "background"; result: Awaited<ReturnType<AgentRuntimeKernel["spawnBackgroundAgent"]>> }
            > = [];
            try {
              for (let index = 0; index < parsed.requestedAgentCount; index += 1) {
                const ordinal = index + 1;
                const siblingRequestId = parsed.requestedAgentCount === 1 ? requestId : `${requestId}:${ordinal}`;
                const siblingExternalRefId = parsed.visible
                  ? parsed.requestedAgentCount === 1
                    ? (parsed.externalRefId ?? randomUUID())
                    : randomUUID()
                  : parsed.externalRefId;
                const titleSuffix = parsed.requestedAgentCount === 1 ? "" : ` (${ordinal}/${parsed.requestedAgentCount})`;
                const childTitle = `${parsed.title ?? `${parentRunId ? "Delegated" : "Background"}: ${parsed.objective.slice(0, 80)}`}${titleSuffix}`;
                const siblingProducerJournal = producerJournal && siblingExternalRefId
                  ? {
                      ...producerJournal,
                      continuityKey: parsed.requestedAgentCount === 1
                        ? producerJournal.continuityKey
                        : `${producerJournal.continuityKey}:${ordinal}`,
                      pillId: siblingExternalRefId,
                      objective: parsed.objective,
                      title: childTitle,
                    }
                  : undefined;
                const siblingMetadata = {
                  ...callerMetadata,
                  visible: parsed.visible,
                  siblingOrdinal: ordinal,
                  ...(parsed.brief ? { brief: parsed.brief } : {}),
                  ...(parsed.requestedAgentCount > 1 && parsed.externalRefId
                    ? { siblingGroupExternalRefId: parsed.externalRefId }
                    : {}),
                  ...(parsed.visible && siblingExternalRefId ? { pillId: siblingExternalRefId } : {}),
                  ...(siblingProducerJournal ? { producerJournal: siblingProducerJournal } : {}),
                };
                const mcpServers = buildControlRunMcpServers(context, {
                  mode: "act",
                  cwd,
                  ownerId,
                  requestId: siblingRequestId,
                  clientId: parsed.clientId,
                  adapterId: adapterId ?? defaultControlAdapterId(context),
                  surfaceKind: childSurfaceKind,
                  externalRefKind: childExternalRefKind,
                  externalRefId: siblingExternalRefId,
                  screenContext: true,
                  executionRole: "leaf",
                });
                if (inheritsParentExecutionProfile) {
                  if (!parentRunId) {
                    throw new Error("Parent-linked agent spawn is missing its parent run");
                  }
                  const result = await executeAuthorizedControlEffect(context, () => context.kernel.delegateAgent({
                    ...controlRunRecovery(context, adapterId ?? defaultControlAdapterId(context)),
                    mode: "spawn",
                    parentRunId,
                    objective: parsed.objective,
                    ownerId,
                    requestId: siblingRequestId,
                    adapterId,
                    defaultAdapterId: adapterId,
                    childSurfaceKind,
                    childExternalRefKind,
                    childExternalRefId: siblingExternalRefId,
                    childTitle,
                    cwd,
                    model,
                    runMode: "act",
                    clientId: parsed.clientId,
                    metadata: siblingMetadata,
                    toolPolicy: parsed.toolPolicy,
                    authoritySignal: context.executionLease?.signal,
                    mcpServers,
                  }));
                  siblings.push({
                    kind: "delegated",
                    result,
                  });
                  context.executionLease?.retainRun?.(result.childRun.runId);
                } else {
                  const result = await executeAuthorizedControlEffect(context, () => context.kernel.spawnBackgroundAgent({
                    ...controlRunRecovery(context, adapterId ?? defaultControlAdapterId(context)),
                    ...(isAuthorizedIndependentLocalProviderSpawn
                      ? { trustedUserSpawn: true }
                      : backgroundSpawnAuthority(context)),
                    ownerId,
                    clientId: parsed.clientId,
                    requestId: siblingRequestId,
                    prompt: parsed.objective,
                    title: childTitle,
                    surfaceKind: childSurfaceKind,
                    externalRefKind: childExternalRefKind,
                    externalRefId: siblingExternalRefId,
                    adapterId,
                    defaultAdapterId: adapterId,
                    cwd,
                    model,
                    mode: "act",
                    metadata: {
                      ...siblingMetadata,
                      provider: parsed.provider ?? null,
                    },
                    toolPolicy: parsed.toolPolicy,
                    admittedContextSnapshot: producerContextSnapshot,
                    authoritySignal: context.executionLease?.signal,
                    mcpServers,
                  }));
                  siblings.push({
                    kind: "background",
                    result,
                  });
                  context.executionLease?.retainRun?.(result.run.runId);
                }
              }
            } catch (error) {
              if (siblings.length === 0) throw error;
              const cancellations: PartialAgentSpawnCancellation[] = [];
              for (const sibling of siblings) {
                const runId = sibling.kind === "delegated"
                  ? sibling.result.childRun.runId
                  : sibling.result.run.runId;
                try {
                  const cancellation = await context.kernel.cancelRun(runId, { ownerId });
                  cancellations.push({
                    runId,
                    accepted: cancellation.accepted,
                    dispatchAttempted: cancellation.dispatchAttempted,
                    adapterAcknowledged: cancellation.adapterAcknowledged,
                  });
                } catch (cancellationError) {
                  cancellations.push({
                    runId,
                    error: cancellationError instanceof Error
                      ? cancellationError.message
                      : String(cancellationError),
                  });
                }
              }
              throw new PartialAgentSpawnError({ cause: error, cancellations });
            }
            return siblings;
          },
        );
        const agents = routed.result.map((sibling) => sibling.kind === "delegated"
          ? {
              kind: sibling.kind,
              delegation: serializeDelegation(sibling.result.delegation),
              session: serializeSession(sibling.result.childSession),
              run: serializeRun(sibling.result.childRun),
              attempt: sibling.result.childAttempt ? serializeAttempt(sibling.result.childAttempt) : null,
            }
          : {
              kind: sibling.kind,
              delegation: null,
              session: serializeSession(sibling.result.session),
              run: serializeRun(sibling.result.run),
              attempt: sibling.result.attempt ? serializeAttempt(sibling.result.attempt) : null,
            });
        const first = agents[0]!;
        return stringifyToolResult({
          routeDecision: routed.decision,
          requestedAgentCount: parsed.requestedAgentCount,
          agents,
          delegation: first.delegation,
          session: first.session,
          run: first.run,
          attempt: first.attempt,
        });
      }
      case "run_agent_and_wait": {
        assertAgentSpawningAllowed(context);
        const parsed = agentControlToolSchemas.run_agent_and_wait.parse(input);
        assertCanonicalRunId(parsed.parentRunId, "parentRunId");
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const requestId = parsed.requestId ?? `run-and-wait-${Date.now()}-${Math.random().toString(16).slice(2)}`;
        const adapterId = parsed.adapterId ?? context.kernel.defaultAdapterIdForRun(parsed.parentRunId);
        assertAdapterAllowedForControlRun(context, adapterId);
        const routed = await executeAuthorizedControlEffect(context, () => context.kernel.applyDesktopIntentEffect(
          {
            ownerId,
            callerSessionId: context.callerSessionId,
            restrictiveCallerExecutionRole: context.executionRole,
            surfaceKind: parsed.originSurfaceKind,
            snapshotVersion: controlRouteSnapshotVersion(parsed.metadata),
            utterance: parsed.objective,
            effect: "spawn_agent",
            syntaxFacts: {
              parentRunId: parsed.parentRunId,
              explicitProvider: adapterId,
              requestedAgentCount: 1,
            },
          },
          () => context.kernel.delegateAgent({
            ...controlRunRecovery(context, adapterId),
            mode: "call",
            parentRunId: parsed.parentRunId,
            objective: parsed.objective,
            context: parsed.context,
            ownerId,
            requestId,
            adapterId,
            defaultAdapterId: adapterId,
            cwd: parsed.cwd,
            model: parsed.model,
            runMode: parsed.runMode,
            clientId: parsed.clientId,
            maxDepth: parsed.maxDepth,
            maxBudgetUsd: parsed.maxBudgetUsd,
            metadata: { ...(parsed.metadata ?? {}) },
            authoritySignal: context.executionLease?.signal,
            mcpServers: buildControlRunMcpServers(context, {
              mode: parsed.runMode,
              cwd: parsed.cwd,
              ownerId,
              requestId,
              clientId: parsed.clientId,
              adapterId,
              screenContext: true,
              executionRole: "leaf",
            }),
          }),
        ));
        const result = routed.result;
        return stringifyToolResult({
          routeDecision: routed.decision,
          delegation: serializeDelegation(result.delegation),
          session: serializeSession(result.childSession),
          run: serializeRun(result.childRun),
          attempt: result.childAttempt ? serializeAttempt(result.childAttempt) : null,
          adapterSessionId: result.adapterSessionId ?? null,
          terminalStatus: result.terminalStatus ?? null,
          result: result.result
            ? {
                ...result.result,
                artifacts: result.result.artifacts.map(serializeArtifact),
              }
            : null,
        });
      }
      case "set_desktop_attention_override": {
        const parsed = agentControlToolSchemas.set_desktop_attention_override.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const override = await executeAuthorizedControlEffect(context, () => context.kernel.setDesktopAttentionOverride({
          ownerId,
          subjectKind: parsed.subjectKind,
          subjectId: parsed.subjectId,
          dismissedAtMs: parsed.dismissed ? Date.now() : null,
          hiddenUntilMs: parsed.hiddenUntilMs ?? null,
          reason: parsed.reason ?? null,
        }));
        return stringifyToolResult({ override });
      }
      case "prepare_workstream_continuity": {
        const parsed = agentControlToolSchemas.prepare_workstream_continuity.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const migration = await executeAuthorizedControlEffect(context, () =>
          context.kernel.migrateTaskSessionsToWorkstreams({
            ownerId,
            mappings: parsed.taskIds.map((taskId) => ({
              taskId,
              workstreamId: parsed.workstreamId,
            })),
          }));
        let importedSession = null;
        if (parsed.checkpoint) {
          const now = Date.now();
          const createdAtMs = now;
          const checkpoint: WorkstreamContinuationCheckpoint = {
            checkpointId: parsed.checkpoint.checkpointId,
            ownerId,
            workstreamId: parsed.workstreamId,
            sourceRuntimeId: parsed.checkpoint.runtimeId,
            canonicalSummary: parsed.checkpoint.contextSummary,
            redactedCanonicalSummary: parsed.checkpoint.contextSummary,
            summarySensitivityTier: "private",
            currentTask: null,
            selectedEvents: [],
            artifactHeads: [],
            provenance: {
              snapshotVersion: `backend-checkpoint:${parsed.checkpoint.lastEventSequence}`,
              fetchedAtMs: now,
              source: "canonical_backend",
            },
            evidenceRefs: parsed.checkpoint.evidenceRefs as EvidenceRef[],
            lastEventSequence: parsed.checkpoint.lastEventSequence,
            createdAtMs,
            expiresAtMs: now + 7 * 24 * 60 * 60 * 1_000,
          };
          importedSession = await executeAuthorizedControlEffect(context, () =>
            context.kernel.importWorkstreamContinuationCheckpoint(checkpoint));
        }
        const session = await executeAuthorizedControlEffect(context, () => context.kernel.resolveWorkstreamSession({
          ownerId,
          workstreamId: parsed.workstreamId,
        }));
        const summary = context.kernel
          .listSessions({ ownerId, surfaceKind: "workstream", limit: 200 })
          .find((candidate) => candidate.session.sessionId === session.agentSessionId);
        const run = summary?.activeRun ?? summary?.latestRun ?? null;
        return stringifyToolResult({
          migration,
          importedSession,
          session,
          run: run
            ? {
                runId: run.runId,
                status: run.status,
                statusText: run.finalText,
                errorMessage: run.errorMessage,
                updatedAtMs: run.updatedAtMs,
                completedAtMs: run.completedAtMs,
              }
            : null,
          deliveries: context.kernel
            .listArtifactDeliveries({
              ownerId,
              targetRef: parsed.workstreamId,
              statuses: ["pending", "failed", "retrying"],
            })
            .map(serializeContinuityDelivery),
        });
      }
      case "persist_workstream_continuity": {
        const parsed = agentControlToolSchemas.persist_workstream_continuity.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const contextPacket = await executeAuthorizedControlEffect(context, () =>
          context.kernel.persistWorkstreamContextPacket({
            ownerId,
            workstreamId: parsed.workstreamId,
            objective: "Continue canonical workstream",
            context: parsed.context as unknown as WorkstreamProductContext,
          }));
        const artifactVersions: Array<ReturnType<AgentRuntimeKernel["persistWorkstreamArtifactVersion"]>> = [];
        for (const artifact of parsed.artifacts) {
          artifactVersions.push(await executeAuthorizedControlEffect(context, () =>
            context.kernel.persistWorkstreamArtifactVersion({
              ownerId,
              workstreamId: parsed.workstreamId,
              logicalKey: artifact.logicalKey,
              evidenceRefs: artifact.evidenceRefs as EvidenceRef[],
              sourceArtifactId: artifact.sourceArtifactId,
              artifact: {
                kind: artifact.kind,
                role: artifact.role,
                uri: artifact.uri,
                displayName: artifact.displayName ?? null,
                mimeType: artifact.mimeType ?? null,
                contentHash: artifact.contentHash ?? null,
                sizeBytes: artifact.sizeBytes ?? null,
                runId: artifact.runId ?? null,
                attemptId: artifact.attemptId ?? null,
                metadataJson: "{}",
              },
            })));
        }
        const checkpoint = await executeAuthorizedControlEffect(context, () =>
          context.kernel.exportWorkstreamContinuationCheckpoint({
            ownerId,
            workstreamId: parsed.workstreamId,
            // Device-local citations can support the local artifact record, but
            // must not cross the backend checkpoint boundary without a separate
            // export approval. The durable checkpoint remains useful with its
            // canonical evidence subset.
            context: canonicalCheckpointContext(parsed.context as unknown as WorkstreamProductContext),
            ttlMs: parsed.ttlMs,
          }));
        const artifactDeliveries: Array<ReturnType<AgentRuntimeKernel["queueArtifactDelivery"]>> = [];
        for (const [index, version] of artifactVersions.entries()) {
          const contentHash = version.artifact.contentHash ?? hashReadableFileArtifact(version.artifact.uri);
          artifactDeliveries.push(await executeAuthorizedControlEffect(context, () =>
            context.kernel.queueArtifactDelivery({
              deliveryId: `artifactDelivery:workstream:${parsed.workstreamId}:${parsed.artifacts[index]!.sourceArtifactId}`,
              artifactId: version.artifact.artifactId,
              ownerId,
              sourceSessionId: version.artifact.sessionId,
              sourceRunId: version.artifact.runId,
              sourceAttemptId: version.artifact.attemptId,
              intendedSurface: "canonical_workstream",
              targetKind: "task_chat",
              targetRef: parsed.workstreamId,
              contentHash,
              deliveryStatus: contentHash ? "pending" : "cancelled",
              errorJson: contentHash
                ? null
                : JSON.stringify({
                  code: "local_only_artifact",
                  message: "Artifact has no content hash and is not a readable local file",
                }),
              receiptJson: JSON.stringify({
                kind: "artifact_descriptor",
                sourceArtifactId: parsed.artifacts[index]!.sourceArtifactId,
                logicalKey: version.logicalKey,
                artifactKind: version.artifact.kind,
                uri: version.artifact.uri,
                contentHash,
                sourceRunId: version.artifact.runId,
                evidenceRefs: version.evidenceRefs,
              }),
            })));
        }
        const checkpointArtifactId = `artifact_${checkpoint.checkpointId}`;
        let checkpointArtifact;
        try {
          checkpointArtifact = context.kernel.inspectArtifacts({
            artifactId: checkpointArtifactId,
            ownerId,
            limit: 1,
          })[0];
        } catch {
          checkpointArtifact = undefined;
        }
        if (!checkpointArtifact) {
          const session = await executeAuthorizedControlEffect(context, () => context.kernel.resolveWorkstreamSession({
            ownerId,
            workstreamId: parsed.workstreamId,
          }));
          checkpointArtifact = await executeAuthorizedControlEffect(context, () => context.kernel.persistArtifact({
            artifactId: checkpointArtifactId,
            sessionId: session.agentSessionId,
            kind: "workstream_continuation_checkpoint",
            role: "checkpoint",
            uri: `omi-artifact://workstream-checkpoint/${checkpoint.checkpointId}`,
            displayName: "Workstream continuation checkpoint",
            metadata: { checkpoint },
          }));
        }
        const checkpointDelivery = await executeAuthorizedControlEffect(context, () =>
          context.kernel.queueArtifactDelivery({
            deliveryId: `artifactDelivery:workstream-checkpoint:${checkpoint.checkpointId}`,
            artifactId: checkpointArtifact.artifactId,
            ownerId,
            sourceSessionId: checkpointArtifact.sessionId,
            intendedSurface: "canonical_workstream",
            targetKind: "task_chat",
            targetRef: parsed.workstreamId,
            receiptJson: JSON.stringify({
              kind: "continuation_checkpoint",
              checkpoint,
            }),
          }));
        return stringifyToolResult({
          contextPacket: { packetId: contextPacket.packet.packetId },
          artifactVersions: artifactVersions.map((version, index) => ({
            sourceArtifactId: parsed.artifacts[index]?.sourceArtifactId,
            logicalKey: version.logicalKey,
            version: version.version,
            supersedesArtifactId: version.supersedesArtifactId,
            evidenceRefs: version.evidenceRefs,
            artifact: serializeArtifact(version.artifact),
          })),
          checkpoint,
          deliveries: [...artifactDeliveries, checkpointDelivery]
            .filter((delivery) => delivery.deliveryStatus !== "delivered" && delivery.deliveryStatus !== "cancelled")
            .map(serializeContinuityDelivery),
        });
      }
      case "persist_prepared_workstream_artifact": {
        const parsed = agentControlToolSchemas.persist_prepared_workstream_artifact.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const version = await executeAuthorizedControlEffect(context, () =>
          context.kernel.persistAuthorizedPreparedArtifact({
            ownerId,
            workstreamId: parsed.workstreamId,
            logicalKey: parsed.logicalKey,
            evidenceRefs: parsed.evidenceRefs as EvidenceRef[],
            sourceArtifactId: parsed.sourceArtifactId,
            grantId: parsed.grantId,
            artifact: {
              kind: parsed.kind,
              role: "result",
              uri: parsed.uri,
              contentHash: parsed.contentHash,
              metadataJson: JSON.stringify({ status: "awaiting_review" }),
            },
          }));
        const delivery = await executeAuthorizedControlEffect(context, () =>
          context.kernel.queueArtifactDelivery({
            deliveryId: `artifactDelivery:workstream:${parsed.workstreamId}:${parsed.sourceArtifactId}`,
            artifactId: version.artifact.artifactId,
            ownerId,
            sourceSessionId: version.artifact.sessionId,
            sourceRunId: version.artifact.runId,
            sourceAttemptId: version.artifact.attemptId,
            intendedSurface: "canonical_workstream",
            targetKind: "task_chat",
            targetRef: parsed.workstreamId,
            contentHash: parsed.contentHash,
            receiptJson: JSON.stringify({
              kind: "artifact_descriptor",
              sourceArtifactId: parsed.sourceArtifactId,
              logicalKey: version.logicalKey,
              artifactKind: version.artifact.kind,
              uri: version.artifact.uri,
              contentHash: parsed.contentHash,
              sourceRunId: version.artifact.runId,
              evidenceRefs: version.evidenceRefs,
            }),
          }));
        return stringifyToolResult({
          artifactVersion: {
            sourceArtifactId: parsed.sourceArtifactId,
            logicalKey: version.logicalKey,
            version: version.version,
            supersedesArtifactId: version.supersedesArtifactId,
            evidenceRefs: version.evidenceRefs,
            artifact: serializeArtifact(version.artifact),
          },
          deliveries:
            delivery.deliveryStatus === "delivered" || delivery.deliveryStatus === "cancelled"
              ? []
              : [serializeContinuityDelivery(delivery)],
        });
      }
      case "resolve_workstream_continuity_delivery": {
        const parsed = agentControlToolSchemas.resolve_workstream_continuity_delivery.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const current = context.kernel
          .listArtifactDeliveries({ ownerId, limit: 500 })
          .find((delivery) => delivery.deliveryId === parsed.deliveryId);
        if (!current) throw new Error(`Unknown continuity delivery ${parsed.deliveryId}`);
        const delivery = await executeAuthorizedControlEffect(context, () =>
          context.kernel.updateArtifactDelivery(parsed.deliveryId, {
            ownerId,
            deliveryStatus: parsed.status,
            attemptCount: current.attemptCount + 1,
            receiptJson: parsed.receipt ? JSON.stringify(parsed.receipt) : current.receiptJson,
            errorJson: parsed.error ? JSON.stringify(parsed.error) : current.errorJson,
            deliveredAtMs: parsed.status === "delivered" ? Date.now() : null,
          }));
        return stringifyToolResult({
          delivery: serializeContinuityDelivery(delivery),
        });
      }
      case "project_workstream_continuity": {
        const parsed = agentControlToolSchemas.project_workstream_continuity.parse(input);
        const ownerId = effectiveControlToolOwnerId(context, parsed.ownerId);
        const projection = context.kernel.projectWorkstreamContinuity({
          ownerId,
          workstreamId: parsed.workstreamId,
        });
        return stringifyToolResult({
          projection: {
            ...projection,
            artifactVersions: projection.artifactVersions.map((version) => ({
              ...version,
              artifact: serializeArtifact(version.artifact),
            })),
          },
        });
      }
    }
    } catch (error) {
      const rawCode = error && typeof error === "object" && "code" in error
        ? String((error as { code: unknown }).code)
        : "";
      const routeReasonCode = error && typeof error === "object" && "reasonCode" in error
        ? String((error as { reasonCode: unknown }).reasonCode)
        : "";
      const details = error instanceof PartialAgentSpawnError ? error.details : undefined;
      // A directed local provider is a user-visible capability, not an opaque
      // routing failure. Keep this translation at the control-tool boundary so
      // every surface (including PTT) receives the same bounded recovery state.
      const requestedDirectedProvider = name === "spawn_agent"
        && (input.provider === "hermes" || input.provider === "openclaw")
        ? input.provider
        : undefined;
      const isProviderSetupNeeded = (rawCode === "provider_unavailable" || routeReasonCode === "provider_unavailable")
        && requestedDirectedProvider !== undefined;
      const isAuthorizedExternalSpawnAdmission = name === "spawn_agent"
        && context.authorizedCallerRunId !== undefined
        && context.authorizedProducerJournal !== undefined;
      const errorCode = error instanceof z.ZodError
        ? "invalid_tool_input"
        : isProviderSetupNeeded ? "provider_setup_needed"
        : /^[a-z0-9_]{1,64}$/.test(rawCode) ? rawCode : "control_tool_failed";
      return stringifyToolResult({
        error: {
          // Realtime callers consume this response through a model tool result,
          // so an admission failure needs a stable recovery signal rather than
          // an adapter/policy exception that may contain implementation detail.
          code: isAuthorizedExternalSpawnAdmission && errorCode === "control_tool_failed"
            ? "external_spawn_admission_failed"
            : errorCode,
          message: isAuthorizedExternalSpawnAdmission && errorCode === "control_tool_failed"
            ? "The requested agent could not be started. Try again."
            : isProviderSetupNeeded
              ? `${requestedDirectedProvider === "hermes" ? "Hermes" : "OpenClaw"} needs setup before it can run an agent.`
            : error instanceof Error ? error.message : String(error),
          ...(isProviderSetupNeeded ? { provider: requestedDirectedProvider } : {}),
          ...(isAuthorizedExternalSpawnAdmission ? { retryable: true } : {}),
          ...(details ? { details } : {}),
        },
      }, "failed");
    }
  });
}

export function buildControlRunMcpServers(
  context: AgentControlToolContext,
  input: {
    mode: "ask" | "act";
    cwd?: string;
    ownerId: string;
    requestId: string;
    clientId: string;
    adapterId: string;
    surfaceKind?: string;
    externalRefKind?: string;
    externalRefId?: string;
    screenContext?: boolean;
    executionRole?: AgentExecutionRole;
  },
): Record<string, unknown>[] | undefined {
  if (!context.buildMcpServers) {
    return undefined;
  }
  const servers = context.buildMcpServers(input.mode, input.cwd, undefined, {
    ownerId: input.ownerId,
    requestId: input.requestId,
    clientId: input.clientId,
    adapterId: input.adapterId,
    protocolVersion: 2,
    surfaceKind: input.surfaceKind,
    externalRefKind: input.externalRefKind,
    externalRefId: input.externalRefId,
    includeSwiftBackedTools: true,
    screenContext: input.screenContext === true,
    executionRole: input.executionRole,
  });
  return servers;
}

function assertCanonicalRunId(value: string, fieldName: string): void {
  if (!value.startsWith("run_")) {
    throw new Error(
      `${fieldName} must be a canonical Omi run_id starting with "run_"; omit it for a top-level background agent`,
    );
  }
}

function controlRouteSnapshotVersion(metadata: Record<string, unknown> | undefined): string {
  const value = metadata?.contextSnapshotVersion ?? metadata?.snapshotVersion;
  return typeof value === "string" && value.trim() ? value.trim() : "snapshot:control-unversioned";
}

function controlToolOwnerId(context: AgentControlToolContext): string {
  const ownerId = context.getOwnerId?.().trim();
  return ownerId || "desktop-local-user";
}


function effectiveControlToolOwnerId(context: AgentControlToolContext, requestedOwnerId?: string): string {
  const activeOwnerId = controlToolOwnerId(context);
  const ownerGuard = requestedOwnerId?.trim();
  if (requestedOwnerId !== undefined && !ownerGuard) {
    throw new Error("Requested ownerId cannot be empty");
  }
  if (ownerGuard && ownerGuard !== activeOwnerId) {
    throw new Error("Requested ownerId does not match the active control owner");
  }
  return activeOwnerId;
}

function rejectSynchronousNestedRun(context: AgentControlToolContext, adapterId: string, sessionId?: string): void {
  if (!context.kernel.isAdapterRegistered(adapterId)) {
    return;
  }
  if (
    (sessionId && context.kernel.hasActiveExecutionForSessionAdapter(sessionId, adapterId)) ||
    !context.kernel.hasExecutionCapacityForAdapter(adapterId)
  ) {
    throw new Error(
      `Synchronous ${adapterId} control-tool runs are unavailable while that adapter is already executing; use spawn mode or retry after the current run finishes.`,
    );
  }
}

// Direct desktop control is authenticated local IPC, not a provider tool
// response. It still has a bounded payload so UI reconciliation cannot be held
// hostage by historical state, but it must not inherit the provider budget and
// lose structural roots such as the active owner.
const MAX_DIRECT_CONTROL_TOOL_RESULT_BYTES = 128 * 1024;

function isDirectControlOutput(context: AgentControlToolContext | undefined): boolean {
  return context?.trustedUserControl === true && context.callerSessionId === undefined;
}

function controlToolResultByteBudget(context: AgentControlToolContext | undefined): number {
  return isDirectControlOutput(context)
    ? MAX_DIRECT_CONTROL_TOOL_RESULT_BYTES
    : toolResultBudgetBytes(
      context?.authorizedToolInvocation?.toolName ?? "unknown_control_tool",
      context?.authorizedToolInvocation?.surfaceKind === "realtime"
        || context?.authorizedToolInvocation?.surfaceKind === "realtime_voice"
        ? "realtime_voice"
        : "desktop_chat",
    );
}

function controlToolResultProvenance(
  context: AgentControlToolContext | undefined,
  toolName: string,
): ToolResultEnvelope["provenance"] {
  const authorized = context?.authorizedToolInvocation;
  if (authorized) {
    // The capability tuple is the only identity a provider may observe. This
    // applies equally to validation, budget, and catch branches.
    return {
      invocationId: authorized.invocationId,
      runId: authorized.runId,
      attemptId: authorized.attemptId,
      toolName: authorized.toolName,
    };
  }
  return {
    invocationId: `control:${toolName}:${randomUUID()}`,
    runId: context?.authorizedCallerRunId ?? "unknown",
    attemptId: "unknown",
    toolName,
  };
}

/**
 * Provider-facing results carry one typed envelope.  The compact response is
 * useful in a realtime turn, while the full local result is recoverable by a
 * canonical artifact reference instead of being silently discarded.
 */
function withToolResultEnvelope(
  context: AgentControlToolContext,
  toolName: string,
  fullPayload: Record<string, unknown>,
  projectedPayload: Record<string, unknown>,
  ownerId: string,
  sessionId: string | undefined,
  existingFullOutputRef?: string,
  directProjectedPayload?: Record<string, unknown>,
): Record<string, unknown> {
  const byteBudget = controlToolResultByteBudget(context);
  const fullJson = JSON.stringify(fullPayload);
  const originalBytes = Buffer.byteLength(fullJson, "utf8");
  // A trusted desktop-control caller is a local UI/control-plane consumer, not
  // a model-visible realtime response. Preserve its typed schema whenever the
  // result fits the local bridge, and compact structurally (never into a JSON
  // string preview) only when it does not. This is the shared boundary used by
  // every coordinator action, including `get_agent_run`.
  const responsePayload = isDirectControlOutput(context)
    ? (directProjectedPayload ?? projectDirectControlPayload(fullPayload))
    : projectedPayload;
  const projectedBytes = Buffer.byteLength(JSON.stringify(responsePayload), "utf8");
  // Small structural projections are normal response shaping, not an
  // artifact-backed truncation. Once the full payload cannot cross the
  // provider boundary (or the caller supplied an existing canonical ref),
  // it must be recoverable or become a typed failure.
  const needsArtifactBackedProjection = originalBytes > projectedBytes
    && (existingFullOutputRef !== undefined || originalBytes > byteBudget);
  const fullOutputRef = needsArtifactBackedProjection
    ? existingFullOutputRef
      ?? (sessionId
      ? persistToolOutputArtifact(context, ownerId, sessionId, toolName, fullJson)
      : null)
    : null;
  if (needsArtifactBackedProjection && fullOutputRef === null) {
    return JSON.parse(stringifyProjectedControlSuccess(
      toolName, fullJson, originalBytes, null, context,
    )) as Record<string, unknown>;
  }
  const isRecoverableProjection = needsArtifactBackedProjection && fullOutputRef !== null;
  const result = {
    ...responsePayload,
    toolResultEnvelope: makeToolResultEnvelope({
      status: "succeeded",
      truncated: isRecoverableProjection,
      originalBytes: isRecoverableProjection ? originalBytes : projectedBytes,
      projectedBytes,
      fullOutputRef,
      provenance: controlToolResultProvenance(context, toolName),
    }),
  };
  if (Buffer.byteLength(JSON.stringify({ ok: true, ...result }), "utf8") > byteBudget) {
    const recoveredRef = fullOutputRef ?? (sessionId
      ? persistToolOutputArtifact(context, ownerId, sessionId, toolName, fullJson)
      : null);
    return JSON.parse(stringifyProjectedControlSuccess(
      toolName, fullJson, originalBytes, recoveredRef, context,
    )) as Record<string, unknown>;
  }
  return result;
}

function persistToolOutputArtifact(
  context: AgentControlToolContext,
  ownerId: string,
  sessionId: string,
  toolName: string,
  fullJson: string,
): string | null {
  try {
    const rootDir = defaultArtifactRoot();
    const directory = join(rootDir, TOOL_OUTPUT_DIRECTORY_NAME, ownerId, sessionId);
    mkdirSync(directory, { recursive: true });
    const path = join(directory, `${toolName}-${randomUUID()}.json`);
    writeFileSync(path, `${fullJson}\n`, "utf8");
    maybePruneExpiredToolOutputs(rootDir);
    const artifact = context.kernel.persistArtifact({
      sessionId,
      kind: "tool_output",
      role: "tool_output",
      uri: pathToFileURL(path).toString(),
      displayName: `${toolName} full output`,
      mimeType: "application/json",
      contentHash: `sha256:${createHash("sha256").update(fullJson).digest("hex")}`,
      sizeBytes: Buffer.byteLength(fullJson, "utf8"),
      metadata: { toolName, projection: "provider_bounded", ownerId },
    });
    return `artifact:${artifact.artifactId}`;
  } catch {
    return null;
  }
}

function readToolOutputArtifact(context: AgentControlToolContext, artifactId: string, ownerId: string): AgentArtifact {
  const canonicalArtifactId = artifactId.startsWith("artifact:") ? artifactId.slice("artifact:".length) : artifactId;
  const artifact = context.kernel.inspectArtifacts({ artifactId: canonicalArtifactId, ownerId, limit: 1 })[0];
  if (!artifact || artifact.role !== "tool_output") {
    throw new Error("Tool output artifact was not found");
  }
  return artifact;
}

function readLocalArtifactText(uri: string): string {
  if (!uri.startsWith("file://")) throw new Error("Tool output artifact is not locally readable");
  return readFileSync(fileURLToPath(uri), "utf8");
}

function truncateUtf8(text: string, maxBytes: number): { text: string; truncated: boolean } {
  if (Buffer.byteLength(text, "utf8") <= maxBytes) return { text, truncated: false };
  let end = Math.min(text.length, maxBytes);
  while (end > 0 && Buffer.byteLength(text.slice(0, end), "utf8") > maxBytes) end -= 1;
  return { text: text.slice(0, end), truncated: true };
}

/**
 * The one and only provider-result finalizer for control tools. It owns both
 * normal and error output so malformed input, denied policy, and unexpected
 * throws cannot bypass the envelope/artifact contract.
 */
function stringifyToolResult(
  payload: Record<string, unknown>,
  requestedStatus?: "succeeded" | "failed" | "cancelled",
): string {
  const scope = controlToolOutputScope.getStore();
  const toolName = scope?.toolName ?? "unscoped_control_tool";
  // Realtime spawn results have a second, stricter compaction boundary in the
  // protocol relay (`compactRealtimeSpawnToolResult`).  Do not run the generic
  // provider projection first: accepted spawn payloads contain the durable
  // child run/session/attempt lifecycle under `agents[0]`, and that projection
  // can legitimately be hundreds of KB when the admitted context is large.
  // The relay compacts the full accepted result into the bounded canonical
  // child receipt before it reaches Swift or a provider. Typed/main-chat
  // callers keep the normal projection path below.
  if (
    toolName === "spawn_agent"
      && scope?.context.authorizedToolInvocation?.toolName === "spawn_agent"
      && scope?.context.authorizedProducerJournal
      && ["realtime", "realtime_voice"].includes(scope.context.authorizedProducerJournal.surface.surfaceKind)
      && Array.isArray(payload.agents)
      && payload.agents.length > 0
      && !Object.hasOwn(payload, "error")
      && payload.toolResultEnvelope === undefined
  ) {
    return stringifyRealtimeSpawnPrecompactResult(payload, requestedStatus, scope.context);
  }
  const existingEnvelope = payload.toolResultEnvelope;
  if (existingEnvelope) {
    // Dedicated detail tools have already persisted the complete source before
    // returning their compact projection. Preserve that reference verbatim.
    try {
      assertToolResultEnvelope(existingEnvelope);
      const sourceEnvelope = existingEnvelope;
      const status = requestedStatus ?? sourceEnvelope.status;
      const envelope = makeToolResultEnvelope({
        status,
        truncated: sourceEnvelope.truncated,
        originalBytes: sourceEnvelope.originalBytes,
        projectedBytes: sourceEnvelope.projectedBytes,
        fullOutputRef: sourceEnvelope.fullOutputRef,
        provenance: controlToolResultProvenance(scope?.context, toolName),
      });
      const result = JSON.stringify({ ok: status === "succeeded", ...payload, toolResultEnvelope: envelope });
      if (Buffer.byteLength(result, "utf8") <= controlToolResultByteBudget(scope?.context)) return result;
      if (status === "succeeded") {
        return stringifyProjectedControlSuccess(toolName, JSON.stringify(payload), envelope.originalBytes, envelope.fullOutputRef, scope?.context);
      }
      if (status === "cancelled") {
        return stringifyProjectedControlCancellation(toolName, envelope.originalBytes, envelope.fullOutputRef, scope?.context);
      }
      return stringifyProviderBudgetFailure(toolName, envelope.originalBytes, envelope.fullOutputRef, scope?.context);
    } catch {
      // An invalid envelope is itself an untrusted transport value. Continue
      // through the finalizer below so it becomes a typed bounded failure.
    }
  }

  const fullJson = JSON.stringify(payload) ?? "{}";
  const originalBytes = Buffer.byteLength(fullJson, "utf8");
  const status = requestedStatus ?? (Object.hasOwn(payload, "error") ? "failed" : "succeeded");
  const ownerId = scope ? safeControlToolOwnerId(scope.context) : null;
  const sessionId = scope ? scope.context.callerSessionId ?? findSessionIdForToolOutput(payload) : undefined;
  let persistedFullOutputRef: string | null | undefined;
  const candidates = [
    payload,
    ...([[512, 24, 32], [256, 16, 24], [128, 10, 16], [64, 6, 10], [32, 3, 8]] as const)
      .map((limits) => compactProviderPayload(payload, ...limits)),
  ];

  for (const projectedPayload of candidates) {
    const projectedJson = JSON.stringify(projectedPayload) ?? "{}";
    const projectedBytes = Buffer.byteLength(projectedJson, "utf8");
    const projected = projectedBytes < originalBytes;
    if (projected && persistedFullOutputRef === undefined) {
      persistedFullOutputRef = ownerId && sessionId && scope
        ? persistToolOutputArtifact(scope.context, ownerId, sessionId, toolName, fullJson)
        : null;
    }
    const fullOutputRef = projected ? persistedFullOutputRef ?? null : null;
    if (projected && !fullOutputRef) {
      if (status === "succeeded") {
        return stringifyProjectedControlSuccess(toolName, fullJson, originalBytes, null, scope?.context);
      }
      if (status === "cancelled") {
        return stringifyProjectedControlCancellation(toolName, originalBytes, null, scope?.context);
      }
      return stringifyProjectedControlSuccess(toolName, fullJson, originalBytes, null, scope?.context);
    }
    const toolResultEnvelope = makeToolResultEnvelope({
      status,
      truncated: projected,
      originalBytes: projected ? originalBytes : projectedBytes,
      projectedBytes,
      fullOutputRef,
      provenance: controlToolResultProvenance(scope?.context, toolName),
    });
    const result = JSON.stringify({
      ok: status === "succeeded",
      ...projectedPayload,
      toolResultEnvelope,
    });
    if (Buffer.byteLength(result, "utf8") <= controlToolResultByteBudget(scope?.context)) return result;
  }

  if (status === "succeeded") {
    return stringifyProjectedControlSuccess(toolName, fullJson, originalBytes, persistedFullOutputRef ?? null, scope?.context);
  }
  if (status === "cancelled") {
    return stringifyProjectedControlCancellation(
      toolName, originalBytes, persistedFullOutputRef ?? null, scope?.context,
    );
  }
  return stringifyProjectedControlSuccess(
    toolName, fullJson, originalBytes, persistedFullOutputRef ?? null, scope?.context,
  );
}

function stringifyProjectedControlSuccess(
  toolName: string,
  fullJson: string,
  originalBytes: number,
  existingRef: string | null,
  context: AgentControlToolContext | undefined,
): string {
  if (isDirectControlOutput(context)) {
    return stringifyProjectedDirectControlSuccess(toolName, fullJson, originalBytes, existingRef, context!);
  }
  const budget = controlToolResultByteBudget(context);
  const ownerId = context ? safeControlToolOwnerId(context) : null;
  const sessionId = context?.callerSessionId;
  let persistedRef: string | null | undefined = existingRef ?? undefined;
  const recoveryRef = (): string => {
    if (persistedRef === undefined) {
      persistedRef = ownerId && sessionId && context
        ? persistToolOutputArtifact(context, ownerId, sessionId, toolName, fullJson)
        : null;
    }
    return persistedRef ?? "artifact:unavailable";
  };
  for (let reserve = 768; reserve < budget; reserve += 256) {
    const projection = projectToolResultPayload({
      toolName,
      result: fullJson,
      purpose: context?.authorizedToolInvocation?.purpose
        ? truncateUtf8(context.authorizedToolInvocation.purpose, 256).text
        : undefined,
      maxBytes: Math.max(0, budget - reserve),
    });
    const projectedBytes = Buffer.byteLength(JSON.stringify(projection), "utf8");
    const truncated = !projectionIsComplete(projection);
    if (truncated && projectedBytes >= originalBytes) continue;
    const result = JSON.stringify({
      ok: true,
      ...projection,
      toolResultEnvelope: makeToolResultEnvelope({
        status: "succeeded",
        truncated,
        originalBytes: truncated ? originalBytes : projectedBytes,
        projectedBytes,
        fullOutputRef: truncated ? recoveryRef() : null,
        purpose: context?.authorizedToolInvocation?.purpose
          ? truncateUtf8(context.authorizedToolInvocation.purpose, 256).text
          : undefined,
        provenance: controlToolResultProvenance(context, toolName),
      }),
    });
    if (Buffer.byteLength(result, "utf8") <= budget) {
      if (truncated) recordControlProjectionFallback(toolName, originalBytes, projectedBytes);
      return result;
    }
  }
  const projection = { text: "Tool result available via fullOutputRef.", omitted: {} };
  const projectedBytes = Buffer.byteLength(JSON.stringify(projection), "utf8");
  recordControlProjectionFallback(toolName, originalBytes, projectedBytes);
  return JSON.stringify({
    ok: true,
    ...projection,
    toolResultEnvelope: makeToolResultEnvelope({
      status: "succeeded",
      truncated: true,
      originalBytes,
      projectedBytes,
      fullOutputRef: recoveryRef(),
      provenance: controlToolResultProvenance(context, toolName),
    }),
  });
}

function stringifyProjectedDirectControlSuccess(
  toolName: string,
  fullJson: string,
  originalBytes: number,
  existingRef: string | null,
  context: AgentControlToolContext,
): string {
  const budget = controlToolResultByteBudget(context);
  let parsed: Record<string, unknown>;
  try {
    const value = JSON.parse(fullJson) as unknown;
    parsed = value && typeof value === "object" && !Array.isArray(value)
      ? value as Record<string, unknown>
      : { result: value };
  } catch {
    parsed = { result: fullJson };
  }
  const typedPayload = { ...parsed };
  delete typedPayload.ok;
  delete typedPayload.toolResultEnvelope;
  const canonicalOriginalBytes = Math.max(originalBytes, Buffer.byteLength(fullJson, "utf8"));
  const ownerId = safeControlToolOwnerId(context);
  const sessionId = context.callerSessionId ?? findSessionIdForToolOutput(typedPayload);
  const fullOutputRef = existingRef ?? (ownerId && sessionId
    ? persistToolOutputArtifact(context, ownerId, sessionId, toolName, fullJson)
    : null);
  if (!fullOutputRef) {
    return stringifyToolOutputPersistFailure(toolName, canonicalOriginalBytes, context);
  }

  const candidates = [
    projectDirectControlPayload(typedPayload),
    ...([[256, 16, 24], [128, 8, 16], [64, 4, 8], [32, 2, 4]] as const)
      .map((limits) => compactProviderPayload(typedPayload, ...limits)),
  ];
  for (const projectedPayload of candidates) {
    const projectedBytes = Buffer.byteLength(JSON.stringify(projectedPayload), "utf8");
    if (projectedBytes >= canonicalOriginalBytes) continue;
    const result = JSON.stringify({
      ...projectedPayload,
      ok: true,
      toolResultEnvelope: makeToolResultEnvelope({
        status: "succeeded",
        truncated: true,
        originalBytes: canonicalOriginalBytes,
        projectedBytes,
        fullOutputRef,
        provenance: controlToolResultProvenance(context, toolName),
      }),
    });
    if (Buffer.byteLength(result, "utf8") <= budget) {
      recordControlProjectionFallback(toolName, canonicalOriginalBytes, projectedBytes);
      return result;
    }
  }

  // The final shape is still typed and retains array omission accounting.
  const projection = compactProviderPayload(typedPayload, 16, 1, 1);
  const projectedBytes = Buffer.byteLength(JSON.stringify(projection), "utf8");
  recordControlProjectionFallback(toolName, canonicalOriginalBytes, projectedBytes);
  return JSON.stringify({
    ...projection,
    ok: true,
    toolResultEnvelope: makeToolResultEnvelope({
      status: "succeeded",
      truncated: true,
      originalBytes: canonicalOriginalBytes,
      projectedBytes,
      fullOutputRef,
      provenance: controlToolResultProvenance(context, toolName),
    }),
  });
}

function stringifyToolOutputPersistFailure(
  toolName: string,
  originalBytes: number,
  context: AgentControlToolContext,
): string {
  const failure = {
    error: {
      code: "tool_output_persist_failed",
      message: "The full tool output could not be persisted for recovery.",
      originalBytes,
    },
  };
  const projectedBytes = Buffer.byteLength(JSON.stringify(failure), "utf8");
  return JSON.stringify({
    ok: false,
    ...failure,
    toolResultEnvelope: makeToolResultEnvelope({
      status: "failed",
      truncated: false,
      originalBytes: projectedBytes,
      projectedBytes,
      fullOutputRef: null,
      provenance: controlToolResultProvenance(context, toolName),
    }),
  });
}

function recordControlProjectionFallback(toolName: string, originalBytes: number, projectedBytes: number): void {
  // Mirrors index.ts logErr: a bounded projection of a successful result is
  // routine, so emit a plain operational line through a pipe-safe stderr write
  // instead of error-level console output that can throw on a destroyed pipe.
  try {
    process.stderr.write(
      `[agent] fallback area=tool_result_projection outcome=degraded toolName=${toolName} originalBytes=${originalBytes} projectedBytes=${projectedBytes}\n`);
  } catch {
    // Parent stderr pipe is gone; nothing to record.
  }
}

function stringifyProjectedControlCancellation(
  toolName: string,
  originalBytes: number,
  existingRef: string | null,
  context: AgentControlToolContext | undefined,
): string {
  const cancellation = {
    cancellation: { code: "cancelled", message: "The tool operation was cancelled." },
  };
  const projectedBytes = Buffer.byteLength(JSON.stringify(cancellation), "utf8");
  const truncated = existingRef !== null && originalBytes > projectedBytes;
  return JSON.stringify({
    ok: false,
    ...cancellation,
    toolResultEnvelope: makeToolResultEnvelope({
      status: "cancelled",
      truncated,
      originalBytes: truncated ? originalBytes : projectedBytes,
      projectedBytes,
      fullOutputRef: truncated ? existingRef : null,
      provenance: controlToolResultProvenance(context, toolName),
    }),
  });
}

/**
 * Preserve the complete accepted spawn shape until the realtime relay can
 * derive its compact semantic child receipt. This is intentionally scoped to
 * a kernel-authorized realtime producer; every other control-tool caller still
 * uses `stringifyToolResult`'s bounded projection/artifact behavior.
 */
function stringifyRealtimeSpawnPrecompactResult(
  payload: Record<string, unknown>,
  requestedStatus: "succeeded" | "failed" | "cancelled" | undefined,
  context: AgentControlToolContext,
): string {
  const fullJson = JSON.stringify(payload) ?? "{}";
  const bytes = Buffer.byteLength(fullJson, "utf8");
  const status = requestedStatus ?? (Object.hasOwn(payload, "error") ? "failed" : "succeeded");
  const ownerId = safeControlToolOwnerId(context);
  const fullOutputRef = ownerId && context.callerSessionId
    ? persistToolOutputArtifact(context, ownerId, context.callerSessionId, "spawn_agent", fullJson)
    : null;
  // The second compaction boundary removes the large run/context fields. Keep
  // the source envelope explicitly artifact-backed so the relay's finalizer
  // can preserve the complete control result while replacing its projection.
  // `projectedBytes` describes that downstream projection target, not the
  // precompact JSON emitted here; the relay validates the source envelope but
  // remeasures and reprojects the payload before any provider observes it.
  // A missing artifact is not silently relabeled as an untruncated success.
  if (!fullOutputRef) {
    if (status === "succeeded") {
      return stringifyProjectedControlSuccess("spawn_agent", fullJson, bytes, null, context);
    }
    if (status === "cancelled") {
      return stringifyProjectedControlCancellation("spawn_agent", bytes, null, context);
    }
    return stringifyProviderBudgetFailure("spawn_agent", bytes, null, context);
  }
  const envelope = makeToolResultEnvelope({
    status,
    truncated: true,
    originalBytes: bytes,
    projectedBytes: Math.min(
      Math.max(0, bytes - 1),
      toolResultBudgetBytes("spawn_agent", "realtime_voice"),
    ),
    fullOutputRef,
    provenance: controlToolResultProvenance(context, "spawn_agent"),
  });
  return JSON.stringify({
    ok: status === "succeeded",
    ...payload,
    toolResultEnvelope: envelope,
  });
}

function stringifyProviderBudgetFailure(
  toolName: string,
  originalBytes?: number,
  fullOutputRef: string | null = null,
  context: AgentControlToolContext | undefined = controlToolOutputScope.getStore()?.context,
): string {
  const failure = {
    error: {
      code: "tool_result_exceeded_provider_budget",
      message: "The tool result exceeded the provider budget and was not delivered.",
    },
  };
  const projectedBytes = Buffer.byteLength(JSON.stringify(failure), "utf8");
  const truncated = fullOutputRef !== null && (originalBytes ?? projectedBytes) > projectedBytes;
  return JSON.stringify({
    ok: false,
    ...failure,
    toolResultEnvelope: makeToolResultEnvelope({
      status: "failed",
      truncated,
      originalBytes: truncated ? originalBytes! : projectedBytes,
      projectedBytes,
      fullOutputRef: truncated ? fullOutputRef : null,
      provenance: controlToolResultProvenance(context, toolName),
    }),
  });
}

function safeControlToolOwnerId(context: AgentControlToolContext): string | null {
  try {
    return controlToolOwnerId(context);
  } catch {
    return null;
  }
}

function findSessionIdForToolOutput(value: unknown, depth = 0): string | undefined {
  if (depth > 6 || !value || typeof value !== "object") return undefined;
  if (Array.isArray(value)) {
    for (const item of value.slice(0, 64)) {
      const sessionId = findSessionIdForToolOutput(item, depth + 1);
      if (sessionId) return sessionId;
    }
    return undefined;
  }
  const record = value as Record<string, unknown>;
  if (typeof record.sessionId === "string" && record.sessionId.startsWith("ses_")) return record.sessionId;
  for (const key of ["session", "sessions", "run", "runs", "snapshot", "route", "dispatch", "result"]) {
    const sessionId = findSessionIdForToolOutput(record[key], depth + 1);
    if (sessionId) return sessionId;
  }
  return undefined;
}

/**
 * Last-resort transport guard for every control-tool branch. Operations with a
 * recoverable full result use `withToolResultEnvelope`; this path makes an
 * unexpected oversize response a typed failure instead of a provider-specific
 * disconnect or an unbounded JSONL frame.
 */
function providerBudgetFailure(
  toolName: string,
  context: AgentControlToolContext | undefined = controlToolOutputScope.getStore()?.context,
): Record<string, unknown> {
  const failure = {
    error: {
      code: "tool_result_exceeded_provider_budget",
      message: "The tool result exceeded the provider budget and was not delivered.",
    },
  };
  const bytes = Buffer.byteLength(JSON.stringify(failure), "utf8");
  return {
    ...failure,
    toolResultEnvelope: makeToolResultEnvelope({
      status: "failed",
      truncated: false,
      originalBytes: bytes,
      projectedBytes: bytes,
      fullOutputRef: null,
      provenance: controlToolResultProvenance(context, toolName),
    }),
  };
}

/** A compact projection for detail endpoints whose stored JSON can be huge. */
function projectProviderPayload(fullPayload: Record<string, unknown>, toolName: string): Record<string, unknown> {
  // Preserve structural roots used by the coordinator while deriving the
  // compaction target from the manifest-owned provider budget. The canonical
  // projector below remains the sole final fit check.
  const maximumProjectedBytes = Math.max(
    256,
    toolResultBudgetBytes(toolName, "realtime_voice") - PROVIDER_DETAIL_PROJECTION_RESERVE_BYTES,
  );
  for (const limits of [[512, 24, 32], [256, 16, 24], [128, 10, 16], [64, 6, 10]] as const) {
    const compact = compactProviderPayload(fullPayload, ...limits);
    if (Buffer.byteLength(JSON.stringify(compact), "utf8") <= maximumProjectedBytes) return compact;
  }
  return compactProviderPayload(fullPayload, 64, 6, 10);
}

/**
 * Desktop automation and the Swift coordinator parse these values as JSON.
 * Their contract must remain structurally usable even when one historical run
 * contains a large stored context or event ledger. Keep a small reserve for
 * the typed envelope and artifact reference, then progressively compact the
 * same object shape rather than returning a provider-only string preview.
 */
function projectDirectControlPayload(fullPayload: Record<string, unknown>): Record<string, unknown> {
  const maximumProjectedBytes = MAX_DIRECT_CONTROL_TOOL_RESULT_BYTES - PROVIDER_TOOL_RESULT_BUDGET_BYTES;
  if (Buffer.byteLength(JSON.stringify(fullPayload), "utf8") <= maximumProjectedBytes) return fullPayload;
  for (const limits of [[4096, 200, 128], [2048, 128, 96], [1024, 64, 64], [512, 32, 40]] as const) {
    const compact = compactProviderPayload(fullPayload, ...limits);
    if (Buffer.byteLength(JSON.stringify(compact), "utf8") <= maximumProjectedBytes) return compact;
  }
  return compactProviderPayload(fullPayload, 256, 16, 24);
}

const OMITTED_PROVIDER_VALUE = Symbol("omitted_provider_value");

/**
 * Central defensive projection for model-visible control results. Dedicated
 * operations retain a full artifact reference; this fallback keeps unrelated
 * control responses structurally useful and under the transport ceiling.
 */
function compactProviderPayload(
  payload: Record<string, unknown>,
  stringLimit = 512,
  arrayLimit = 24,
  fieldLimit = 32,
): Record<string, unknown> {
  return compactProviderValue(payload, "", 0, stringLimit, arrayLimit, fieldLimit) as Record<string, unknown>;
}

function compactProviderValue(
  value: unknown,
  key: string,
  depth: number,
  stringLimit: number,
  arrayLimit: number,
  fieldLimit: number,
): unknown {
  const lowerKey = key.toLocaleLowerCase();
  if (lowerKey.includes("surfacecontext") || lowerKey.includes("admittedcontext") || lowerKey === "renderedcontext") {
    return OMITTED_PROVIDER_VALUE;
  }
  if (typeof value === "string") {
    return truncateUtf8(value, stringLimit).text;
  }
  if (Array.isArray(value)) {
    const retained = value.length <= arrayLimit
      ? value
      : [...value.slice(0, Math.min(3, arrayLimit)), ...value.slice(-(arrayLimit - Math.min(3, arrayLimit)))];
    const items = retained
      .map((item) => compactProviderValue(item, "", depth + 1, stringLimit, arrayLimit, fieldLimit))
      .filter((item) => item !== OMITTED_PROVIDER_VALUE);
    if (value.length > items.length) items.push({ truncatedItemCount: value.length - items.length });
    return items;
  }
  if (!value || typeof value !== "object") return value;
  if (depth >= 5) return { projection: "depth_limited" };
  const actualFieldLimit = depth == 0 ? Math.max(fieldLimit, 64) : fieldLimit;
  const entries = Object.entries(value as Record<string, unknown>).slice(0, actualFieldLimit);
  const compact: Record<string, unknown> = {};
  for (const [childKey, childValue] of entries) {
    const projected = compactProviderValue(childValue, childKey, depth + 1, stringLimit, arrayLimit, fieldLimit);
    if (projected !== OMITTED_PROVIDER_VALUE) compact[childKey] = projected;
  }
  if (Object.keys(value as Record<string, unknown>).length > entries.length) {
    compact.truncatedFieldCount = Object.keys(value as Record<string, unknown>).length - entries.length;
  }
  return compact;
}

function serializeContinuityDelivery(delivery: {
  deliveryId: string;
  artifactId: string;
  deliveryStatus: string;
  attemptCount: number;
  receiptJson: string | null;
  errorJson: string | null;
}): Record<string, unknown> {
  return {
    deliveryId: delivery.deliveryId,
    artifactId: delivery.artifactId,
    status: delivery.deliveryStatus,
    attemptCount: delivery.attemptCount,
    payload: delivery.receiptJson ? JSON.parse(delivery.receiptJson) : {},
    error: delivery.errorJson ? JSON.parse(delivery.errorJson) : null,
  };
}

function canonicalCheckpointContext(context: WorkstreamProductContext): WorkstreamProductContext {
  const canonicalEvidence = (refs: EvidenceRef[] | undefined): EvidenceRef[] | undefined =>
    refs?.filter((ref) => ref.scope === "canonical");
  return {
    ...context,
    selectedEvents: context.selectedEvents?.map((event) => ({
      ...event,
      evidenceRefs: canonicalEvidence(event.evidenceRefs),
    })),
    artifactHeads: context.artifactHeads?.map((artifact) => ({
      ...artifact,
      evidenceRefs: canonicalEvidence(artifact.evidenceRefs),
    })),
  };
}

function hashReadableFileArtifact(uri: string): string | null {
  if (!uri.startsWith("file://")) return null;
  try {
    return `sha256:${createHash("sha256")
      .update(readFileSync(fileURLToPath(uri)))
      .digest("hex")}`;
  } catch {
    return null;
  }
}

function serializeAgentSessionsList(
  sessions: Parameters<typeof serializeSessionSummary>[0][],
  overrides: {
    subjectKind: string;
    subjectId: string;
    dismissedAtMs?: number | null;
    hiddenUntilMs?: number | null;
  }[],
): Record<string, unknown> {
  // This result is used directly as a realtime provider tool response. Keep
  // the canonical list well below the provider's aggregate-turn budget so a
  // routine status lookup cannot prevent the provider from speaking the
  // completed child result it just found.
  // Reserve room for the common ToolResultEnvelope. The final guard above is
  // authoritative and protects every provider response from transport drift.
  const maximumSerializedBytes = PROVIDER_TOOL_RESULT_BUDGET_BYTES - PROVIDER_RESULT_ENVELOPE_RESERVE_BYTES;
  const dismissed = new Set(
    overrides
      .filter((override) => override.dismissedAtMs != null || (override.hiddenUntilMs ?? 0) > Date.now())
      .map((override) => `${override.subjectKind}:${override.subjectId}`),
  );
  // Keep the canonical list operation compact. A session's persisted run input
  // can include hundreds of kilobytes of surface context, and returning that
  // here used to make a routine realtime `list_agent_sessions` response exceed
  // provider WebSocket limits. Full run/session detail remains available from
  // `get_agent_run` and the internal awareness snapshot.
  const serializedSessions: Record<string, unknown>[] = [];
  const floatingAgentPills: Record<string, unknown>[] = [];
  const taskAgents: Record<string, unknown>[] = [];
  let truncated = false;

  for (const summary of sessions) {
    const serializedSession = serializeSessionListSummary(summary);
    const run = summary.activeRun ?? summary.latestRun;
    const runId = run?.runId ?? null;
    const sessionId = summary.session.sessionId;
    const surfaceKind = summary.session.surfaceKind;
    const floatingPill = (
      (surfaceKind === "floating_bar" || surfaceKind === "background_agent" || surfaceKind === "floating_pill")
      && !(runId && dismissed.has(`run:${runId}`))
      && !dismissed.has(`session:${sessionId}`)
    ) ? serializeFloatingPillSnapshot(summary) : null;
    const taskAgent = surfaceKind === "task_chat" ? serializeTaskAgentSnapshot(summary) : null;

    serializedSessions.push(serializedSession);
    if (floatingPill) floatingAgentPills.push(floatingPill);
    if (taskAgent) taskAgents.push(taskAgent);
    const candidate = {
      sessions: serializedSessions,
      task_agents: taskAgents,
      floating_agent_pills: floatingAgentPills,
      truncated: false,
      fetched_session_count: sessions.length,
    };
    if (Buffer.byteLength(JSON.stringify({ ok: true, ...candidate }), "utf8") > maximumSerializedBytes) {
      serializedSessions.pop();
      if (floatingPill) floatingAgentPills.pop();
      if (taskAgent) taskAgents.pop();
      truncated = true;
      break;
    }
  }

  return {
    sessions: serializedSessions,
    task_agents: taskAgents,
    floating_agent_pills: floatingAgentPills,
    truncated,
    returned_session_count: serializedSessions.length,
    fetched_session_count: sessions.length,
  };
}

function serializeFullSessionListing(
  sessions: Parameters<typeof serializeSessionSummary>[0][],
  projected: Record<string, unknown>,
): Record<string, unknown> {
  return {
    ...projected,
    canonicalSessions: sessions.map((summary) => ({
      session: summary.session,
      latestRun: summary.latestRun ?? null,
      activeRun: summary.activeRun ?? null,
      adapterBindings: summary.adapterBindings,
    })),
  };
}

const CONTROL_LIST_TEXT_LIMIT = 512;
const CONTROL_LIST_BINDING_LIMIT = 4;

function boundedControlListText(value: unknown, limit = CONTROL_LIST_TEXT_LIMIT): string | null {
  if (typeof value !== "string" || value.length === 0) return null;
  return value.length <= limit ? value : `${value.slice(0, limit)}\n[truncated]`;
}

function serializeSessionListSummary(summary: {
  session: AgentSession;
  latestRun?: AgentRun;
  activeRun?: AgentRun;
  adapterBindings: AdapterBinding[];
}): Record<string, unknown> {
  const session = summary.session;
  return {
    session: {
      sessionId: session.sessionId,
      ownerId: session.ownerId,
      title: boundedControlListText(session.title, 160),
      status: session.status,
      surfaceKind: session.surfaceKind,
      executionRole: session.executionRole,
      externalRefKind: session.externalRefKind,
      externalRefId: session.externalRefId,
      defaultAdapterId: session.defaultAdapterId,
      executionProfileGeneration: session.executionProfileGeneration,
      modelProfile: session.modelProfile,
      createdAtMs: session.createdAtMs,
      updatedAtMs: session.updatedAtMs,
      lastActivityAtMs: session.lastActivityAtMs,
    },
    latestRun: summary.latestRun ? serializeRunListSummary(summary.latestRun) : null,
    activeRun: summary.activeRun ? serializeRunListSummary(summary.activeRun) : null,
    // Binding history grows as a long-lived session is refreshed. It is not a
    // second source of agent identity, so never let it evict the session/run
    // roots from a bounded status response.
    adapterBindings: summary.adapterBindings.slice(0, CONTROL_LIST_BINDING_LIMIT).map((binding) => ({
      bindingId: binding.bindingId,
      sessionId: binding.sessionId,
      adapterId: binding.adapterId,
      adapterNativeSessionId: binding.adapterNativeSessionId,
      resumeFidelity: binding.resumeFidelity,
      status: binding.status,
      modelId: binding.modelId,
      updatedAtMs: binding.updatedAtMs,
    })),
    adapterBindingsTruncated: summary.adapterBindings.length > CONTROL_LIST_BINDING_LIMIT,
  };
}

function serializeRunListSummary(run: AgentRun): Record<string, unknown> {
  const input = parseJsonObject(run.inputJson) as Record<string, unknown>;
  return appendErrorFields(
    {
      runId: run.runId,
      sessionId: run.sessionId,
      profileGeneration: run.profileGeneration,
      parentRunId: run.parentRunId,
      status: run.status,
      mode: run.mode,
      input: {
        prompt: boundedControlListText(input.prompt),
      },
      requestedModelId: run.requestedModelId,
      finalText: boundedControlListText(run.finalText),
      createdAtMs: run.createdAtMs,
      startedAtMs: run.startedAtMs,
      completedAtMs: run.completedAtMs,
      updatedAtMs: run.updatedAtMs,
    },
    run.errorCode,
    boundedControlListText(run.errorMessage),
  );
}

function serializeDirectControlRunSummary(run: AgentRun): Record<string, unknown> {
  const input = parseJsonObject(run.inputJson) as Record<string, unknown>;
  const metadata = input.metadata;
  const externalSurface = metadata && typeof metadata === "object" && !Array.isArray(metadata)
    ? (metadata as Record<string, unknown>).externalSurface
    : undefined;
  const externalAuthority = externalSurface && typeof externalSurface === "object" && !Array.isArray(externalSurface)
    ? boundedControlListText((externalSurface as Record<string, unknown>).authority, 96)
    : null;
  const summary = serializeRunListSummary(run);
  if (!externalAuthority) return summary;
  const inputSummary = summary.input as Record<string, unknown>;
  return {
    ...summary,
    input: {
      ...inputSummary,
      metadata: {
        externalSurface: {
          authority: externalAuthority,
        },
      },
    },
  };
}

function serializeFloatingPillSnapshot(summary: {
  session: AgentSession;
  latestRun?: AgentRun;
  activeRun?: AgentRun;
}): Record<string, unknown> {
  const session = summary.session;
  const run = summary.activeRun ?? summary.latestRun;
  const input = (run ? parseJsonObject(run.inputJson) : {}) as Record<string, unknown>;
  const metadata = parseJsonObject(session.metadataJson) as Record<string, unknown>;
  const runId = run?.runId ?? null;
  const sessionId = session.sessionId || null;
  const errorMessage = run?.errorMessage || null;
  const errorCode = run?.errorCode || null;
  const pillId =
    session.externalRefId ||
    (typeof metadata.pillId === "string" ? metadata.pillId : null) ||
    runId ||
    sessionId;
  const adapterId = session.defaultAdapterId;
  const authoritativeProvider = adapterId === "openclaw" || adapterId === "hermes"
    ? adapterId
    : null;
  const legacyProvider = metadata.provider === "openclaw" || metadata.provider === "hermes"
    ? metadata.provider
    : null;
  return {
    id: pillId,
    runId,
    sessionId,
    title: boundedControlListText(session.title, 160) ?? "Background agent",
    status: run?.status ?? session.status,
    latestActivity: boundedControlListText(run?.finalText ?? errorMessage ?? input.prompt ?? session.title ?? "") ?? "",
    query: boundedControlListText(input.prompt) ?? "",
    createdAtMs: session.createdAtMs ?? null,
    completedAtMs: run?.completedAtMs ?? null,
    provider: authoritativeProvider ?? legacyProvider,
    errorCode: boundedControlListText(errorCode, 128),
    errorMessage: boundedControlListText(errorMessage),
  };
}

function serializeTaskAgentSnapshot(summary: {
  session: AgentSession;
  latestRun?: AgentRun;
  activeRun?: AgentRun;
}): Record<string, unknown> {
  const session = summary.session;
  const run = summary.activeRun ?? summary.latestRun;
  return {
    taskId: session.externalRefId ?? null,
    sessionId: session.sessionId ?? null,
    runId: run?.runId ?? null,
    title: boundedControlListText(session.title, 160),
    status: run?.status ?? session.status,
    statusText: boundedControlListText(run?.finalText),
    lastError: boundedControlListText(run?.errorMessage),
    updatedAtMs: run?.updatedAtMs ?? session.updatedAtMs ?? null,
  };
}

function serializeSessionSummary(summary: {
  session: AgentSession;
  latestRun?: AgentRun;
  activeRun?: AgentRun;
  adapterBindings: AdapterBinding[];
}): Record<string, unknown> {
  return {
    session: serializeSession(summary.session),
    latestRun: summary.latestRun ? serializeRun(summary.latestRun) : null,
    activeRun: summary.activeRun ? serializeRun(summary.activeRun) : null,
    adapterBindings: summary.adapterBindings.map(serializeBinding),
  };
}

function serializeRunDetails(details: {
  session: AgentSession;
  run: AgentRun;
  attempts: RunAttempt[];
  adapterBindings: AdapterBinding[];
  artifacts: AgentArtifact[];
  events: AgentEvent[];
  parentDelegations: AgentDelegation[];
  childDelegations: AgentDelegation[];
  toolInvocations: Array<{
    invocationId: string;
    runId: string;
    attemptId: string;
    toolName: string;
    status: string;
    errorCode: string | null;
    preparedAtMs: number;
    dispatchedAtMs: number | null;
    completedAtMs: number | null;
    updatedAtMs: number;
  }>;
}): Record<string, unknown> {
  return {
    session: serializeSession(details.session),
    run: serializeRun(details.run),
    attempts: details.attempts.map(serializeAttempt),
    adapterBindings: details.adapterBindings.map(serializeBinding),
    artifacts: details.artifacts.map(serializeArtifact),
    events: details.events.map(serializeEvent),
    parentDelegations: details.parentDelegations.map(serializeDelegation),
    childDelegations: details.childDelegations.map(serializeDelegation),
    toolInvocations: details.toolInvocations,
  };
}

function serializeAwarenessSnapshot(snapshot: DesktopAwarenessSnapshot): Record<string, unknown> {
  return {
    ownerId: snapshot.ownerId,
    generatedAtMs: snapshot.generatedAtMs,
    sessions: snapshot.sessions.map(serializeSessionSummary),
    runs: snapshot.runs.map(serializeRun),
    dispatches: snapshot.dispatches,
    artifactDeliveries: snapshot.artifactDeliveries,
    memoryCandidates: snapshot.memoryCandidates,
    taskCandidates: snapshot.taskCandidates,
    actionQueue: snapshot.actionQueue,
    runtime: snapshot.runtime,
  };
}

/**
 * Direct UI reconciliation needs the canonical owner/session/run identity, not
 * every historical run input. Reuse the safe status-list fields, preserve
 * newest-first ordering, and leave the complete snapshot recoverable through
 * the envelope when it is larger than this local bridge view.
 */
function projectDirectControlAwarenessSnapshot(snapshot: DesktopAwarenessSnapshot): Record<string, unknown> {
  const sessionListing = serializeAgentSessionsList(snapshot.sessions, []);
  const sessions = Array.isArray(sessionListing.sessions) ? sessionListing.sessions : [];
  const runs = snapshot.runs.slice(0, 50).map(serializeDirectControlRunSummary);
  return {
    snapshot: {
      ownerId: snapshot.ownerId,
      generatedAtMs: snapshot.generatedAtMs,
      sessions,
      runs,
      runtime: snapshot.runtime,
      sessionCount: snapshot.sessions.length,
      runCount: snapshot.runs.length,
      sessionsTruncated: sessionListing.truncated === true,
      runsTruncated: snapshot.runs.length > runs.length,
    },
  };
}

function serializeSession(session: AgentSession): Record<string, unknown> {
  return {
    sessionId: session.sessionId,
    ownerId: session.ownerId,
    agentDefinitionId: session.agentDefinitionId,
    title: session.title,
    status: session.status,
    surfaceKind: session.surfaceKind,
    executionRole: session.executionRole,
    providerBoundary: session.providerBoundary,
    externalRefKind: session.externalRefKind,
    externalRefId: session.externalRefId,
    defaultAdapterId: session.defaultAdapterId,
    defaultCwd: session.defaultCwd,
    modelProfile: session.modelProfile,
    metadata: parseJsonObject(session.metadataJson),
    createdAtMs: session.createdAtMs,
    updatedAtMs: session.updatedAtMs,
    lastActivityAtMs: session.lastActivityAtMs,
  };
}

function appendErrorFields(
  payload: Record<string, unknown>,
  errorCode: string | null | undefined,
  errorMessage: string | null | undefined,
): Record<string, unknown> {
  if (errorCode != null && errorCode !== "") {
    payload.errorCode = errorCode;
  }
  if (errorMessage != null && errorMessage !== "") {
    payload.errorMessage = errorMessage;
  }
  return payload;
}

function serializeRun(run: AgentRun): Record<string, unknown> {
  const result = parseOptionalJsonObject(run.resultJson);
  const resultRecord = result && typeof result === "object" && !Array.isArray(result)
    ? result as Record<string, unknown>
    : undefined;
  const providerTargets = Array.isArray(resultRecord?.providerTargets)
    ? resultRecord.providerTargets.filter((value): value is string => typeof value === "string" && value.length > 0)
    : [];
  const modelsUsed = Array.isArray(resultRecord?.modelsUsed)
    ? resultRecord.modelsUsed.filter((value): value is string => typeof value === "string" && value.length > 0)
    : [];
  return appendErrorFields(
    {
      runId: run.runId,
      sessionId: run.sessionId,
      parentRunId: run.parentRunId,
      status: run.status,
      mode: run.mode,
      requestedModelId: run.requestedModelId,
      providerTargets,
      modelsUsed,
      result,
      finalText: run.finalText,
      clientId: run.clientId,
      requestId: run.requestId,
      idempotencyKey: run.idempotencyKey,
      input: parseJsonObject(run.inputJson),
      cwd: run.cwd,
      usage: {
        inputTokens: run.inputTokens,
        outputTokens: run.outputTokens,
        cacheReadTokens: run.cacheReadTokens,
        cacheWriteTokens: run.cacheWriteTokens,
        costUsd: run.costUsd,
      },
      createdAtMs: run.createdAtMs,
      startedAtMs: run.startedAtMs,
      completedAtMs: run.completedAtMs,
      updatedAtMs: run.updatedAtMs,
    },
    run.errorCode,
    run.errorMessage,
  );
}

function serializeAttempt(attempt: RunAttempt): Record<string, unknown> {
  return appendErrorFields(
    {
      attemptId: attempt.attemptId,
      runId: attempt.runId,
      attemptNo: attempt.attemptNo,
      status: attempt.status,
      adapterId: attempt.adapterId,
      runtimeNodeId: attempt.runtimeNodeId,
      bindingId: attempt.bindingId,
      adapterNativeRunId: attempt.adapterNativeRunId,
      resumeFromAttemptId: attempt.resumeFromAttemptId,
      checkpointArtifactId: attempt.checkpointArtifactId,
      retryReason: attempt.retryReason,
      retryable: attempt.retryable === 1,
      cancellationRequestedAtMs: attempt.cancellationRequestedAtMs,
      cancellationDispatchedAtMs: attempt.cancellationDispatchedAtMs,
      cancellationAcknowledgedAtMs: attempt.cancellationAcknowledgedAtMs,
      metadata: parseJsonObject(attempt.metadataJson),
      createdAtMs: attempt.createdAtMs,
      startedAtMs: attempt.startedAtMs,
      completedAtMs: attempt.completedAtMs,
      updatedAtMs: attempt.updatedAtMs,
    },
    attempt.errorCode,
    attempt.errorMessage,
  );
}

function serializeBinding(binding: AdapterBinding): Record<string, unknown> {
  return {
    bindingId: binding.bindingId,
    sessionId: binding.sessionId,
    adapterId: binding.adapterId,
    bindingGeneration: binding.bindingGeneration,
    adapterNativeSessionId: binding.adapterNativeSessionId,
    adapterInstanceId: binding.adapterInstanceId,
    resumeFidelity: binding.resumeFidelity,
    status: binding.status,
    cwd: binding.cwd,
    modelId: binding.modelId,
    metadata: parseJsonObject(binding.metadataJson),
    createdAtMs: binding.createdAtMs,
    updatedAtMs: binding.updatedAtMs,
    lastUsedAtMs: binding.lastUsedAtMs,
    invalidatedAtMs: binding.invalidatedAtMs,
  };
}

function serializeEvent(event: AgentEvent): Record<string, unknown> {
  return {
    eventSeq: event.eventSeq,
    eventId: event.eventId,
    sessionId: event.sessionId,
    runId: event.runId,
    attemptId: event.attemptId,
    type: event.type,
    retentionClass: event.retentionClass,
    visibility: event.visibility,
    payload: parseJsonObject(event.payloadJson),
    createdAtMs: event.createdAtMs,
  };
}

function serializeDelegation(delegation: AgentDelegation): Record<string, unknown> {
  return {
    delegationId: delegation.delegationId,
    parentSessionId: delegation.parentSessionId,
    parentRunId: delegation.parentRunId,
    childSessionId: delegation.childSessionId,
    childRunId: delegation.childRunId,
    mode: delegation.mode,
    status: delegation.status,
    objective: delegation.objective,
    request: parseJsonObject(delegation.requestJson),
    resultArtifactId: delegation.resultArtifactId,
    createdAtMs: delegation.createdAtMs,
    completedAtMs: delegation.completedAtMs,
  };
}

function parseOptionalJsonObject(value: string | null): unknown {
  return value === null ? null : parseJsonObject(value);
}

function parseJsonObject(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return { raw: value };
  }
}
