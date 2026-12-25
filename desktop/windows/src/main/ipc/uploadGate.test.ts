import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  PAUSE_LIMIT_MS,
  SETTLE_LIMIT_MS,
  beginUpload,
  endUpload,
  mayUpload,
  pauseUploads,
  resumeUploads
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
})
