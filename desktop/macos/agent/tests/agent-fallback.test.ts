import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import {
  AGENT_FALLBACK_CHAIN_KEY,
  AGENT_FALLBACK_EXTERNAL_REF_KEY,
  AGENT_FALLBACK_FROM_KEY,
  AGENT_FALLBACK_STAMP_KEY,
  createAgentFallbackSupervisor,
  type AgentFallbackPlan,
  type AgentFallbackSpawnInput,
} from "../src/runtime/agent-fallback.js";
import {
  handleAgentControlToolCall,
  type AgentControlToolContext,
} from "../src/runtime/control-tools.js";
import { AdapterRegistry } from "../src/runtime/adapter-registry.js";
import { AgentRuntimeKernel } from "../src/runtime/kernel.js";
import { SqliteAgentStore } from "../src/runtime/sqlite-store.js";
import { readSessionExecutionProfile } from "../src/runtime/session-execution-profile.js";
import type { AgentEvent } from "../src/runtime/types.js";
import { FakeRuntimeAdapter } from "./kernel-fakes.js";

const tempDirs: string[] = [];
const openStores: SqliteAgentStore[] = [];

afterEach(() => {
  while (openStores.length) openStores.pop()!.close();
  while (tempDirs.length) {
    try {
      rmSync(tempDirs.pop()!, { recursive: true, force: true });
    } catch {
      // Windows may still hold the SQLite handle; temp cleanup is the OS's job.
    }
  }
});

function runFailedEvent(runId: string, type = "run.failed"): AgentEvent {
  return {
    eventId: `event-${runId}`,
    sessionId: "session-1",
    runId,
    attemptId: "attempt-1",
    type,
    retentionClass: "standard" as AgentEvent["retentionClass"],
    visibility: "internal" as AgentEvent["visibility"],
    payloadJson: "{}",
    createdAtMs: 0,
  };
}

function planFor(overrides: Partial<AgentFallbackPlan> = {}): AgentFallbackPlan {
  return {
    ownerId: "owner",
    sessionId: "session-1",
    failedRunId: "run-1",
    clientId: "client-1",
    requestId: "req-1",
    prompt: "fix the failing test",
    failedAdapterId: "acp",
    nextAdapterId: "hermes",
    remainingChain: ["codex"],
    metadata: {},
    agentFallback: { chain: ["codex"], allowedAdapterIds: ["acp", "hermes", "codex"], failedAdapterIds: ["acp"] },
    mode: "act",
    surfaceKind: "floating_bar",
    ...overrides,
  };
}

interface Recorder {
  spawns: AgentFallbackSpawnInput[];
  logs: string[];
}

function supervisorWith(
  plan: AgentFallbackPlan | null,
  options: {
    rejectSpawn?: boolean;
    recoverRunInput?: Parameters<typeof createAgentFallbackSupervisor>[0]["recoverRunInput"];
    isOwnerActive?: (ownerId: string) => boolean;
  } = {},
): { handle: (event: AgentEvent) => void; recorder: Recorder } {
  const recorder: Recorder = { spawns: [], logs: [] };
  const handle = createAgentFallbackSupervisor({
    planForRun: () => plan,
    spawn: async (input) => {
      recorder.spawns.push(input);
      if (options.rejectSpawn) throw new Error("spawn refused");
      return {};
    },
    recoverRunInput: options.recoverRunInput,
    isOwnerActive: options.isOwnerActive,
    log: (message) => recorder.logs.push(message),
  });
  return { handle, recorder };
}

describe("agent fallback supervisor", () => {
  it("retries the failed task on the next agent in the chain", () => {
    const { handle, recorder } = supervisorWith(planFor());

    handle(runFailedEvent("run-1"));

    expect(recorder.spawns).toHaveLength(1);
    expect(recorder.spawns[0]).toMatchObject({
      adapterId: "hermes",
      defaultAdapterId: "hermes",
      prompt: "fix the failing test",
      ownerId: "owner",
      trustedUserSpawn: true,
    });
    // The retry carries the shortened chain, so the sequence terminates.
    expect(recorder.spawns[0].agentFallback.chain).toEqual(["codex"]);
  });

  it("gives the retry the same recovery inputs a control-tool spawn of that agent gets", () => {
    // Before: the retry skipped controlRunRecovery, so it ran without the
    // agent's maxAttempts / recoverAfterError.
    const recoverAfterError = async () => false;
    const asked: string[] = [];
    const { handle, recorder } = supervisorWith(planFor(), {
      recoverRunInput: (adapterId) => {
        asked.push(adapterId);
        return { maxAttempts: 3, recoverAfterError };
      },
    });

    handle(runFailedEvent("run-1"));

    expect(asked).toEqual(["hermes"]);
    expect(recorder.spawns[0]).toMatchObject({ maxAttempts: 3, recoverAfterError });
  });

  it("starts no retry once the task's owner no longer holds the runtime", () => {
    // The caller's execution lease has ended by the time a run fails, so the
    // retry cannot inherit it; it must at least not outlive the owner.
    const { handle, recorder } = supervisorWith(planFor(), { isOwnerActive: () => false });

    handle(runFailedEvent("run-1"));

    expect(recorder.spawns).toHaveLength(0);
    expect(recorder.logs.join(" ")).toContain("owner_inactive");
  });

  it("names the agent that failed, so the log is not just a mystery retry", () => {
    const { handle, recorder } = supervisorWith(planFor());

    handle(runFailedEvent("run-1"));

    expect(recorder.logs.join(" ")).toContain("from=acp");
    expect(recorder.logs.join(" ")).toContain("next=hermes");
  });

  it("gives each hop its own request id so no retry replays an earlier one", () => {
    const { handle, recorder } = supervisorWith(planFor());
    handle(runFailedEvent("run-1"));
    expect(recorder.spawns[0].requestId).toBe("req-1-fallback-1");

    const second = supervisorWith(planFor({ requestId: "req-1-fallback-1" }));
    second.handle(runFailedEvent("run-2"));
    expect(second.recorder.spawns[0].requestId).toBe("req-1-fallback-2");
  });

  it("ignores everything that is not a terminal run failure", () => {
    const { handle, recorder } = supervisorWith(planFor());

    handle(runFailedEvent("run-1", "run.running"));
    handle(runFailedEvent("run-1", "run.queued"));
    handle(runFailedEvent("run-1", "attempt.failed"));

    expect(recorder.spawns).toHaveLength(0);
  });

  it("does nothing when the run has no agents left to try", () => {
    const { handle, recorder } = supervisorWith(null);

    handle(runFailedEvent("run-1"));

    expect(recorder.spawns).toHaveLength(0);
  });

  it("retries a given run only once, even on a duplicate event", () => {
    const { handle, recorder } = supervisorWith(planFor());

    handle(runFailedEvent("run-1"));
    handle(runFailedEvent("run-1"));

    expect(recorder.spawns).toHaveLength(1);
  });

  it("stops after the per-request ceiling, whatever the metadata claims", () => {
    // A hand-written chain cannot turn fallback into an unbounded loop.
    const { handle, recorder } = supervisorWith(
      planFor({ requestId: "req-1-fallback-9" }),
    );

    handle(runFailedEvent("run-1"));

    expect(recorder.spawns).toHaveLength(0);
    expect(recorder.logs.join(" ")).toContain("agent_fallback_exhausted");
  });

  it("logs and swallows a failed retry rather than throwing at the emitter", async () => {
    // Subscribers run inside the kernel's emit path; a broken fallback must not
    // take down the run that reported the failure.
    const { handle, recorder } = supervisorWith(planFor(), { rejectSpawn: true });

    expect(() => handle(runFailedEvent("run-1"))).not.toThrow();
    await Promise.resolve();
    await Promise.resolve();

    expect(recorder.logs.join(" ")).toContain("agent_fallback_failed");
  });
});

/** A kernel with the given production adapters registered as controllable fakes. */
function kernelWith(...adapterIds: string[]): AgentRuntimeKernel {
  const dir = mkdtempSync(join(tmpdir(), "omi-fallback-"));
  tempDirs.push(dir);
  const store = new SqliteAgentStore({
    databasePath: join(dir, "agent.db"),
    reconcileOnOpen: false,
  });
  openStores.push(store);
  const registry = new AdapterRegistry();
  for (const adapterId of adapterIds) {
    registry.register(adapterId, () => new FakeRuntimeAdapter(adapterId), 1);
  }
  return new AgentRuntimeKernel({
    store,
    registry,
    toolCapabilityProfileForSession: (sessionId) => {
      const profile = readSessionExecutionProfile(store, sessionId);
      return {
        ...profile,
        adapterId: adapterIds.includes(profile.adapterId) ? profile.adapterId : adapterIds[0],
      };
    },
  });
}

const ownerContext = (kernel: AgentRuntimeKernel): AgentControlToolContext => ({
  kernel,
  getOwnerId: () => "owner",
});

async function spawn(
  kernel: AgentRuntimeKernel,
  prompt: string,
  requestId: string,
  extra: Record<string, unknown> = {},
): Promise<Record<string, any>> {
  return JSON.parse(
    await handleAgentControlToolCall(ownerContext(kernel), "spawn_background_agent", {
      prompt,
      title: "Fallback chain",
      externalRefKind: "pill",
      externalRefId: "pill-1",
      originSurfaceKind: "floating_bar",
      requestId,
      clientId: "test-client",
      ownerId: "owner",
      ...extra,
    }),
  );
}

describe("the fallback chain survives on the run", () => {
  it("records the untried agents so a later failure can use them", async () => {
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "chain-1");

    const plan = kernel.agentFallbackPlanForRun(spawned.run.runId);

    expect(plan).not.toBeNull();
    // acp led the chain and took the task, so hermes is what remains.
    expect(plan!.nextAdapterId).toBe("hermes");
    expect(plan!.prompt).toBe("fix the failing test");
    expect(plan!.ownerId).toBe("owner");
  });

  it("shortens the chain on each hop until nothing is left", async () => {
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "chain-2");

    const first = kernel.agentFallbackPlanForRun(spawned.run.runId)!;
    expect(first.nextAdapterId).toBe("hermes");
    expect(first.remainingChain).toEqual([]);
  });

  it("records no chain when the caller named the agent itself", async () => {
    // An explicit adapterId is a decision; it must never be substituted away.
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "chain-3", {
      adapterId: "hermes",
    });

    expect(kernel.agentFallbackPlanForRun(spawned.run.runId)).toBeNull();
  });

  it("records no chain when only one agent can do the job", async () => {
    // openclaw declares supportsTools: false, so it is never a fallback.
    const kernel = kernelWith("acp", "openclaw");
    const spawned = await spawn(kernel, "fix the failing test", "chain-4");

    expect(kernel.agentFallbackPlanForRun(spawned.run.runId)).toBeNull();
  });

  it("records which agent failed, so the retry run can say what it replaced", async () => {
    // This is what makes a fallback visible instead of silent: the new run
    // itself carries the trail of agents that already failed the task.
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "trail-1");

    const plan = kernel.agentFallbackPlanForRun(spawned.run.runId)!;

    expect(plan.failedAdapterId).toBe("acp");
    expect(plan.agentFallback.failedAdapterIds).toEqual(["acp"]);
  });

  it("ignores a hand-written chain naming something that is not an adapter", async () => {
    // Run metadata is caller-supplied, so fallback keys in it are dropped:
    // only the kernel's own stamp can steer a retry.
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "hostile-1", {
      adapterId: "hermes",
      metadata: { [AGENT_FALLBACK_CHAIN_KEY]: ["definitely-not-an-adapter"] },
    });

    expect(kernel.agentFallbackPlanForRun(spawned.run.runId)).toBeNull();
  });

  it("ignores a chain naming an adapter this runtime has not registered", async () => {
    // codex is a real production adapter, but it is not connected here; a retry
    // must not be pointed at a provider the runtime cannot actually run.
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "hostile-2", {
      adapterId: "hermes",
      metadata: { [AGENT_FALLBACK_CHAIN_KEY]: ["codex"] },
    });

    expect(kernel.agentFallbackPlanForRun(spawned.run.runId)).toBeNull();
  });

  it("returns no plan for a run that does not exist", () => {
    const kernel = kernelWith("acp");
    expect(kernel.agentFallbackPlanForRun("run-does-not-exist")).toBeNull();
  });
});

describe("a retry is the same task, on the same kind of agent", () => {
  it("never falls back from a local agent to Omi cloud (INV-AGENT-*)", async () => {
    // Before: pi-mono ranks right behind acp, so a local Claude failure re-sent
    // the prompt and cwd to Omi cloud without the user choosing it.
    const kernel = kernelWith("acp", "pi-mono", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "scope-1");

    const plan = kernel.agentFallbackPlanForRun(spawned.run.runId)!;

    expect(plan.failedAdapterId).toBe("acp");
    expect(plan.nextAdapterId).toBe("hermes");
    expect(plan.remainingChain).not.toContain("pi-mono");
  });

  it("drops a hand-written chain that would cross into another credential scope", async () => {
    const kernel = kernelWith("acp", "pi-mono");
    const spawned = await spawn(kernel, "fix the failing test", "scope-2", {
      adapterId: "acp",
      metadata: { [AGENT_FALLBACK_CHAIN_KEY]: ["pi-mono"] },
    });

    expect(kernel.agentFallbackPlanForRun(spawned.run.runId)).toBeNull();
  });

  it("keeps the failed run's mode, surface and title, and links back to its pill", async () => {
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "carry-1", { mode: "ask" });

    const plan = kernel.agentFallbackPlanForRun(spawned.run.runId)!;

    expect(plan).toMatchObject({ mode: "ask", surfaceKind: "floating_bar", title: "Fallback chain" });
    expect(plan.agentFallback.externalRef).toEqual({ kind: "pill", id: "pill-1" });
  });

  it("starts the retry with them and with MCP servers built for its own request", async () => {
    // Before: the retry ran as act with no MCP servers (no screen context, no
    // Omi tools) and no trace of its pill. The servers are request-scoped, so
    // the failed run's cannot be reused; the retry must get its own. It cannot
    // rejoin the pill's session, which is pinned to the agent that failed.
    const kernel = kernelWith("acp", "hermes");
    const spawned = await spawn(kernel, "fix the failing test", "carry-2", { mode: "ask" });
    const built: Array<Record<string, unknown>> = [];
    let retry: Promise<Awaited<ReturnType<AgentRuntimeKernel["spawnBackgroundAgent"]>>> | undefined;
    let retryInput: AgentFallbackSpawnInput | undefined;
    const handle = createAgentFallbackSupervisor({
      planForRun: (runId) => kernel.agentFallbackPlanForRun(runId),
      spawn: (input) => {
        retryInput = input;
        retry = kernel.spawnBackgroundAgent(input);
        return retry;
      },
      buildMcpServers: (input) => {
        built.push({ ...input });
        return [{ name: "omi-tools", requestId: input.requestId, adapterId: input.adapterId }];
      },
    });

    handle(runFailedEvent(spawned.run.runId));
    const result = await retry!;

    expect(built).toEqual([expect.objectContaining({
      requestId: "carry-2-fallback-1",
      adapterId: "hermes",
      mode: "ask",
    })]);
    expect(retryInput!.mcpServers).toEqual([
      { name: "omi-tools", requestId: "carry-2-fallback-1", adapterId: "hermes" },
    ]);
    expect(result.run.mode).toBe("ask");
    expect(result.session).toMatchObject({ defaultAdapterId: "hermes", title: "Fallback chain" });
    const shown = JSON.parse(result.run.inputJson).metadata;
    expect(shown[AGENT_FALLBACK_EXTERNAL_REF_KEY]).toEqual({ kind: "pill", id: "pill-1" });
    // Surfaces read what the retry replaced from its metadata, written by the kernel.
    expect(shown[AGENT_FALLBACK_FROM_KEY]).toEqual(["acp"]);
  });
});

describe("a retry never starts an agent the original caller could not", () => {
  it("never retries a child pinned to its coordinator's session, whatever it carries", async () => {
    // Before: the plan checked credential scope only, and the retry spawns with
    // trustedUserSpawn, so a Hermes session's child could be retried on Claude
    // Code (also local), which resolveAdapterWithinBoundary would refuse.
    const kernel = kernelWith("acp", "hermes");
    const caller = await kernel.executeRun({
      ownerId: "owner",
      surfaceKind: "floating_bar",
      clientId: "test-client",
      requestId: "seed-hermes",
      prompt: "seed",
      adapterId: "hermes",
      defaultAdapterId: "hermes",
      externalRefKind: "pill",
      externalRefId: "hermes-pill",
    });

    // Through the control tool, from inside the Hermes session.
    const viaTool = JSON.parse(await handleAgentControlToolCall(
      {
        kernel,
        getOwnerId: () => "owner",
        callerSessionId: caller.session.sessionId,
        providerBoundary: caller.session.providerBoundary,
        defaultAdapterId: "hermes",
      },
      "spawn_background_agent",
      {
        prompt: "fix the failing test",
        originSurfaceKind: "floating_bar",
        requestId: "pinned-1",
        clientId: "test-client",
        ownerId: "owner",
        metadata: { [AGENT_FALLBACK_CHAIN_KEY]: ["acp"] },
      },
    ));
    expect(viaTool.session.defaultAdapterId).toBe("hermes");
    expect(kernel.agentFallbackPlanForRun(viaTool.run.runId)).toBeNull();

    // And straight at the kernel, with a stamp that would allow acp.
    const direct = await kernel.spawnBackgroundAgent({
      ownerId: "owner",
      clientId: "test-client",
      requestId: "pinned-2",
      prompt: "fix the failing test",
      callerSessionId: caller.session.sessionId,
      agentFallback: { chain: ["acp"], allowedAdapterIds: ["acp", "hermes"] },
    });
    expect(JSON.parse(direct.run.inputJson)).not.toHaveProperty(AGENT_FALLBACK_STAMP_KEY);
    expect(kernel.agentFallbackPlanForRun(direct.run.runId)).toBeNull();
  });

  it("checks every hop against the caller's persisted allowed set, not just the scope", async () => {
    // acp and hermes are both local, so a scope check alone would allow this.
    const kernel = kernelWith("acp", "hermes");
    const run = await kernel.spawnBackgroundAgent({
      ownerId: "owner",
      clientId: "test-client",
      requestId: "allowed-1",
      prompt: "fix the failing test",
      adapterId: "hermes",
      defaultAdapterId: "hermes",
      trustedUserSpawn: true,
      agentFallback: { chain: ["acp"], allowedAdapterIds: ["hermes"] },
    });

    expect(kernel.agentFallbackPlanForRun(run.run.runId)).toBeNull();
  });

  it("carries the allowed set to the retry unchanged, so it cannot widen hop by hop", async () => {
    const kernel = kernelWith("acp", "hermes", "codex");
    const spawned = await spawn(kernel, "fix the failing test", "allowed-2");

    const plan = kernel.agentFallbackPlanForRun(spawned.run.runId)!;
    const stored = JSON.parse(
      kernel.getRun({ runId: spawned.run.runId, ownerId: "owner", includeEvents: false }).run.inputJson,
    );

    expect(plan.agentFallback.allowedAdapterIds).toEqual(stored[AGENT_FALLBACK_STAMP_KEY].allowedAdapterIds);
    expect(plan.metadata).not.toHaveProperty(AGENT_FALLBACK_CHAIN_KEY);
  });
});
