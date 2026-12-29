// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('../components/recording/LiveNotesPanel', () => ({ LiveNotesPanel: () => null }))
vi.mock('../lib/omiListenClient', () => ({ startOmiListen: vi.fn() }))

import { LiveConversation } from './LiveConversation'
import { liveConversation } from '../lib/liveConversation'

afterEach(() => {
  cleanup()
  liveConversation.reset()
})

it('says the monthly limit was reached instead of blaming the microphone', () => {
  render(
    <MemoryRouter>
      <LiveConversation />
    </MemoryRouter>
  )
  act(() =>
    liveConversation.setStatus('error', 'Omi transcription stopped: Omi free quota exhausted')
  )
  expect(screen.queryByText('Microphone unavailable')).toBeNull()
  expect(screen.queryByText(/Privacy → Microphone/)).toBeNull()
  expect(screen.getAllByText('Monthly limit reached').length).toBeGreaterThan(0)
  expect(screen.getByText(/hit your monthly limit/)).toBeTruthy()

  act(() => liveConversation.setStatus('error', 'Permission denied'))
  expect(screen.getAllByText('Microphone unavailable').length).toBeGreaterThan(0)
})
