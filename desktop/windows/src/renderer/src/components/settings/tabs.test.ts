import { describe, it, expect, vi, afterEach } from 'vitest'
import { getSettingsTabs } from './tabs'

// The private-build .env sets VITE_SELF_HOSTED=1; stub explicitly so both
// variants are deterministic regardless of the developer's env.
afterEach(() => vi.unstubAllEnvs())

describe('getSettingsTabs — VITE_SELF_HOSTED', () => {
  it('includes plan-usage when the flag is unset', () => {
    vi.stubEnv('VITE_SELF_HOSTED', '')
    expect(getSettingsTabs().map((t) => t.id)).toContain('plan-usage')
  })

  it('hides plan-usage when the flag is set', () => {
    vi.stubEnv('VITE_SELF_HOSTED', '1')
    const ids = getSettingsTabs().map((t) => t.id)
    expect(ids).not.toContain('plan-usage')
    // Everything else (including the always-local tabs) stays.
    expect(ids).toEqual([
      'general',
      'memories',
      'agents',
      'transcription',
      'rewind',
      'notifications',
      'privacy',
      'account',
      'shortcuts',
      'advanced',
      'about'
    ])
  })
})
