// responseErrorHandler 401 path: force-refresh once + retry, else route to
// reauth. ./firebase and ./authSession are mocked so no real Firebase SDK loads.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type RefreshOutcome = { status: 'ok'; token: string } | { status: 'dead' } | { status: 'transient' }

const h = vi.hoisted(() => ({
  refreshIdToken: vi.fn<() => Promise<RefreshOutcome>>(),
  forceReauth: vi.fn(async () => {}),
  deviceHash: vi.fn(async () => 'hash'),
  byok: {} as Record<string, string>
}))

vi.mock('./firebase', () => ({ auth: { currentUser: null } }))
vi.mock('./byokKeys', () => ({
  withByokHeadersIfActive: (headers: object) => ({ ...headers, ...h.byok })
}))
vi.mock('./clientDevice', () => ({ getWindowsDeviceIdHash: h.deviceHash }))
vi.mock('./authSession', () => ({
  refreshIdToken: h.refreshIdToken,
  forceReauth: h.forceReauth
}))

import { applyPlatformHeaders, omiApi, responseErrorHandler, setAppVersion } from './apiClient'
import { auth } from './firebase'

type HeaderConfig = { headers: Record<string, unknown> }

// A stand-in axios instance: records the retried request and echoes success.
function fakeClient() {
  const calls: Array<{ headers: Record<string, unknown> }> = []
  const client = vi.fn(async (config: { headers: Record<string, unknown> }) => {
    calls.push(config)
    return { status: 200, data: 'ok', config }
  })
  return { client: client as unknown as never, calls }
}

type ErrorArg = Parameters<typeof responseErrorHandler>[1]

function err401(extra: Record<string, unknown> = {}): ErrorArg {
  return { config: { headers: {}, ...extra }, response: { status: 401 } } as unknown as ErrorArg
}

beforeEach(() => {
  h.refreshIdToken.mockReset()
  h.forceReauth.mockClear()
})
afterEach(() => vi.restoreAllMocks())

describe('responseErrorHandler — 401 handling', () => {
  it('an expired operation does not refresh or sign out the replacement owner', async () => {
    const { client, calls } = fakeClient()
    await expect(
      responseErrorHandler(client, err401({ __canSend: () => false }))
    ).rejects.toBeDefined()
    expect(h.refreshIdToken).not.toHaveBeenCalled()
    expect(h.forceReauth).not.toHaveBeenCalled()
    expect(calls).toHaveLength(0)
  })

  it('marks a request that its owner check held back as never sent', async () => {
    const adapter = vi.fn()
    const options = { adapter, __canSend: () => false }
    await expect(omiApi.delete('/v3/memories/a', options as object)).rejects.toMatchObject({
      message: 'Request owner changed',
      notSent: true
    })
    expect(adapter).not.toHaveBeenCalled()
  })

  it.each(['token', 'device'])(
    'asks the owner check again after waiting for the %s',
    async (at) => {
      let there = true
      const signedIn = auth as unknown as { currentUser: unknown }
      signedIn.currentUser = {
        getIdToken: async () => {
          there = at !== 'token'
          return 'token'
        }
      }
      h.deviceHash.mockImplementationOnce(async () => {
        there = at !== 'device' // back again after the token: only the check right there sees it
        return 'hash'
      })
      const adapter = vi.fn()
      const options = { adapter, __canSend: () => there }
      await expect(omiApi.delete('/v3/memories/a', options as object)).rejects.toMatchObject({
        notSent: true
      })
      expect(adapter).not.toHaveBeenCalled()
      signedIn.currentUser = null
    }
  )

  it('marks a request without a token as never sent, but not one without an answer', async () => {
    const signedIn = auth as unknown as { currentUser: unknown }
    signedIn.currentUser = { getIdToken: () => Promise.reject(new Error('no token')) }
    await expect(omiApi.get('/x')).rejects.toMatchObject({ message: 'no token', notSent: true })
    signedIn.currentUser = null
    const adapter = (): Promise<never> => Promise.reject(new Error('Network Error'))
    const lost = await omiApi.get('/x', { adapter }).catch((e) => e)
    expect(lost.message).toBe('Network Error')
    expect(lost.notSent).toBeUndefined()
  })

  it('an owner change during refresh cannot reauthenticate the replacement owner', async () => {
    let current = true
    h.refreshIdToken.mockImplementation(async () => {
      current = false
      return { status: 'dead' }
    })
    const { client, calls } = fakeClient()
    await expect(
      responseErrorHandler(client, err401({ __canSend: () => current }))
    ).rejects.toBeDefined()
    expect(h.forceReauth).not.toHaveBeenCalled()
    expect(calls).toHaveLength(0)
  })

  it('force-refreshes once and retries with the fresh token', async () => {
    h.refreshIdToken.mockResolvedValue({ status: 'ok', token: 'fresh-token' })
    const { client, calls } = fakeClient()
    const error = err401()

    const res = await responseErrorHandler(client, error)

    expect(h.refreshIdToken).toHaveBeenCalledTimes(1)
    expect(calls).toHaveLength(1)
    expect(calls[0].headers.Authorization).toBe('Bearer fresh-token')
    expect((res as { data: string }).data).toBe('ok')
    expect(h.forceReauth).not.toHaveBeenCalled()
  })

  it('routes to reauth when the refresh is dead (permanent failure / no user)', async () => {
    h.refreshIdToken.mockResolvedValue({ status: 'dead' })
    const { client, calls } = fakeClient()

    await expect(responseErrorHandler(client, err401())).rejects.toBeDefined()

    expect(h.forceReauth).toHaveBeenCalledTimes(1)
    expect(calls).toHaveLength(0) // no retry
  })

  it('does NOT reauth on a TRANSIENT refresh failure (network blip) — keeps the session', async () => {
    h.refreshIdToken.mockResolvedValue({ status: 'transient' })
    const { client, calls } = fakeClient()

    await expect(responseErrorHandler(client, err401())).rejects.toBeDefined()

    expect(h.forceReauth).not.toHaveBeenCalled() // the whole point — no sign-out on a blip
    expect(calls).toHaveLength(0) // no retry; caller retries later
  })

  it('routes to reauth (no second refresh) when the refreshed token is ALSO rejected', async () => {
    h.refreshIdToken.mockResolvedValue({ status: 'ok', token: 'fresh-token' })
    const { client } = fakeClient()
    // First pass marks __reauthTried + retries; the retried request 401s again →
    // same config comes back through the handler.
    const error = err401()
    await responseErrorHandler(client, error)
    h.refreshIdToken.mockClear()

    await expect(responseErrorHandler(client, error)).rejects.toBeDefined()

    expect(h.refreshIdToken).not.toHaveBeenCalled() // already tried once
    expect(h.forceReauth).toHaveBeenCalledTimes(1)
  })

  it('__sessionPreserving refreshes + retries but never forces reauth on death', async () => {
    h.refreshIdToken.mockResolvedValue({ status: 'dead' })
    const { client } = fakeClient()

    await expect(
      responseErrorHandler(client, err401({ __sessionPreserving: true }))
    ).rejects.toBeDefined()

    expect(h.refreshIdToken).toHaveBeenCalledTimes(1) // still attempts the refresh
    expect(h.forceReauth).not.toHaveBeenCalled() // background poller: no sign-in kick
  })

  it('does not touch a 401 flagged __noRetry', async () => {
    const { client } = fakeClient()
    await expect(responseErrorHandler(client, err401({ __noRetry: true }))).rejects.toBeDefined()
    expect(h.refreshIdToken).not.toHaveBeenCalled()
    expect(h.forceReauth).not.toHaveBeenCalled()
  })

  it('passes a non-retryable status (404) straight through as a rejection', async () => {
    const { client, calls } = fakeClient()
    await expect(
      responseErrorHandler(client, {
        config: { headers: {} },
        response: { status: 404 }
      } as unknown as ErrorArg)
    ).rejects.toBeDefined()
    expect(calls).toHaveLength(0)
    expect(h.forceReauth).not.toHaveBeenCalled()
  })
})

describe('responseErrorHandler — a server short of capacity', () => {
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => void vi.useRealTimers())

  // When each send of one request reaches a server that keeps answering `status`.
  async function sends(method: string, status: number, over: object = {}): Promise<number[]> {
    const start = Date.now()
    const sentAt = [0]
    const refused = {
      config: { headers: {}, method, ...over },
      response: { status, headers: status === 503 ? { 'retry-after': '10' } : {} }
    } as unknown as ErrorArg
    const client = ((): Promise<unknown> => {
      sentAt.push(Date.now() - start)
      return responseErrorHandler(client as never, refused)
    }) as unknown
    const done = responseErrorHandler(client as never, refused).catch(() => {})
    await vi.runAllTimersAsync()
    await done
    return sentAt
  }

  it('asks once more for a read answered 503, after the wait the server named', async () => {
    expect(await sends('get', 503)).toEqual([0, 10_000])
  })

  it('keeps every retry for a write and for a rate limit', async () => {
    expect(await sends('post', 503)).toHaveLength(6)
    expect(await sends('get', 429)).toHaveLength(6)
  })

  it('sends once when the caller owns the retries', async () => {
    expect(await sends('post', 503, { __maxRetries: 0 })).toEqual([0])
    expect(await sends('get', 429, { __maxRetries: 0 })).toEqual([0])
  })
})

describe('applyPlatformHeaders — platform identity headers', () => {
  afterEach(() => setAppVersion(undefined)) // reset the module-level version

  it('always stamps X-App-Platform: windows', () => {
    const config = { headers: {} } as unknown as HeaderConfig
    applyPlatformHeaders(config as never)
    expect(config.headers['X-App-Platform']).toBe('windows')
    expect(config.headers['X-Omi-Plan-Identity']).toBe('1')
  })

  it('pins BOTH platform and version once the app version is known', () => {
    setAppVersion('0.11.324')
    const config = { headers: {} } as unknown as HeaderConfig
    applyPlatformHeaders(config as never)
    expect(config.headers['X-App-Platform']).toBe('windows')
    expect(config.headers['X-Omi-Plan-Identity']).toBe('1')
    expect(config.headers['X-App-Version']).toBe('0.11.324')
  })

  it('omits X-App-Version until the version resolves (never blocks a request)', () => {
    const config = { headers: {} } as unknown as HeaderConfig
    applyPlatformHeaders(config as never)
    expect(config.headers['X-App-Platform']).toBe('windows')
    expect(config.headers['X-Omi-Plan-Identity']).toBe('1')
    expect('X-App-Version' in config.headers).toBe(false)
  })
})

describe('one account per request, also without an owner check of its own', () => {
  const signedIn = auth as unknown as { currentUser: unknown }
  const user = (uid: string, token = `token-${uid}`): object => ({
    uid,
    getIdToken: async () => token
  })
  type Sent = { headers: Record<string, unknown> }
  beforeEach(() => {
    vi.useFakeTimers()
    signedIn.currentUser = user('a')
  })
  afterEach(() => {
    signedIn.currentUser = null
    vi.useRealTimers()
  })
  /** Sends one request; `answers` are the statuses it gets, `then` runs after the first. */
  async function send(answers: number[], then: () => void): Promise<{ sent: Sent[]; e?: unknown }> {
    const sent: Sent[] = []
    const adapter = async (config: Sent): Promise<unknown> => {
      sent.push({ headers: { ...config.headers } })
      const status = answers[sent.length - 1] ?? 200
      if (sent.length === 1) then()
      const response = { status, data: null, headers: {}, config }
      if (status === 200) return response
      throw Object.assign(new Error(`HTTP ${status}`), { config, response })
    }
    const done = omiApi.post('/x', {}, { adapter } as object).then(
      () => ({ sent }),
      (e) => ({ sent, e })
    )
    await vi.runAllTimersAsync()
    return done
  }

  it.each([429, 503, 401])('is not sent again as the next account after a %i', async (status) => {
    h.refreshIdToken.mockResolvedValue({ status: 'ok', token: 'token-b' })
    const { sent, e } = await send([status], () => (signedIn.currentUser = user('b')))
    expect(sent.map((s) => s.headers.Authorization)).toEqual(['Bearer token-a'])
    expect(e).toMatchObject({ message: `HTTP ${status}` })
    expect(h.refreshIdToken).not.toHaveBeenCalled()
    expect(h.forceReauth).not.toHaveBeenCalled()
  })

  it('is not sent again when the account changes during the wait', async () => {
    const { sent, e } = await send([429], () => {
      setTimeout(() => (signedIn.currentUser = user('b')), 100)
    })
    expect(sent).toHaveLength(1)
    expect(e).toMatchObject({ message: 'HTTP 429' })
  })

  it('is not sent again with the old token after a sign-out', async () => {
    const { sent } = await send([429], () => (signedIn.currentUser = null))
    expect(sent).toHaveLength(1)
  })

  it('does not act on a refresh that ends in the next account', async () => {
    h.refreshIdToken.mockImplementation(async () => {
      signedIn.currentUser = user('b')
      return { status: 'dead' }
    })
    const { sent } = await send([401], () => {})
    expect(sent).toHaveLength(1)
    expect(h.forceReauth).not.toHaveBeenCalled()
  })

  it('is sent again for the same account, signed anew', async () => {
    const { sent, e } = await send([429], () => (signedIn.currentUser = user('a', 'newer')))
    expect(e).toBeUndefined()
    expect(sent.map((s) => s.headers.Authorization)).toEqual(['Bearer token-a', 'Bearer newer'])
  })

  it.each(['token', 'device'])('never leaves when the account changes at the %s', async (at) => {
    const other = (): void => void (signedIn.currentUser = user('b'))
    signedIn.currentUser = {
      uid: 'a',
      getIdToken: async () => {
        if (at === 'token') other()
        return 'token-a'
      }
    }
    if (at === 'device')
      h.deviceHash.mockImplementationOnce(async () => {
        other()
        return 'hash'
      })
    const { sent, e } = await send([], () => {})
    expect(sent).toEqual([])
    expect(e).toMatchObject({ notSent: true })
  })

  it('drops the provider keys of the first attempt when they are gone', async () => {
    h.byok = { 'X-BYOK-OpenAI': 'key-a' }
    const { sent } = await send([429], () => (h.byok = {}))
    expect(sent.map((s) => s.headers['X-BYOK-OpenAI'])).toEqual(['key-a', undefined])
  })
})
