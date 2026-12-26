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
  planActions: async () => {
    planned()
    await wait.plan?.()
    return { ok: true, plan: {} }
  }
}))
vi.mock('../lib/agentLLM', () => ({ callAgentLLM: vi.fn() }))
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
const save = vi.fn(async (_: unknown) => null)
vi.mock('../lib/desktopChatMessages', () => ({ saveDesktopMessage: (r: unknown) => save(r) }))
vi.mock('../lib/chatQuotaGate', () => ({
  createChatQuotaGate: () => ({
    check: async () => {
      await wait.quota?.()
      return { blocked: false }
    },
    recordQuery: vi.fn()
  })
}))

import { useChat } from './useChat'
import { addAttachments, clearAttachments, getPendingAttachments } from '../lib/chatAttachments'
import { reconcileAccountForSignIn } from '../lib/authTeardown'

const user = (uid: string): User => ({ uid, getIdToken: async () => `token-${uid}` })
const announce = (): void => listeners.forEach((fn) => fn(auth.currentUser))
/** The next sign-in while something waits. `announced`: the app has already heard of it. */
async function next(uid: string, announced = true): Promise<void> {
  auth.currentUser = user(uid)
  if (!announced) return
  await reconcileAccountForSignIn(uid)
  announce()
}

const claude = [{ id: 'claude', connected: true, displayName: 'Claude' }]
let sent: { authorization: string; text: string }[] = []
let status = 200
let engine = 'legacy_sse'
const omi = {
  automationEnabled: true,
  automationTargetWindow: async () => null,
  automationConfirmRun: vi.fn(async () => ({ ok: true })),
  chatGetEngine: async () => engine,
  getLocalConversation: vi.fn(async (): Promise<unknown> => null),
  insertLocalConversation: vi.fn(async (_: unknown) => {}),
  notifyConversationsChanged: vi.fn(),
  onMainChatEvent: () => () => {},
  mainChatSend: vi.fn(async () => ({ ok: true, text: 'Answer' })),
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
    await act(() => next('two'))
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
