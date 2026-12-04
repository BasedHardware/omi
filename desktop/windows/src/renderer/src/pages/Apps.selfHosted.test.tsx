// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, cleanup, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

// A self-hosted build (VITE_SELF_HOSTED=1) has no marketplace backend: the Apps
// page must show one honest empty state and never fetch (no retry loop).

const getMock = vi.fn()
vi.mock('../lib/apiClient', () => ({ omiApi: { get: (...a: unknown[]) => getMock(...a) } }))
vi.mock('../lib/toast', () => ({ toast: vi.fn() }))

beforeEach(() => {
  vi.stubEnv('VITE_SELF_HOSTED', '1')
  getMock.mockReset()
  localStorage.clear()
})
afterEach(() => {
  cleanup()
  vi.resetModules()
  vi.unstubAllEnvs()
})

async function renderApps(): Promise<void> {
  const { Apps } = await import('./Apps')
  render(
    <MemoryRouter>
      <Apps />
    </MemoryRouter>
  )
}

describe('Apps — self-hosted build', () => {
  it('shows the unavailable empty state and never fetches the catalog', async () => {
    await renderApps()

    expect(screen.getByText('App marketplace unavailable')).toBeTruthy()
    expect(screen.getByText('The app marketplace is not available on this build.')).toBeTruthy()
    // No fetch loop and no retry affordance — the surface is gone, not failing.
    expect(getMock).not.toHaveBeenCalled()
    expect(screen.queryByText('Try again later')).toBeNull()
    expect(screen.queryByText('Retry')).toBeNull()
  })
})
