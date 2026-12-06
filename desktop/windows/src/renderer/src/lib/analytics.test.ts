import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('./firebase', () => ({ auth: { currentUser: { uid: 'user-123' } } }))

const TEST_KEY = 'phc_test_key'

// POSTHOG_KEY is read at module load, so each scenario stubs the env var and
// re-imports to exercise the value the build actually baked in.
async function importAnalytics(key: string): Promise<typeof import('./analytics')> {
  vi.stubEnv('VITE_POSTHOG_KEY', key)
  vi.resetModules()
  return import('./analytics')
}

describe('analytics capture contract', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllEnvs()
  })

  it('sends PostHog identity and Windows enrichment inside properties', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response())
    const { trackEvent } = await importAnalytics(TEST_KEY)

    trackEvent('App Launched', { feature: 'voice' })

    expect(fetchMock).toHaveBeenCalledOnce()
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('https://us.i.posthog.com/i/v0/e/')
    expect(JSON.parse(init?.body as string)).toEqual({
      api_key: TEST_KEY,
      event: 'App Launched',
      distinct_id: 'user-123',
      properties: {
        feature: 'voice',
        $lib: 'omi-windows',
        $os: 'Windows',
        platform: 'windows'
      }
    })
  })

  // A blank VITE_POSTHOG_KEY must disable analytics outright — it once fell
  // back to Omi's production key, leaking a private build's events to PostHog.
  it('makes tracking a no-op that never fetches when VITE_POSTHOG_KEY is blank', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response())
    const { trackEvent, trackHowDidYouHear } = await importAnalytics('')

    trackEvent('App Launched')
    trackHowDidYouHear('Friend')

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it.each(['index.html', 'capture.html', 'glow.html', 'insight-toast.html'])(
    'allows PostHog capture from %s',
    (entry) => {
      const html = readFileSync(resolve(__dirname, '../../', entry), 'utf8')
      expect(html).toMatch(/connect-src[\s\S]*https:\/\/us\.i\.posthog\.com[\s\S]*;/)
    }
  )

  // A VITE_POSTHOG_HOST override used to be honoured here, which sent capture to
  // an origin the renderer CSP does not allow. Assert the runtime behaviour, not
  // the source text: a set override must not reach fetch.
  it('ignores a VITE_POSTHOG_HOST override and posts to the CSP-allowed origin', async () => {
    vi.stubEnv('VITE_POSTHOG_HOST', 'https://not-in-csp.example.com')
    const { trackEvent: trackWithOverride } = await importAnalytics(TEST_KEY)
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response())

    trackWithOverride('App Launched')

    expect(fetchMock.mock.calls[0][0]).toBe('https://us.i.posthog.com/i/v0/e/')
  })

  it('collapses plan and interval aliases onto the closed funnel vocabulary', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response())
    const { trackPaywallOpened, trackUpgradePlanSelected } = await importAnalytics(TEST_KEY)

    trackPaywallOpened('Usage Page Plan Sheet', 'pro')
    trackUpgradePlanSelected('free', 'Annual', 'windows_billing')
    trackUpgradePlanSelected('plus', 'Plus Yearly Monthly', 'windows_settings_view')

    const bodies = fetchMock.mock.calls.map((call) =>
      JSON.parse(String((call[1] as RequestInit).body))
    )
    expect(bodies.map((body: { event: string }) => body.event)).toEqual([
      'Paywall Opened',
      'Upgrade Plan Selected',
      'Upgrade Plan Selected'
    ])
    expect(bodies[0].properties).toMatchObject({ source: 'unknown', current_plan: 'unknown' })
    expect(bodies[1].properties).toMatchObject({
      plan: 'basic',
      billing_interval: 'year',
      source: 'windows_billing'
    })
    expect(bodies[2].properties).toMatchObject({
      plan: 'plus',
      billing_interval: 'year',
      source: 'windows_settings_view'
    })
  })
})
