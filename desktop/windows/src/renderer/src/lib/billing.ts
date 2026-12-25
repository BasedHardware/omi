import { omiApi } from './apiClient'
import type {
  UserSubscriptionResponse,
  Subscription,
  SubscriptionPlan,
  PricingOption,
  ChatUsageQuota,
  TrialMetadata,
  OverageInfoResponse,
  PaymentCheckoutSessionResponse,
  PaymentUpgradeSubscriptionResponse,
  CustomerPortalSessionResponse
} from './omiApi.generated'
import type { ChatPauseText, CheckoutOutcome } from '../../../shared/types'
import {
  UNKNOWN_PLAN_SUBTITLE,
  canonicalPlanId,
  isPaidPlanValue,
  parsePlanResponse,
  planDisplayName
} from './billingPlans'

/** Generated DTOs describe a closed union; runtime billing values do not. */
export type BillingSubscription = Omit<Subscription, 'plan'> & { plan?: unknown }

// Billing model + logic for the Plan & Usage tab. Ported from the macOS app
// (SettingsContentView+AccountBilling.swift / +BillingHelpers.swift) — same
// resolution rules, copy, and checkout flow — with one mandated deviation: no
// purple (Mac accents Architect purple / Neo+Operator green; here Architect is
// neutral white, the green stays, and the usage bar warns in amber, never purple).

// ── Data layer ──────────────────────────────────────────────────────────────
// axios client auto-injects the Firebase token + X-App-Platform: windows header
// (the backend version-gates the plan catalog on it).

export function fetchSubscription(): Promise<UserSubscriptionResponse> {
  return omiApi.get('/v1/users/me/subscription').then((r) => {
    const data = parsePlanResponse(r.data as UserSubscriptionResponse)
    reportLegacyCatalog(data.available_plans)
    return data
  })
}

export function fetchChatQuota(): Promise<ChatUsageQuota> {
  return omiApi.get('/v1/users/me/usage-quota').then((r) => r.data as ChatUsageQuota)
}

export function fetchTrial(): Promise<TrialMetadata> {
  return omiApi.get('/v1/users/me/trial').then((r) => r.data as TrialMetadata)
}

export function fetchOverageInfo(): Promise<OverageInfoResponse> {
  return omiApi.get('/v1/payments/overage-info').then((r) => r.data as OverageInfoResponse)
}

// ── Legacy-catalog canary ────────────────────────────────────────────────────
// The backend version-gates the plan catalog on X-App-Platform/X-App-Version. If
// it doesn't recognize this client's platform it serves the LEGACY catalog
// (adapt_plans_for_legacy_client in backend/utils/subscription.py), which renames
// Architect to "Omi Pro" and Neo (unlimited) to "Unlimited Plan". The current
// catalog is Omi Pro (unlimited_v2) plus the caller's own plan, so neither the
// "Omi Pro" title nor a missing Operator plan is a legacy signal on its own; only
// a legacy title on the plan id the adapter renames proves the legacy shape.
// We do NOT block rendering (fail-open UX — the catalog still renders), the canary
// just makes the divergence impossible to miss in logs/verification.

// Plan id -> title the legacy adapter gives it. Its presence proves legacy shape.
const LEGACY_PLAN_RENAMES: Readonly<Record<string, string>> = {
  architect: 'Omi Pro',
  unlimited: 'Unlimited Plan'
}

/**
 * Mechanical legacy-shape detection, derived from adapt_plans_for_legacy_client.
 * An empty catalog is NOT legacy (nothing served yet) — only a populated catalog
 * carrying an adapter rename trips it.
 */
export function detectLegacyCatalog(plans: SubscriptionPlan[] | undefined): {
  legacy: boolean
  reasons: string[]
} {
  const renamed = (plans ?? []).filter((p) => LEGACY_PLAN_RENAMES[p.id] === p.title)
  if (renamed.length === 0) return { legacy: false, reasons: [] }
  return {
    legacy: true,
    reasons: [`legacy plan titles present: ${renamed.map((p) => `${p.id}=${p.title}`).join(', ')}`]
  }
}

// Report once per session — this is a config-level divergence (the backend doesn't
// know our platform), not a per-request event, so repeating it is pure noise.
let legacyCatalogReported = false

/** Reset the once-per-session guard (test seam). */
export function resetLegacyCatalogReport(): void {
  legacyCatalogReported = false
}

/**
 * Fire the canary if `plans` is the legacy catalog: a loud, structured
 * console.error (no renderer-side recordFallback exists) plus a one-shot Sentry
 * capture when Sentry is wired. Returns whether the catalog was legacy. Never
 * throws and never blocks rendering. See the section comment for why.
 */
export function reportLegacyCatalog(plans: SubscriptionPlan[] | undefined): boolean {
  const { legacy, reasons } = detectLegacyCatalog(plans)
  if (!legacy) return false
  console.error(
    '[billing:legacy-catalog] Legacy plan catalog served to the Windows desktop client — ' +
      'backend did not recognize this platform/version, so it returned the legacy-adapted ' +
      `catalog. The plan grid is rendering the wrong catalog. Signals: ${reasons.join('; ')}.`,
    { plan_ids: plans?.map((p) => p.id), plan_titles: plans?.map((p) => p.title) }
  )
  if (!legacyCatalogReported) {
    legacyCatalogReported = true
    captureLegacyCatalog(reasons, plans)
  }
  return true
}

// One-shot Sentry capture, gated on a configured DSN exactly like main.tsx's init
// (so dev builds and tests, which have no DSN, never load the SDK). Dynamic import
// keeps the Sentry dependency out of billing.ts's static graph.
function captureLegacyCatalog(reasons: string[], plans: SubscriptionPlan[] | undefined): void {
  if (!import.meta.env.VITE_SENTRY_DSN) return
  void import('@sentry/electron/renderer')
    .then((Sentry) => {
      Sentry.captureMessage('Legacy plan catalog served to Windows desktop client', {
        level: 'error',
        tags: { area: 'billing', signal: 'legacy_catalog', platform: 'windows' },
        extra: {
          reasons,
          plan_ids: (plans ?? []).map((p) => p.id),
          plan_titles: (plans ?? []).map((p) => p.title)
        }
      })
    })
    .catch(() => {})
}

// ── Plan-name resolution (BillingHelpers.currentPlanTitle) ──────────────────

/**
 * Whether the current subscription is really Operator. The backend serializes
 * Operator as plan='unlimited' for old-mobile compatibility; Mac disambiguates
 * by checking whether current_price_id belongs to the catalog plan titled
 * "Operator". (BillingHelpers.isCurrentSubscriptionOperator.)
 */
export function isCurrentSubscriptionOperator(
  sub: Pick<BillingSubscription, 'plan' | 'current_price_id'>,
  availablePlans: SubscriptionPlan[] | undefined
): boolean {
  if (!canonicalPlanId(sub.plan)) return false
  const priceId = sub.current_price_id
  if (!priceId) return false
  return (availablePlans ?? [])
    .filter((p) => p.id === 'operator')
    .some((p) => (p.prices ?? []).some((price) => price.id === priceId))
}

/**
 * Display name for the current subscription. BYOK always wins (checked first,
 * as on Mac). Then CATALOG-FIRST: if the current price belongs to a catalog
 * plan, show THAT plan's title — the exact name the user bought and sees in the
 * grid (the Windows catalog titles plans "Unlimited Plan"/"Omi Pro", so the
 * enum names would mismatch). This price-id match also subsumes Mac's
 * Operator-as-unlimited disambiguation. Fall back to the Mac enum names only
 * when there's no catalog match (empty catalog / legacy price id).
 */
export function resolvePlanTitle(
  sub: Pick<BillingSubscription, 'plan' | 'current_price_id' | 'features'>,
  availablePlans: SubscriptionPlan[] | undefined
): string {
  const planId = canonicalPlanId(sub.plan)
  if (!planId) return planDisplayName(sub.plan)
  if ((sub.features ?? []).includes('byok')) return 'Free (BYOK)'
  const owning = owningCatalogPlan(sub, availablePlans)
  if (owning) return planDisplayName(owning.id)
  return planDisplayName(planId)
}

/** BillingHelpers.hasPaidSubscription — BYOK is never "paid". */
export function hasPaidSubscription(
  sub: Pick<BillingSubscription, 'plan' | 'status' | 'features'>
): boolean {
  if ((sub.features ?? []).includes('byok')) return false
  return isPaidPlanValue(sub.plan) && sub.status === 'active'
}

/** The catalog plan that owns the current price (for the billing-detail subtitle). */
function owningCatalogPlan(
  sub: Pick<BillingSubscription, 'current_price_id'>,
  availablePlans: SubscriptionPlan[] | undefined
): SubscriptionPlan | undefined {
  const priceId = sub.current_price_id
  if (!priceId) return undefined
  return (availablePlans ?? []).find((p) => (p.prices ?? []).some((price) => price.id === priceId))
}

/**
 * Current-plan card subtitle (BillingHelpers.currentPlanSubtitle): the paid
 * billing detail ("<plan> <interval> • <price>") when resolvable, else a plain
 * paid/free line.
 */
export function currentPlanSubtitle(
  sub: BillingSubscription,
  availablePlans: SubscriptionPlan[] | undefined
): string {
  if (!canonicalPlanId(sub.plan)) return UNKNOWN_PLAN_SUBTITLE
  const paid = hasPaidSubscription(sub)
  if (paid && sub.current_price_id) {
    const plan = owningCatalogPlan(sub, availablePlans)
    const price = (plan?.prices ?? []).find((p) => p.id === sub.current_price_id)
    if (plan && price) return `${planDisplayName(plan.id)} ${price.title} • ${price.price_string}`
  }
  return paid ? 'Your paid plan is active.' : 'You are currently on the free tier.'
}

/**
 * "Renews on <date>" / "Access ends on <date>" for paid plans with a period end
 * (BillingHelpers.currentPlanPeriodText). Medium date style, no time.
 */
export function currentPlanPeriodText(sub: BillingSubscription): string {
  if (!hasPaidSubscription(sub) || !sub.current_period_end) return ''
  const date = formatMediumDate(sub.current_period_end)
  if (sub.cancel_at_period_end) {
    return `Your ${planDisplayName(sub.plan)} plan ends ${date}.`
  }
  return `Renews on ${date}`
}

export function formatMediumDate(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return ''
  return new Date(epochSeconds * 1000).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}

// ── Chat usage / quota (AccountBilling chat-usage card) ─────────────────────

export const QUOTA_WARNING_PERCENT = 80

export type QuotaView = {
  /** "30 / 30", "$2.50 / $10", "999 / ∞". */
  valueText: string
  /** "Chat questions on <plan> plan" / "Chat spend on <plan> plan". */
  description: string
  /** 0–1, clamped, for the bar width. */
  fraction: number
  percent: number
  allowed: boolean
  resetAt: number | null
  /** Bar/warning tint on: !allowed, or percent ≥ 80 (Mac uses purple; we use amber). */
  warning: boolean
  /** Below-bar caption when limited/near-limit, or '' when fine. */
  belowBarWarning: string
}

function formatUsageValue(quota: ChatUsageQuota): string {
  if (quota.unit === 'cost_usd') {
    const limit = quota.limit == null ? '—' : `$${quota.limit.toFixed(0)}`
    return `$${(quota.used ?? 0).toFixed(2)} / ${limit}`
  }
  const limit = quota.limit == null ? '∞' : String(Math.round(quota.limit))
  return `${Math.round(quota.used ?? 0)} / ${limit}`
}

/** Omi Pro, the plan with nothing above it. */
export const TOP_PLAN_ID = 'unlimited_v2'

/** What the top plan reads at its limit, or undefined while there is a higher plan to offer. The
 *  caller decides whether the limit is reached. The words are the server's; ours stand in when this
 *  PC counts to the limit before the server has said so (same text as Mac's `topPlanPause`). */
export function chatPauseText(quota: ChatUsageQuota | null): ChatPauseText | undefined {
  const pause = quota?.chat_at_cap
  if (pause) {
    if (pause.upgrade_label) return undefined
    return { title: pause.title, detail: `${pause.body} ${pause.reset_line}` }
  }
  if (quota?.plan_type !== TOP_PLAN_ID) return undefined
  const back = quota.reset_at
    ? `on ${new Date(quota.reset_at * 1000).toLocaleDateString('en-US', { month: 'long', day: 'numeric' })}`
    : 'next month'
  return {
    title: 'Chat is paused',
    detail: `You've used all the questions included in your plan this month. Chat is back ${back}.`
  }
}

/** Derive the chat-usage card view model. `isOveragePlan` picks the overage
 *  variant of the limit-reached caption. */
export function chatQuotaView(quota: ChatUsageQuota, isOveragePlan = false): QuotaView {
  const percent = quota.percent ?? 0
  const allowed = quota.allowed ?? true
  const warning = !allowed || percent >= QUOTA_WARNING_PERCENT
  const pause = allowed ? undefined : chatPauseText(quota)
  let belowBarWarning = ''
  if (pause) {
    belowBarWarning = `${pause.title}. ${pause.detail}`
  } else if (!allowed) {
    belowBarWarning = isOveragePlan
      ? "You're past your included limit — extra usage is billed as overage at end of cycle."
      : "You've reached this month's limit. Upgrade your plan or wait until the next reset."
  } else if (percent >= QUOTA_WARNING_PERCENT) {
    belowBarWarning = "You're close to your monthly limit."
  }
  return {
    valueText: formatUsageValue(quota),
    description:
      quota.unit === 'cost_usd'
        ? `Chat spend on ${quota.plan} plan`
        : `Chat questions on ${quota.plan} plan`,
    fraction: Math.max(0, Math.min(1, percent / 100)),
    percent,
    allowed,
    // The pause text names its own return, and the day count here can contradict it.
    resetAt: pause ? null : (quota.reset_at ?? null),
    warning,
    belowBarWarning
  }
}

/**
 * "Resets today/tomorrow/in N days" (BillingHelpers.chatUsageQuotaResetText).
 * Day count is Int-truncated elapsed days (floor), matching Mac exactly.
 */
export function quotaResetText(resetAtSeconds: number | null, now: Date = new Date()): string {
  if (!resetAtSeconds) return ''
  const days = Math.max(0, Math.floor((resetAtSeconds * 1000 - now.getTime()) / 86_400_000))
  if (days <= 0) return 'Resets today'
  if (days === 1) return 'Resets tomorrow'
  return `Resets in ${days} days`
}

// ── Plan catalog (AccountBilling plan grid) ─────────────────────────────────

// Omi Pro (unlimited_v2) is the only plan sold. Retired tiers are never offered
// in the grid; a subscriber still sees and manages their own retired plan on the
// current-plan card.
const RETIRED_PLAN_IDS: ReadonlySet<string> = new Set([
  'plus',
  'unlimited',
  'operator',
  'architect'
])

// Omi Pro first. Unknown ids sort last.
const PLAN_ORDER: Record<string, number> = { unlimited_v2: 0 }

/** True if this catalog plan is the one the user is currently on (operator↔
 *  unlimited aliasing + current-price ownership). */
export function isCurrentCatalogPlan(
  plan: SubscriptionPlan,
  sub: Pick<BillingSubscription, 'plan' | 'current_price_id'>,
  availablePlans: SubscriptionPlan[] | undefined
): boolean {
  if (!canonicalPlanId(sub.plan)) return false
  if (sub.current_price_id && (plan.prices ?? []).some((p) => p.id === sub.current_price_id)) {
    return true
  }
  const operator = isCurrentSubscriptionOperator(sub, availablePlans)
  const planId = canonicalPlanId(sub.plan)
  const effectivePlanId = planId === 'unlimited' && operator ? 'operator' : planId
  return plan.id === effectivePlanId
}

/** Order the catalog (Omi Pro first, unknown last, stable) and drop retired
 *  tiers and the plan the user is already on. */
export function orderedCatalog(
  sub: Pick<BillingSubscription, 'plan' | 'current_price_id'>,
  availablePlans: SubscriptionPlan[] | undefined
): SubscriptionPlan[] {
  return (availablePlans ?? [])
    .filter((p) => !RETIRED_PLAN_IDS.has(p.id))
    .filter((p) => !isCurrentCatalogPlan(p, sub, availablePlans))
    .map((p, i) => ({ p, i }))
    .sort((a, b) => {
      const oa = PLAN_ORDER[a.p.id] ?? 99
      const ob = PLAN_ORDER[b.p.id] ?? 99
      return oa - ob || a.i - b.i
    })
    .map(({ p }) => p)
}

// Single edit point for the Omi Pro price quoted in the deprecation-banner
// fallback (used only when the API omits `deprecation_message`).
export const OMI_PRO_DEPRECATION_FALLBACK_PRICE = '$29.99/mo'

// Per-plan-id fallbacks (BillingHelpers planEyebrow/planSubtitle/planDescription/
// fallback features), used only when the catalog omits the field.
const PLAN_FALLBACKS: Record<
  string,
  { eyebrow: string; subtitle: string; description: string; features: string[] }
> = {
  unlimited_v2: {
    eyebrow: '7-day free trial',
    subtitle: 'Everything in Omi',
    description: 'The full Omi experience on desktop, mobile and web.',
    features: [
      'Unlimited listening and transcription',
      'Unlimited memories and insights',
      'Omi desktop app included',
      'Shared with mobile and web'
    ]
  }
}

export function planEyebrow(plan: SubscriptionPlan): string {
  return (plan.eyebrow ?? PLAN_FALLBACKS[plan.id]?.eyebrow ?? 'Plan').toUpperCase()
}
export function planSubtitle(plan: SubscriptionPlan): string {
  return plan.subtitle ?? PLAN_FALLBACKS[plan.id]?.subtitle ?? ''
}
export function planDescription(plan: SubscriptionPlan): string {
  return plan.description ?? PLAN_FALLBACKS[plan.id]?.description ?? ''
}
export function planFeatures(plan: SubscriptionPlan): string[] {
  const feats =
    plan.features && plan.features.length > 0
      ? plan.features
      : (PLAN_FALLBACKS[plan.id]?.features ?? [])
  return feats.slice(0, 4)
}

/** Prices sorted month-first (BillingHelpers.sortedPrices): the interval whose
 *  title/id doesn't mention "year" comes first. */
export function sortedPrices(plan: SubscriptionPlan): PricingOption[] {
  const isYearly = (p: PricingOption): boolean => /year|annual/i.test(`${p.title} ${p.id}`)
  return (plan.prices ?? []).slice().sort((a, b) => Number(isYearly(a)) - Number(isYearly(b)))
}

/** "starting price" summary: the monthly (or first) price string. */
export function planStartingPrice(plan: SubscriptionPlan): string {
  return sortedPrices(plan)[0]?.price_string ?? ''
}

/**
 * Whether the user may purchase this plan. Mac blocks an Architect/Operator user
 * from "downgrading" to unlimited (Neo) via the grid (canPurchase=false).
 */
export function canPurchasePlan(
  plan: SubscriptionPlan,
  sub: Pick<BillingSubscription, 'plan'>
): boolean {
  const currentPlanId = canonicalPlanId(sub.plan)
  if (plan.id === 'unlimited' && (currentPlanId === 'architect' || currentPlanId === 'operator'))
    return false
  return true
}

/** Architect stays neutral (Mac purple → white per INV-UI-1); others green. */
export function planAccent(plan: SubscriptionPlan): 'neutral' | 'green' {
  return plan.id === 'architect' ? 'neutral' : 'green'
}

// ── Trial (AccountBilling trial card) ────────────────────────────────────────

export function isTrialActive(trial: TrialMetadata): boolean {
  return !trial.trial_expired && trial.trial_started_at != null
}

/** BillingHelpers.trialCountdownText — d/h/m thresholds. */
export function trialCountdownText(remainingSeconds: number): string {
  if (remainingSeconds <= 0) return 'Expired'
  const hours = Math.floor(remainingSeconds / 3600)
  if (hours >= 24) {
    const days = Math.floor(hours / 24)
    return `${days}d ${hours % 24}h remaining`
  }
  if (hours > 0) {
    const minutes = Math.floor((remainingSeconds % 3600) / 60)
    return `${hours}h ${minutes}m remaining`
  }
  return `${Math.floor(remainingSeconds / 60)}m remaining`
}

/** 0–1 progress through the trial. */
export function trialProgress(trial: TrialMetadata): number {
  const total = trial.trial_duration_seconds ?? 0
  if (total <= 0) return 0
  return Math.max(0, Math.min(1, (trial.trial_remaining_seconds ?? 0) / total))
}

/** Trial urgency tone: amber ≤1h (Mac warning), yellow ≤24h, else green. */
export function trialTimeTone(remainingSeconds: number): 'amber' | 'yellow' | 'green' {
  if (remainingSeconds <= 3600) return 'amber'
  if (remainingSeconds <= 86_400) return 'yellow'
  return 'green'
}

// ── Checkout orchestration (BillingHelpers.startCheckout) ───────────────────

export const RESUBSCRIBE_FIRST = 'Resubscribe first to change plans.'
export const EXISTING_SUBSCRIPTION =
  'You already have a subscription. Manage your existing subscription instead of starting a new checkout.'

function isConflict(e: unknown): boolean {
  return (e as { response?: { status?: number } } | null)?.response?.status === 409
}

export type StartCheckoutResult =
  | { kind: 'upgraded' }
  | { kind: 'reactivated'; message?: string }
  | { kind: 'blocked' }
  | { kind: 'existing_subscription' }
  | { kind: 'completed' }
  | { kind: 'refresh_lagging' }
  | { kind: 'cancelled' }

export type CheckoutDeps = {
  createCheckoutSession: (
    priceId: string,
    promotionCode?: string
  ) => Promise<PaymentCheckoutSessionResponse>
  upgradeSubscription: (
    priceId: string,
    promotionCode?: string
  ) => Promise<PaymentUpgradeSubscriptionResponse>
  openCheckout: (url: string) => Promise<CheckoutOutcome>
  fetchSubscription: () => Promise<UserSubscriptionResponse>
  wait: (ms: number) => Promise<void>
}

const POLL_ATTEMPTS = 8
const POLL_INTERVAL_MS = 1000

/**
 * Drive a purchase for `priceId`. macOS parity (BillingHelpers.startCheckout):
 *  - Active paid sub NOT scheduled to cancel → upgrade in place (no browser).
 *  - Else create a checkout session; 'reactivated' means the sub was un-cancelled
 *    (no browser); otherwise open the Stripe URL in the in-app window.
 *  - On success, poll the subscription (8 × 1s, fixed) until current_price_id
 *    matches AND the plan is a paid active plan. If it never catches up, return
 *    'refresh_lagging' so the caller can show the "catching up" message.
 */
export async function startCheckout(
  args: { priceId: string; promotionCode?: string; currentSubscription: BillingSubscription },
  deps: CheckoutDeps
): Promise<StartCheckoutResult> {
  const { priceId, promotionCode, currentSubscription: sub } = args

  if (sub.cancel_at_period_end) {
    const current = sub.current_price_id
    if (!current || priceId !== current) return { kind: 'blocked' }
  }

  const upgradeInPlace = hasPaidSubscription(sub) && sub.cancel_at_period_end === false
  // The two routes use 409 for different refusals: upgrade means a pending
  // cancellation, checkout means the account already has a subscription.
  if (upgradeInPlace) {
    try {
      await deps.upgradeSubscription(priceId, promotionCode)
    } catch (e) {
      if (isConflict(e)) return { kind: 'blocked' }
      throw e
    }
    return { kind: 'upgraded' }
  }

  let session: PaymentCheckoutSessionResponse
  try {
    session = await deps.createCheckoutSession(priceId, promotionCode)
  } catch (e) {
    if (isConflict(e)) return { kind: 'existing_subscription' }
    throw e
  }
  if (session.status === 'reactivated') {
    const seconds = session.next_billing_date ?? sub.current_period_end
    const date = formatMediumDate(seconds)
    return {
      kind: 'reactivated',
      ...(date ? { message: `Your ${planDisplayName(sub.plan)} plan will renew on ${date}.` } : {})
    }
  }
  if (!session.url) return { kind: 'cancelled' }

  const outcome = await deps.openCheckout(session.url)
  if (outcome !== 'success') return { kind: 'cancelled' }

  for (let attempt = 0; attempt < POLL_ATTEMPTS; attempt++) {
    const fresh = await deps.fetchSubscription()
    const s = fresh.subscription
    const matched = s.current_price_id === priceId
    const paidActive = hasPaidSubscription(s)
    if (matched && paidActive) return { kind: 'completed' }
    if (attempt < POLL_ATTEMPTS - 1) await deps.wait(POLL_INTERVAL_MS)
  }
  return { kind: 'refresh_lagging' }
}

// ── API-bound checkout deps (tests inject fakes instead) ────────────────────

export function createCheckoutSession(
  priceId: string,
  promotionCode?: string
): Promise<PaymentCheckoutSessionResponse> {
  return omiApi
    .post('/v1/payments/checkout-session', {
      price_id: priceId,
      ...(promotionCode ? { promotion_code: promotionCode } : {})
    })
    .then((r) => r.data as PaymentCheckoutSessionResponse)
}

export function upgradeSubscription(
  priceId: string,
  promotionCode?: string
): Promise<PaymentUpgradeSubscriptionResponse> {
  return omiApi
    .post('/v1/payments/upgrade-subscription', {
      price_id: priceId,
      ...(promotionCode ? { promotion_code: promotionCode } : {})
    })
    .then((r) => parsePlanResponse(r.data as PaymentUpgradeSubscriptionResponse))
}

/** Open the Stripe customer portal in the system browser (Mac parity). */
export function openCustomerPortal(): Promise<void> {
  return omiApi
    .post('/v1/payments/customer-portal')
    .then((r) => (r.data as CustomerPortalSessionResponse).url)
    .then((url) => {
      if (url) void window.omi.openExternalUrl(url)
    })
}
