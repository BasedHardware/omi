// The cached context is good only for the session it was loaded under.
import { beforeEach, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ epoch: 1, token: 'a', fetch: vi.fn() }))
vi.mock('electron', () => ({ net: { fetch: h.fetch } }))
vi.mock('../core/session', () => ({
  getAbortSignal: () => undefined,
  getBackendSession: () => ({ apiBase: 'https://api', desktopApiBase: 'd', token: h.token }),
  getSessionEpoch: () => h.epoch
}))
vi.mock('../aiUserProfile/service', () => ({ getLatestProfileText: () => null }))

import { _resetFocusContextCache, loadFocusContext } from './context'

const NOW = new Date('2026-07-14T15:00:00Z')

function changeSession(token: string): void {
  h.epoch++
  h.token = token
}

beforeEach(() => {
  _resetFocusContextCache()
  h.token = 'a'
  h.fetch.mockReset()
  h.fetch.mockImplementation(async (url: string, init: { headers: { Authorization: string } }) => ({
    ok: true,
    json: async () =>
      url.includes('/goals/') ? [{ title: `goal for ${init.headers.Authorization}` }] : []
  }))
})

it('is reused under one session and loaded again under the next', async () => {
  await loadFocusContext(NOW)
  await loadFocusContext(NOW)
  expect(h.fetch).toHaveBeenCalledTimes(3)
  changeSession('b')
  expect((await loadFocusContext(NOW)).goals[0].title).toBe('goal for Bearer b')
  expect(h.fetch).toHaveBeenCalledTimes(6)
})

it('is not kept when the session changed during the load', async () => {
  const loading = loadFocusContext(NOW)
  changeSession('b')
  await loading
  expect((await loadFocusContext(NOW)).goals[0].title).toBe('goal for Bearer b')
})
