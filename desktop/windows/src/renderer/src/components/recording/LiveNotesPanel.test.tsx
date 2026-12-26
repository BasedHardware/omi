// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

vi.mock('../../lib/analytics', () => ({ trackEvent: vi.fn() }))
vi.mock('../../lib/geminiClient', () => ({ generate: vi.fn() }))
const toastSpy = vi.hoisted(() => vi.fn())
vi.mock('../../lib/toast', () => ({ toast: toastSpy }))

import { LiveNotesPanel } from './LiveNotesPanel'

const omi = {
  createTranscriptionSession: vi.fn(async () => {}),
  createLiveNote: vi.fn(async () => {}),
  updateLiveNote: vi.fn(async () => {})
}

beforeEach(() => {
  ;(window as unknown as { omi: unknown }).omi = omi
  Element.prototype.scrollIntoView = vi.fn()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('keeps what was typed when a note cannot be stored', async () => {
  render(<LiveNotesPanel />)
  const box = screen.getByPlaceholderText('Add a note…') as HTMLInputElement

  omi.createLiveNote.mockRejectedValueOnce(new Error('disk full'))
  fireEvent.change(box, { target: { value: 'call the plumber' } })
  fireEvent.keyDown(box, { key: 'Enter' })
  await waitFor(() => expect(omi.createLiveNote).toHaveBeenCalledTimes(1))
  await waitFor(() => expect(box.value).toBe('call the plumber'))
  expect(toastSpy).toHaveBeenCalledTimes(1)

  fireEvent.keyDown(box, { key: 'Enter' })
  await screen.findByText('call the plumber')
  expect(box.value).toBe('')

  // Same for an edit: the editor stays open with the new words.
  omi.updateLiveNote.mockRejectedValueOnce(new Error('disk full'))
  fireEvent.click(screen.getByTitle('Edit'))
  fireEvent.change(screen.getByDisplayValue('call the plumber'), {
    target: { value: 'call the plumber at 9' }
  })
  fireEvent.click(screen.getByTitle('Save'))
  await waitFor(() => expect(toastSpy).toHaveBeenCalledTimes(2))
  expect(screen.getByDisplayValue('call the plumber at 9')).toBeTruthy()

  fireEvent.click(screen.getByTitle('Save'))
  await screen.findByText('call the plumber at 9')
})
