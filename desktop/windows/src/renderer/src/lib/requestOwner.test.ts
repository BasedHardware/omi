// A request, retries included, runs only for the account that started it. Drives the
// real interceptors through a fake axios adapter.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AxiosError, type InternalAxiosRequestConfig } from 'axios'

type FakeUser = { uid: string; getIdToken: () => Promise<string> }
const h = vi.hoisted(() => ({
  auth: { authStateReady: vi.fn(async () => {}), currentUser: null as FakeUser | null },
  refresh: vi.fn(),
  reauth: vi.fn()
}))
vi.mock('./firebase', () => ({ auth: h.auth }))
vi.mock('./authSession', () => ({ refreshIdToken: h.refresh, forceReauth: h.reauth }))
vi.mock('./clientDevice', () => ({ getWindowsDeviceIdHash: async () => 'test-device' }))
vi.mock('./byokKeys', () => ({ withByokHeadersIfActive: () => ({}) }))

import { callAgentLLM } from './agentLLM'
import { desktopApi, omiApi } from './apiClient'

const user = (uid: string): FakeUser => ({ uid, getIdToken: async () => `token-${uid}` })
const originalAdapter = omiApi.defaults.adapter
let sent: string[]
let statuses: number[]

beforeEach(() => {
  vi.useFakeTimers()
  sent = []
  h.auth.currentUser = user('a')
  h.auth.authStateReady.mockImplementation(async () => {})
  h.refresh.mockReset()
  h.reauth.mockReset()
  omiApi.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    sent.push(String(config.headers.Authorization))
    const status = statuses.shift() ?? 200
    const response = { data: 'ok', status, statusText: '', headers: {}, config }
    if (status >= 400) throw new AxiosError('failed', undefined, config, undefined, response)
    return response
  }
})
afterEach(() => {
  omiApi.defaults.adapter = originalAdapter
  vi.useRealTimers()
})

it.each([429, 503])('does not retry a %i for another account', async (status) => {
  statuses = [status]
  const request = omiApi.post('/v3/memories', {})
  const outcome = expect(request).rejects.toThrow('Request owner changed')
  await vi.waitFor(() => expect(sent).toEqual(['Bearer token-a']))
  h.auth.currentUser = user('b')
  await vi.runAllTimersAsync()
  await outcome
  expect(sent).toEqual(['Bearer token-a'])
})

it('retries for the same account, with its own token', async () => {
  statuses = [429, 503, 200]
  const request = omiApi.post('/v3/memories', {})
  await vi.runAllTimersAsync()
  expect((await request).data).toBe('ok')
  expect(sent).toEqual(['Bearer token-a', 'Bearer token-a', 'Bearer token-a'])
})

it('does not retry a 401 for another account, and does not sign that account out', async () => {
  statuses = [401]
  h.refresh.mockImplementation(async () => {
    h.auth.currentUser = user('b')
    return { status: 'ok', token: 'token-b' }
  })
  await expect(omiApi.post('/v3/memories', {})).rejects.toThrow('Request owner changed')
  expect(sent).toEqual(['Bearer token-a'])
  expect(h.reauth).not.toHaveBeenCalled()
})

it('does not refresh the next account when a 401 arrives after the switch', async () => {
  statuses = [401]
  const adapter = omiApi.defaults.adapter as (c: InternalAxiosRequestConfig) => Promise<never>
  omiApi.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    h.auth.currentUser = user('b')
    return adapter(config)
  }
  await expect(omiApi.get('/v3/memories')).rejects.toBeDefined()
  expect(h.refresh).not.toHaveBeenCalled()
  expect(h.reauth).not.toHaveBeenCalled()
})

it('does not send a request started while signed out as the next account', async () => {
  statuses = [429]
  h.auth.currentUser = null
  const request = omiApi.post('/v3/memories', {})
  const outcome = expect(request).rejects.toBeDefined()
  await vi.waitFor(() => expect(sent).toHaveLength(1))
  h.auth.currentUser = user('b')
  await vi.runAllTimersAsync()
  await outcome
  expect(sent).toEqual(['undefined'])
})

it('still says why when the refresh finds the session dead and signs it out', async () => {
  statuses = [401]
  h.refresh.mockImplementation(async () => {
    h.auth.currentUser = null
    return { status: 'dead' }
  })
  await expect(omiApi.get('/v3/memories')).rejects.toBeDefined()
  expect(h.reauth).toHaveBeenCalledTimes(1)
  expect(sent).toHaveLength(1)
})

it('waits for the saved session at launch', async () => {
  statuses = [200]
  h.auth.currentUser = null
  h.auth.authStateReady.mockImplementation(async () => {
    h.auth.currentUser = user('a')
  })
  await omiApi.get('/v3/memories')
  expect(sent).toEqual(['Bearer token-a'])
})

it.each([429, undefined])(
  'does not take the planner’s other route for another account (%s)',
  async (status) => {
    const adapter = desktopApi.defaults.adapter
    desktopApi.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
      sent.push(String(config.headers.Authorization))
      if (status === undefined) h.auth.currentUser = user('b')
      const response = status && { data: '', status, statusText: '', headers: {}, config }
      throw new AxiosError('failed', undefined, config, undefined, response || undefined)
    }
    const outcome = expect(callAgentLLM('plan')).rejects.toThrow('Request owner changed')
    await vi.waitFor(() => expect(sent).toHaveLength(1))
    h.auth.currentUser = user('b')
    await vi.runAllTimersAsync()
    await outcome
    expect(sent).toEqual(['Bearer token-a'])
    desktopApi.defaults.adapter = adapter
  }
)
