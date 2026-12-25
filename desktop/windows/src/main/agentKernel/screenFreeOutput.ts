// What a stored run may tell another model. The agent-control tools (list_agent_sessions,
// get_agent_run, build_desktop_awareness_snapshot, …) answer from the run log, which holds
// what a model was given: screen text in the prompt and the answers of screen tools. None
// of it leaves again, whether "Screen Sharing in Chat" is on or off, so nothing read here
// has to be tracked or taken back later. controlTools' serializeRun and serializeEvent are
// the only ways a run or an event gets out, and both go through this file.

import type { AgentEvent, AgentRun } from './types'

/** Every main-chat run carries it in its client id, in released versions too. */
export const MAIN_CHAT_CLIENT_ID_PREFIX = 'main-chat-'

/** The run input as saved. `savedPrompt` is the prompt without the screen text. */
export function runInputJson(input: {
  prompt: string
  savedPrompt?: string
  systemPrompt?: string
  metadata?: Record<string, unknown>
}): string {
  return JSON.stringify({
    prompt: input.savedPrompt ?? input.prompt,
    ...(input.savedPrompt === undefined ? {} : { screenTextLeftOut: true }),
    systemPrompt: input.systemPrompt ?? '',
    metadata: input.metadata ?? {}
  })
}

/** A main-chat run without the mark was stored by a version that put the screen text
 *  inside the prompt. It cannot be cut out reliably, so the prompt is left out. */
export function runInputWithoutScreen(run: Pick<AgentRun, 'clientId' | 'inputJson'>): unknown {
  const input = parseObject(run.inputJson)
  if (input.screenTextLeftOut || !run.clientId.startsWith(MAIN_CHAT_CLIENT_ID_PREFIX)) return input
  delete input.prompt
  return input
}

/** Of what an agent streamed, only the text of its answer and which tools ran. Tool input,
 *  tool output and thinking are left out for every tool: Claude Code and other agents name
 *  tools in free text, so a name cannot tell which ones read the screen. Such a free text
 *  can quote the tool's input, so only a plain tool name is passed on. */
export function eventPayloadWithoutScreen(event: Pick<AgentEvent, 'payloadJson'>): unknown {
  const payload = parseObject(event.payloadJson)
  if (typeof payload.type !== 'string') return payload // written by the kernel itself
  const { type, status, toolUseId, text } = payload
  const name =
    typeof payload.name === 'string' && !/^[\w.:-]+$/.test(payload.name) ? 'tool' : payload.name
  return { type, name, status, toolUseId, ...(type === 'text_delta' ? { text } : {}) }
}

function parseObject(json: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(json)
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : {}
  } catch {
    return {}
  }
}
