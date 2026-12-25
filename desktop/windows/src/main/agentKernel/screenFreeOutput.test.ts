// What the agent-inspection tools hand to a model must hold no screen text and no tool
// output, for new runs and for runs an older version stored. Driven through the real
// kernel, the real main-chat door and the real tool dispatch (chat/agent and voice).

import { mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { DatabaseSync } from 'node:sqlite'
import { afterEach, describe, expect, it } from 'vitest'
import { AgentRuntimeKernel } from './kernel'
import { AdapterRegistry } from './adapterRegistry'
import { SqliteAgentStore, type DatabaseFactory } from './store'
import { executeHostTool } from './toolRelayBridge'
import { handleAgentControlToolCall } from './controlTools'
import {
  adapterCapabilitiesFor,
  type AdapterStreamEvent,
  type RuntimeAdapter
} from '../codingAgent/interface'
import { runMainChatTurn } from '../ipc/mainChat'
import { executeVoiceHubTool } from '../ipc/voiceTool'

const OWNER = 'owner-screen-free'
const SCREEN = '[Screen context — OCR of what is on the screen]\nbank balance 4711'
const cleanup: Array<() => void> = []

afterEach(() => {
  for (const undo of cleanup.splice(0).reverse()) undo()
})

/** A model that searched the screen history, thought about it, and answered. */
const EVENTS: AdapterStreamEvent[] = [
  { type: 'thinking_delta', text: 'The page says 4711.' },
  {
    type: 'tool_activity',
    name: 'semantic_search',
    status: 'started',
    toolUseId: 't1',
    input: { query: 'balance 4711' }
  },
  { type: 'tool_activity', name: 'semantic_search', status: 'completed', toolUseId: 't1' },
  { type: 'tool_result_display', toolUseId: 't1', name: 'semantic_search', output: 'IBAN 4711' },
  // Coding agents name their tools in free text, which can quote what the tool was given.
  { type: 'tool_result_display', toolUseId: 't2', name: 'WebSearch: "4711"', output: 'chat 4711' }
]

function setup(): { kernel: AgentRuntimeKernel; store: SqliteAgentStore; prompts: string[] } {
  const dir = mkdtempSync(join(tmpdir(), 'omi-screen-free-'))
  const store = new SqliteAgentStore({
    databaseFactory: DatabaseSync as unknown as DatabaseFactory,
    databasePath: join(dir, 'omi-agentd.sqlite3')
  })
  cleanup.push(
    () => rmSync(dir, { recursive: true, force: true }),
    () => store.close()
  )
  const prompts: string[] = []
  const registry = new AdapterRegistry()
  registry.register('pi-mono', () => {
    let opened = 0
    return {
      adapterId: 'pi-mono',
      capabilities: adapterCapabilitiesFor('pi-mono'),
      start: async () => {},
      stop: async () => {},
      openBinding: async (input: { sessionId: string }) => ({
        adapterId: 'pi-mono',
        sessionId: input.sessionId,
        adapterNativeSessionId: `native-${++opened}`,
        resumeFidelity: 'none'
      }),
      executeAttempt: async (
        context: { prompt: Array<{ type: string; text?: string }>; binding: unknown },
        sink: (event: AdapterStreamEvent) => void
      ) => {
        prompts.push(context.prompt.map((block) => block.text ?? '').join(''))
        EVENTS.forEach(sink)
        return { text: 'Done.', adapterSessionId: 'native-1', terminalStatus: 'succeeded' }
      },
      cancelAttempt: async () => ({
        accepted: true,
        dispatchAttempted: true,
        adapterAcknowledged: true
      })
    } as unknown as RuntimeAdapter
  })
  return { kernel: new AgentRuntimeKernel({ store, registry }), store, prompts }
}

async function chatTurn(kernel: AgentRuntimeKernel): Promise<string> {
  const result = await runMainChatTurn(
    {
      requestId: 'r1',
      prompt: 'pay my rent',
      cleanUserText: 'pay my rent',
      screenContext: SCREEN
    },
    () => {},
    { kernel, ownerId: OWNER, isScreenSharingEnabled: () => true }
  )
  expect(result.ok).toBe(true)
  return result.runId
}

/** Every inspection tool, asked by another chat's model. */
async function inspect(kernel: AgentRuntimeKernel, runId: string): Promise<Map<string, string>> {
  const { agentSessionId } = kernel.resolveSurfaceSession({
    ownerId: OWNER,
    surfaceRef: { surfaceKind: 'main_chat', externalRefKind: 'chat', externalRefId: 'other' },
    defaultAdapterId: 'pi-mono'
  })
  const out = new Map<string, string>()
  for (const [name, input] of [
    ['list_agent_sessions', {}],
    ['get_agent_run', { runId }],
    ['build_desktop_awareness_snapshot', {}],
    ['list_desktop_action_queue', {}],
    ['get_desktop_open_loops', {}]
  ] as const) {
    out.set(
      name,
      await executeHostTool(name, input, {
        kernel,
        sessionId: agentSessionId,
        adapterId: 'pi-mono'
      })
    )
  }
  return out
}

/** The run as a released version stored it: screen text inside the prompt, no mark. */
function storeAsOlderVersion(store: SqliteAgentStore, runId: string): void {
  store.execute('UPDATE runs SET input_json = ? WHERE run_id = ?', [
    JSON.stringify({ prompt: `${SCREEN}\n\npay my rent`, systemPrompt: '', metadata: {} }),
    runId
  ])
}

describe('agent-inspection tools and the screen', () => {
  it.each(['before', 'after'])(
    'return no screen text and no tool output, %s switching off',
    async (when) => {
      const { kernel, prompts } = setup()
      const runId = await chatTurn(kernel)
      expect(prompts[0]).toContain('bank balance 4711') // the model itself did get it
      if (when === 'after') kernel.forgetSharedScreenData()

      const answers = await inspect(kernel, runId)
      for (const [tool, answer] of answers) {
        expect(JSON.parse(answer), tool).toMatchObject({ ok: true })
        expect(answer, tool).not.toContain('4711')
      }
      // Still useful: the message, the answer, and which tools ran.
      const run = answers.get('get_agent_run')!
      expect(run).toContain('pay my rent')
      expect(run).toContain('Done.')
      expect(run).toContain('semantic_search')
    }
  )

  it('does not save the screen text with the run', async () => {
    const { kernel, store } = setup()
    const runId = await chatTurn(kernel)
    const saved = String(
      store.getRow('SELECT input_json FROM runs WHERE run_id = ?', [runId]).input_json
    )
    expect(saved).toContain('pay my rent')
    expect(saved).not.toContain('4711')
  })

  it('marks the session itself, so a message does not search a long event log', async () => {
    const { kernel, store } = setup()
    await chatTurn(kernel)
    const [row] = store.allRows('SELECT session_id, metadata_json FROM sessions')
    const events = (): unknown => store.getRow('SELECT COUNT(*) AS n FROM events').n
    const before = events()
    expect(String(row.metadata_json)).toContain('holdsScreenData')
    kernel.noteScreenDataShared(String(row.session_id))
    kernel.forgetSharedScreenData()
    expect(events()).toBe(before)
    expect(store.getRow('SELECT metadata_json AS m FROM sessions').m).toBe('{}')
  })

  it('leave out the prompt of a chat run stored by an older version', async () => {
    const { kernel, store } = setup()
    const runId = await chatTurn(kernel)
    storeAsOlderVersion(store, runId)
    kernel.forgetSharedScreenData()
    const answers = await inspect(kernel, runId)
    for (const [tool, answer] of answers) expect(answer, tool).not.toContain('4711')
    expect(answers.get('get_agent_run')).toContain('Done.')
  })

  it('a voice call to list_agent_sessions after switching off returns none of it', async () => {
    const { kernel, store } = setup()
    const runId = await chatTurn(kernel)
    storeAsOlderVersion(store, runId)
    kernel.forgetSharedScreenData()
    const answer = await executeVoiceHubTool(
      { name: 'list_agent_sessions', argumentsJSON: '{}' },
      { kernel, ownerId: OWNER, ownerReady: true }
    )
    expect(answer).toContain(runId)
    expect(answer).not.toContain('4711')
  })

  it('keep the task of a background agent, also one an older version started', async () => {
    const { kernel, store } = setup()
    const session = store.insertSession({
      ownerId: OWNER,
      surfaceKind: 'floating_bar',
      defaultAdapterId: 'acp'
    })
    store.insertRun({
      sessionId: session.sessionId,
      clientId: 'pill-1',
      requestId: 'r',
      status: 'succeeded',
      mode: 'act',
      inputJson: JSON.stringify({ prompt: 'tidy the repo' })
    })
    const pills = JSON.parse(
      await handleAgentControlToolCall(
        { kernel, trustedUserControl: true, executionRole: 'coordinator', getOwnerId: () => OWNER },
        'list_agent_sessions',
        {}
      )
    ).floating_agent_pills
    expect(pills[0].query).toBe('tidy the repo')
  })
})
