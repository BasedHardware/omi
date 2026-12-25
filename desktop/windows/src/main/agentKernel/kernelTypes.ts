// Kernel API types — Windows port of the macOS agent runtime's kernel-types.ts
// (desktop/macos/agent/src/runtime/kernel-types.ts).
//
// The input/result shapes of every public AgentRuntimeKernel method, plus the
// StaleAdapterBindingError sentinel the binding-resolution path throws and the
// kernel's construction options. Entity types (AgentSession, AgentRun, …) stay in
// ./types, which the store owns; this module is strictly the call surface.

import type {
  AdapterBinding,
  AgentArtifact,
  AgentDelegation,
  AgentEvent,
  AgentGrant,
  AgentRun,
  AgentSession,
  AgentStore,
  ArtifactLifecycleState,
  ArtifactRole,
  AgentExecutionRole,
  DelegationMode,
  DesktopArtifactDelivery,
  DesktopAttentionOverride,
  DesktopCoordinatorDispatch,
  DesktopMemoryCandidate,
  DesktopTaskCandidate,
  NewAgentGrant,
  ProviderBoundary,
  RunAttempt,
  RunMode
} from './types'
import type { PromptBlock, ToolDef } from '../codingAgent/interface'
import type { AdapterRegistry } from './adapterRegistry'
import type { OmiArtifactStorage } from './artifactStorage'
import type { DesktopActionQueueItem } from './desktopActionQueue'
import type { DesktopContextPacketBuildInput } from './desktopContextPacket'
import type { ResolveSurfaceSessionResult, SurfaceRef } from './surfaceSession'

export type { ResolveSurfaceSessionResult, SurfaceRef }

export interface KernelSessionResolutionInput {
  sessionId?: string
  ownerId: string
  surfaceKind: string
  executionRole?: AgentExecutionRole
  providerBoundary?: ProviderBoundary
  externalRefKind?: string
  externalRefId?: string
  title?: string
  defaultAdapterId?: string
}

export interface ExecuteAgentRunInput extends KernelSessionResolutionInput {
  clientId: string
  requestId: string
  prompt: string
  promptBlocks?: PromptBlock[]
  systemPrompt?: string
  mode?: RunMode
  adapterId?: string
  cwd?: string
  model?: string
  mcpServers?: Record<string, unknown>[]
  maxAttempts?: number
  tools?: ToolDef[]
  metadata?: Record<string, unknown>
  parentRunId?: string
  recoverAfterError?: (error: unknown) => Promise<boolean>
  attachmentMetadataJson?: string | null
  surfaceContextJson?: string | null
  imagePresent?: boolean
}

export interface KernelRunResult {
  session: AgentSession
  run: AgentRun
  attempt: RunAttempt
  artifacts: AgentArtifact[]
  adapterSessionId: string | null
  terminalStatus: 'succeeded' | 'failed' | 'cancelled'
  text: string
  completionDeltaArtifacts?: AgentArtifact[]
}

export interface CancelRunResult {
  accepted: boolean
  dispatchAttempted: boolean
  adapterAcknowledged: boolean
  runId: string
  attemptId?: string
}

export interface ListSessionsInput {
  ownerId?: string
  status?: AgentSession['status']
  surfaceKind?: string
  limit?: number
  beforeUpdatedAtMs?: number
}

export interface KernelSessionSummary {
  session: AgentSession
  latestRun?: AgentRun
  activeRun?: AgentRun
  adapterBindings: AdapterBinding[]
}

export interface GetRunInput {
  runId: string
  ownerId?: string
  includeEvents?: boolean
  eventLimit?: number
}

export interface KernelRunDetails {
  session: AgentSession
  run: AgentRun
  attempts: RunAttempt[]
  adapterBindings: AdapterBinding[]
  artifacts: AgentArtifact[]
  events: AgentEvent[]
  parentDelegations: AgentDelegation[]
  childDelegations: AgentDelegation[]
}

export interface InspectArtifactsInput {
  artifactId?: string
  sessionId?: string
  runId?: string
  attemptId?: string
  ownerId?: string
  role?: ArtifactRole
  limit?: number
}

export interface DesktopAwarenessSnapshotInput {
  ownerId?: string
  limit?: number
}

export interface DesktopAwarenessSnapshot {
  ownerId: string
  generatedAtMs: number
  sessions: KernelSessionSummary[]
  runs: AgentRun[]
  dispatches: DesktopCoordinatorDispatch[]
  artifactDeliveries: DesktopArtifactDelivery[]
  memoryCandidates: DesktopMemoryCandidate[]
  taskCandidates: DesktopTaskCandidate[]
  actionQueue: DesktopActionQueueItem[]
  runtime: {
    activeExecutionCount: number
    registeredAdapters: string[]
  }
}

export interface DesktopActionQueueInput {
  ownerId?: string
  staleAfterMs?: number
  limit?: number
}

export interface DesktopContextPacketPersistInput extends Omit<
  DesktopContextPacketBuildInput,
  'ownerId'
> {
  ownerId?: string
}

export interface ResolveDesktopDispatchInput {
  ownerId: string
  status: 'resolved' | 'cancelled'
  resolvedBy?: string | null
  resolutionJson?: string | null
  resolvedAtMs?: number
  grant?: Omit<NewAgentGrant, 'sessionId'> & { sessionId?: string }
}

export interface ResolveDesktopDispatchResult {
  dispatch: DesktopCoordinatorDispatch
  grant: AgentGrant | null
  event: AgentEvent | null
}

export interface UpdateArtifactLifecycleInput {
  artifactId: string
  state: ArtifactLifecycleState
  ownerId?: string
  sessionId?: string
  runId?: string
  attemptId?: string
  reason?: string
  metadata?: Record<string, unknown>
}

export interface UpdateArtifactLifecycleResult {
  artifact: AgentArtifact
  changed: boolean
  event: AgentEvent | null
}

export interface PersistArtifactInput {
  sessionId?: string
  runId?: string | null
  attemptId?: string | null
  kind: string
  role: ArtifactRole
  uri: string
  displayName?: string | null
  mimeType?: string | null
  contentHash?: string | null
  sizeBytes?: number | null
  metadata?: Record<string, unknown>
  metadataJson?: string
  artifactId?: string
  createdAtMs?: number
}

export interface InvalidateBindingsInput extends KernelSessionResolutionInput {
  adapterId?: string
  reason?: string
}

export interface InvalidateBindingsResult {
  sessionId?: string
  invalidatedBindingIds: string[]
}

export interface StaleProcessLocalBindingsInput {
  adapterId: string
  reason: string
}

export interface StaleProcessLocalBindingsResult {
  staleBindingIds: string[]
}

export interface SendAgentMessageInput {
  sessionId: string
  ownerId: string
  clientId: string
  requestId: string
  prompt: string
  promptBlocks?: PromptBlock[]
  /** System prompt to bake into the adapter binding for this send. Threaded to
   *  the run/binding so pi-mono spawns with `--system-prompt`. Keep it stable
   *  across a session's turns — a changed hash restarts the pi subprocess. */
  systemPrompt?: string
  mode?: RunMode
  adapterId?: string
  cwd?: string
  model?: string
  mcpServers?: Record<string, unknown>[]
  maxAttempts?: number
  recoverAfterError?: (error: unknown) => Promise<boolean>
  metadata?: Record<string, unknown>
}

export interface SpawnBackgroundAgentInput {
  ownerId: string
  clientId: string
  requestId: string
  prompt: string
  title?: string
  surfaceKind?: string
  externalRefKind?: string
  externalRefId?: string
  adapterId?: string
  defaultAdapterId?: string
  /** When set, the caller session must be a coordinator owned by ownerId. */
  callerSessionId?: string
  /**
   * Trusted desktop/user control may spawn without a caller session.
   * Agent-originated spawns must supply callerSessionId instead.
   */
  trustedUserSpawn?: boolean
  cwd?: string
  model?: string
  mcpServers?: Record<string, unknown>[]
  mode?: RunMode
  maxAttempts?: number
  recoverAfterError?: (error: unknown) => Promise<boolean>
  metadata?: Record<string, unknown>
}

export interface SpawnBackgroundAgentResult {
  session: AgentSession
  run: AgentRun
  attempt?: RunAttempt
}

export interface DelegateAgentInput {
  mode: DelegationMode
  parentRunId: string
  objective: string
  ownerId?: string
  clientId: string
  requestId: string
  childSessionId?: string
  childSurfaceKind?: string
  childExternalRefKind?: string
  childExternalRefId?: string
  childTitle?: string
  adapterId?: string
  defaultAdapterId?: string
  cwd?: string
  model?: string
  mcpServers?: Record<string, unknown>[]
  runMode?: RunMode
  context?: string
  maxDepth?: number
  maxBudgetUsd?: number
  maxAttempts?: number
  recoverAfterError?: (error: unknown) => Promise<boolean>
  metadata?: Record<string, unknown>
}

export interface DelegateAgentResult {
  delegation: AgentDelegation
  childSession: AgentSession
  childRun: AgentRun
  childAttempt?: RunAttempt
  adapterSessionId?: string | null
  terminalStatus?: KernelRunResult['terminalStatus']
  result?: {
    summary: string
    artifacts: AgentArtifact[]
    verifiedEffects: unknown[]
    openQuestions: unknown[]
    usage: {
      inputTokens: number | null
      outputTokens: number | null
      cacheReadTokens: number | null
      cacheWriteTokens: number | null
      costUsd: number | null
    }
  }
}

export type KernelEventSubscriber = (event: AgentEvent) => void

/** Adapter-scoped recovery applied by the kernel to every run entry point. */
export type KernelRunRecoveryPolicy = (
  adapterId: string
) => Pick<ExecuteAgentRunInput, 'maxAttempts' | 'recoverAfterError'>

export class StaleAdapterBindingError extends Error {
  constructor(message = 'Adapter binding is stale') {
    super(message)
    this.name = 'StaleAdapterBindingError'
  }
}

export interface AgentRuntimeKernelOptions {
  store: AgentStore
  registry: AdapterRegistry
  runtimeNodeId?: string
  artifactStorage?: OmiArtifactStorage
  recoverRunInput?: KernelRunRecoveryPolicy
  /**
   * The MCP server config that lets this binding's model call the agent-control
   * tools, appended to the caller's own `mcpServers` when a binding is opened or
   * resumed. Injected rather than imported so the kernel stays free of the
   * socket transport (and so unit tests need no pipe). Wired in controlPlane.ts;
   * when absent, models simply get no control tools.
   */
  controlMcpServers?: (sessionId: string, adapterId: string) => Record<string, unknown>[]
  /**
   * Whether this owner is the account signed in now. A run can outlive its account's
   * session: it then starts no attempt and its tools are refused, because both would use
   * the session of whoever is signed in. Always true when absent.
   */
  isCurrentOwner?: (ownerId: string) => boolean
}

/** Attention-override upsert input (kernel-owned; the store persists the row). */
export interface SetDesktopAttentionOverrideInput {
  ownerId: string
  subjectKind: string
  subjectId: string
  dismissedAtMs?: number | null
  hiddenUntilMs?: number | null
  reason?: string | null
}

export type { DesktopAttentionOverride }
