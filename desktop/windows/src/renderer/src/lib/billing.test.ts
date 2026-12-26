import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest'
import {
  detectLegacyCatalog,
  reportLegacyCatalog,
  resetLegacyCatalogReport,
  isCurrentSubscriptionOperator,
  resolvePlanTitle,
  hasPaidSubscription,
  currentPlanSubtitle,
  currentPlanPeriodText,
  chatQuotaView,
  quotaResetText,
  orderedCatalog,
  isCurrentCatalogPlan,
  planEyebrow,
  planSubtitle,
  planDescription,
  planFeatures,
  sortedPrices,
  planStartingPrice,
  canPurchasePlan,
  planAccent,
  trialCountdownText,
  trialProgress,
  trialTimeTone,
  startCheckout,
  type CheckoutDeps
} from './billing'
import {
  canonicalPlanId,
  decodePlan,
  encodePlan,
  parsePlanResponse,
  planDisplayName,
  UNKNOWN_PLAN_TITLE
} from './billingPlans'
import type {
  Subscription,
  SubscriptionPlan,
  ChatUsageQuota,
  TrialMetadata,
  UserSubscriptionResponse
} from './omiApi.generated'

type TestSubscription = Omit<Subscription, 'plan'> & { plan?: string }

// billing.ts imports the axios client at module load; the pure helpers under
// test never touch it, so a bare stub is enough to let the module import.
vi.mock('./apiClient', () => ({ omiApi: { get: vi.fn(), post: vi.fn() } }))

const OMI_PRO: SubscriptionPlan = {
  id: 'unlimited_v2',
  title: 'Omi Pro',
  prices: [{ id: 'price_omi_pro_m', title: 'Monthly', price_string: '$29.99/mo' }]
}

const CATALOG: SubscriptionPlan[] = [
  {
    id: 'unlimited',
    title: 'Neo',
    prices: [{ id: 'price_neo_m', title: 'Monthly', price_string: '$14/mo' }]
  },
  {
    id: 'operator',
    title: 'Operator',
    prices: [
      { id: 'price_op_m', title: 'Monthly', price_string: '$49/mo' },
      { id: 'price_op_y', title: 'Annual', price_string: '$490/yr' }
    ]
  },
  {
    id: 'architect',
    title: 'Architect',
    prices: [{ id: 'price_arch_m', title: 'Monthly', price_string: '$99/mo' }]
  }
]

function sub(partial: Partial<TestSubscription>): TestSubscription {
  return { plan: 'basic', status: 'active', cancel_at_period_end: false, ...partial }
}

describe('resolvePlanTitle', () => {
  it('short-circuits to Free (BYOK) for any plan with the byok feature', () => {
    expect(resolvePlanTitle(sub({ plan: 'basic', features: ['byok'] }), CATALOG)).toBe(
      'Free (BYOK)'
    )
    expect(resolvePlanTitle(sub({ plan: 'unlimited', features: ['byok'] }), CATALOG)).toBe(
      'Free (BYOK)'
    )
  })
  it('maps basic to Free', () => {
    expect(resolvePlanTitle(sub({ plan: 'basic' }), CATALOG)).toBe('Free')
  })
  it('maps unlimited to Neo by default', () => {
    expect(
      resolvePlanTitle(sub({ plan: 'unlimited', current_price_id: 'price_neo_m' }), CATALOG)
    ).toBe('Neo')
  })
  it('remaps unlimited to Operator when the price belongs to the Operator catalog plan', () => {
    expect(
      resolvePlanTitle(sub({ plan: 'unlimited', current_price_id: 'price_op_y' }), CATALOG)
    ).toBe('Operator')
  })
  it('maps operator to Operator and architect to Architect', () => {
    expect(resolvePlanTitle(sub({ plan: 'operator' }), CATALOG)).toBe('Operator')
    expect(resolvePlanTitle(sub({ plan: 'architect' }), CATALOG)).toBe('Architect')
  })
  it.each([
    ['plus', 'Plus'],
    ['unlimited_v2', 'Omi Pro'],
    ['pro', 'Architect']
  ] as const)('handles the known wire plan %s', (wirePlan, title) => {
    expect(resolvePlanTitle(sub({ plan: wirePlan }), undefined)).toBe(title)
    expect(hasPaidSubscription(sub({ plan: wirePlan }))).toBe(true)
  })
  it('uses neutral copy and no paid capability for an unknown future plan', () => {
    const future = sub({ plan: 'future_plan_123' })
    expect(resolvePlanTitle(future, CATALOG)).toBe(UNKNOWN_PLAN_TITLE)
    expect(hasPaidSubscription(future)).toBe(false)
    expect(currentPlanSubtitle(future, CATALOG)).toBe('Your plan details are unavailable.')
  })
  it('keeps unknown plans neutral even when a BYOK flag is present', () => {
    expect(resolvePlanTitle(sub({ plan: 'future_plan_123', features: ['byok'] }), CATALOG)).toBe(
      UNKNOWN_PLAN_TITLE
    )
  })
})

describe('lossless plan decoding', () => {
  const FIXTURE_PLANS = [
    'basic',
    'plus',
    'unlimited',
    'unlimited_v2',
    'operator',
    'architect',
    'pro',
    'future_plan_123'
  ] as const

  it.each(FIXTURE_PLANS)('decodes and re-encodes %s without throwing', (wirePlan) => {
    const decoded = decodePlan(wirePlan)
    expect(decoded).toBeDefined()
    expect(encodePlan(decoded)).toBe(wirePlan)
  })
  it('maps the legacy pro alias to Architect for capability decisions', () => {
    expect(canonicalPlanId(decodePlan('pro'))).toBe('architect')
    expect(planDisplayName('pro')).toBe('Architect')
  })
  it('preserves an unknown plan as unknown rather than rewriting it to Basic', () => {
    const decoded = decodePlan('future_plan_123')
    expect(decoded).toEqual({ kind: 'unknown', raw: 'future_plan_123' })
    expect(canonicalPlanId(decoded)).toBeUndefined()
    expect(planDisplayName(decoded)).toBe(UNKNOWN_PLAN_TITLE)
  })
  it('does not classify prototype keys as known plans', () => {
    const decoded = decodePlan('__proto__')
    expect(decoded).toEqual({ kind: 'unknown', raw: '__proto__' })
    expect(canonicalPlanId(decoded)).toBeUndefined()
    expect(planDisplayName(decoded)).toBe(UNKNOWN_PLAN_TITLE)
  })
  it('parses the API response boundary while retaining the future wire value', () => {
    const response = parsePlanResponse({ subscription: { plan: 'future_plan_123' } })
    expect(response.subscription.plan).toBe('future_plan_123')
  })
})

// The Windows-served catalog titles its plans differently from the enum names,
// so the catalog-first rule must show what the user actually bought.
const LIVE_CATALOG: SubscriptionPlan[] = [
  {
    id: 'unlimited',
    title: 'Unlimited Plan',
    prices: [
      { id: 'price_u_m', title: 'Monthly', price_string: '$19.99/month' },
      { id: 'price_u_y', title: 'Annual', price_string: '$199.99/year' }
    ]
  },
  {
    id: 'architect',
    title: 'Omi Pro',
    prices: [{ id: 'price_p_m', title: 'Monthly', price_string: '$199.00/month' }]
  }
]

describe('resolvePlanTitle — catalog-first with the live Windows catalog', () => {
  it('uses the canonical name when a legacy catalog title differs', () => {
    expect(
      resolvePlanTitle(sub({ plan: 'unlimited', current_price_id: 'price_u_m' }), LIVE_CATALOG)
    ).toBe('Neo')
    expect(
      resolvePlanTitle(sub({ plan: 'architect', current_price_id: 'price_p_m' }), LIVE_CATALOG)
    ).toBe('Architect')
  })
  it('falls back to the enum name when the price id is not in the catalog', () => {
    expect(
      resolvePlanTitle(sub({ plan: 'unlimited', current_price_id: 'legacy_price' }), LIVE_CATALOG)
    ).toBe('Neo')
  })
  it('still short-circuits to Free (BYOK) even with a catalog price match', () => {
    expect(
      resolvePlanTitle(
        sub({ plan: 'unlimited', current_price_id: 'price_u_m', features: ['byok'] }),
        LIVE_CATALOG
      )
    ).toBe('Free (BYOK)')
  })
  it('filters the subscriber’s own plan out of the grid even when titles differ from enum names', () => {
    const s = sub({ plan: 'unlimited', current_price_id: 'price_u_m' })
    expect(isCurrentCatalogPlan(LIVE_CATALOG[0], s, LIVE_CATALOG)).toBe(true)
    expect(orderedCatalog(s, [...LIVE_CATALOG, OMI_PRO]).map((p) => p.id)).toEqual(['unlimited_v2'])
  })
})

describe('isCurrentSubscriptionOperator', () => {
  it('is true only when the price belongs to the Operator plan', () => {
    expect(isCurrentSubscriptionOperator(sub({ current_price_id: 'price_op_m' }), CATALOG)).toBe(
      true
    )
    expect(isCurrentSubscriptionOperator(sub({ current_price_id: 'price_neo_m' }), CATALOG)).toBe(
      false
    )
    expect(isCurrentSubscriptionOperator(sub({}), CATALOG)).toBe(false)
    expect(isCurrentSubscriptionOperator(sub({ current_price_id: 'price_op_m' }), undefined)).toBe(
      false
    )
  })
})

describe('canonical plan aliases', () => {
  it('uses the pro alias as Architect for current-plan and purchase decisions', () => {
    const architect = CATALOG.find((plan) => plan.id === 'architect')!
    expect(isCurrentCatalogPlan(architect, sub({ plan: 'pro' }), CATALOG)).toBe(true)
    expect(canPurchasePlan(CATALOG[0], sub({ plan: 'pro' }))).toBe(false)
  })
})

describe('hasPaidSubscription', () => {
  it('treats byok as unpaid even on a paid plan', () => {
    expect(hasPaidSubscription(sub({ plan: 'operator', features: ['byok'] }))).toBe(false)
  })
  it('is false for basic and inactive paid plans', () => {
    expect(hasPaidSubscription(sub({ plan: 'basic' }))).toBe(false)
    expect(hasPaidSubscription(sub({ plan: 'operator', status: 'inactive' }))).toBe(false)
  })
  it('is true for an active paid plan', () => {
    expect(hasPaidSubscription(sub({ plan: 'operator', status: 'active' }))).toBe(true)
  })
})

describe('currentPlanSubtitle', () => {
  it('shows the billing detail for a paid plan', () => {
    expect(
      currentPlanSubtitle(
        sub({ plan: 'operator', status: 'active', current_price_id: 'price_op_m' }),
        CATALOG
      )
    ).toBe('Operator Monthly • $49/mo')
  })
  it('uses the price owner id despite a stale legacy title', () => {
    const catalog = CATALOG.map((p) => ({
      ...p,
      title: p.id === 'architect' ? 'Omi Pro' : p.title
    }))
    expect(
      currentPlanSubtitle(
        sub({ plan: 'architect', status: 'active', current_price_id: 'price_arch_m' }),
        catalog
      )
    ).toBe('Architect Monthly • $99/mo')
  })
  it('shows the free-tier line otherwise', () => {
    expect(currentPlanSubtitle(sub({ plan: 'basic' }), CATALOG)).toBe(
      'You are currently on the free tier.'
    )
  })
})

describe('currentPlanPeriodText', () => {
  const end = Math.floor(new Date('2026-08-01T00:00:00').getTime() / 1000)
  it('says Renews on <date> for an active paid plan', () => {
    const t = currentPlanPeriodText(
      sub({ plan: 'operator', status: 'active', current_period_end: end })
    )
    expect(t).toMatch(/^Renews on /)
    expect(t).toContain('2026')
  })
  it('says Access ends on <date> when cancelling', () => {
    const t = currentPlanPeriodText(
      sub({
        plan: 'operator',
        status: 'active',
        current_period_end: end,
        cancel_at_period_end: true
      })
    )
    expect(t).toMatch(/^Your Operator plan ends /)
    expect(t).toContain('2026')
  })
  it('is empty for a free plan', () => {
    expect(currentPlanPeriodText(sub({ plan: 'basic' }))).toBe('')
  })
  it('is empty when a cancellation is pending and the end date is missing', () => {
    expect(
      currentPlanPeriodText(sub({ plan: 'operator', status: 'active', cancel_at_period_end: true }))
    ).toBe('')
    expect(
      currentPlanPeriodText(
        sub({
          plan: 'operator',
          status: 'active',
          cancel_at_period_end: true,
          current_period_end: 0
        })
      )
    ).toBe('')
  })
})

describe('chatQuotaView', () => {
  const q = (p: Partial<ChatUsageQuota>): ChatUsageQuota => ({
    plan: 'basic',
    plan_type: 'free',
    unit: 'questions',
    used: 0,
    ...p
  })

  it('formats questions as used / limit', () => {
    expect(chatQuotaView(q({ used: 30, limit: 30, percent: 100 })).valueText).toBe('30 / 30')
  })
  it('formats an unlimited question quota with ∞', () => {
    expect(chatQuotaView(q({ used: 12, limit: null })).valueText).toBe('12 / ∞')
  })
  it('formats a cost quota as dollars', () => {
    expect(chatQuotaView(q({ unit: 'cost_usd', used: 2.5, limit: 10 })).valueText).toBe(
      '$2.50 / $10'
    )
  })
  it('describes the quota by unit', () => {
    expect(chatQuotaView(q({ plan: 'Neo' })).description).toBe('Chat questions on Neo plan')
    expect(chatQuotaView(q({ plan: 'Neo', unit: 'cost_usd' })).description).toBe(
      'Chat spend on Neo plan'
    )
  })
  it('warns at 80% and when not allowed', () => {
    expect(chatQuotaView(q({ percent: 79 })).warning).toBe(false)
    expect(chatQuotaView(q({ percent: 80 })).warning).toBe(true)
    expect(chatQuotaView(q({ percent: 10, allowed: false })).warning).toBe(true)
  })
  it('shows the pause text of the top plan alone, without a second reset date', () => {
    const chat_at_cap = {
      title: 'Chat is paused',
      body: 'You’ve reached today’s limit for questions.',
      reset_at: 4102444800,
      reset_line: 'Chat is back tomorrow.'
    }
    const view = chatQuotaView(
      q({ allowed: false, limit: null, reset_at: 4102444800, chat_at_cap })
    )
    expect(view.belowBarWarning).toBe(
      'Chat is paused. You’ve reached today’s limit for questions. Chat is back tomorrow.'
    )
    expect(view.resetAt).toBeNull()
    expect(chatQuotaView(q({ allowed: false, reset_at: 4102444800 })).resetAt).toBe(4102444800)
  })
  it('names the return of Omi Pro itself when the server sends no pause text', () => {
    const pro = { plan: 'Omi Pro', plan_type: 'unlimited_v2', allowed: false }
    const text = "Chat is paused. You've used all the questions included in your plan this month."
    expect(chatQuotaView(q({ ...pro, reset_at: Date.UTC(2027, 0, 1, 12) / 1000 }))).toMatchObject({
      belowBarWarning: `${text} Chat is back on January 1.`,
      resetAt: null
    })
    expect(chatQuotaView(q(pro)).belowBarWarning).toBe(`${text} Chat is back next month.`)
  })
  it('picks the right below-bar caption', () => {
    expect(chatQuotaView(q({ percent: 85, allowed: true })).belowBarWarning).toBe(
      "You're close to your monthly limit."
    )
    expect(chatQuotaView(q({ allowed: false })).belowBarWarning).toBe(
      "You've reached this month's limit. Upgrade your plan or wait until the next reset."
    )
    expect(chatQuotaView(q({ allowed: false }), true).belowBarWarning).toBe(
      "You're past your included limit — extra usage is billed as overage at end of cycle."
    )
    expect(chatQuotaView(q({ percent: 20, allowed: true })).belowBarWarning).toBe('')
  })
})

describe('quotaResetText', () => {
  const now = new Date('2026-07-13T12:00:00')
  const at = (iso: string): number => Math.floor(new Date(iso).getTime() / 1000)
  it('returns empty for no reset time', () => {
    expect(quotaResetText(null, now)).toBe('')
  })
  it('truncates elapsed days (floor), matching Mac', () => {
    // 23h away → 0 days → today
    expect(quotaResetText(at('2026-07-14T11:00:00'), now)).toBe('Resets today')
    // 25h away → 1 day → tomorrow
    expect(quotaResetText(at('2026-07-14T13:00:00'), now)).toBe('Resets tomorrow')
    // ~5.5 days away → floor 5
    expect(quotaResetText(at('2026-07-19T00:00:00'), now)).toBe('Resets in 5 days')
  })
})

describe('plan catalog helpers', () => {
  it('offers only Omi Pro, first, and never a retired tier', () => {
    const plans = [...CATALOG, { id: 'plus', title: 'Plus' }, OMI_PRO]
    expect(orderedCatalog(sub({ plan: 'basic' }), plans).map((p) => p.id)).toEqual(['unlimited_v2'])
  })
  it('keeps a retired subscriber on their own plan and offers them Omi Pro', () => {
    const s = sub({ plan: 'unlimited', current_price_id: 'price_op_m' })
    expect(isCurrentCatalogPlan(CATALOG[1], s, CATALOG)).toBe(true)
    expect(orderedCatalog(s, [...CATALOG, OMI_PRO]).map((p) => p.id)).toEqual(['unlimited_v2'])
  })
  it('drops the Omi Pro card for an Omi Pro subscriber', () => {
    const s = sub({ plan: 'unlimited_v2', current_price_id: 'price_omi_pro_m' })
    expect(orderedCatalog(s, [OMI_PRO])).toEqual([])
  })
  it('uppercases the eyebrow and falls back per plan id', () => {
    expect(planEyebrow({ id: 'unlimited_v2', title: 'X' })).toBe('7-DAY FREE TRIAL')
    expect(planEyebrow({ id: 'unlimited_v2', title: 'X', eyebrow: 'featured' })).toBe('FEATURED')
    expect(planEyebrow({ id: 'operator', title: 'X' })).toBe('PLAN')
  })
  it('falls back subtitle/description/features by plan id and caps features at 4', () => {
    const p: SubscriptionPlan = { id: 'unlimited_v2', title: 'Omi Pro' }
    expect(planSubtitle(p)).toBeTruthy()
    expect(planDescription(p)).toContain('desktop')
    expect(planFeatures(p)).toHaveLength(4)
    expect(planFeatures({ id: 'x', title: 'X', features: ['a', 'b', 'c', 'd', 'e'] })).toEqual([
      'a',
      'b',
      'c',
      'd'
    ])
  })
  it('sorts prices month-first and reads the starting price', () => {
    expect(sortedPrices(CATALOG[1]).map((p) => p.title)).toEqual(['Monthly', 'Annual'])
    expect(planStartingPrice(CATALOG[1])).toBe('$49/mo')
  })
  it('blocks Operator/Architect users from downgrading to Neo', () => {
    expect(canPurchasePlan(CATALOG[0], sub({ plan: 'operator' }))).toBe(false)
    expect(canPurchasePlan(CATALOG[0], sub({ plan: 'basic' }))).toBe(true)
    expect(canPurchasePlan(CATALOG[1], sub({ plan: 'operator' }))).toBe(true)
  })
  it('keeps Architect neutral (no purple) and others green', () => {
    expect(planAccent(CATALOG[2])).toBe('neutral')
    expect(planAccent(CATALOG[1])).toBe('green')
  })
})

describe('trial helpers', () => {
  it('formats the countdown by threshold', () => {
    expect(trialCountdownText(0)).toBe('Expired')
    expect(trialCountdownText(3 * 86400 + 5 * 3600)).toBe('3d 5h remaining')
    expect(trialCountdownText(5 * 3600 + 30 * 60)).toBe('5h 30m remaining')
    expect(trialCountdownText(45 * 60)).toBe('45m remaining')
  })
  it('computes progress and urgency tone', () => {
    const t: TrialMetadata = {
      trial_duration_seconds: 100,
      trial_remaining_seconds: 25,
      trial_started_at: 1
    }
    expect(trialProgress(t)).toBeCloseTo(0.25)
    expect(trialTimeTone(1800)).toBe('amber')
    expect(trialTimeTone(50_000)).toBe('yellow')
    expect(trialTimeTone(200_000)).toBe('green')
  })
})

// ── startCheckout branching ─────────────────────────────────────────────────

function makeDeps(over: Partial<CheckoutDeps> = {}): CheckoutDeps {
  return {
    createCheckoutSession: vi.fn().mockResolvedValue({ url: 'https://checkout.stripe.com/x' }),
    upgradeSubscription: vi.fn().mockResolvedValue({ status: 'ok' }),
    openCheckout: vi.fn().mockResolvedValue('success'),
    fetchSubscription: vi.fn().mockResolvedValue({
      subscription: { current_price_id: 'price_op_m', plan: 'operator', status: 'active' }
    } as UserSubscriptionResponse),
    wait: vi.fn().mockResolvedValue(undefined),
    ...over
  }
}

describe('startCheckout', () => {
  it('a checkout 409 is an existing subscription, an upgrade 409 a pending cancellation', async () => {
    const conflict = Object.assign(new Error('Conflict'), { response: { status: 409 } })
    const checkout = makeDeps({ createCheckoutSession: vi.fn().mockRejectedValue(conflict) })
    expect(
      await startCheckout(
        { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
        checkout
      )
    ).toEqual({ kind: 'existing_subscription' })

    const upgrade = makeDeps({ upgradeSubscription: vi.fn().mockRejectedValue(conflict) })
    expect(
      await startCheckout(
        {
          priceId: 'price_op_m',
          currentSubscription: sub({
            plan: 'unlimited',
            status: 'active',
            cancel_at_period_end: false
          })
        },
        upgrade
      )
    ).toEqual({ kind: 'blocked' })

    const other = Object.assign(new Error('Server'), { response: { status: 500 } })
    await expect(
      startCheckout(
        { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
        makeDeps({ createCheckoutSession: vi.fn().mockRejectedValue(other) })
      )
    ).rejects.toBe(other)
  })

  it('upgrades an active paid sub in place (no browser)', async () => {
    const deps = makeDeps()
    const res = await startCheckout(
      {
        priceId: 'price_op_m',
        currentSubscription: sub({
          plan: 'unlimited',
          status: 'active',
          cancel_at_period_end: false
        })
      },
      deps
    )
    expect(res).toEqual({ kind: 'upgraded' })
    expect(deps.upgradeSubscription).toHaveBeenCalledWith('price_op_m', undefined)
    expect(deps.openCheckout).not.toHaveBeenCalled()
  })

  it('does NOT upgrade in place when the paid sub is scheduled to cancel', async () => {
    const deps = makeDeps()
    await startCheckout(
      {
        priceId: 'price_op_m',
        currentSubscription: sub({
          plan: 'unlimited',
          status: 'active',
          cancel_at_period_end: true,
          current_price_id: 'price_op_m'
        })
      },
      deps
    )
    expect(deps.upgradeSubscription).not.toHaveBeenCalled()
    expect(deps.createCheckoutSession).toHaveBeenCalled()
  })

  it('refuses a different price while cancellation is pending without calling the API', async () => {
    const deps = makeDeps()
    const res = await startCheckout(
      {
        priceId: 'price_op_y',
        currentSubscription: sub({
          plan: 'operator',
          status: 'active',
          cancel_at_period_end: true,
          current_price_id: 'price_op_m'
        })
      },
      deps
    )
    expect(res).toEqual({ kind: 'blocked' })
    expect(deps.createCheckoutSession).not.toHaveBeenCalled()
    expect(deps.upgradeSubscription).not.toHaveBeenCalled()
  })

  it('opens the Stripe URL for a free user and completes on success', async () => {
    const deps = makeDeps()
    const res = await startCheckout(
      { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
      deps
    )
    expect(deps.openCheckout).toHaveBeenCalledWith('https://checkout.stripe.com/x')
    expect(res.kind).toBe('completed')
  })

  it('names the plan and renew date when a cancel-pending subscription is reactivated', async () => {
    const end = Math.floor(new Date('2026-11-03T00:00:00').getTime() / 1000)
    const deps = makeDeps({
      createCheckoutSession: vi
        .fn()
        .mockResolvedValue({ status: 'reactivated', next_billing_date: end })
    })
    const res = await startCheckout(
      {
        priceId: 'price_op_m',
        currentSubscription: sub({
          plan: 'operator',
          status: 'active',
          cancel_at_period_end: true,
          current_price_id: 'price_op_m',
          current_period_end: end
        })
      },
      deps
    )
    expect(res.kind).toBe('reactivated')
    if (res.kind === 'reactivated') {
      expect(res.message).toMatch(/^Your Operator plan will renew on /)
      expect(res.message).toContain('2026')
    }
    expect(deps.openCheckout).not.toHaveBeenCalled()
  })

  it('skips the browser when the session reports reactivated', async () => {
    const deps = makeDeps({
      createCheckoutSession: vi.fn().mockResolvedValue({ status: 'reactivated' })
    })
    const res = await startCheckout(
      { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
      deps
    )
    expect(res).toEqual({ kind: 'reactivated' })
    expect(deps.openCheckout).not.toHaveBeenCalled()
  })

  it('treats a session with no URL as cancelled', async () => {
    const deps = makeDeps({ createCheckoutSession: vi.fn().mockResolvedValue({}) })
    const res = await startCheckout(
      { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
      deps
    )
    expect(res).toEqual({ kind: 'cancelled' })
  })

  it('treats a closed checkout window as cancelled (no poll)', async () => {
    const deps = makeDeps({ openCheckout: vi.fn().mockResolvedValue('closed') })
    const res = await startCheckout(
      { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
      deps
    )
    expect(res).toEqual({ kind: 'cancelled' })
    expect(deps.fetchSubscription).not.toHaveBeenCalled()
  })

  it('polls until the price matches and the plan is paid+active', async () => {
    const fetchSubscription = vi
      .fn()
      .mockResolvedValueOnce({
        subscription: { current_price_id: 'old', plan: 'basic', status: 'active' }
      })
      .mockResolvedValueOnce({
        subscription: { current_price_id: 'price_op_m', plan: 'operator', status: 'active' }
      })
    const deps = makeDeps({ fetchSubscription })
    const res = await startCheckout(
      { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
      deps
    )
    expect(res.kind).toBe('completed')
    expect(fetchSubscription).toHaveBeenCalledTimes(2)
    expect(deps.wait).toHaveBeenCalledTimes(1)
  })

  it('returns refresh_lagging after the attempt cap if the plan never flips', async () => {
    const fetchSubscription = vi.fn().mockResolvedValue({
      subscription: { current_price_id: 'old', plan: 'basic', status: 'active' }
    })
    const deps = makeDeps({ fetchSubscription })
    const res = await startCheckout(
      { priceId: 'price_op_m', currentSubscription: sub({ plan: 'basic' }) },
      deps
    )
    expect(res).toEqual({ kind: 'refresh_lagging' })
    expect(fetchSubscription).toHaveBeenCalledTimes(8)
  })
})

// The shape adapt_plans_for_legacy_client emits: operator + pro dropped, architect
// retitled "Omi Pro", unlimited retitled "Unlimited Plan". This is exactly what the
// bug served the Windows client when the backend didn't recognize its platform.
const LEGACY_CATALOG: SubscriptionPlan[] = [
  { id: 'unlimited', title: 'Unlimited Plan', legacy: false, prices: [] },
  { id: 'architect', title: 'Omi Pro', prices: [] }
]

describe('detectLegacyCatalog', () => {
  it('flags the correct new-shape catalog as NOT legacy', () => {
    expect(detectLegacyCatalog(CATALOG)).toEqual({ legacy: false, reasons: [] })
  })

  it('treats an empty / absent catalog as NOT legacy (nothing served yet)', () => {
    expect(detectLegacyCatalog([])).toEqual({ legacy: false, reasons: [] })
    expect(detectLegacyCatalog(undefined)).toEqual({ legacy: false, reasons: [] })
  })

  it('flags the legacy-adapted catalog by its renamed plans', () => {
    const { legacy, reasons } = detectLegacyCatalog(LEGACY_CATALOG)
    expect(legacy).toBe(true)
    expect(reasons.some((r) => r.includes('Omi Pro') && r.includes('Unlimited Plan'))).toBe(true)
  })

  it('treats the Omi-Pro-only catalog (no Operator) as the expected shape', () => {
    expect(detectLegacyCatalog([OMI_PRO])).toEqual({ legacy: false, reasons: [] })
    expect(detectLegacyCatalog([OMI_PRO, CATALOG[1]])).toEqual({ legacy: false, reasons: [] })
  })
})

describe('reportLegacyCatalog', () => {
  beforeEach(() => resetLegacyCatalogReport())
  afterEach(() => vi.restoreAllMocks())

  it('does not fire the canary for the correct catalog', () => {
    const err = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(reportLegacyCatalog(CATALOG)).toBe(false)
    expect(reportLegacyCatalog([OMI_PRO])).toBe(false)
    expect(err).not.toHaveBeenCalled()
  })

  it('fires a loud, structured console.error for a legacy catalog', () => {
    const err = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(reportLegacyCatalog(LEGACY_CATALOG)).toBe(true)
    expect(err).toHaveBeenCalledTimes(1)
    expect(err.mock.calls[0][0]).toContain('[billing:legacy-catalog]')
  })
})
