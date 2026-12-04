import { describe, it, expect, vi } from 'vitest'
import {
  scheduleStartupAssistants,
  scheduleStartupSteps,
  ASSISTANT_STARTUP_DELAYS_MS,
  DEFAULT_STEP_GAP_MS,
  type StartupStep
} from './startupScheduler'

// A manual timer: records (cb, ms) instead of scheduling, so tests drive
// execution deterministically without real timers.
function makeManualTimer() {
  const scheduled: { cb: () => void; ms: number }[] = []
  const setTimerFn = (cb: () => void, ms: number): unknown => {
    scheduled.push({ cb, ms })
    return 0
  }
  // Run pending callbacks in scheduled-delay order (stable for equal delays),
  // matching how a real timer queue fires.
  const flush = (): void => {
    scheduled
      .map((s, i) => ({ ...s, i }))
      .sort((a, b) => a.ms - b.ms || a.i - b.i)
      .forEach((s) => s.cb())
  }
  return { scheduled, setTimerFn, flush }
}

describe('scheduleStartupSteps', () => {
  it('runs every step exactly once, in order', () => {
    const order: string[] = []
    const steps: StartupStep[] = ['a', 'b', 'c', 'd'].map((name) => ({
      name,
      run: () => {
        order.push(name)
      }
    }))
    const { setTimerFn, flush } = makeManualTimer()
    scheduleStartupSteps(steps, 24, setTimerFn)
    expect(order).toEqual([]) // nothing runs synchronously
    flush()
    expect(order).toEqual(['a', 'b', 'c', 'd'])
  })

  it('spaces steps by gapMs, first step at delay 0', () => {
    const { scheduled, setTimerFn } = makeManualTimer()
    scheduleStartupSteps(
      [
        { name: 'a', run: () => {} },
        { name: 'b', run: () => {} },
        { name: 'c', run: () => {} }
      ],
      30,
      setTimerFn
    )
    expect(scheduled.map((s) => s.ms)).toEqual([0, 30, 60])
  })

  it('isolates a throwing step so the rest still run', () => {
    const order: string[] = []
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const steps: StartupStep[] = [
      {
        name: 'ok1',
        run: () => {
          order.push('ok1')
        }
      },
      {
        name: 'boom',
        run: () => {
          throw new Error('kaboom')
        }
      },
      {
        name: 'ok2',
        run: () => {
          order.push('ok2')
        }
      }
    ]
    const { setTimerFn, flush } = makeManualTimer()
    scheduleStartupSteps(steps, 24, setTimerFn)
    flush()
    expect(order).toEqual(['ok1', 'ok2'])
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('boom'))
    warn.mockRestore()
  })

  it('defaults the gap when omitted', () => {
    const { scheduled, setTimerFn } = makeManualTimer()
    scheduleStartupSteps(
      [
        { name: 'a', run: () => {} },
        { name: 'b', run: () => {} }
      ],
      undefined,
      setTimerFn
    )
    expect(scheduled.map((s) => s.ms)).toEqual([0, DEFAULT_STEP_GAP_MS])
  })

  it('skips steps while shouldStop returns true (e.g. app quitting mid-stagger)', () => {
    const order: string[] = []
    const steps: StartupStep[] = ['a', 'b', 'c'].map((name) => ({
      name,
      run: () => {
        order.push(name)
      }
    }))
    let quitting = false
    const { setTimerFn, flush } = makeManualTimer()
    scheduleStartupSteps(steps, 24, setTimerFn, () => quitting)
    quitting = true // quit lands before any deferred step runs
    flush()
    expect(order).toEqual([]) // nothing ran against the tearing-down app
  })

  it('handles an empty step list without scheduling anything', () => {
    const { scheduled, setTimerFn } = makeManualTimer()
    scheduleStartupSteps([], 24, setTimerFn)
    expect(scheduled).toEqual([])
  })

  it('schedules focus, memory, and goals 20 seconds apart', () => {
    const { scheduled, setTimerFn } = makeManualTimer()
    scheduleStartupAssistants(
      ['focus', 'memory', 'goals'].map((name) => ({ name, run: () => {} })),
      setTimerFn
    )
    expect(scheduled.map((s) => s.ms)).toEqual([0, 20_000, 40_000])
    expect(ASSISTANT_STARTUP_DELAYS_MS).toEqual([0, 20_000, 40_000])
  })

  it('skips an assistant slot while its previous async startup is running', async () => {
    const scheduled: { cb: () => void; ms: number }[] = []
    const setTimerFn = (cb: () => void, ms: number): unknown => {
      scheduled.push({ cb, ms })
      return 0
    }
    let resolveFocus!: () => void
    const focus = new Promise<void>((resolve) => (resolveFocus = resolve))
    const runMemory = vi.fn()
    const runGoals = vi.fn()
    scheduleStartupAssistants(
      [
        { name: 'focus', run: () => focus },
        { name: 'memory', run: runMemory },
        { name: 'goals', run: runGoals }
      ],
      setTimerFn
    )
    scheduled[0].cb()
    scheduled[1].cb()
    expect(runMemory).not.toHaveBeenCalled()
    resolveFocus()
    await focus
    await Promise.resolve()
    scheduled[2].cb()
    expect(runGoals).toHaveBeenCalledOnce()
  })

  it('skips a slot while a registered background run is still active', () => {
    const { scheduled, setTimerFn } = makeManualTimer()
    let backgroundRunning = true
    const runMemory = vi.fn()
    const runGoals = vi.fn()
    scheduleStartupAssistants(
      [
        { name: 'focus', run: () => {} },
        { name: 'memory', run: runMemory },
        { name: 'goals', run: runGoals }
      ],
      setTimerFn,
      undefined,
      () => backgroundRunning
    )
    scheduled[0].cb()
    scheduled[1].cb()
    expect(runMemory).not.toHaveBeenCalled()
    backgroundRunning = false
    scheduled[2].cb()
    expect(runGoals).toHaveBeenCalledOnce()
  })
})
