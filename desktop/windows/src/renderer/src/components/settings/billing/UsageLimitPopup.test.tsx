// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

const trackPaywallOpened = vi.hoisted(() => vi.fn())
vi.mock('../../../lib/analytics', () => ({ trackPaywallOpened }))
vi.mock('../../../lib/byokKeys', () => ({ hasTranscriptionByokCached: () => false }))

import { showUsageLimit, __resetUsageLimitSession } from '../../../lib/usageLimit'
import { UsageLimitPopup } from './UsageLimitPopup'

afterEach(() => {
  cleanup()
  act(() => __resetUsageLimitSession())
  trackPaywallOpened.mockClear()
})

const open = (...limit: Parameters<typeof showUsageLimit>): void => {
  render(
    <MemoryRouter>
      <UsageLimitPopup />
    </MemoryRouter>
  )
  act(() => showUsageLimit(...limit))
}

describe('UsageLimitPopup', () => {
  it('names the pause and offers no upgrade when there is no higher plan', () => {
    open('chat', { title: 'Chat is paused', detail: 'Chat is back tomorrow.' })
    expect(screen.getByRole('heading').textContent).toBe('Chat is paused')
    expect(screen.getByText('Chat is back tomorrow.')).toBeTruthy()
    expect(document.body.textContent?.toLowerCase()).not.toContain('upgrade')
    expect(screen.getByRole('button', { name: 'Bring your own keys' })).toBeTruthy()
    expect(trackPaywallOpened).not.toHaveBeenCalled()
  })

  it('still offers the upgrade to everyone else', () => {
    open('chat')
    expect(screen.getByRole('heading').textContent).toBe("You've hit your monthly limit")
    expect(screen.getByRole('button', { name: 'Upgrade' })).toBeTruthy()
    expect(trackPaywallOpened).toHaveBeenCalledTimes(1)
  })

  it('counts one opening however often a send is refused while it is open', () => {
    open('chat')
    act(() => showUsageLimit('chat'))
    act(() => showUsageLimit('chat'))
    expect(trackPaywallOpened).toHaveBeenCalledTimes(1)
  })
})
