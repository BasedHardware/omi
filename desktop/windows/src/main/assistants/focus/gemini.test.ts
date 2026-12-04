// Ambiguous local timeouts and session cancellation are both terminal. Only the
// backend may explicitly authorize a replay via its typed response contract.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  fetch: vi.fn(),
  abortSignal: undefined as AbortSignal | undefined
}))

vi.mock('electron', () => ({ net: { fetch: h.fetch } }))
vi.mock('../core/session', () => ({ getAbortSignal: () => h.abortSignal }))

import { analyzeScreenshot } from './gemini'
import { geminiClientPlatform } from '../../../shared/geminiProxy'
import type { BackendSession } from '../core/session'

const session = (): BackendSession => ({ apiBase: 'a', desktopApiBase: 'd', token: 't' })

// A fetch that never resolves on its own — it only rejects when the signal it was
// handed aborts, mirroring real fetch abort semantics (rejects with the reason).
function fetchThatAbortsWithSignal(): void {
  h.fetch.mockImplementation((_url: string, opts: { signal: AbortSignal }) => {
    const s = opts.signal
    return new Promise((_resolve, reject) => {
      const fail = (): void => reject(s.reason ?? new DOMException('aborted', 'AbortError'))
      if (s.aborted) return fail()
      s.addEventListener('abort', fail, { once: true })
    })
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  h.abortSignal = undefined
})

afterEach(() => {
  vi.useRealTimers()
})

describe('analyzeScreenshot — retry classification', () => {
  it('does not replay a per-request timeout after dispatch', async () => {
    vi.useFakeTimers()
    h.abortSignal = undefined // no session abort in flight
    fetchThatAbortsWithSignal()

    const promise = analyzeScreenshot(session(), 'sys', 'prompt', 'BASE64')
    // Attach the rejection expectation synchronously so the rejection is handled.
    const assertion = expect(promise).rejects.toMatchObject({ name: 'TimeoutError' })

    await vi.advanceTimersByTimeAsync(30_000)

    await assertion
    expect(h.fetch).toHaveBeenCalledTimes(1)
  })

  it('selects 120 seconds for self-hosted builds', async () => {
    vi.stubEnv('MAIN_VITE_SELF_HOSTED', '1')
    vi.resetModules()
    const { REQUEST_TIMEOUT_MS, analyzeScreenshot: analyze } = await import('./gemini')
    expect(REQUEST_TIMEOUT_MS).toBe(120_000)
    vi.unstubAllEnvs()
    vi.resetModules()
    expect(typeof analyze).toBe('function')
  })

  it('does NOT retry a genuine session sign-out (single attempt, AbortError)', async () => {
    const ctrl = new AbortController()
    ctrl.abort() // the user signed out before the request went out
    h.abortSignal = ctrl.signal
    fetchThatAbortsWithSignal()

    await expect(analyzeScreenshot(session(), 'sys', 'prompt', 'BASE64')).rejects.toMatchObject({
      name: 'AbortError'
    })
    expect(h.fetch).toHaveBeenCalledTimes(1)
  })

  it('emits the bounded attribution headers on the proxy request', async () => {
    h.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ candidates: [{ content: { parts: [{ text: '{}' }] } }] })
    })
    await analyzeScreenshot(session(), 'sys', 'prompt', 'BASE64')
    const [url, init] = h.fetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/v1/proxy/gemini/models/')
    expect(init.headers).toMatchObject({
      'Content-Type': 'application/json',
      Authorization: 'Bearer t',
      'X-Omi-Lane': 'focus',
      'X-Omi-Workload': 'extraction'
    })
    expect((init.headers as Record<string, string>)['X-Omi-Client-Platform']).toBe(
      geminiClientPlatform(process.platform)
    )
  })
})
