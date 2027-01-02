// @vitest-environment jsdom
import { it, expect } from 'vitest'
import { clearUserScopedPreferences, getPreferences, setPreferences } from './preferences'

it('retentionMode defaults to dry-run', () => {
  expect(getPreferences().retentionMode ?? 'dry-run').toBe('dry-run')
})

it('retentionMode round-trips', () => {
  setPreferences({ retentionMode: 'live' })
  expect(getPreferences().retentionMode).toBe('live')
})

it('the next account does not inherit permission to delete, but keeps the safe choices', () => {
  setPreferences({ retentionMode: 'live' })
  clearUserScopedPreferences()
  expect(getPreferences().retentionMode ?? 'dry-run').toBe('dry-run')
  setPreferences({ retentionMode: 'off' })
  clearUserScopedPreferences()
  expect(getPreferences().retentionMode).toBe('off')
})
