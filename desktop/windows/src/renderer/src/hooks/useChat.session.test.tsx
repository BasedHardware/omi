// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, renderHook } from '@testing-library/react'

type User = { uid: string; getIdToken: () => Promise<string> }
const { auth, listeners, wait, detect, planned } = vi.hoisted(() => ({
  auth: { currentUser: null as User | null },
  listeners: new Set<(user: unknown) => void>(),
  // What a send waits for on its way out. Each runs once, in place of an instant answer.
  wait: {
    quota: null as null | (() => Promise<void>),
    screen: null as null | (() => Promise<void>),
    plan: null as null | (() => Promise<void>)
  },
  planned: vi.fn(),
  detect: vi.fn<() => { agentId?: string; prompt: string } | null>()
}))
vi.mock('../lib/firebase', () => ({
  auth,
  onAuthStateChanged: (_: unknown, fn: (user: unknown) => void) => {
    listeners.add(fn)
    return () => listeners.delete(fn)
  }
}))
vi.mock('../lib/localAgent', () => ({ gatherLocalContext: async () => '' }))
vi.mock('../lib/screenContext', () => ({
  readCurrentScreen: async () => {
    await wait.screen?.()
    return 'SCREEN'
  }
}))
vi.mock('../lib/actionPlanner', () => ({
  looksLikeAction: () => !!wait.plan,
  looksLikeRawPlan: () => false,
  planActions: async (_: string, deps: { callLLM: (prompt: string) => Promise<string> }) => {
    planned()
    await deps.callLLM('plan')
    await wait.plan?.()
    return { ok: true, plan: {} }
  }
}))
const askPlanner = vi.fn(async (_prompt: string, _canSend: () => boolean) => '')
vi.mock('../lib/agentLLM', () => ({
  callAgentLLM: (prompt: string, canSend: () => boolean) => askPlanner(prompt, canSend)
}))
vi.mock('../lib/agentTask', () => ({
  detectAgentTask: detect,
  resolveTaskCwd: async () => {
    await wait.screen?.()
    return '/tmp'
  }
}))
vi.mock('../lib/voice/voiceController', () => ({ speakText: async () => {} }))
vi.mock('../lib/chatSessionsClient', () => ({ getMessages: async () => [] }))
vi.mock('../lib/analytics', () => ({ trackEvent: vi.fn() }))
vi.mock('../lib/preferences', () => ({
  getPreferences: () => ({ chatHistoryMode: 'infinite', automationConsentedAt: 'yes' }),
  clearUserScopedPreferences: vi.fn(),
  resetOnboarding: vi.fn()
}))
const save = vi.fn(async (_: unknown, _canSend: () => boolean) => null)
vi.mock('../lib/desktopChatMessages', () => ({
  saveDesktopMessage: (r: unknown, canSend: () => boolean) => save(r, canSend)
}))
vi.mock('../lib/chatQuotaGate', () => ({
  createChatQuotaGate: () => ({
    check: async () => {
      await wait.quota?.()
      return { blocked: false }
    },
    recordQuery: vi.fn()
  })
}))

import {
  getLocalDataId,
  getLocalDataOwner,
  handLocalDataTo,
  startNewLocalData,
  takesRecording
} from '../../../main/rewind/rewindAccount'
import { useChat } from './useChat'
import { addAttachments, clearAttachments, getPendingAttachments } from '../lib/chatAttachments'
import { reconcileAccountForSignIn } from '../lib/authTeardown'
import { endSessions } from '../lib/ownerGuard'

const user = (uid: string): User => ({ uid, getIdToken: async () => `token-${uid}` })
const announce = (): void => listeners.forEach((fn) => fn(auth.currentUser))
/** The next sign-in while something waits. `announced`: the app has already heard of it. */
async function next(uid: string, announced = true): Promise<void> {
  auth.currentUser = user(uid)
  if (!announced) return
  await reconcileAccountForSignIn(uid)
  if (getLocalDataOwner() !== uid) startNewLocalData()
  handLocalDataTo(uid)
  announce()
}

const claude = [{ id: 'claude', connected: true, displayName: 'Claude' }]
let sent: { authorization: string; text: string }[] = []
let status = 200
let engine = 'legacy_sse'
let chatEvent = (_: unknown): void => {}
let cardEvent = (_: unknown): void => {}
const omi = {
  automationEnabled: true,
  automationTargetWindow: async () => null,
  automationConfirmRun: vi.fn(async () => ({ ok: true })),
  chatGetEngine: async () => engine,
  getLocalConversation: vi.fn(async (): Promise<unknown> => null),
  localDataId: async () => getLocalDataId(),
  // The real rule of the main process.
  insertLocalConversation: vi.fn(async (_: unknown, id: number, owner: string) =>
    takesRecording(id, owner)
  ),
  notifyConversationsChanged: vi.fn(),
  onMainChatEvent: (fn: typeof chatEvent) => {
    chatEvent = fn
    return () => {}
  },
  onAgentCardEvent: (fn: typeof cardEvent) => {
    cardEvent = fn
    return () => {}
  },
  mainChatSend: vi.fn(async (_: { requestId: string }) => ({ ok: true, text: 'Answer' })),
  mainChatCancel: vi.fn(async () => true),
  codingAgentList: vi.fn(async (): Promise<unknown> => []),
  onCodingAgentEvent: () => () => {},
  codingAgentRun: vi.fn(async () => ({ ok: true, text: 'Answer' })),
  codingAgentCancel: vi.fn(async () => {}),
  voiceHubRecordTurn: vi.fn(async () => {})
}
async function open(): Promise<{ current: ReturnType<typeof useChat> }> {
  const { result } = renderHook(() => useChat())
  await act(async () => {})
  return result
}
const nothingLeft = (): void => {
  expect(sent).toEqual([])
  expect(omi.mainChatSend).not.toHaveBeenCalled()
  expect(omi.codingAgentRun).not.toHaveBeenCalled()
  expect(omi.automationConfirmRun).not.toHaveBeenCalled()
}

beforeEach(async () => {
  localStorage.clear()
  vi.clearAllMocks()
  wait.quota = wait.screen = wait.plan = null
  detect.mockReset().mockReturnValue(null)
  sent = []
  status = 200
  engine = 'legacy_sse'
  clearAttachments()
  omi.getLocalConversation.mockReset().mockResolvedValue(null)
  omi.automationConfirmRun.mockReset().mockResolvedValue({ ok: true })
  omi.codingAgentList.mockReset().mockResolvedValue(claude)
  ;(window as unknown as { omi: unknown }).omi = omi
  global.fetch = vi.fn(async (_url: unknown, init: RequestInit) => {
    const headers = init.headers as Record<string, string>
    sent.push({ authorization: headers.Authorization, text: JSON.parse(String(init.body)).text })
    if (status !== 200) return { ok: false, status } as Response
    const parts = [new TextEncoder().encode('data: Answer\n')]
    const read = async (): Promise<object> =>
      parts.length ? { done: false, value: parts.pop() } : { done: true }
    return { ok: true, status, body: { getReader: () => ({ read }) } } as unknown as Response
  }) as unknown as typeof fetch
  await next('one')
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('useChat and the session', () => {
  it('sends and shows a message within one session', async () => {
    const chat = await open()
    await act(() => chat.current.send('hello'))
    expect(sent).toEqual([{ authorization: 'Bearer token-one', text: 'SCREEN\n\nhello' }])
    expect(chat.current.history.map((m) => m.content)).toEqual(['hello', 'Answer'])
  })

  describe.each(['legacy_sse', 'pi_mono'])('with %s', (which) => {
    it.each(['quota', 'screen', 'plan'] as const)(
      'sends nothing when the session ends during the wait for: %s',
      async (at) => {
        engine = which
        const chat = await open()
        wait[at] = () => next('two')
        await act(() => chat.current.send('typed before'))
        nothingLeft()
        expect(chat.current.history).toEqual([])
        expect(chat.current.sending).toBe(false)
        if (at !== 'screen') expect(save).not.toHaveBeenCalled()
      }
    )

    it('sends nothing when the end of the session is not announced yet', async () => {
      engine = which
      const chat = await open()
      wait.screen = () => next('two', false)
      await act(() => chat.current.send('typed before'))
      nothingLeft()
      expect(save.mock.calls.length).toBeLessThan(2)
    })
  })

  it('sends nothing when the session ends during an upload, and drops the file', async () => {
    const chat = await open()
    let uploaded = (_: unknown): void => {}
    const upload = (): Promise<never> => new Promise((r) => (uploaded = r as never))
    const bytes = new Uint8Array([1])
    addAttachments([{ name: 'a.txt', mimeType: 'text/plain', size: 1, bytes }] as never, { upload })
    await act(async () => {
      const done = chat.current.send('about this file')
      await Promise.resolve()
      await next('two')
      uploaded({ id: 'file-one' })
      await done
    })
    nothingLeft()
    expect(getPendingAttachments()).toEqual([])
  })

  it('starts no agent task after its session', async () => {
    detect.mockReturnValue({ prompt: 'do it' })
    const chat = await open()
    wait.screen = () => next('two')
    await act(() => chat.current.send('ask an agent'))
    nothingLeft()
  })

  it.each(['found', 'not found'])(
    'goes no further when the session ends during the look for an agent: %s',
    async (outcome) => {
      detect.mockReturnValue({ prompt: 'do it' })
      wait.plan = async () => {}
      const chat = await open()
      omi.codingAgentList.mockImplementation(async () => {
        await next('two')
        if (outcome === 'not found') throw new Error('no bridge')
        return claude
      })
      await act(() => chat.current.send('ask an agent'))
      nothingLeft()
      expect(planned).not.toHaveBeenCalled()
      expect(chat.current.history).toEqual([])
      expect(chat.current.agentActive).toBe(false)
    }
  )

  it('adds no outcome of an action to the next session', async () => {
    const chat = await open()
    wait.plan = async () => {}
    omi.automationConfirmRun.mockImplementation(async () => {
      await next('two')
      return { ok: true }
    })
    await act(() => chat.current.send('do something'))
    expect(omi.automationConfirmRun).toHaveBeenCalled()
    expect(chat.current.history).toEqual([])
    expect(omi.insertLocalConversation).not.toHaveBeenCalled()
  })

  it('leaves the chosen server thread with its session', async () => {
    const chat = await open()
    act(() => chat.current.switchThread('thread-1'))
    expect(chat.current.currentThreadId).toBe('thread-1')
    await act(async () => {
      auth.currentUser = null
      announce()
    })
    expect(chat.current.currentThreadId).toBeNull()
  })

  it('does not try again after a rate limit when the session ended', async () => {
    vi.useFakeTimers()
    const chat = await open()
    status = 429
    await act(async () => {
      const done = chat.current.send('hello')
      await vi.advanceTimersByTimeAsync(10)
      auth.currentUser = user('two')
      await vi.advanceTimersByTimeAsync(180_000)
      await done
    })
    expect(sent).toHaveLength(1)
  })

  it('empties the thread, and stores nothing more of it, when the session ends', async () => {
    const chat = await open()
    await act(() => chat.current.send('hello'))
    act(() => chat.current.selectApp('app-1'))
    omi.insertLocalConversation.mockClear()
    await act(() => next('two'))
    expect(chat.current.history).toEqual([])
    expect(chat.current.selectedAppId).toBeNull()
    expect(omi.insertLocalConversation).not.toHaveBeenCalled()
  })

  it('works in the next session', async () => {
    const chat = await open()
    await act(() => chat.current.send('hello'))
    await act(() => next('two'))
    await act(() => chat.current.send('again'))
    expect(sent.at(-1)).toEqual({ authorization: 'Bearer token-two', text: 'SCREEN\n\nagain' })
    expect(chat.current.history.map((m) => m.content)).toEqual(['again', 'Answer'])
  })

  it('stores its thread, and only in the local data it was open in', async () => {
    const chat = await open()
    await act(() => chat.current.send('hello'))
    const outcomes = (): Promise<unknown[]> =>
      Promise.all(omi.insertLocalConversation.mock.results.map((r) => r.value))
    expect(new Set(await outcomes())).toEqual(new Set([true]))
    expect(omi.notifyConversationsChanged).toHaveBeenCalled()
    omi.insertLocalConversation.mockClear()
    omi.notifyConversationsChanged.mockClear()
    // Cleared by a window whose sign-out this one has not heard of.
    omi.getLocalConversation.mockImplementation(async () => {
      startNewLocalData()
      handLocalDataTo('one')
      return null
    })
    await act(() => chat.current.send('again'))
    expect(new Set(await outcomes())).toEqual(new Set([false]))
    expect(omi.notifyConversationsChanged).not.toHaveBeenCalled()
  })

  it('shows no thread that was read for an ended session', async () => {
    let answer = (_: unknown): void => {}
    omi.getLocalConversation.mockReturnValue(new Promise((r) => (answer = r)))
    const chat = await open()
    auth.currentUser = user('two')
    await act(async () => answer({ messages: [{ role: 'user', content: 'old' }] }))
    expect(chat.current.history).toEqual([])
  })

  it('records no voice turn after its session', async () => {
    const chat = await open()
    auth.currentUser = user('two')
    act(() => chat.current.recordVoiceTurn('said', 'answered'))
    expect(omi.voiceHubRecordTurn).not.toHaveBeenCalled()
    expect(save).not.toHaveBeenCalled()
  })

  it('sends and records nothing while nobody is signed in any more', async () => {
    const chat = await open()
    await act(async () => {
      auth.currentUser = null
      announce()
    })
    omi.insertLocalConversation.mockClear()
    const onRefused = vi.fn()
    await act(async () => {
      await chat.current.send('typed after', { onRefused })
      chat.current.recordVoiceTurn('said', 'answered')
      await next('two')
    })
    expect(onRefused).toHaveBeenCalled()
    nothingLeft()
    expect(save).not.toHaveBeenCalled()
    expect(omi.voiceHubRecordTurn).not.toHaveBeenCalled()
    expect(omi.insertLocalConversation).not.toHaveBeenCalled()
    expect(chat.current.history).toEqual([])
  })

  it('sends what was typed during the start only for the sign-in of this device', async () => {
    vi.useFakeTimers()
    auth.currentUser = null
    announce()
    const chat = await open()
    await act(async () => {
      const done = chat.current.send('first')
      await vi.advanceTimersByTimeAsync(400)
      await next('two')
      await vi.advanceTimersByTimeAsync(3_000)
      await done
    })
    nothingLeft()
    expect(chat.current.history).toEqual([])
  })

  it.each(['planner', 'typed', 'voice'])(
    'lets no request leave after its session: %s',
    async (which) => {
      engine = 'pi_mono'
      const chat = await open()
      if (which === 'planner') wait.plan = async () => {}
      await act(async () => {
        if (which === 'voice') chat.current.recordVoiceTurn('said', 'answered')
        else await chat.current.send('hello')
      })
      const checks = [...askPlanner.mock.calls, ...save.mock.calls].map((c) => c[1])
      expect(checks).toHaveLength(which === 'planner' ? 1 : 2)
      expect(checks.map((canSend) => canSend())).not.toContain(false)
      auth.currentUser = user('two') // not announced yet
      expect(checks.map((canSend) => canSend())).not.toContain(true)
    }
  )

  it('opens the next session in a thread of its own', async () => {
    const chat = await open()
    await act(() => chat.current.send('hello'))
    const first = omi.insertLocalConversation.mock.calls[0][0] as { id: string }
    await act(() => next('two'))
    omi.insertLocalConversation.mockClear()
    await act(() => chat.current.send('again'))
    const second = omi.insertLocalConversation.mock.calls[0][0] as { id: string }
    expect(second.id).not.toBe(first.id)
  })

  it('shows its thread again when a sign-out failed', async () => {
    omi.getLocalConversation.mockResolvedValue({ messages: [{ role: 'user', content: 'stored' }] })
    const chat = await open()
    let over = (): void => {}
    await act(async () => void (over = endSessions()))
    expect(chat.current.history).toEqual([])
    await act(async () => over())
    expect(chat.current.history.map((m) => m.content)).toEqual(['stored'])
  })

  it.each(['before', 'after'])(
    'starts once this device is ready, when it opened %s the sign-in',
    async (when) => {
      let chat = when === 'before' ? await open() : null
      await act(async () => {
        auth.currentUser = user('two')
        announce()
      })
      chat ??= await open()
      const opened = chat
      await act(() => opened.current.send('too early'))
      nothingLeft()
      await act(() => reconcileAccountForSignIn('two'))
      await act(() => opened.current.send('hello'))
      expect(sent.map((s) => s.authorization)).toEqual(['Bearer token-two'])
    }
  )

  it('changes no thread and shows no card after its session', async () => {
    const chat = await open()
    await act(() => chat.current.send('hello'))
    const { id } = omi.insertLocalConversation.mock.calls[0][0] as { id: string }
    auth.currentUser = user('two') // not announced yet
    act(() => {
      chat.current.switchThread('thread-1')
      chat.current.selectApp('app-1')
      cardEvent({ chatId: id, id: 'card', blocks: [{ id: 'b' }] })
    })
    expect(chat.current.currentThreadId).toBeNull()
    expect(chat.current.selectedAppId).toBeNull()
    expect(chat.current.history).toHaveLength(2)
  })

  it('cancels an answer that is accepted only after it was dismissed', async () => {
    engine = 'pi_mono'
    const chat = await open()
    omi.mainChatSend.mockImplementationOnce(async ({ requestId }) => {
      chat.current.reset()
      chatEvent({ type: 'accepted', requestId, runId: 'run-1' })
      return { ok: true, text: 'late' }
    })
    await act(() => chat.current.send('hello'))
    expect(omi.mainChatCancel).toHaveBeenCalledWith('run-1')
    expect(chat.current.history).toEqual([])
  })

  it('gives the text back while the next session is still being set up', async () => {
    const chat = await open()
    auth.currentUser = user('two')
    const onRefused = vi.fn()
    await act(() => chat.current.send('too early', { onRefused }))
    expect(onRefused).toHaveBeenCalled()
    nothingLeft()
  })

  it('still sends the first message while the saved sign-in is being restored', async () => {
    vi.useFakeTimers()
    const saved = auth.currentUser
    auth.currentUser = null
    announce()
    const chat = await open()
    await act(async () => {
      const done = chat.current.send('first')
      await vi.advanceTimersByTimeAsync(400)
      auth.currentUser = saved
      announce()
      await vi.advanceTimersByTimeAsync(400)
      await done
    })
    expect(sent.map((s) => s.authorization)).toEqual(['Bearer token-one'])
    expect(chat.current.history.map((m) => m.content)).toEqual(['first', 'Answer'])
  })
})
