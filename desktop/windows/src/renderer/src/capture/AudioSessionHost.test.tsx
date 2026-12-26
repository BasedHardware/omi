// @vitest-environment jsdom
import { act, cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CaptureCommand, CaptureEvent } from '../../../shared/types'
import type { PipelineSetupResult } from '../lib/capture/pipelineHandle'

const h = vi.hoisted(() => ({
  commandHandler: null as null | ((command: CaptureCommand, ownerId: number) => void),
  pipelineReady: Promise.resolve({ ok: true } as PipelineSetupResult),
  pipelineStop: vi.fn(),
  gateStop: vi.fn(),
  trackStop: vi.fn(),
  captureEmit: vi.fn(),
  micAcquires: 0,
  systemAcquires: 0,
  // Rejection for the Nth acquire (1-based); unset acquires resolve.
  acquireErrors: new Map<number, { name: string; message: string }>(),
  // `ended` listeners of every track handed out, newest stream last.
  endedListeners: [] as Array<() => void>,
  onChunks: [] as Array<(pcm: Int16Array) => void>
}))

function fakeStream(): MediaStream {
  const track = {
    stop: h.trackStop,
    addEventListener: (type: string, fn: () => void) => {
      if (type === 'ended') h.endedListeners.push(fn)
    },
    removeEventListener: (type: string, fn: () => void) => {
      if (type === 'ended') h.endedListeners = h.endedListeners.filter((l) => l !== fn)
    }
  }
  return { getTracks: () => [track], getAudioTracks: () => [track] } as unknown as MediaStream
}

async function acquire(count: number): Promise<MediaStream> {
  const err = h.acquireErrors.get(count)
  if (err) throw Object.assign(new Error(err.message), { name: err.name })
  return fakeStream()
}

vi.mock('../lib/audio', () => ({
  acquireMicStream: () => acquire(++h.micAcquires)
}))
vi.mock('../lib/capture/systemAudio', () => ({
  getSystemAudioStream: () => acquire(++h.systemAcquires)
}))
vi.mock('../lib/capture/captureEngine', () => ({
  createPcmPipeline: (_stream: MediaStream, onChunk: (pcm: Int16Array) => void) => {
    h.onChunks.push(onChunk)
    return { stop: h.pipelineStop, ready: h.pipelineReady }
  },
  // Passthrough gate so a captured onChunk reaches listenFeed.
  createVadGate: (opts: { onVoiced: (pcm: Int16Array) => void }) => ({
    push: opts.onVoiced,
    stop: h.gateStop
  })
}))
vi.mock('../lib/capture/loopbackMusicFilter', () => ({
  createLoopbackMusicFilter: (feed: (pcm: Int16Array) => void) => ({
    push: feed,
    stop: vi.fn(),
    verdict: vi.fn()
  })
}))
vi.mock('../lib/preferences', () => ({ getPreferences: () => ({ vadGateEnabled: true }) }))
vi.mock('./assistantGate', () => ({
  assistantGate: { setSpeaking: vi.fn() },
  wrapFeed: (feed: unknown) => feed
}))
vi.mock('../lib/capture/vadGate', () => ({ resolveVadGateMode: () => 'gated' }))

import { AudioSessionHost } from './AudioSessionHost'

// jsdom has no mediaDevices; one shared target so the host's listener is real.
Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: new EventTarget() })

beforeEach(() => {
  h.commandHandler = null
  h.pipelineReady = Promise.resolve({ ok: true })
  h.pipelineStop.mockReset()
  h.gateStop.mockReset()
  h.trackStop.mockReset()
  h.captureEmit.mockReset()
  h.micAcquires = 0
  h.systemAcquires = 0
  h.acquireErrors.clear()
  h.endedListeners = []
  h.onChunks = []
  Object.defineProperty(window, 'omi', {
    configurable: true,
    value: {
      listenFeed: vi.fn(),
      captureEmit: h.captureEmit,
      onCaptureCommand: (handler: (command: CaptureCommand, ownerId: number) => void) => {
        h.commandHandler = handler
        return () => {
          h.commandHandler = null
        }
      }
    }
  })
})

afterEach(() => {
  cleanup()
})

describe('AudioSessionHost readiness', () => {
  it('emits ready only after the PCM pipeline setup resolves', async () => {
    let resolveSetup!: (result: PipelineSetupResult) => void
    h.pipelineReady = new Promise((resolve) => {
      resolveSetup = resolve
    })
    render(<AudioSessionHost />)

    act(() => {
      h.commandHandler?.({ type: 'audio-start', sessionId: 'delayed', source: 'mic' }, 42)
    })
    await act(async () => {
      await Promise.resolve()
    })
    expect(h.captureEmit).not.toHaveBeenCalled()

    await act(async () => {
      resolveSetup({ ok: true })
      await h.pipelineReady
    })
    expect(h.captureEmit).toHaveBeenCalledWith(
      { type: 'audio-source-ready', sessionId: 'delayed' },
      42
    )

    act(() => {
      h.commandHandler?.({ type: 'audio-stop', sessionId: 'delayed' }, 42)
    })
  })

  it('reports pipeline setup failure without claiming the source is ready', async () => {
    h.pipelineReady = Promise.resolve({ ok: false, error: new Error('audio graph failed') })
    render(<AudioSessionHost />)

    act(() => {
      h.commandHandler?.({ type: 'audio-start', sessionId: 'failed', source: 'mic' }, 7)
    })
    await act(async () => {
      await h.pipelineReady
    })

    const events = h.captureEmit.mock.calls.map(([event]) => event as CaptureEvent)
    expect(events).toContainEqual({
      type: 'audio-source-error',
      sessionId: 'failed',
      name: 'Error',
      message: 'audio graph failed'
    })
    expect(events.some((event) => event.type === 'audio-source-ready')).toBe(false)
    expect(h.pipelineStop).toHaveBeenCalledOnce()
  })
})

describe('AudioSessionHost device change (WIN-AUDIO-001)', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  async function startLive(sessionId: string, source: 'mic' | 'system'): Promise<void> {
    render(<AudioSessionHost />)
    act(() => {
      h.commandHandler?.({ type: 'audio-start', sessionId, source }, 3)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(h.captureEmit).toHaveBeenCalledWith({ type: 'audio-source-ready', sessionId }, 3)
  }

  async function endTrackAndSettle(): Promise<void> {
    await act(async () => {
      h.endedListeners.forEach((l) => l())
      await vi.advanceTimersByTimeAsync(300)
    })
  }

  for (const source of ['mic', 'system'] as const) {
    it(`reacquires ${source} into the same session when the track ends`, async () => {
      await startLive('s1', source)
      const acquires = (): number => (source === 'mic' ? h.micAcquires : h.systemAcquires)
      expect(acquires()).toBe(1)

      await endTrackAndSettle()

      expect(acquires()).toBe(2)
      expect(h.pipelineStop).toHaveBeenCalledOnce()
      h.onChunks[1](new Int16Array([1, 2, 3]))
      expect(window.omi?.listenFeed).toHaveBeenCalledWith('s1', expect.any(ArrayBuffer))
      const events = h.captureEmit.mock.calls.map(([event]) => event as CaptureEvent)
      expect(events.some((e) => e.type === 'audio-source-error')).toBe(false)
      act(() => {
        h.commandHandler?.({ type: 'audio-stop', sessionId: 's1' }, 3)
      })
    })
  }

  it('debounces a burst of ended + devicechange into one rebuild', async () => {
    await startLive('s2', 'mic')
    await act(async () => {
      h.endedListeners.forEach((l) => l())
      await vi.advanceTimersByTimeAsync(200)
      navigator.mediaDevices.dispatchEvent(new Event('devicechange'))
      await vi.advanceTimersByTimeAsync(300)
    })
    expect(h.micAcquires).toBe(2)
    act(() => {
      h.commandHandler?.({ type: 'audio-stop', sessionId: 's2' }, 3)
    })
  })

  it('a failed reacquire is the session audio-source-error and frees the id', async () => {
    h.acquireErrors.set(2, { name: 'NotFoundError', message: 'Requested device not found' })
    await startLive('s3', 'mic')

    await endTrackAndSettle()

    expect(h.captureEmit).toHaveBeenCalledWith(
      {
        type: 'audio-source-error',
        sessionId: 's3',
        name: 'NotFoundError',
        message: 'Requested device not found'
      },
      3
    )
    act(() => {
      h.commandHandler?.({ type: 'audio-start', sessionId: 's3', source: 'mic' }, 3)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(h.micAcquires).toBe(3)
    act(() => {
      h.commandHandler?.({ type: 'audio-stop', sessionId: 's3' }, 3)
    })
  })

  it('audio-stop cancels a pending rebuild', async () => {
    await startLive('s4', 'mic')
    await act(async () => {
      h.endedListeners.forEach((l) => l())
      h.commandHandler?.({ type: 'audio-stop', sessionId: 's4' }, 3)
      await vi.advanceTimersByTimeAsync(300)
    })
    expect(h.micAcquires).toBe(1)
  })
})
