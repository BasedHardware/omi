// One entry point from "what the user said" to "which agent runs it".
//
// The pieces each answer one question — agent-mention.ts what was asked for,
// adapter-scoring.ts what fits, agent-install.ts what to say when the answer is
// "nothing" — and this composes them into the single decision a surface needs
// before it hands a proposal to `DesktopIntentRouter`.
//
// Nothing here executes an attempt or touches the kernel. It returns a decision
// the kernel is still free to reject; `explicitProvider` on the returned route
// is exactly what belongs in `DesktopIntentSyntaxFacts`.

import type { ProductionAdapterId } from "../adapters/interface.js";
import {
  agentDisplayName,
  agentUnavailableGuidance,
  type AgentUnavailableGuidance,
} from "./agent-install.js";
import {
  explicitProviderFrom,
  negatedAgentsFrom,
  type MentionableAgentId,
} from "./agent-mention.js";
import {
  scoreAdapters,
  selectAdapterChain,
  selectRequestedAdapterChain,
  type AdapterCandidate,
  type AgentTaskRequirements,
} from "./adapter-scoring.js";

export interface AgentRouteRequest {
  /** Raw utterance, e.g. the push-to-talk transcript. */
  readonly utterance: string;
  /** Adapters registered and activated in this runtime, with capabilities. */
  readonly connected: readonly AdapterCandidate[];
  readonly requirements?: AgentTaskRequirements;
  /**
   * The agent the caller would use if the user named nobody: the caller's own
   * session adapter, or the owner's default execution profile. An unnamed
   * request runs on it; scoring only orders the fallbacks behind it, so a user
   * who picked Hermes, OpenClaw or Omi AI keeps that agent.
   */
  readonly defaultAdapterId?: string;
  /**
   * Whether the caller may start this agent. Routing never proposes an agent
   * the caller's own authority check would reject, so a request from a session
   * pinned to one provider boundary is never routed outside it (INV-AGENT-*).
   */
  readonly isAllowed?: (adapterId: string) => boolean;
}

export interface AgentRouteSelected {
  readonly kind: "route";
  /** Agent to run on. */
  readonly adapterId: ProductionAdapterId;
  /** Full attempt order: `adapterId` first, then fallbacks. */
  readonly chain: readonly ProductionAdapterId[];
  /** True when the user named this agent. */
  readonly explicit: boolean;
  /**
   * Value for `DesktopIntentSyntaxFacts.explicitProvider`. Null when the user
   * named nobody, which keeps the kernel's own provider checks unchanged.
   */
  readonly explicitProvider: string | null;
  /**
   * Set when the user named an agent that is connected but cannot do this task.
   * The surface should say so rather than silently substituting.
   */
  readonly requestedButIneligible?: {
    readonly adapterId: MentionableAgentId;
    readonly missing: readonly string[];
  };
  readonly reasons: readonly string[];
}

export interface AgentRouteInstallRequired {
  readonly kind: "install_required";
  /** The agent the user named. */
  readonly adapterId: MentionableAgentId;
  readonly guidance: AgentUnavailableGuidance;
}

export interface AgentRouteUnavailable {
  readonly kind: "no_agent_available";
  /** Why each connected agent was ruled out. */
  readonly reasons: readonly string[];
  /**
   * Set when the user's own words left nothing to run: they named or ruled out
   * an agent. The surface must answer with this rather than start the task on a
   * default, which could be the very agent they excluded. Unset for an unnamed
   * task, where the caller's default is still the right answer.
   */
  readonly refusal?: string;
}

/**
 * The user named an agent that is connected, but this caller may not start it,
 * because the request comes from a session pinned to another provider boundary.
 * Nothing runs: substituting would hand the task to an agent the user did not
 * name, and honouring the name would cross the boundary.
 */
export interface AgentRouteNotAllowed {
  readonly kind: "not_allowed";
  readonly adapterId: MentionableAgentId;
  readonly refusal: string;
}

export type AgentRoute =
  | AgentRouteSelected
  | AgentRouteInstallRequired
  | AgentRouteUnavailable
  | AgentRouteNotAllowed;

/**
 * Decide which agent should run an utterance.
 *
 * - Named an agent that isn't connected → `install_required`.
 * - Named a connected agent this caller may not start → `not_allowed`.
 * - Named a connected agent → it leads, the ranked remainder is its fallback.
 * - Named nobody → the caller's default leads; without one, the best-scoring.
 * - Nothing can do the job → `no_agent_available`.
 */
export function routeAgentRequest(request: AgentRouteRequest): AgentRoute {
  const { utterance, connected: registered, requirements = {}, defaultAdapterId, isAllowed } = request;
  const requested = explicitProviderFrom(utterance);

  // Only agents this caller may actually start are candidates at all.
  const allConnected = isAllowed
    ? registered.filter((candidate) => isAllowed(candidate.adapterId))
    : registered;
  if (
    requested
    && registered.some((candidate) => candidate.adapterId === requested)
    && !allConnected.some((candidate) => candidate.adapterId === requested)
  ) {
    const name = agentDisplayName(requested);
    const usable = allConnected.map((candidate) => agentDisplayName(candidate.adapterId as MentionableAgentId));
    return {
      kind: "not_allowed",
      adapterId: requested,
      refusal: usable.length
        ? `${name} is connected, but this conversation can only start ${usable.join(", ")}, so nothing was started.`
        : `${name} is connected, but this conversation can't start it, so nothing was started.`,
    };
  }

  // An agent the user ruled out is dropped before scoring, so it can be neither
  // selected nor fallen back to.
  const excluded = new Set<string>(negatedAgentsFrom(utterance));
  const connected = allConnected.filter(
    (candidate) => !excluded.has(candidate.adapterId),
  );
  if (connected.length === 0 && allConnected.length > 0) {
    return {
      kind: "no_agent_available",
      reasons: [`every connected agent was ruled out (${[...excluded].join(", ")})`],
      refusal: `Every connected agent was ruled out (${namesOf(excluded)}), so nothing was started.`,
    };
  }

  const scored = scoreAdapters(connected, requirements);
  const rankedChain = selectAdapterChain(connected, requirements);

  if (requested) {
    const isConnected = connected.some(
      (candidate) => candidate.adapterId === requested,
    );

    if (!isConnected) {
      return {
        kind: "install_required",
        adapterId: requested,
        guidance: agentUnavailableGuidance(requested),
      };
    }

    const chain = selectRequestedAdapterChain(connected, requested, requirements);
    const leads = chain[0] === requested;

    if (leads) {
      return {
        kind: "route",
        adapterId: requested as ProductionAdapterId,
        chain,
        explicit: true,
        explicitProvider: requested,
        reasons: [`${requested} was named in the request`],
      };
    }

    // Connected, but it fails a hard requirement, so it was dropped from the
    // chain. Route to what can actually do the job and report the substitution,
    // preferring the caller's own default when it can.
    const skipped = scored.find((entry) => entry.adapterId === requested);
    if (rankedChain.length === 0) {
      const name = agentDisplayName(requested);
      return {
        kind: "no_agent_available",
        reasons: reasonsFrom(scored),
        refusal: `${name} can't run this task (missing ${(skipped?.missing ?? []).join(", ") || "requirements"}), and no other connected agent can, so nothing was started.`,
      };
    }
    const substitute = rankedChain.find((id) => id === defaultAdapterId) ?? rankedChain[0];
    return {
      kind: "route",
      adapterId: substitute,
      chain: [substitute, ...rankedChain.filter((id) => id !== substitute)],
      explicit: false,
      // The named agent cannot run this, so it must not be proposed to the
      // kernel as the requested provider.
      explicitProvider: null,
      requestedButIneligible: {
        adapterId: requested,
        missing: skipped?.missing ?? [],
      },
      reasons: [
        `${requested} cannot run this task (${(skipped?.missing ?? []).join(", ") || "unmet requirements"})`,
        `${substitute} selected instead`,
      ],
    };
  }

  // Nobody named: the caller's default runs it, whatever it scores. Scoring
  // only orders what to fall back to.
  const defaultCandidate = connected.find((candidate) => candidate.adapterId === defaultAdapterId);
  if (defaultCandidate) {
    const leader = defaultCandidate.adapterId as ProductionAdapterId;
    return {
      kind: "route",
      adapterId: leader,
      chain: [leader, ...rankedChain.filter((id) => id !== leader)],
      explicit: false,
      explicitProvider: null,
      reasons: [`${leader} is the caller's default agent`],
    };
  }

  if (rankedChain.length === 0) {
    return {
      kind: "no_agent_available",
      reasons: reasonsFrom(scored),
      ...(excluded.size > 0
        ? { refusal: `No connected agent can run this task once ${namesOf(excluded)} is ruled out, so nothing was started.` }
        : {}),
    };
  }

  const winner = scored.find((entry) => entry.adapterId === rankedChain[0]);
  return {
    kind: "route",
    adapterId: rankedChain[0],
    chain: rankedChain,
    explicit: false,
    explicitProvider: null,
    reasons: winner?.reasons ?? [],
  };
}

/**
 * What to tell the user when a named agent was passed over. `ranOn` is the agent
 * actually running the task: the route's pick on a spawn, the session's own agent
 * on a follow-up. Undefined when the named agent is the one running it.
 */
export function agentSubstitutionNotice(route: AgentRoute, ranOn: string) {
  if (route.kind !== "route" || !route.requestedButIneligible) return undefined;
  const { adapterId: requestedAdapterId, missing } = route.requestedButIneligible;
  if (requestedAdapterId === ranOn) return undefined;
  const reason = missing.join(", ") || "requirements";
  return {
    requestedAdapterId,
    adapterId: ranOn,
    missing,
    message: `${agentDisplayName(requestedAdapterId)} can't run this task (missing ${reason}), so ${agentDisplayName(ranOn as MentionableAgentId)} is running it instead.`,
  };
}

/**
 * What to tell the user when a follow-up rules out the agent its session runs
 * on. A session's adapter is fixed for its lifetime, so the follow-up still runs
 * there; this only makes sure that happens out loud. Undefined otherwise.
 */
export function sessionAgentExclusionNotice(utterance: string, sessionAdapterId: string) {
  if (!negatedAgentsFrom(utterance).includes(sessionAdapterId as MentionableAgentId)) return undefined;
  const name = agentDisplayName(sessionAdapterId as MentionableAgentId);
  return {
    adapterId: sessionAdapterId,
    message: `This task is running on ${name} and a task can't switch agents, so it is continuing on ${name}. Start a new task to use a different agent.`,
  };
}

function namesOf(agents: ReadonlySet<string>): string {
  return [...agents].map((id) => agentDisplayName(id as MentionableAgentId)).join(", ");
}

function reasonsFrom(scored: readonly { adapterId: string; missing: readonly string[] }[]): readonly string[] {
  if (scored.length === 0) return ["no agents are connected"];
  return scored.map(
    (entry) => `${entry.adapterId}: missing ${entry.missing.join(", ") || "nothing"}`,
  );
}
