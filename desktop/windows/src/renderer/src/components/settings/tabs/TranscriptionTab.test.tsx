// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, cleanup, fireEvent, screen } from '@testing-library/react'
import { TranscriptionTab } from './TranscriptionTab'
import { SettingsSearchProvider } from '../SettingsSearchProvider'
import { getPreferences, onPreferencesChange, setPreferences } from '../../../lib/preferences'

// The tab syncs the chosen language to the backend via the shared helper; stub it
// so the test is hermetic (no firebase/axios/network at import time).
const syncLanguage = vi.fn().mockResolvedValue(undefined)
vi.mock('../../../lib/userProfile', () => ({
  syncLanguage: (...a: unknown[]) => syncLanguage(...a)
}))

const renderTab = (): void => {
  render(
    <SettingsSearchProvider>
      <TranscriptionTab />
    </SettingsSearchProvider>
  )
}

beforeEach(() => {
  localStorage.clear()
  syncLanguage.mockClear()
})
afterEach(cleanup)

describe('TranscriptionTab', () => {
  it('defaults to single-language mode with the language dropdown visible', () => {
    renderTab()
    // Default language is English (not the multi sentinel) → single card selected.
    expect(
      screen.getByRole('radio', { name: /Single language/ }).getAttribute('aria-checked')
    ).toBe('true')
    expect(screen.getByRole('combobox')).toBeTruthy()
  })

  it('changes the single language: persists the preference and syncs the backend', () => {
    renderTab()
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'es' } })
    expect(getPreferences().language).toBe('es')
    expect(syncLanguage).toHaveBeenCalledWith('es')
  })

  it('does not rewrite the language when opening or dismissing the picker', () => {
    setPreferences({ language: 'es' })
    renderTab()
    const dropdown = screen.getByRole('combobox')
    const changed = vi.fn()
    const unsubscribe = onPreferencesChange(changed)
    try {
      fireEvent.click(dropdown)
      fireEvent.keyDown(dropdown, { key: 'Escape' })
    } finally {
      unsubscribe()
    }
    expect(changed).not.toHaveBeenCalled()
    expect(syncLanguage).not.toHaveBeenCalled()
  })

  it.each(['Enter', ' '])('leaves %j to the picker and syncs only the change', (key) => {
    setPreferences({ language: 'es' })
    renderTab()
    const dropdown = screen.getByRole('combobox')
    expect(fireEvent.keyDown(dropdown, { key })).toBe(true)
    fireEvent.change(dropdown, { target: { value: 'pt-BR' } })
    fireEvent.click(dropdown)
    expect(getPreferences().language).toBe('pt-BR')
    expect(syncLanguage.mock.calls).toEqual([['pt-BR']])
  })

  it('syncs each mode switch once and restores the last single language', () => {
    setPreferences({ language: 'es' })
    renderTab()
    const auto = screen.getByRole('radio', { name: /Auto-detect/ })
    const single = screen.getByRole('radio', { name: /Single language/ })
    fireEvent.click(single)
    fireEvent.keyDown(auto, { key: ' ' })
    fireEvent.click(auto)
    fireEvent.keyDown(single, { key: 'Enter' })
    expect(getPreferences().language).toBe('es')
    expect(syncLanguage.mock.calls).toEqual([['multi'], ['es']])
  })

  it('offers Brazilian Portuguese and persists its regional code (#7461)', () => {
    renderTab()
    const dropdown = screen.getByRole('combobox')
    expect(Array.from(dropdown.querySelectorAll('option')).map((o) => o.textContent)).toContain(
      'Portuguese (Brazil)'
    )
    fireEvent.change(dropdown, { target: { value: 'pt-BR' } })
    expect(getPreferences().language).toBe('pt-BR')
    expect(syncLanguage).toHaveBeenCalledWith('pt-BR')
  })

  it('auto-detect maps to the multi sentinel and hides the dropdown', () => {
    renderTab()
    fireEvent.click(screen.getByText('Auto-detect (multi-language)'))
    expect(getPreferences().language).toBe('multi')
    expect(syncLanguage).toHaveBeenCalledWith('multi')
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('toggles the local VAD gate preference (on by default)', () => {
    renderTab()
    const toggle = screen.getByRole('switch', { name: 'Local VAD gate' })
    expect(toggle.getAttribute('aria-checked')).toBe('true')
    fireEvent.click(toggle)
    expect(getPreferences().vadGateEnabled).toBe(false)
  })
})
