import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: null as null | { uid: string } },
  startOmiListen: vi.fn()
}))

vi.mock('./firebase', () => ({ auth: h.auth }))
vi.mock('./omiListenClient', () => ({ startOmiListen: h.startOmiListen }))

import {
  LISTEN_CLOSED_ERROR,
  startTranscription,
  type TranscriptionCallbacks
} from './transcriptionClient'
import { isRetryableDropError } from '../capture/liveRescue'

function callbacks(): TranscriptionCallbacks {
  return {
    onLine: vi.fn(),
    onInterim: vi.fn(),
    onBackend: vi.fn(),
    onError: vi.fn()
  }
}

beforeEach(() => {
  h.auth.currentUser = null
  h.startOmiListen.mockReset()
})

describe('startTranscription startup contract', () => {
  it('rejects instead of returning an empty handle when the user is not signed in', async () => {
    const cb = callbacks()

    await expect(startTranscription('system', cb, 'transcribe')).rejects.toThrow(
      'Omi transcription unavailable (not signed in)'
    )
    expect(cb.onError).toHaveBeenCalledOnce()
    expect(h.startOmiListen).not.toHaveBeenCalled()
  })

  it('rejects when the source or transport fails before readiness', async () => {
    h.auth.currentUser = { uid: 'user-1' }
    const stop = vi.fn()
    h.startOmiListen.mockImplementation(
      async (_source: string, listener: { onError: (error: Error, fatal: boolean) => void }) => {
        const error = new Error('loopback unavailable')
        error.name = 'NotAllowedError'
        setTimeout(() => listener.onError(error, true), 0)
        return { stop, finalize: vi.fn() }
      }
    )
    const cb = callbacks()

    await expect(startTranscription('system', cb, 'transcribe')).rejects.toMatchObject({
      name: 'NotAllowedError',
      message: 'loopback unavailable'
    })
    expect(cb.onError).toHaveBeenCalledOnce()
    expect(stop).toHaveBeenCalledOnce()
  })

  it('aborts and tears down an in-flight startup immediately', async () => {
    h.auth.currentUser = { uid: 'user-1' }
    const stop = vi.fn()
    h.startOmiListen.mockResolvedValue({ stop, finalize: vi.fn() })
    const cb = callbacks()
    const controller = new AbortController()

    const startup = startTranscription('system', cb, 'transcribe', undefined, controller.signal)
    await Promise.resolve()
    controller.abort()

    await expect(startup).rejects.toMatchObject({ name: 'AbortError' })
    expect(stop).toHaveBeenCalledOnce()
    expect(cb.onError).toHaveBeenCalledOnce()
  })
})

// WIN-MEET-001: the transcribe stream closes 1008 on 60s of silence. Only a close
// whose reason names the quota is entitlement loss; a bare or idle 1008 is retryable.
describe('startTranscription close classification', () => {
  async function connectedSession(): Promise<{
    cb: TranscriptionCallbacks
    listener: { onClosed: (code: number, reason: string) => void; onConnected: () => void }
  }> {
    h.auth.currentUser = { uid: 'user-1' }
    let listener!: { onClosed: (code: number, reason: string) => void; onConnected: () => void }
    h.startOmiListen.mockImplementation(async (_source: string, l: typeof listener) => {
      listener = l
      l.onConnected()
      return { stop: vi.fn(), finalize: vi.fn(), reconnect: vi.fn() }
    })
    const cb = callbacks()
    await startTranscription('system', cb, 'transcribe')
    return { cb, listener }
  }

  it('an idle 1008 is a retryable drop, not the quota message', async () => {
    const { cb, listener } = await connectedSession()
    listener.onClosed(1008, 'Idle timeout: no audio for 60s')
    const err = vi.mocked(cb.onError).mock.calls[0][0]
    expect(err.message).toBe(
      'Omi transcription stopped: Omi /v4/listen closed (1008) Idle timeout: no audio for 60s'
    )
    expect(err.name).toBe(LISTEN_CLOSED_ERROR)
    expect(isRetryableDropError(err.message, err.name)).toBe(true)
  })

  it('a trial_expired 1008 is the quota message and not retryable', async () => {
    const { cb, listener } = await connectedSession()
    listener.onClosed(1008, 'trial_expired')
    const err = vi.mocked(cb.onError).mock.calls[0][0]
    expect(err.message).toContain('free Omi transcription quota is used up (1008)')
    expect(isRetryableDropError(err.message, err.name)).toBe(false)
  })

  it('a bare 1008 is a retryable drop', async () => {
    const { cb, listener } = await connectedSession()
    listener.onClosed(1008, '')
    const err = vi.mocked(cb.onError).mock.calls[0][0]
    expect(err.message).toBe('Omi transcription stopped: Omi /v4/listen closed (1008)')
    expect(isRetryableDropError(err.message, err.name)).toBe(true)
  })

  it('a reconnect of the live session reports the backend again', async () => {
    const { cb, listener } = await connectedSession()
    expect(cb.onBackend).toHaveBeenCalledOnce()
    listener.onConnected()
    expect(cb.onBackend).toHaveBeenCalledTimes(2)
  })
})

it('returns a stoppable local-only handle on a persisted pause without claiming a live backend', async () => {
  h.auth.currentUser = { uid: 'synthetic' }
  const stop = vi.fn()
  h.startOmiListen.mockImplementation(async (_source, listener) => {
    listener.onLocalCaptureReady()
    return { stop }
  })
  const cb = callbacks()
  const handle = await startTranscription('mic', cb)
  expect(cb.onBackend).not.toHaveBeenCalled()
  handle.stop()
  expect(stop).toHaveBeenCalledOnce()
})
