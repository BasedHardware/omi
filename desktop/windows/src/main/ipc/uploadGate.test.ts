import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  PAUSE_LIMIT_MS,
  SETTLE_LIMIT_MS,
  beginUpload,
  endUpload,
  isBeingSent,
  markBeingSent,
  mayUpload,
  pauseUploads,
  resumeUploads,
  stoppedSending,
  windowStoppedSending
} from './uploadGate'

beforeEach(() => {
  vi.useFakeTimers()
})
afterEach(() => {
  resumeUploads()
  vi.useRealTimers()
})

describe('upload gate', () => {
  it('waits for uploads already sent, in any window, and starts no more', async () => {
    const first = beginUpload()
    beginUpload()
    expect(mayUpload(first)).toBe(true)
    const settled = vi.fn()
    void pauseUploads().then(settled)
    expect(mayUpload(first)).toBe(false) // a transport retry of the same upload
    expect(beginUpload()).toBeNull()
    endUpload()
    await vi.advanceTimersByTimeAsync(0)
    expect(settled).not.toHaveBeenCalled()
    endUpload()
    await vi.advanceTimersByTimeAsync(0)
    expect(settled).toHaveBeenCalledOnce()
  })

  it('stops waiting at the limit, and that upload can never send again', async () => {
    const stuck = beginUpload()
    const settled = vi.fn()
    void pauseUploads().then(settled)
    await vi.advanceTimersByTimeAsync(SETTLE_LIMIT_MS - 1)
    expect(settled).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(settled).toHaveBeenCalledOnce()
    resumeUploads()
    expect(mayUpload(stuck)).toBe(false)
    const next = beginUpload()
    expect(mayUpload(next)).toBe(true)
    endUpload()
    endUpload()
  })

  it('lifts a pause nobody ended', async () => {
    await pauseUploads()
    await vi.advanceTimersByTimeAsync(PAUSE_LIMIT_MS)
    expect(beginUpload()).not.toBeNull()
    endUpload()
  })

  it('knows a recording is being sent until its own window stops or is gone', () => {
    markBeingSent('a', 1)
    markBeingSent('b', 1)
    markBeingSent('c', 2)
    stoppedSending('a', 2)
    expect(isBeingSent('a')).toBe(true)
    stoppedSending('a', 1)
    expect(isBeingSent('a')).toBe(false)
    windowStoppedSending(1)
    expect(['b', 'c'].map(isBeingSent)).toEqual([false, true])
    windowStoppedSending(2)
  })
})
