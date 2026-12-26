import { describe, it, expect, vi } from 'vitest'
import type { ChatUsageQuota } from './omiApi.generated'
import {
  createChatQuotaGate,
  isLimitReached,
  limitMessage,
  COLD_START_SYNC_TIMEOUT_MS
} from './chatQuotaGate'

// The bar's pre-send chat-quota gate (port of macOS FloatingBarUsageLimiter).
// The bug it closes: the bar's send path had NO gate, so a user over their
// monthly limit could keep asking from the bar (the main window only probes the
// quota AFTER a send). Every send from the bar — typed and PTT — now checks here.

vi.mock('./firebase', () => ({ auth: { currentUser: null } }))

const quota = (over: Partial<ChatUsageQuota> = {}): ChatUsageQuota => ({
  plan: 'Free',
  plan_type: 'basic',
  unit: 'questions',
  used: 0,
  limit: 30,
  percent: 0,
  allowed: true,
  reset_at: null,
  ...over
})

describe('isLimitReached', () => {
  it('blocks when the server says allowed=false — whatever the unit', () => {
    expect(isLimitReached(quota({ allowed: false }), 0)).toBe(true)
    expect(isLimitReached(quota({ allowed: false, unit: 'cost_usd', limit: 20 }), 0)).toBe(true)
  })

  it('blocks locally once used + sends-since-sync reaches a questions limit', () => {
    // The server snapshot still says allowed (it predates these sends), but the
    // optimistic delta has carried the user over — Mac blocks here too, so
    // back-to-back sends between two syncs cannot slip past the cap.
    expect(isLimitReached(quota({ used: 28 }), 1)).toBe(false)
    expect(isLimitReached(quota({ used: 28 }), 2)).toBe(true)
  })

  it('trusts the server alone for cost_usd plans (no client-side spend estimate)', () => {
    expect(isLimitReached(quota({ unit: 'cost_usd', limit: 20, used: 19.5 }), 5)).toBe(false)
  })

  it('never blocks on an unlimited (limit: null) plan — e.g. BYOK, which the backend exempts', () => {
    expect(isLimitReached(quota({ plan: 'Free (BYOK)', limit: null, used: 999 }), 3)).toBe(false)
  })

  it('fails OPEN with no snapshot — a network blip must not lock the user out', () => {
    expect(isLimitReached(null, 99)).toBe(false)
  })
})

// What the server sends once Omi Pro, the top plan, stops for the day.
const paused = (over: Partial<ChatUsageQuota> = {}): ChatUsageQuota =>
  quota({
    plan: 'Omi Pro',
    plan_type: 'unlimited_v2',
    used: 1400,
    limit: null,
    allowed: false,
    chat_at_cap: {
      title: 'Chat is paused',
      body: 'You’ve reached today’s limit for questions.',
      reset_at: 4102444800,
      reset_line: 'Chat is back tomorrow.'
    },
    ...over
  })

describe('top plan at its limit — nothing to upgrade to', () => {
  const detail = 'You’ve reached today’s limit for questions. Chat is back tomorrow.'

  it('says in the server’s words that chat is paused and when it is back', async () => {
    const gate = createChatQuotaGate(async () => paused())
    const refusal = {
      blocked: true,
      message: `Chat is paused. ${detail}`,
      pause: { title: 'Chat is paused', detail }
    }
    expect(await gate.check()).toEqual(refusal)
    expect(gate.checkSync()).toEqual(refusal)
    expect(refusal.message.toLowerCase()).not.toContain('upgrade')
  })

  it('never says Upgrade when this PC counts to the limit before the server says so', async () => {
    const pro = quota({ plan: 'Omi Pro', plan_type: 'unlimited_v2', used: 999, limit: 1000 })
    const gate = createChatQuotaGate(async () => pro)
    await gate.sync()
    expect(gate.checkSync()).toEqual({ blocked: false })
    gate.recordQuery()
    const pause = {
      title: 'Chat is paused',
      detail:
        "You've used all the questions included in your plan this month. Chat is back next month."
    }
    expect(gate.checkSync()).toEqual({
      blocked: true,
      message: `${pause.title}. ${pause.detail}`,
      pause
    })
  })

  it('keeps the upgrade line while there is a higher plan', () => {
    const pause = { ...paused().chat_at_cap!, upgrade_label: 'Upgrade to Omi Pro' }
    expect(limitMessage(paused({ chat_at_cap: pause }))).toContain('Upgrade to keep chatting')
  })
})

describe('a refusal that no longer holds', () => {
  it('ends at its reset, also for push-to-talk, which cannot ask the server', async () => {
    vi.useFakeTimers({ now: new Date('2026-12-25T23:59:00Z') })
    try {
      const gate = createChatQuotaGate(async () => {
        throw new Error('offline')
      })
      gate.applyQuota(paused({ reset_at: Date.UTC(2026, 11, 26) / 1000 }))
      expect(gate.checkSync()).toMatchObject({ blocked: true })
      vi.setSystemTime(new Date('2026-12-26T00:00:01Z'))
      expect(gate.checkSync()).toEqual({ blocked: false })
      expect(await gate.check()).toEqual({ blocked: false })
    } finally {
      vi.useRealTimers()
    }
  })

  it('is read again before the next send, so an upgrade does not need a restart', async () => {
    vi.useFakeTimers({ now: new Date('2026-12-25T12:00:00Z') })
    try {
      const fetchQuota = vi
        .fn<() => Promise<ChatUsageQuota>>()
        .mockResolvedValueOnce(quota({ allowed: false, used: 30 }))
        .mockResolvedValue(quota({ plan: 'Omi Pro', used: 30, limit: 1000 }))
      const gate = createChatQuotaGate(fetchQuota)
      expect(await gate.check()).toMatchObject({ blocked: true })
      // Within a minute the answer is the same one, not a second request.
      expect(await gate.check()).toMatchObject({ blocked: true })
      expect(fetchQuota).toHaveBeenCalledTimes(1)
      vi.setSystemTime(new Date('2026-12-25T12:02:00Z'))
      expect(await gate.check()).toEqual({ blocked: false })
    } finally {
      vi.useRealTimers()
    }
  })
})

const pro = quota({ plan: 'Omi Pro', plan_type: 'unlimited_v2', used: 1, limit: 1000 })
const spent = quota({ allowed: false, used: 30 })

describe('a send the server refused', () => {
  it('reads the quota again at once, whatever was read a moment ago', async () => {
    const fetchQuota = vi
      .fn<() => Promise<ChatUsageQuota>>()
      .mockResolvedValueOnce(pro)
      .mockResolvedValue(paused())
    const gate = createChatQuotaGate(fetchQuota)
    expect(await gate.check()).toEqual({ blocked: false })
    expect(await gate.recheck()).toMatchObject({
      blocked: true,
      pause: { title: 'Chat is paused' }
    })
  })

  it('does not trust a read that left before the refusal, however late it lands', async () => {
    let answerOld: (q: ChatUsageQuota) => void = () => {}
    const fetchQuota = vi
      .fn<() => Promise<ChatUsageQuota>>()
      .mockReturnValueOnce(new Promise((resolve) => (answerOld = resolve)))
      .mockResolvedValue(paused())
    const gate = createChatQuotaGate(fetchQuota)
    const old = gate.sync()
    expect(await gate.recheck()).toMatchObject({ blocked: true })
    answerOld(pro)
    await old
    expect(gate.checkSync()).toMatchObject({ blocked: true })
  })

  it('asks nothing on a plan whose words would stay the same', async () => {
    const fetchQuota = vi.fn(async () => quota({ used: 3 }))
    const gate = createChatQuotaGate(fetchQuota)
    await gate.check()
    expect(await gate.recheck()).toEqual({ blocked: false })
    expect(fetchQuota).toHaveBeenCalledTimes(1)
  })
})

describe('another account on the same PC', () => {
  let uid: string | undefined
  const gateFor = (
    fetchQuota: () => Promise<ChatUsageQuota>
  ): ReturnType<typeof createChatQuotaGate> =>
    createChatQuotaGate(fetchQuota, 50, 60_000, () => uid)

  it('does not inherit the refusal, even within the minute', async () => {
    uid = 'free'
    const gate = gateFor(async () => (uid === 'free' ? spent : pro))
    expect(await gate.check()).toMatchObject({ blocked: true })
    uid = 'pro'
    expect(gate.checkSync()).toEqual({ blocked: false })
    expect(await gate.check()).toEqual({ blocked: false })
  })

  it('does not get an answer that was asked for the previous one', async () => {
    uid = 'free'
    let answer: (q: ChatUsageQuota) => void = () => {}
    const gate = gateFor(() => new Promise((resolve) => (answer = resolve)))
    const late = gate.sync()
    uid = 'pro'
    answer(spent)
    await late
    expect(gate.checkSync()).toEqual({ blocked: false })
  })

  it('gets its own answer while the previous one is still on its way', async () => {
    uid = 'pro'
    const fetchQuota = vi
      .fn<() => Promise<ChatUsageQuota>>()
      .mockReturnValueOnce(new Promise(() => {}))
      .mockResolvedValue(spent)
    const gate = gateFor(fetchQuota)
    void gate.sync()
    uid = 'free'
    expect(await gate.check()).toMatchObject({ blocked: true })
  })
})

describe('limitMessage', () => {
  it('reads Mac verbatim, per unit', () => {
    expect(limitMessage(quota({ used: 30 }))).toBe(
      "You've reached 30 Free messages this month. Upgrade to keep chatting without restrictions."
    )
    expect(limitMessage(quota({ unit: 'cost_usd', limit: 20, plan: 'Architect' }))).toContain(
      'your $20 Architect monthly spend limit'
    )
    expect(limitMessage(null)).toContain('your monthly free message limit')
  })
})

describe('createChatQuotaGate', () => {
  it('blocks a send once the quota is exhausted, and reports the limit line', async () => {
    const gate = createChatQuotaGate(async () => quota({ allowed: false, used: 30 }))
    await gate.sync()
    expect(await gate.check()).toEqual({
      blocked: true,
      message: limitMessage(quota({ allowed: false, used: 30 }))
    })
  })

  it('lets an in-quota send through untouched', async () => {
    const gate = createChatQuotaGate(async () => quota({ used: 2 }))
    await gate.sync()
    expect(await gate.check()).toEqual({ blocked: false })
  })

  it('keeps the send path OFF the network — one cold fetch, then a cached verdict', async () => {
    const fetchQuota = vi.fn(async () => quota({ used: 2 }))
    const gate = createChatQuotaGate(fetchQuota)
    await gate.sync()
    expect(fetchQuota).toHaveBeenCalledTimes(1)
    // Warm sends: no further round trip per send/keystroke.
    for (let i = 0; i < 5; i++) {
      expect(await gate.check()).toEqual({ blocked: false })
      gate.recordQuery()
    }
    expect(fetchQuota).toHaveBeenCalledTimes(1)
  })

  it('cold start (no snapshot yet) forces exactly ONE sync so an over-cap user gets no free send', async () => {
    const fetchQuota = vi.fn(async () => quota({ allowed: false }))
    const gate = createChatQuotaGate(fetchQuota)
    // No sync() first — this is the very first send after launch.
    expect(await gate.check()).toMatchObject({ blocked: true })
    expect(fetchQuota).toHaveBeenCalledTimes(1)
  })

  it('TIME-BOXES the cold-start sync — a stalled probe cannot hold the send (or a voice turn)', async () => {
    vi.useFakeTimers()
    try {
      let land!: (q: ChatUsageQuota) => void
      const fetchQuota = vi.fn(
        () =>
          new Promise<ChatUsageQuota>((resolve) => {
            land = resolve
          })
      )
      const gate = createChatQuotaGate(fetchQuota, 5_000)

      // First send, no snapshot yet, and the probe never comes back (apiClient
      // retries 429/503 with backoff — an unbounded await stalls the send ~30s).
      const verdict = gate.check()
      await vi.advanceTimersByTimeAsync(5_000)
      expect(await verdict).toEqual({ blocked: false })

      // The probe still lands in the background, so the NEXT send is gated on the
      // real verdict rather than fetching again.
      land(quota({ allowed: false }))
      await vi.advanceTimersByTimeAsync(0)
      expect(await gate.check()).toMatchObject({ blocked: true })
      expect(fetchQuota).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('uses the exported time box when the caller names none — the path production takes', async () => {
    // Every case above passes an explicit 5_000, so none of them reads
    // COLD_START_SYNC_TIMEOUT_MS. Production does the opposite: barSend.ts calls
    // createChatQuotaGate() with no arguments and therefore runs entirely on the
    // default. A mutation audit confirmed the gap — setting the constant to 0
    // left this whole file green while defeating the cold-start gate in the
    // shipped app, because the box would fire before the first sync could land
    // and an over-cap user would get a free send.
    vi.useFakeTimers()
    try {
      let land!: (q: ChatUsageQuota) => void
      const fetchQuota = vi.fn(
        () =>
          new Promise<ChatUsageQuota>((resolve) => {
            land = resolve
          })
      )
      const gate = createChatQuotaGate(fetchQuota)

      const verdict = gate.check()
      // Just inside the box: the send is still waiting, so a verdict that lands
      // here still gates.
      await vi.advanceTimersByTimeAsync(COLD_START_SYNC_TIMEOUT_MS - 1)
      land(quota({ allowed: false }))
      await vi.advanceTimersByTimeAsync(0)
      expect(await verdict).toMatchObject({ blocked: true })
    } finally {
      vi.useRealTimers()
    }
  })

  it('pins the cold-start box, which the cases above cannot', () => {
    // Five seconds is chosen against a real bound rather than picked: apiClient
    // retries 429/503 with backoff over five tries up to 16s apart, so an
    // unbounded await would hold a send — and a voice turn — for roughly 30s
    // with no feedback. The box has to be short enough to stay under a user's
    // patience and long enough for a healthy round trip.
    expect(COLD_START_SYNC_TIMEOUT_MS).toBe(5_000)
  })

  it('fails OPEN when the quota fetch errors — the server stays the real enforcer', async () => {
    const gate = createChatQuotaGate(async () => {
      throw new Error('offline')
    })
    await expect(gate.sync()).resolves.toBeUndefined()
    expect(await gate.check()).toEqual({ blocked: false })
  })

  it('counts sends since the last sync, then blocks — and a fresh sync resets the count', async () => {
    const gate = createChatQuotaGate(async () => quota({ used: 29 }))
    await gate.sync()
    expect(await gate.check()).toEqual({ blocked: false })
    gate.recordQuery() // 29 + 1 === 30
    expect(await gate.check()).toMatchObject({ blocked: true })
    // The server's next snapshot is the truth again (the user upgraded).
    gate.applyQuota(quota({ plan: 'Neo', used: 30, limit: 1000 }))
    expect(await gate.check()).toEqual({ blocked: false })
  })
})

describe('checkSync — synchronous PTT pre-capture veto', () => {
  it('blocks (with the limit line) from the local snapshot, no network', () => {
    const fetchQuota = vi.fn(async () => quota({ allowed: false, used: 30 }))
    const gate = createChatQuotaGate(fetchQuota)
    gate.applyQuota(quota({ allowed: false, used: 30 }))
    expect(gate.checkSync()).toEqual({
      blocked: true,
      message: limitMessage(quota({ allowed: false, used: 30 }))
    })
    // Never awaits a fetch — the gesture path must not stall on the network.
    expect(fetchQuota).not.toHaveBeenCalled()
  })

  it('allows an in-quota snapshot', () => {
    const gate = createChatQuotaGate()
    gate.applyQuota(quota({ used: 2 }))
    expect(gate.checkSync()).toEqual({ blocked: false })
  })

  it('FAILS OPEN with no snapshot — a cold-start hold must let the user speak, never await', () => {
    const fetchQuota = vi.fn(async () => quota({ allowed: false }))
    const gate = createChatQuotaGate(fetchQuota)
    // No sync() yet: unlike check(), checkSync does NOT force a cold-start fetch.
    expect(gate.checkSync()).toEqual({ blocked: false })
    expect(fetchQuota).not.toHaveBeenCalled()
  })

  it('respects the optimistic delta — back-to-back holds between syncs cannot slip past', () => {
    const gate = createChatQuotaGate()
    gate.applyQuota(quota({ used: 29 }))
    expect(gate.checkSync()).toEqual({ blocked: false })
    gate.recordQuery() // 29 + 1 === 30
    expect(gate.checkSync()).toMatchObject({ blocked: true })
  })
})

describe('sync throttle — reveal/reply request volume', () => {
  // The regression: `sync()` had only an in-flight dedupe, which does nothing for
  // sequential calls. It runs on every bar reveal and after every chat reply, so a
  // normal voice session issued one GET /v1/users/me/usage-quota per interaction.
  const gate = (
    fetchQuota: () => Promise<ChatUsageQuota>
  ): ReturnType<typeof createChatQuotaGate> => createChatQuotaGate(fetchQuota, 5_000, 60_000)

  it('fetches once across a burst of reveals', async () => {
    const fetchQuota = vi.fn(async () => quota())
    const g = gate(fetchQuota)
    for (let i = 0; i < 8; i++) await g.sync()
    expect(fetchQuota).toHaveBeenCalledTimes(1)
  })

  it('throttles on the shipped default when built with no interval argument', async () => {
    // barSend.ts calls createChatQuotaGate() with no arguments, so production runs
    // entirely on MIN_SYNC_INTERVAL_MS. Every other case here passes an explicit
    // interval, which would leave the shipped constant unread by any test.
    const fetchQuota = vi.fn(async () => quota())
    const g = createChatQuotaGate(fetchQuota)
    for (let i = 0; i < 8; i++) await g.sync()
    expect(fetchQuota).toHaveBeenCalledTimes(1)
  })

  it('fetches again once the interval has elapsed', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(1_700_000_000_000)
    try {
      const fetchQuota = vi.fn(async () => quota())
      const g = gate(fetchQuota)
      await g.sync()
      expect(fetchQuota).toHaveBeenCalledTimes(1)

      vi.advanceTimersByTime(59_999)
      await g.sync()
      expect(fetchQuota).toHaveBeenCalledTimes(1)

      vi.advanceTimersByTime(1)
      await g.sync()
      expect(fetchQuota).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('never throttles the cold start, so an over-cap user still gets blocked', async () => {
    // check() forces a sync when there is no snapshot. Throttling that would hand a
    // free send to exactly the user the gate exists to stop.
    const fetchQuota = vi.fn(async () => quota({ used: 30 }))
    const g = gate(fetchQuota)
    await expect(g.check()).resolves.toMatchObject({ blocked: true })
    expect(fetchQuota).toHaveBeenCalledTimes(1)
  })

  it('keeps counting sends while the snapshot is held, so the cap still binds', async () => {
    // The throttle is only safe because the optimistic delta covers the gap.
    const fetchQuota = vi.fn(async () => quota({ used: 28 }))
    const g = gate(fetchQuota)
    await g.sync()
    expect(g.isLimitReached()).toBe(false)

    g.recordQuery()
    await g.sync() // throttled — no fresh snapshot to reset the delta
    g.recordQuery()
    expect(fetchQuota).toHaveBeenCalledTimes(1)
    expect(g.isLimitReached()).toBe(true)
  })

  it('backs off a failing probe instead of retrying it on every reveal', async () => {
    const fetchQuota = vi.fn(async () => {
      throw new Error('boom')
    })
    const g = gate(fetchQuota)
    await g.sync()
    await g.sync()
    await g.sync()
    // A failure leaves no snapshot, so the cold-start exemption would let every
    // reveal re-probe a backend that is already failing. The attempt stamp stops it.
    expect(fetchQuota).toHaveBeenCalledTimes(1)
  })
})
