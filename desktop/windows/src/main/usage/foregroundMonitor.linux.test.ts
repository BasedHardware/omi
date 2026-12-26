import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

vi.stubGlobal('process', { ...process, platform: 'linux' })

const pruneAppUsage = vi.fn()
const addAppUsage = vi.fn()
let wipes = 0
const getForegroundExePath = vi.fn(() => '/usr/bin/code')
const subscribeForegroundChange = vi.fn(() => () => {})

vi.mock('../ipc/db', () => ({
  pruneAppUsage: (...args: unknown[]) => pruneAppUsage(...args),
  addAppUsage: (...args: unknown[]) => addAppUsage(...args),
  getWipeCount: () => wipes
}))
vi.mock('./nativeForeground', () => ({
  getForegroundExePath: () => getForegroundExePath(),
  subscribeForegroundChange: () => subscribeForegroundChange()
}))
vi.mock('./usageSettings', () => ({
  getUsageSettings: () => ({ enabled: true, retentionDays: 30 })
}))
vi.mock('./usageRetention', () => ({
  usageCutoff: () => 0
}))

beforeEach(() => {
  vi.resetModules()
  pruneAppUsage.mockClear()
  addAppUsage.mockClear()
  getForegroundExePath.mockClear()
  subscribeForegroundChange.mockClear()
})

afterEach(async () => {
  const m = await import('./foregroundMonitor')
  m.stopForegroundMonitor()
})

describe('foregroundMonitor on linux', () => {
  it('drops the time collected before a wipe, then counts again', async () => {
    vi.useFakeTimers()
    const m = await import('./foregroundMonitor')
    m.startForegroundMonitor()
    await vi.advanceTimersByTimeAsync(45_000)
    wipes++
    m.flushForegroundMonitor()
    expect(addAppUsage).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(45_000)
    m.flushForegroundMonitor()
    expect(addAppUsage).toHaveBeenCalled()
    vi.useRealTimers()
  })

  it('starts (does not win32-gate) and prunes', async () => {
    const m = await import('./foregroundMonitor')
    m.startForegroundMonitor()
    expect(pruneAppUsage).toHaveBeenCalledTimes(1)
    expect(subscribeForegroundChange).toHaveBeenCalledTimes(1)
    m.stopForegroundMonitor()
  })
})
