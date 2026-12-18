// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act, cleanup } from '@testing-library/react'
import type { AgentThreadCardMsg, ChatMessage, CodingAgentEvent } from '../../../shared/types'

// useChat is the app's single chat engine. These tests cover the two wiring
// fixes: C4 — the terminal `done:` payload (citation-stripped text + server id +
// citations) must win over the raw streamed text; and C5 — reset() mid-stream
// must abort the fetch and prevent the dismissed reply from writing into state
// or SQLite (no zombie resurface, no busy-flag interleaving).
//
// Everything useChat imports that touches firebase/IPC/screen is mocked; the SSE
// parser (messagesSse) and the merge helper (chatConversation) are the REAL
// modules, since the fix lives at their boundary.

// Mutable so the first-chat not-ready tests can start with a null (not-yet-
// rehydrated) session and flip it mid-poll. Reset to the ready default in
// beforeEach so every other test runs the byte-identical already-signed-in path.
const fbAuth = vi.hoisted(
  () =>
    ({
      currentUser: { getIdToken: async () => 'test-token' }
    }) as { currentUser: { getIdToken: () => Promise<string> } | null }
)
vi.mock('../lib/firebase', () => ({ auth: fbAuth }))
vi.mock('../lib/pageCache', () => ({ invalidateConversationsCache: vi.fn() }))
vi.mock('../lib/localAgent', () => ({ gatherLocalContext: async () => '' }))
vi.mock('../lib/screenContext', () => ({ readCurrentScreen: async () => '' }))
vi.mock('../lib/actionPlanner', () => ({
  looksLikeAction: () => false,
  looksLikeRawPlan: () => false,
  planActions: vi.fn()
}))
vi.mock('../lib/agentLLM', () => ({ callAgentLLM: vi.fn() }))
// detectAgentTask is controllable per-test: default null (fall through to chat),
// overridden to return a detection for the agent-task path test.
const agentMocks = vi.hoisted(() => ({
  detectAgentTask: vi.fn<(t: string) => { agentId?: string; prompt: string } | null>(() => null),
  resolveTaskCwd: vi.fn(async () => '/tmp/cwd')
}))
vi.mock('../lib/agentTask', () => ({
  detectAgentTask: agentMocks.detectAgentTask,
  resolveTaskCwd: agentMocks.resolveTaskCwd
}))
// Mutable so the rehydrate tests can flip to 'infinite' (which arms the mount
// loader). Reset to 'per-launch' in beforeEach so every other test is unchanged.
const prefs = vi.hoisted(() => ({
  chatHistoryMode: 'per-launch' as 'per-launch' | 'infinite',
  automationConsentedAt: null as string | null,
  agentCommands: {} as Record<string, unknown>
}))
vi.mock('../lib/preferences', () => ({ getPreferences: () => prefs }))
// The session-thread message reader (R3 rehydrate). Controllable per-test.
const sessionMocks = vi.hoisted(() => ({
  getMessages: vi.fn(async (): Promise<unknown[]> => [])
}))
vi.mock('../lib/chatSessionsClient', () => ({ getMessages: sessionMocks.getMessages }))
const speakSpy = vi.fn((_t: string) => Promise.resolve())
vi.mock('../lib/voice/voiceController', () => ({ speakText: (t: string) => speakSpy(t) }))
// Fallback/degrade telemetry — spied so the 429-retry tests assert the ops signal
// without a real PostHog fetch (which would otherwise pollute the global.fetch mock).
const trackEventSpy = vi.fn((_e: string, _p?: Record<string, unknown>) => {})
vi.mock('../lib/analytics', () => ({
  trackEvent: (e: string, p?: Record<string, unknown>) => trackEventSpy(e, p)
}))
// Shared-thread continuity is best-effort HTTP; stub it so recordVoiceTurn's
// backend echo is hermetic (and assertable).
const saveDesktopMessageSpy = vi.fn(async (_r: unknown) => null)
vi.mock('../lib/desktopChatMessages', () => ({
  saveDesktopMessage: (r: unknown) => saveDesktopMessageSpy(r)
}))

// Chat quota gate — default allow (blocked: false) so existing tests are unaffected.
const gateMocks = vi.hoisted(() => ({
  check: vi
    .fn<() => Promise<{ blocked: false } | { blocked: true; message: string }>>()
    .mockResolvedValue({
      blocked: false
    }),
  recordQuery: vi.fn(),
  sync: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
  checkSync: vi.fn().mockReturnValue({ blocked: false }),
  applyQuota: vi.fn(),
  isLimitReached: vi.fn().mockReturnValue(false)
}))
vi.mock('../lib/chatQuotaGate', () => ({ createChatQuotaGate: () => gateMocks }))
const showUsageLimitSpy = vi.hoisted(() => vi.fn())
vi.mock('../lib/usageLimit', () => ({
  showUsageLimit: showUsageLimitSpy,
  dismissUsageLimit: vi.fn(),
  onUsageLimit: vi.fn(() => () => {})
}))

import {
  useChat,
  CHAT_STREAM_TIMEOUT_MS,
  CHAT_NOT_READY_INTERIM,
  CHAT_NOT_READY_FINAL
} from './useChat'
import { CHAT_BUSY_RETRY_INTERIM } from '../lib/chat/chatRetry'
import {
  addAttachments,
  awaitUploadsSettled,
  clearAttachments,
  getPendingAttachments
} from '../lib/chatAttachments'
import type { FileChat } from '../lib/omiApi.generated'
import type { PickedChatFile } from '../../../shared/types'

const b64 = (s: string): string => Buffer.from(s, 'utf-8').toString('base64')

// A hand-driven ReadableStream reader: push() enqueues an SSE frame, close()
// ends the stream. read() resolves immediately if data is queued, else waits for
// the next push/close — so a test can interleave reset()/timeouts between frames.
// Abort-aware: when the fetch signal aborts, a pending read rejects with an
// AbortError, exactly like a real fetch stream, so the hook's catch runs.
function makeManualStream(signal?: AbortSignal): {
  push: (text: string) => void
  close: () => void
  reader: { read: () => Promise<{ done: boolean; value?: Uint8Array }> }
} {
  const enc = new TextEncoder()
  const queue: Array<{ done: boolean; value?: Uint8Array }> = []
  let pendingRes: ((v: { done: boolean; value?: Uint8Array }) => void) | null = null
  let pendingRej: ((e: unknown) => void) | null = null
  const abortError = (): Error =>
    Object.assign(new Error('The operation was aborted.'), { name: 'AbortError' })
  const deliver = (item: { done: boolean; value?: Uint8Array }): void => {
    if (pendingRes) {
      pendingRes(item)
      pendingRes = pendingRej = null
    } else {
      queue.push(item)
    }
  }
  if (signal) {
    signal.addEventListener('abort', () => {
      if (pendingRej) {
        pendingRej(abortError())
        pendingRes = pendingRej = null
      }
    })
  }
  return {
    push: (text) => deliver({ done: false, value: enc.encode(text) }),
    close: () => deliver({ done: true }),
    reader: {
      read: () => {
        if (signal?.aborted) return Promise.reject(abortError())
        if (queue.length)
          return Promise.resolve(queue.shift() as { done: boolean; value?: Uint8Array })
        return new Promise((res, rej) => {
          pendingRes = res
          pendingRej = rej
        })
      }
    }
  }
}

let streams: ReturnType<typeof makeManualStream>[] = []
let signals: Array<AbortSignal | undefined> = []
let bodies: string[] = []
let persisted: ChatMessage[][] = []
// Coding-agent bridge harness (agent-task path).
let agentEventCb: ((e: CodingAgentEvent) => void) | null = null
let agentRunTaskId: string | null = null
let agentRunResolve: ((r: { ok: boolean; text?: string; error?: string }) => void) | null = null
const codingAgentCancelSpy = vi.fn(async () => {})
const voiceHubRecordTurnSpy = vi.fn(async () => ({ recorded: true, duplicate: false }))

beforeEach(() => {
  vi.clearAllMocks()
  fbAuth.currentUser = { getIdToken: async () => 'test-token' } // ready by default
  streams = []
  signals = []
  bodies = []
  persisted = []
  clearAttachments() // reset the module-level pending-attachment singleton
  prefs.chatHistoryMode = 'per-launch' // default; rehydrate tests opt into 'infinite'
  sessionMocks.getMessages.mockReset()
  sessionMocks.getMessages.mockResolvedValue([])
  agentEventCb = null
  agentRunTaskId = null
  agentRunResolve = null
  agentMocks.detectAgentTask.mockReset()
  agentMocks.detectAgentTask.mockReturnValue(null)
  agentMocks.resolveTaskCwd.mockReset()
  agentMocks.resolveTaskCwd.mockResolvedValue('/tmp/cwd')
  global.fetch = vi.fn(async (_url: unknown, init?: { signal?: AbortSignal; body?: unknown }) => {
    const s = makeManualStream(init?.signal)
    streams.push(s)
    signals.push(init?.signal)
    bodies.push(typeof init?.body === 'string' ? init.body : String(init?.body ?? ''))
    return { ok: true, body: { getReader: () => s.reader } } as unknown as Response
  }) as unknown as typeof fetch
  ;(window as unknown as { omi: unknown }).omi = {
    automationEnabled: false,
    getLocalConversation: async () => null,
    insertLocalConversation: async (c: { messages?: ChatMessage[] }) => {
      // Snapshot the thread as-persisted so later mutations can't rewrite history.
      persisted.push(JSON.parse(JSON.stringify(c.messages ?? [])))
    },
    notifyConversationsChanged: vi.fn(),
    // Coding-agent bridge (used only by the agent-task path test).
    codingAgentList: async () => [
      { id: 'claude', connected: true, displayName: 'Claude', installHint: null }
    ],
    onCodingAgentEvent: (cb: (e: CodingAgentEvent) => void) => {
      agentEventCb = cb
      return () => {
        if (agentEventCb === cb) agentEventCb = null
      }
    },
    codingAgentRun: (opts: { taskId: string }) => {
      agentRunTaskId = opts.taskId
      return new Promise((res) => (agentRunResolve = res))
    },
    codingAgentCancel: codingAgentCancelSpy,
    kgSearchFiles: async () => [],
    kgExecuteSql: async () => ({ columns: [], rows: [] }),
    voiceHubRecordTurn: voiceHubRecordTurnSpy,
    voiceHubGetSeedContext: async () => ({ context: '', idempotencyKeys: [] })
  }
  saveDesktopMessageSpy.mockClear()
  voiceHubRecordTurnSpy.mockClear()
})
afterEach(() => cleanup())

const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))
// send() awaits the planner + context gather + fetch before the stream opens, so
// wait for fetch to have created stream `i` before pushing frames into it.
async function waitForStream(i: number): Promise<void> {
  for (let k = 0; k < 100 && !streams[i]; k++) await flush()
  if (!streams[i]) throw new Error(`stream ${i} never opened`)
}
const lastAssistant = (
  msgs: { role: string; content: string }[]
): { content: string } | undefined => [...msgs].reverse().find((m) => m.role === 'assistant')

describe('useChat — C4 done payload', () => {
  it('replaces streamed text with the citation-stripped final text and stores the server id + citations', async () => {
    const { result } = renderHook(() => useChat())
    const done = {
      id: 'srv-msg-9',
      text: 'Your standup is at 10am.', // [1] stripped by the backend
      memories: [
        {
          id: 'conv-1',
          structured: { title: 'Standup', emoji: '📝' },
          created_at: '2026-07-13T00:00:00Z'
        }
      ],
      ask_for_nps: true
    }
    await act(async () => {
      const p = result.current.send('when is standup')
      await waitForStream(0)
      // Streamed chunks still carry the literal [1] citation marker...
      streams[0].push('data: Your standup is at 10am. [1]\n')
      // ...but the done frame's text has it stripped, and carries the metadata.
      streams[0].push(`done: ${b64(JSON.stringify(done))}\n\n`)
      streams[0].close()
      await p
    })

    const msg = lastAssistant(result.current.history) as {
      content: string
      serverId?: string
      citations?: { id: string; title: string }[]
      askForNps?: boolean
    }
    expect(msg.content).toBe('Your standup is at 10am.')
    expect(msg.content).not.toContain('[1]')
    expect(msg.serverId).toBe('srv-msg-9')
    expect(msg.citations).toEqual([{ id: 'conv-1', title: 'Standup', emoji: '📝' }])
    expect(msg.askForNps).toBe(true)

    // The FINAL persisted thread carries the stripped text + server id (so a
    // reload shows no bracket leak and rating/report have an id to key off).
    const finalThread = persisted.at(-1) as (ChatMessage & { serverId?: string })[]
    const persistedAssistant = [...finalThread]
      .reverse()
      .find((m) => m.role === 'assistant') as ChatMessage & {
      serverId?: string
    }
    expect(persistedAssistant.content).toBe('Your standup is at 10am.')
    expect(persistedAssistant.content).not.toContain('[1]')
    expect(persistedAssistant.serverId).toBe('srv-msg-9')
    expect(result.current.quotaCheckSeq).toBe(1)
  })

  it('drops a message: side-frame instead of leaking its base64 into the reply', async () => {
    const { result } = renderHook(() => useChat())
    const sideFrame = b64(JSON.stringify({ id: 'file-msg', text: 'side' }))
    await act(async () => {
      const p = result.current.send('summarize this file')
      await waitForStream(0)
      streams[0].push('data: Here is the summary.\n')
      // A `message:` side-frame (file-chat) must NOT be concatenated as text.
      streams[0].push(`message: ${sideFrame}\n`)
      streams[0].push(
        `done: ${b64(JSON.stringify({ id: 'srv', text: 'Here is the summary.' }))}\n\n`
      )
      streams[0].close()
      await p
    })
    const content = lastAssistant(result.current.history)?.content ?? ''
    expect(content).toBe('Here is the summary.')
    expect(content).not.toContain('message:')
    expect(content).not.toContain(sideFrame)
  })
})

describe('useChat — blank-reply guard', () => {
  it('surfaces an error instead of persisting a blank bubble when the stream ends empty', async () => {
    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('when is standup')
      await waitForStream(0)
      // 200 OK, zero bytes: no data chunks, no done: frame — the stream just ends.
      streams[0].close()
      await p
    })
    // The empty pending bubble is replaced with the error copy, not left blank.
    expect(lastAssistant(result.current.history)?.content).toBe(
      "Omi didn't send a reply. Try again."
    )
    // The FINAL persisted assistant message carries the error, never blank text.
    const finalThread = persisted.at(-1) as { role: string; content: string }[]
    const persistedAssistant = [...finalThread].reverse().find((m) => m.role === 'assistant')
    expect(persistedAssistant?.content).toBe("Omi didn't send a reply. Try again.")
    expect(persistedAssistant?.content).not.toBe('')
    // Like the catch path, the no-reply error is never spoken.
    expect(speakSpy).not.toHaveBeenCalled()
  })

  it('does not speak the no-reply error on a voice turn', async () => {
    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('when is standup', { fromVoice: true })
      await waitForStream(0)
      streams[0].close()
      await p
    })
    expect(lastAssistant(result.current.history)?.content).toBe(
      "Omi didn't send a reply. Try again."
    )
    expect(speakSpy).not.toHaveBeenCalled()
  })

  it('renders streamed text unchanged (guard does not fire)', async () => {
    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('hi')
      await waitForStream(0)
      streams[0].push('data: hello there\n')
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'hello there' }))}\n\n`)
      streams[0].close()
      await p
    })
    expect(lastAssistant(result.current.history)?.content).toBe('hello there')
  })

  it('renders a done-only reply (text in the done frame, no data chunks)', async () => {
    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('hi')
      await waitForStream(0)
      // No `data:` chunks at all — only the terminal done frame carries text.
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'from done only' }))}\n\n`)
      streams[0].close()
      await p
    })
    expect(lastAssistant(result.current.history)?.content).toBe('from done only')
  })

  it('does not fire when a done frame carries structured content with empty text', async () => {
    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('chart me')
      await waitForStream(0)
      // Empty text but a chart payload — an intentional empty-but-valid completion.
      streams[0].push(
        `done: ${b64(JSON.stringify({ id: 'srv', text: '', chart_data: { series: [1, 2, 3] } }))}\n\n`
      )
      streams[0].close()
      await p
    })
    const msg = lastAssistant(result.current.history) as { content: string; chartData?: unknown }
    expect(msg.content).toBe('')
    expect(msg.content).not.toBe("Omi didn't send a reply. Try again.")
    expect(msg.chartData).toEqual({ series: [1, 2, 3] })
  })
})

// PR-C error taxonomy: a non-OK HTTP response makes the legacy_sse path throw
// `HTTP <status>`; the catch must render friendly, plain-English copy instead of
// an `Error: HTTP <status>` bubble. No stream opens on an error response, so we
// just await the send.
describe('useChat — legacy_sse error taxonomy (friendly copy, never raw)', () => {
  const respondWithStatus = (status: number): void => {
    global.fetch = vi.fn(
      async () => ({ ok: false, status }) as unknown as Response
    ) as unknown as typeof fetch
  }

  it('shows the friendly 5xx copy for an HTTP 500 — never `Error: HTTP 500`', async () => {
    respondWithStatus(500)
    const { result } = renderHook(() => useChat())
    await act(async () => {
      await result.current.send('hello')
      await flush()
    })
    const content = lastAssistant(result.current.history)?.content
    expect(content).toBe('Omi couldn’t answer right now. Try again.')
    expect(content).not.toContain('HTTP 500')
    expect(content).not.toMatch(/^Error:/)
  })

  it('shows the sign-in copy for an HTTP 401 — never `Error: HTTP 401`', async () => {
    respondWithStatus(401)
    const { result } = renderHook(() => useChat())
    await act(async () => {
      await result.current.send('hello')
      await flush()
    })
    const content = lastAssistant(result.current.history)?.content
    expect(content).toBe('Please sign in to continue.')
    expect(content).not.toMatch(/^Error:/)
  })

  it('does not publish a hosted completion when fetch throws before accepting the request', async () => {
    global.fetch = vi.fn(() => {
      throw new TypeError('request setup failed')
    }) as unknown as typeof fetch
    const { result } = renderHook(() => useChat())

    await act(async () => {
      await result.current.send('hello')
      await flush()
    })

    expect(result.current.quotaCheckSeq).toBe(0)
  })
})

// Legacy_sse rate-limit (429) auto-retry — the sibling of the pi_mono retry, on the
// raw-fetch path that attachment sends + engine=legacy_sse hit in production. A
// transient 429 must back off + re-issue the POST (not surface the throttle copy),
// and both retry+exhaustion must emit the fixed-field fallback event (silent ops is
// not allowed). Fake timers drive the backoff.
describe('useChat — legacy_sse rate-limit (429) auto-retry', () => {
  const pumpUntilStream = async (i: number): Promise<void> => {
    for (let k = 0; k < 200 && !streams[i]; k++) await vi.advanceTimersByTimeAsync(1)
    if (!streams[i]) throw new Error(`stream ${i} never opened`)
  }
  const pumpUntilBusy = async (
    result: ReturnType<typeof renderHook<ReturnType<typeof useChat>, unknown>>['result']
  ): Promise<void> => {
    for (
      let k = 0;
      k < 200 && lastAssistant(result.current.history)?.content !== CHAT_BUSY_RETRY_INTERIM;
      k++
    ) {
      await vi.advanceTimersByTimeAsync(1)
    }
  }

  it('auto-retries a 429 then streams the reply — throttle copy never shows; one user turn; recovered fallback', async () => {
    vi.useFakeTimers()
    try {
      let call = 0
      global.fetch = vi.fn(
        async (_url: unknown, init?: { signal?: AbortSignal; body?: unknown }) => {
          call++
          if (call === 1) return { ok: false, status: 429 } as unknown as Response
          const s = makeManualStream(init?.signal)
          streams.push(s)
          signals.push(init?.signal)
          bodies.push(typeof init?.body === 'string' ? init.body : String(init?.body ?? ''))
          return { ok: true, body: { getReader: () => s.reader } } as unknown as Response
        }
      ) as unknown as typeof fetch

      const { result } = renderHook(() => useChat())
      let p!: Promise<void>
      await act(async () => {
        p = result.current.send('hi')
        await pumpUntilBusy(result)
      })
      // Attempt 1 got a 429 → busy interim shown, one fetch so far.
      expect(call).toBe(1)
      expect(lastAssistant(result.current.history)?.content).toBe(CHAT_BUSY_RETRY_INTERIM)

      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000) // fire the backoff → retry fetch
        await pumpUntilStream(0)
        streams[0].push('data: Recovered reply\n')
        streams[0].close()
        await p
      })
      expect(call).toBe(2) // retried once
      expect(lastAssistant(result.current.history)?.content).toBe('Recovered reply')
      // The old throttle copy NEVER appeared.
      const seen = result.current.history.map((m) => m.content).join(' | ')
      expect(seen).not.toMatch(/too quickly/i)
      // Exactly one user turn — the retry re-POSTs the same text, it does not
      // duplicate the user bubble or persist a second human turn.
      expect(
        result.current.history.filter((m) => m.role === 'user' && m.content === 'hi')
      ).toHaveLength(1)
      expect(persisted.every((thread) => thread.filter((m) => m.role === 'user').length <= 1)).toBe(
        true
      )
      // Silent-ops guard: one recovered fallback event with the fixed fields.
      const fb = trackEventSpy.mock.calls.filter((c) => c[0] === 'fallback_triggered')
      expect(fb).toHaveLength(1)
      expect(fb[0][1]).toMatchObject({
        component: 'chat_send',
        reason: 'rate_limited',
        outcome: 'recovered',
        engine: 'legacy_sse'
      })
    } finally {
      vi.useRealTimers()
    }
  })

  it('exhausts retries when every attempt 429s — busy copy (never "too quickly"), exhausted fallback', async () => {
    vi.useFakeTimers()
    try {
      let call = 0
      global.fetch = vi.fn(async () => {
        call++
        return { ok: false, status: 429 } as unknown as Response
      }) as unknown as typeof fetch

      const { result } = renderHook(() => useChat())
      let p!: Promise<void>
      await act(async () => {
        p = result.current.send('hi')
        await pumpUntilBusy(result)
      })
      expect(call).toBe(1)

      await act(async () => {
        await vi.advanceTimersByTimeAsync(20000) // exhaust every bounded retry
        await p
      })
      // Initial attempt + the bounded retries.
      expect(call).toBeGreaterThanOrEqual(2)
      expect(lastAssistant(result.current.history)?.content).toBe(
        'Omi’s servers are busy. Try again in a moment.'
      )
      expect(lastAssistant(result.current.history)?.content).not.toMatch(/too quickly/i)
      // Silent-ops guard: one exhausted fallback event.
      const fb = trackEventSpy.mock.calls.filter((c) => c[0] === 'fallback_triggered')
      expect(fb).toHaveLength(1)
      expect(fb[0][1]).toMatchObject({ outcome: 'exhausted', engine: 'legacy_sse' })
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('useChat — C5 abort on reset', () => {
  it('aborts the fetch and never persists/renders a dismissed reply; a new send is unaffected', async () => {
    const { result } = renderHook(() => useChat())

    // Start a send and let one chunk stream in.
    let firstSend: Promise<void>
    await act(async () => {
      firstSend = result.current.send('question one')
      await waitForStream(0)
      streams[0].push('data: partial zombie reply\n')
      await flush()
    })
    expect(lastAssistant(result.current.history)?.content).toBe('partial zombie reply')

    // Dismiss mid-stream.
    act(() => result.current.reset())
    expect(signals[0]?.aborted).toBe(true)
    expect(result.current.history).toEqual([])
    expect(result.current.quotaCheckSeq).toBe(0)

    // The stream keeps draining (more text + a done frame) AFTER the dismiss —
    // none of it may reach state or SQLite.
    await act(async () => {
      streams[0].push('data: more zombie\n')
      streams[0].push(
        `done: ${b64(JSON.stringify({ id: 'z', text: 'ZOMBIE FINAL', ask_for_nps: false }))}\n\n`
      )
      streams[0].close()
      await firstSend
    })
    expect(result.current.history).toEqual([])
    const anyZombiePersisted = persisted.some((thread) =>
      thread.some((m) => /zombie|ZOMBIE FINAL/i.test(m.content))
    )
    expect(anyZombiePersisted).toBe(false)
    expect(speakSpy).not.toHaveBeenCalled()

    // A fresh send after the dismiss streams cleanly into a new thread.
    await act(async () => {
      const p = result.current.send('question two')
      await waitForStream(1)
      streams[1].push('data: clean answer\n')
      streams[1].push(`done: ${b64(JSON.stringify({ id: 'srv-2', text: 'clean answer' }))}\n\n`)
      streams[1].close()
      await p
    })
    expect(lastAssistant(result.current.history)?.content).toBe('clean answer')
    expect((lastAssistant(result.current.history) as { serverId?: string }).serverId).toBe('srv-2')
    expect(result.current.quotaCheckSeq).toBe(1)
  })
})

describe('useChat — C5 stream watchdog (180s)', () => {
  // Under fake timers, send()'s pre-fetch awaits (token, context, fetch) are
  // microtasks — advancing 1ms flushes them, opening the stream.
  const pumpFakeUntilStream = async (i: number): Promise<void> => {
    for (let k = 0; k < 100 && !streams[i]; k++) await vi.advanceTimersByTimeAsync(1)
    if (!streams[i]) throw new Error(`stream ${i} never opened`)
  }

  it('aborts a wedged stream at the deadline, unlatches, and surfaces the timeout copy', async () => {
    vi.useFakeTimers()
    try {
      const { result } = renderHook(() => useChat())
      await act(async () => {
        void result.current.send('never finishes')
        await pumpFakeUntilStream(0)
        streams[0].push('data: partial and then silence forever\n') // never closes
        await vi.advanceTimersByTimeAsync(1)
      })
      expect(result.current.sending).toBe(true)

      // Just before the deadline: still streaming, not aborted.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CHAT_STREAM_TIMEOUT_MS - 1000)
      })
      expect(signals[0]?.aborted).toBe(false)
      expect(result.current.sending).toBe(true)

      // Crossing the deadline: watchdog aborts, engine unlatches, timeout shown.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000)
      })
      expect(signals[0]?.aborted).toBe(true)
      expect(result.current.sending).toBe(false)
      expect(lastAssistant(result.current.history)?.content).toBe(
        'Response took too long. Try again.'
      )
    } finally {
      vi.useRealTimers()
    }
  })

  it("an earlier send's watchdog never aborts or times out a later generation", async () => {
    vi.useFakeTimers()
    try {
      const { result } = renderHook(() => useChat())
      // Send #1 wedges.
      await act(async () => {
        void result.current.send('first, will be dismissed')
        await pumpFakeUntilStream(0)
        streams[0].push('data: partial one\n')
        await vi.advanceTimersByTimeAsync(1)
      })
      // Dismiss #1 and immediately open a fresh generation (#2), which wedges too.
      await act(async () => {
        result.current.reset()
        void result.current.send('second, fresh generation')
        await pumpFakeUntilStream(1)
        streams[1].push('data: partial two\n')
        await vi.advanceTimersByTimeAsync(1)
      })
      // #1's teardown must not have aborted #2 nor unlatched the engine.
      expect(signals[1]?.aborted).toBe(false)
      expect(result.current.sending).toBe(true)

      // Advancing a FULL deadline from here fires ONLY #2's own fresh watchdog —
      // #1's (cleared on its dismissal) can't reach across to this generation.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CHAT_STREAM_TIMEOUT_MS)
      })
      expect(signals[1]?.aborted).toBe(true)
      expect(result.current.sending).toBe(false)
      expect(lastAssistant(result.current.history)?.content).toBe(
        'Response took too long. Try again.'
      )
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('useChat — C5 abort on reset (agent-task path)', () => {
  it('reset during an in-flight agent task persists nothing from it and never steals the latch', async () => {
    // First send is an agent task; later sends fall through to normal chat.
    agentMocks.detectAgentTask.mockReturnValueOnce({ prompt: 'refactor the parser' })
    const { result } = renderHook(() => useChat())

    // Kick off the agent task (codingAgentRun stays pending until we resolve it).
    await act(async () => {
      void result.current.send('use an agent to refactor the parser')
      for (let k = 0; k < 100 && !agentRunTaskId; k++) await flush()
    })
    expect(agentRunTaskId).toBeTruthy()
    expect(result.current.sending).toBe(true)
    expect(result.current.agentActive).toBe(true)

    // The agent streams some output into the bubble.
    await act(async () => {
      agentEventCb?.({
        taskId: agentRunTaskId as string,
        type: 'text_delta',
        text: 'zombie agent output'
      } as CodingAgentEvent)
      await flush()
    })

    // Dismiss mid-task: cancels the subprocess, clears UI, unlatches, bumps gen.
    act(() => result.current.reset())
    expect(codingAgentCancelSpy).toHaveBeenCalledWith(agentRunTaskId)
    expect(result.current.sending).toBe(false)
    expect(result.current.agentActive).toBe(false)
    expect(result.current.history).toEqual([])
    expect(result.current.quotaCheckSeq).toBe(0)

    // A fresh chat send takes over and starts streaming (holds the busy latch).
    await act(async () => {
      void result.current.send('what is next')
      await waitForStream(0)
      streams[0].push('data: clean answer\n')
      await flush()
    })
    expect(result.current.sending).toBe(true)
    expect(lastAssistant(result.current.history)?.content).toBe('clean answer')

    // NOW the dismissed agent run finally resolves. Its finally must NOT persist
    // the cancelled thread, unlatch the newer send, or clear the orb pose.
    await act(async () => {
      agentRunResolve?.({ ok: true, text: 'zombie final answer' })
      await flush()
    })
    expect(result.current.sending).toBe(true) // still owned by the chat send
    const anyZombie = persisted.some((thread) => thread.some((m) => /zombie/i.test(m.content)))
    expect(anyZombie).toBe(false)

    // The chat send completes cleanly and owns the final state.
    await act(async () => {
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv-x', text: 'clean answer' }))}\n\n`)
      streams[0].close()
      await flush()
    })
    expect(result.current.sending).toBe(false)
    expect(lastAssistant(result.current.history)?.content).toBe('clean answer')
    expect(result.current.quotaCheckSeq).toBe(1)
    const finalThread = persisted.at(-1) as ChatMessage[]
    expect(finalThread.some((m) => /zombie/i.test(m.content))).toBe(false)
  })
})

describe('useChat — recordVoiceTurn (native hub turn → one timeline, no LLM/TTS)', () => {
  it.each(['mount', 'thread', 'app'])(
    'keeps a voice turn when the local %s read finishes late',
    async (scope) => {
      if (scope === 'mount') prefs.chatHistoryMode = 'infinite'
      const prior = [
        { id: 'older', role: 'user' as const, content: 'hello' },
        { id: 'answer', role: 'assistant' as const, content: 'hi' }
      ]
      const stored = {
        id: 'chat',
        startedAt: 1,
        endedAt: 2,
        createdAt: 1,
        transcript: 'hello',
        messages: prior
      }
      const read = Promise.withResolvers<typeof stored>()
      vi.spyOn(window.omi, 'getLocalConversation')
        .mockReturnValueOnce(read.promise)
        .mockResolvedValue(stored)
      const { result } = renderHook(() => useChat())
      act(() => {
        if (scope === 'thread') {
          result.current.switchThread('session-1')
          result.current.switchThread(null)
        } else if (scope === 'app') {
          result.current.selectApp('app-1')
          result.current.selectApp(null)
        }
      })
      act(() => result.current.recordVoiceTurn('hello', 'hi'))
      const live = result.current.history
      expect(live).toHaveLength(2)
      await act(async () => read.resolve(stored))

      expect(result.current.history).toEqual([...prior, ...live])
      expect(persisted).toHaveLength(1)
      expect(voiceHubRecordTurnSpy).toHaveBeenCalledTimes(1)
      expect(saveDesktopMessageSpy).toHaveBeenCalledTimes(2)
    }
  )

  it.each(['session', 'app', 'app default'])(
    'keeps voice order when the %s read echoes only the reply',
    async (scope) => {
      const read = Promise.withResolvers<unknown[]>()
      const { result } = renderHook(() => useChat())
      if (scope === 'app default') {
        act(() => result.current.selectApp('app-1'))
        act(() => result.current.switchThread('session-1'))
      }
      sessionMocks.getMessages.mockReturnValueOnce(read.promise)
      act(() => {
        if (scope === 'app') result.current.selectApp('app-1')
        else result.current.switchThread(scope === 'session' ? 'session-1' : null)
      })
      act(() => result.current.recordVoiceTurn('hello', 'hi'))
      const live = result.current.history
      expect(live).toHaveLength(2)
      // GET /v2/desktop/messages returns the newest rows first.
      const page = [
        { id: live[1].id, sender: 'ai', text: 'hi' },
        { id: 'a2', sender: 'ai', text: 'second reply' },
        { id: 'q2', sender: 'human', text: 'second question' },
        { id: 'a1', sender: 'ai', text: 'hi' },
        { id: 'q1', sender: 'human', text: 'hello' }
      ]
      Object.freeze(page)
      await act(async () => read.resolve(page))

      expect(result.current.history).toEqual([
        { id: 'q1', role: 'user', content: 'hello' },
        { id: 'a1', role: 'assistant', content: 'hi' },
        { id: 'q2', role: 'user', content: 'second question' },
        { id: 'a2', role: 'assistant', content: 'second reply' },
        ...live
      ])
      expect(voiceHubRecordTurnSpy).toHaveBeenCalledTimes(1)
      expect(saveDesktopMessageSpy).toHaveBeenCalledTimes(2)
    }
  )

  it('keeps a live agent card even when the stored card list is still empty', async () => {
    const subscribe = vi.fn<typeof window.omi.onAgentCardEvent>(() => () => {})
    window.omi.onAgentCardEvent = subscribe
    window.omi.getAgentCardsForChat = async () => []
    const read = Promise.withResolvers<unknown[]>()
    sessionMocks.getMessages.mockReturnValueOnce(read.promise)
    const { result } = renderHook(() => useChat())
    act(() => result.current.switchThread('session-1'))
    const [emit] = subscribe.mock.calls[0]
    act(() => {
      emit({
        chatId: 'session-1',
        createdAtMs: 1,
        block: {
          type: 'agentSpawn',
          id: 'card',
          sessionId: 'agent',
          runId: 'run',
          title: 'Check',
          objective: 'Check'
        }
      })
    })
    await act(async () => read.resolve([{ id: 'older', sender: 'human', text: 'hello' }]))

    expect(result.current.history.map((m) => m.id)).toEqual(['older', 'card'])
    expect(persisted).toEqual([])
  })

  it.each(['before', 'echo', 'tie'])(
    'keeps a delayed spawn before its live completion (%s)',
    async (snapshot) => {
      const subscribe = vi.fn<typeof window.omi.onAgentCardEvent>(() => () => {})
      window.omi.onAgentCardEvent = subscribe
      const read = Promise.withResolvers<AgentThreadCardMsg[]>()
      window.omi.getAgentCardsForChat = () => read.promise
      const { result } = renderHook(() => useChat())
      await act(async () => result.current.switchThread('session-1'))
      const [emit] = subscribe.mock.calls[0]
      const task = { sessionId: 'agent', runId: 'run', title: 'Check' }
      const spawn: AgentThreadCardMsg = {
        chatId: 'session-1',
        createdAtMs: snapshot === 'tie' ? 2 : 1,
        block: { ...task, type: 'agentSpawn', id: 'start', objective: 'Check' }
      }
      const done: AgentThreadCardMsg = {
        chatId: 'session-1',
        createdAtMs: 2,
        block: {
          ...task,
          type: 'agentCompletion',
          id: 'end',
          status: 'succeeded',
          promptSnippet: 'Check',
          output: 'Done'
        }
      }
      act(() => emit(done))
      act(() => result.current.recordVoiceTurn('question', 'answer'))
      const live = result.current.history
      const later: AgentThreadCardMsg = {
        ...spawn,
        createdAtMs: 3,
        block: { ...spawn.block, id: 'next', runId: 'other' }
      }
      await act(async () => {
        read.resolve(snapshot === 'before' ? [spawn] : [later, done, spawn, spawn])
      })

      expect(result.current.history.map((m) => m.id)).toEqual([
        'start',
        'end',
        live[1].id,
        live[2].id,
        ...(snapshot === 'before' ? [] : ['next'])
      ])
      expect(persisted).toHaveLength(1)
      expect(persisted[0].map((m) => m.content)).toEqual(['question', 'answer'])
    }
  )

  it('does not merge a previous session into a voice turn on a new thread', async () => {
    const read = Promise.withResolvers<unknown[]>()
    sessionMocks.getMessages.mockReturnValueOnce(read.promise)
    const { result } = renderHook(() => useChat())
    act(() => result.current.switchThread('old'))
    act(() => result.current.recordVoiceTurn('old question', ''))
    await act(async () => result.current.switchThread('new'))
    act(() => result.current.recordVoiceTurn('', 'new reply'))
    await act(async () => read.resolve([{ id: 'stale', sender: 'human', text: 'old' }]))

    expect(result.current.history.map((m) => m.content)).toEqual(['new reply'])
  })

  it('appends the user + assistant messages and persists them, with NO fetch', async () => {
    const { result } = renderHook(() => useChat())
    act(() => result.current.recordVoiceTurn('what time is it', "it's noon"))
    await act(async () => {
      await flush()
    })
    expect(result.current.history.map((m) => [m.role, m.content])).toEqual([
      ['user', 'what time is it'],
      ['assistant', "it's noon"]
    ])
    const thread = persisted.at(-1) as ChatMessage[]
    expect(thread.map((m) => [m.role, m.content])).toEqual([
      ['user', 'what time is it'],
      ['assistant', "it's noon"]
    ])
    // Append-only: it must NOT re-answer via the LLM stream.
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it('records the turn to the ONE kernel conversation (origin realtime_voice, turnId key)', async () => {
    const { result } = renderHook(() => useChat())
    act(() => result.current.recordVoiceTurn('remember teal', 'noted', false, 'turn-xyz'))
    await act(async () => {
      await flush()
    })
    expect(voiceHubRecordTurnSpy).toHaveBeenCalledTimes(1)
    expect(voiceHubRecordTurnSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        userText: 'remember teal',
        assistantText: 'noted',
        interrupted: false,
        idempotencyKey: 'turn-xyz'
      })
    )
  })

  it('echoes both messages to the shared/mobile thread (messageSource realtime_voice)', async () => {
    const { result } = renderHook(() => useChat())
    act(() => result.current.recordVoiceTurn('hi omi', 'hello', false, 'turn-1'))
    await act(async () => {
      await flush()
    })
    const sources = saveDesktopMessageSpy.mock.calls.map(
      (c) => (c[0] as { messageSource: string }).messageSource
    )
    expect(sources).toEqual(['realtime_voice', 'realtime_voice'])
    const senders = saveDesktopMessageSpy.mock.calls.map((c) => (c[0] as { sender: string }).sender)
    expect(senders).toEqual(['human', 'ai'])
  })

  it('records a one-sided turn (assistant text only) — one bubble, no empty user bubble', async () => {
    const { result } = renderHook(() => useChat())
    // A near-silent hold yields no provider input transcription; the reply still
    // exists. macOS records it; Windows must too ("my message never sent" fix).
    act(() => result.current.recordVoiceTurn('', 'here you go', false, 'turn-a'))
    await act(async () => {
      await flush()
    })
    // Only the assistant bubble is rendered — no empty user bubble.
    expect(result.current.history.map((m) => [m.role, m.content])).toEqual([
      ['assistant', 'here you go']
    ])
    // The kernel still receives the pair (empty user side); it dedups/records.
    expect(voiceHubRecordTurnSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        userText: '',
        assistantText: 'here you go',
        idempotencyKey: 'turn-a'
      })
    )
    // Only the present side is echoed to mobile (no empty message).
    const senders = saveDesktopMessageSpy.mock.calls.map((c) => (c[0] as { sender: string }).sender)
    expect(senders).toEqual(['ai'])
  })

  it('records a one-sided turn (user text only) — one bubble, no empty assistant bubble', async () => {
    const { result } = renderHook(() => useChat())
    // Whitespace-only assistant trims to empty; the user utterance must still appear.
    act(() => result.current.recordVoiceTurn('did it work', '   ', false, 'turn-b'))
    await act(async () => {
      await flush()
    })
    expect(result.current.history.map((m) => [m.role, m.content])).toEqual([
      ['user', 'did it work']
    ])
    expect(voiceHubRecordTurnSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        userText: 'did it work',
        assistantText: '',
        idempotencyKey: 'turn-b'
      })
    )
    const senders = saveDesktopMessageSpy.mock.calls.map((c) => (c[0] as { sender: string }).sender)
    expect(senders).toEqual(['human'])
  })

  it('ignores a BOTH-empty turn — nothing recorded anywhere', () => {
    const { result } = renderHook(() => useChat())
    act(() => result.current.recordVoiceTurn('', '   '))
    expect(result.current.history).toHaveLength(0)
    expect(voiceHubRecordTurnSpy).not.toHaveBeenCalled()
    expect(saveDesktopMessageSpy).not.toHaveBeenCalled()
  })
})

describe('useChat — chat attachments (file_ids)', () => {
  const pick = (name: string): PickedChatFile => ({
    name,
    mimeType: 'text/plain',
    size: 3,
    bytes: new Uint8Array([1, 2, 3])
  })
  const fileChat = (name: string): FileChat => ({
    id: `srv-${name}`,
    name,
    mime_type: 'text/plain',
    openai_file_id: `oai-${name}`,
    created_at: '2026-07-14T00:00:00Z'
  })
  const immediateUpload = async (f: { name: string }): Promise<FileChat> => fileChat(f.name)
  // An upload whose settlement the test controls.
  function deferredUpload(): {
    upload: (f: { name: string }) => Promise<FileChat>
    resolve: (n: string) => void
  } {
    const resolvers = new Map<string, (fc: FileChat) => void>()
    const upload = (f: { name: string }): Promise<FileChat> =>
      new Promise<FileChat>((res) => resolvers.set(f.name, res))
    return { upload, resolve: (n) => resolvers.get(n)?.(fileChat(n)) }
  }

  it('sends NO file_ids and a byte-identical body when there are no attachments (regression guard)', async () => {
    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('hi')
      await waitForStream(0)
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'hello' }))}\n\n`)
      streams[0].close()
      await p
    })
    // Body is exactly `{ text: 'hi' }` — no file_ids key at all.
    expect(JSON.parse(bodies[0])).toEqual({ text: 'hi' })
    expect(bodies[0]).not.toContain('file_ids')
  })

  it('includes uploaded attachments as file_ids and attaches them to the user message', async () => {
    addAttachments([pick('a.txt')], { upload: immediateUpload })
    await awaitUploadsSettled()

    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('describe this')
      await waitForStream(0)
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'ok' }))}\n\n`)
      streams[0].close()
      await p
    })

    expect(JSON.parse(bodies[0])).toEqual({ text: 'describe this', file_ids: ['srv-a.txt'] })
    const userMsg = result.current.history.find((m) => m.role === 'user') as {
      attachments?: { id: string; name: string; mimeType: string }[]
    }
    expect(userMsg.attachments).toEqual([
      { id: 'srv-a.txt', name: 'a.txt', mimeType: 'text/plain' }
    ])
  })

  it('allows an attachment-only send (empty text) — the guard keys on text OR files', async () => {
    addAttachments([pick('img.png')], { upload: immediateUpload })
    await awaitUploadsSettled()

    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('')
      await waitForStream(0)
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'ok' }))}\n\n`)
      streams[0].close()
      await p
    })
    // NOT dropped: it opened /v2/messages with the file_ids and empty text.
    expect(JSON.parse(bodies[0])).toEqual({ text: '', file_ids: ['srv-img.png'] })
  })

  it('still drops a truly empty send — no text AND no attachments', async () => {
    const { result } = renderHook(() => useChat())
    await act(async () => {
      await result.current.send('   ')
      await flush()
    })
    expect(streams[0]).toBeUndefined() // never opened a fetch
  })

  it('aborts an attachment-only send when every upload FAILED (no empty POST)', async () => {
    // The guard passes at click time (an attachment is pending), but after the
    // uploads settle they all failed → zero file_ids + empty text. Must NOT post.
    const failing = (): Promise<never> => Promise.reject(new Error('upload failed'))
    addAttachments([pick('x.png')], { upload: failing })
    await awaitUploadsSettled()

    const { result } = renderHook(() => useChat())
    await act(async () => {
      await result.current.send('')
      await flush()
    })
    expect(streams[0]).toBeUndefined() // no fetch opened — the empty send was aborted
    // The failed attachment is LEFT for retry/remove, not silently cleared.
    expect(getPendingAttachments().map((a) => a.status)).toEqual(['failed'])
  })

  it('blocks the send until an in-flight upload settles (no half-uploaded send)', async () => {
    const { upload, resolve } = deferredUpload()
    addAttachments([pick('a.txt')], { upload }) // stays `uploading`

    const { result } = renderHook(() => useChat())
    let sendP: Promise<void> | undefined
    await act(async () => {
      sendP = result.current.send('later')
      await flush()
    })
    // The upload hasn't settled, so send must NOT have opened the /v2/messages fetch.
    expect(streams[0]).toBeUndefined()

    await act(async () => {
      resolve('a.txt') // upload finishes → send unblocks
      await waitForStream(0)
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'ok' }))}\n\n`)
      streams[0].close()
      await sendP
    })
    expect(JSON.parse(bodies[0])).toEqual({ text: 'later', file_ids: ['srv-a.txt'] })
  })
})

// #123 first-chat not-ready (legacy_sse). Right after sign-in the persisted Firebase
// user may not be rehydrated yet, so auth.currentUser is null and getIdToken() would
// yield `Bearer undefined` → a raw 401 bubble. useChat must show the interim copy and
// briefly WAIT for the session before the fetch (never `Bearer undefined`), then send
// with a valid Bearer if it arrives, or show a friendly line (never `Error: HTTP 401`)
// if it never does. The already-signed-in path stays byte-identical.
describe('useChat — first-chat not ready (legacy_sse readiness wait)', () => {
  const authHeaderOf = (i: number): string | undefined => {
    const calls = (
      global.fetch as unknown as {
        mock: { calls: Array<[unknown, { headers?: Record<string, string> }]> }
      }
    ).mock.calls
    return calls[i]?.[1]?.headers?.Authorization
  }

  it('waits for auth readiness, then sends a REAL Bearer (never `Bearer undefined`)', async () => {
    vi.useFakeTimers()
    try {
      fbAuth.currentUser = null // not yet rehydrated at send time
      const { result } = renderHook(() => useChat())
      let p!: Promise<void>
      await act(async () => {
        p = result.current.send('hello')
        for (
          let k = 0;
          k < 50 && lastAssistant(result.current.history)?.content !== CHAT_NOT_READY_INTERIM;
          k++
        )
          await vi.advanceTimersByTimeAsync(1)
      })
      // Interim copy shown; the fetch has NOT opened yet (no `Bearer undefined`).
      expect(lastAssistant(result.current.history)?.content).toBe(CHAT_NOT_READY_INTERIM)
      expect(streams[0]).toBeUndefined()

      // Session rehydrates; the next poll tick sees it and the fetch opens.
      fbAuth.currentUser = { getIdToken: async () => 't' }
      await act(async () => {
        for (let k = 0; k < 100 && !streams[0]; k++) await vi.advanceTimersByTimeAsync(300)
        streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'hi back' }))}\n\n`)
        streams[0].close()
        await p
      })
      expect(authHeaderOf(0)).toBe('Bearer t')
      expect(lastAssistant(result.current.history)?.content).toBe('hi back')
    } finally {
      vi.useRealTimers()
    }
  })

  it('opens NO fetch and shows the friendly final copy when auth never becomes ready', async () => {
    vi.useFakeTimers()
    try {
      fbAuth.currentUser = null // stays null the whole poll window
      const { result } = renderHook(() => useChat())
      await act(async () => {
        const p = result.current.send('hello')
        for (
          let k = 0;
          k < 50 && lastAssistant(result.current.history)?.content !== CHAT_NOT_READY_INTERIM;
          k++
        )
          await vi.advanceTimersByTimeAsync(1)
        await vi.advanceTimersByTimeAsync(3000) // exhaust the ~1.5s poll window
        await p
      })
      // Never opened a fetch → never `Bearer undefined`; friendly line, not `Error: HTTP 401`.
      expect(streams[0]).toBeUndefined()
      expect(lastAssistant(result.current.history)?.content).toBe(CHAT_NOT_READY_FINAL)
      expect(lastAssistant(result.current.history)?.content).not.toMatch(/^Error: HTTP/)
      expect(result.current.quotaCheckSeq).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('when auth is already ready, opens the fetch immediately with a valid Bearer (byte-identical, no interim)', async () => {
    // fbAuth.currentUser is the ready default (beforeEach).
    const { result } = renderHook(() => useChat())
    await act(async () => {
      const p = result.current.send('hello')
      await waitForStream(0)
      streams[0].push(`done: ${b64(JSON.stringify({ id: 'srv', text: 'hi' }))}\n\n`)
      streams[0].close()
      await p
    })
    expect(authHeaderOf(0)).toBe('Bearer test-token')
    // The pending bubble went straight to the reply — the interim copy never showed.
    expect(lastAssistant(result.current.history)?.content).toBe('hi')
  })
})

// Rehydrate preservation: a reloaded / switched-to thread must keep the file
// attachments on its user messages (the three loader mappers). Without these the
// renderer fix would still show empty bubbles after reload / thread switch.
describe('useChat — rehydrate preserves attachments', () => {
  const withAttachments = {
    id: 'u1',
    role: 'user' as const,
    content: 'see the file',
    attachments: [
      { id: 'srv-x', name: 'x.png', mimeType: 'image/png', thumbnailUrl: 'https://cdn/x.png' }
    ]
  }
  const userAttachmentsOf = (history: { role: string; attachments?: unknown }[]): unknown =>
    history.find((m) => m.role === 'user')?.attachments
  const settle = async (result: { current: { history: { role: string }[] } }): Promise<void> => {
    for (let k = 0; k < 50 && !result.current.history.some((m) => m.role === 'user'); k++)
      await flush()
  }

  it('R1 — the mount loader (infinite) keeps attachments on the default thread', async () => {
    prefs.chatHistoryMode = 'infinite'
    ;(window as unknown as { omi: { getLocalConversation: unknown } }).omi.getLocalConversation =
      async () => ({ startedAt: 1, messages: [withAttachments] })
    const { result } = renderHook(() => useChat())
    await act(async () => {
      await settle(result)
    })
    expect(userAttachmentsOf(result.current.history)).toEqual(withAttachments.attachments)
  })

  it('R2 — switchThread(null) keeps attachments on the default thread', async () => {
    const { result } = renderHook(() => useChat())
    ;(window as unknown as { omi: { getLocalConversation: unknown } }).omi.getLocalConversation =
      async () => ({ startedAt: 1, messages: [withAttachments] })
    await act(async () => {
      result.current.switchThread(null)
      await settle(result)
    })
    expect(userAttachmentsOf(result.current.history)).toEqual(withAttachments.attachments)
  })

  it('R3 — switchThread(id) maps a session message`s attachments into history', async () => {
    sessionMocks.getMessages.mockResolvedValueOnce([
      {
        id: 'm1',
        text: 'look',
        createdAt: '2026-07-14T00:00:00Z',
        sender: 'human',
        attachments: [{ id: 'srv-y', name: 'y.pdf', mimeType: 'application/pdf' }]
      }
    ])
    const { result } = renderHook(() => useChat())
    await act(async () => {
      result.current.switchThread('sess-1')
      await settle(result)
    })
    expect(userAttachmentsOf(result.current.history)).toEqual([
      { id: 'srv-y', name: 'y.pdf', mimeType: 'application/pdf' }
    ])
  })
})

describe('useChat — chat quota gate (Mac AgentBridge.quotaExceeded parity)', () => {
  it('blocks a send when the quota is exhausted — popup shown, no fetch, no history entry', async () => {
    gateMocks.check.mockResolvedValueOnce({ blocked: true, message: "You've reached your limit." })
    const { result } = renderHook(() => useChat())
    await act(async () => {
      await result.current.send('hello')
    })
    expect(showUsageLimitSpy).toHaveBeenCalledWith('chat')
    expect(global.fetch).not.toHaveBeenCalled()
    expect(result.current.history).toHaveLength(0)
    expect(result.current.sending).toBe(false)
  })

  it('lets an in-quota send through and records the query optimistically', async () => {
    const { result } = renderHook(() => useChat())
    void act(async () => {
      await result.current.send('hello')
    })
    await waitForStream(0)
    streams[0].close()
    await act(async () => {
      await flush()
    })
    expect(global.fetch).toHaveBeenCalledTimes(1)
    expect(gateMocks.recordQuery).toHaveBeenCalledTimes(1)
    expect(showUsageLimitSpy).not.toHaveBeenCalled()
  })
})
