# Desktop agent routing (spoken agent selection)

A task can name its agent out loud ("use hermes to fix this"). Selection is
deterministic — no model in the loop.

macOS runtime, `desktop/macos/agent/src/runtime/`:

| Module | Answers |
|---|---|
| `agent-mention.ts` | Which agent did the user name, and which did they rule out |
| `adapter-scoring.ts` | Which connected agents can do this task, best first |
| `agent-install.ts` | What to tell a user who named an agent they have not installed |
| `agent-routing.ts` | Composes the three into one decision |
| `agent-fallback.ts` | Retries a failed run on the next agent in the chain |

Windows mirrors the utterance half in `desktop/windows/src/main/codingAgent/agentMention.ts`
(`agentsForTask` in `taskRunner.ts`); it already had the fallback loop macOS was
missing.

## Where it applies, and where it does not

Routing runs in two control tools only:

- `spawn_background_agent`, when the caller passes no `adapterId`.
- `send_agent_message`, which only reports (install guidance, substitution,
  exclusion notices) beside its normal result and never moves a session to
  another agent. A follow-up that mentions an agent this runtime lacks still
  runs on the session's agent; only a new task (`spawn_background_agent`) is
  refused when it names one.

**`spawn_agent` is not routed.** That is the tool the Swift pill and realtime
path call (`AgentPill.swift`, `DesktopCoordinatorService.swift`). On that path
the realtime model picks the agent through `spawn_agent`'s explicit `provider`
selector, which is valid only when the user names the exact provider (see the
credential-scope section of `.github/agent-docs/agent-control-plane-invariants.mdx`).
So saying "use codex" into push-to-talk does not go through this router. Do not
assume it does.

`spawn_background_agent` is not advertised to Swift
(`SWIFT_ADVERTISED_AGENT_CONTROL_TOOL_NAMES` filters it out). Its callers are
coordinator agents, so the notices below reach the user only through that
agent's reply. Nothing in `desktop/macos/Desktop` reads them, and nothing reads
`agentFallbackFrom` either.

## Rules

The routing suites, the parity fixture and the control-plane guard tests enforce
these; a change that breaks one fails those suites rather than passing quietly.

1. **Selection reads the capability matrix, never a model.** `DesktopIntentRouter`
   documents that it has no language heuristics; keep string matching at the
   surface and capability facts in `desktop/macos/agent/src/adapters/interface.ts`. An agent that declares
   `supportsTools: false` is ineligible for a tool task as a fact, and the tool
   says so rather than silently giving the task to a different agent: both
   `spawn_background_agent` and `send_agent_message` return `agentSubstituted`,
   naming the agent actually running the task.
2. **An explicitly requested adapter is never substituted.** A caller that passes
   `adapterId` gets exactly that agent; only an unnamed task may be routed.
3. **With no agent named, the caller's default runs the task.** The default is
   the caller session's agent; otherwise, for a signed desktop action, the
   owner's default execution profile; otherwise the control context's own
   default adapter (`context.defaultAdapterId`, the agent the daemon booted
   with, which may be Omi AI), and Claude Code only when that is unset too
   (`controlSpawnProfile` in `control-tools.ts`). Do not assume Claude Code is
   the final default. Scoring only orders the fallbacks behind it, so a user who
   picked Hermes, OpenClaw or Omi AI keeps that agent.
4. **Routing never leaves the caller's provider boundary** (`INV-AGENT-*`:
   select no adapter outside the session's persisted provider boundary). The
   router only considers agents that `assertAdapterAllowedForTopLevelLocalProviderSpawn`
   would admit for this caller. A caller inside a session may start only that
   session's agent, because `spawnBackgroundAgent` pins a child to its owning
   session's adapter. A named agent the caller may not start answers
   `agentNotAllowed` and nothing runs: honouring the name would cross the
   boundary, and substituting would run an agent the user did not name. Only a
   signed top-level desktop action (`trustedUserControl`) can start a fresh
   session on any connected agent.
5. **A ruled-out agent is dropped from the chain, not just from selection.**
   "don't use hermes" is not honoured by a runtime that starts elsewhere and then
   falls back to Hermes. If the user's own words leave nothing to run, the route
   carries a `refusal` and `spawn_background_agent` answers with
   `noAgentAvailable` rather than starting on the default, which could be the
   agent they excluded. An unnamed task with nothing eligible keeps the default.
   A follow-up that rules out its own session's agent still runs there, because
   a session's adapter is fixed for its lifetime, and `send_agent_message` says
   so with `sessionAgentExcluded`.
6. **Fallback reacts to the terminal run event, never to the spawn, and stays in
   the same credential scope.** `spawnBackgroundAgent` returns a receipt and runs
   the adapter asynchronously (`void execution` in `kernel-runs.ts`), so a
   spawn-time retry loop cannot observe the failure it is meant to recover from.
   The untried chain rides on the run as a kernel-owned stamp
   (`agentFallback`, stored beside the run's metadata, not in it) and
   `agent-fallback.ts` subscribes to `run.failed`. Callers cannot write the
   stamp through metadata: the kernel strips `agentFallbackChain`,
   `agentFallbackFrom` and `agentFallbackExternalRef` from any metadata it is
   handed and writes them back only as a read-only view of its own stamp. The
   stamp also persists the originating caller's allowed adapter set (every agent
   `assertAdapterAllowedForTopLevelLocalProviderSpawn` admitted for it), because
   provider boundaries are per adapter and a scope check alone would let a
   Hermes task be retried on Claude Code. `agentFallbackPlanForRun` re-validates
   every hop: a registered production adapter, in that allowed set, in the
   failed session's credential scope, so a local agent's failure never re-sends
   the prompt and cwd to Omi cloud, nor the reverse. A child pinned to its
   coordinator's session never carries a stamp, so it is never retried on
   another agent. The retry keeps the failed run's mode, admitted surface and title,
   and gets MCP servers built for its own request id (they are request-scoped,
   so the failed run's cannot be reused). It cannot rejoin the failed task's
   pill, whose session is pinned to the agent that failed, so it records the
   pill in `agentFallbackExternalRef` and what it replaced in
   `agentFallbackFrom`. A retry fires on any terminal failure, including after
   partial work, and re-runs the whole prompt.

   **The retry runs on daemon authority, by design.** It is spawned with
   `trustedUserSpawn` straight from the supervisor, not through
   `executeAuthorizedControlEffect`: the caller's execution lease has ended by
   the time a run fails, so there is no lease to assert or retain. What bounds
   it instead is the persisted allowed set above, a check that the task's owner
   still holds the runtime (`isOwnerActive`; nothing is retried for an owner who
   signed out or was replaced), and the same recovery inputs a control-tool
   spawn of that agent gets (`controlRunRecovery`: `maxAttempts`,
   `recoverAfterError`).
7. **Alias and negation rules are a cross-platform contract.** They are
   implemented twice (macOS + Windows) and pinned by
   `contracts/parity/agent_routing.json`; change behaviour by editing the fixture,
   and both conformance suites must pass. Claude Code answers only to "claude code"
   (and its spellings) or an explicit "@claude": a bare "claude" is an ordinary
   word in prompts about this product, and a false match would move the task,
   and its Claude billing, off the user's default. The fixture pins name matching, not
   eligibility: macOS requires tool support for every spoken task, so "use
   openclaw" never runs on OpenClaw there, while Windows has no capability check
   and does run it.

## Adapter activation and credentials

External adapters are activated by command env vars, one per agent:
`OMI_CODEX_ADAPTER_COMMAND`, `OMI_HERMES_ADAPTER_COMMAND`,
`OMI_OPENCLAW_ADAPTER_COMMAND`. `adapterIsActivated` in
`desktop/macos/agent/src/runtime/adapter-selection.ts` reads them, and `ensureRegisteredAdapter` is the
boot-time gate that decides what "connected" means.

The macOS app sets the Hermes and OpenClaw commands but not
`OMI_CODEX_ADAPTER_COMMAND`, so on a Mac Codex is connected only when that env var
is set by hand. Its install guidance says the app cannot connect it yet instead of
promising that installing it will work.

Each external adapter receives its own credentials only —
`ADAPTER_SPECIFIC_ENV_ALLOWLIST` in `desktop/macos/agent/src/adapters/acp.ts` is keyed by adapter id,
because these commands run under `shell: true` and one agent's API key must never
reach another. Adding a key to the shared allowlist instead would hand it to every
external agent. For the same reason the suggested Codex bridge command is pinned
to a version.

## Checking it on a real machine

```bash
cd desktop/macos/agent && npm run smoke:agent-routing
```

`desktop/macos/agent/scripts/smoke-agent-routing.mjs` takes its inventory from
`ensureRegisteredAdapter`, the same gate `index.ts` uses at boot, so "connected"
means connected on that host. It then asserts the routing behaviours through the
real kernel and the real `spawn_background_agent` control tool, and exits non-zero
on failure.

A check needing an agent the host lacks is skipped and names the env var that
would enable it, rather than being faked, so the output cannot overstate what ran.
`--with=<ids>` flips activation vars for one process to inspect the full matrix,
and labels those agents as simulated. Nothing spawns a subprocess: the
`install_required` branch returns before one starts.

It starts at the utterance a transcript produces. **The audio path above it —
push-to-talk, capture, transcription — is not covered by this script**, and
neither is `spawn_agent`, the tool that path calls.

## Tests

`desktop/macos/agent/tests/`: `agent-mention`, `adapter-scoring`, `agent-routing`,
`agent-routing-kernel`, `agent-routing-continuation`, `agent-fallback`,
`agent-install`, `parity-agent-routing`, `adapter-selection`, `runtime-adapter`,
and the boundary cases in `control-tools`.

Windows: `desktop/windows/src/main/codingAgent/parityAgentRouting.test.ts` and `taskRunner.test.ts`.

Both platforms run the same vectors from `contracts/parity/agent_routing.json`
through their own production code; see `contracts/parity/README.md`.
