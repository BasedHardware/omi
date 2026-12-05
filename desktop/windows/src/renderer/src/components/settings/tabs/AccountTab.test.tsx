// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, cleanup, screen, waitFor } from '@testing-library/react'
import { AccountTab } from './AccountTab'
import { SettingsSearchProvider } from '../SettingsSearchProvider'

// The Account tab falls back to the ID token's claims for accounts minted
// without profile fields (e.g. the self-hosted Auth Emulator user), so the
// "Signed in" row shows the real identity instead of "(not signed in)".

const authMock = vi.hoisted(() => ({
  // Mutable per test: the module-level `auth` object is shared by reference.
  currentUser: null as null | {
    email: string | null
    displayName: string | null
    getIdTokenResult: ReturnType<typeof vi.fn>
  }
}))
vi.mock('../../../lib/firebase', () => ({ auth: authMock, signOutUser: vi.fn() }))
vi.mock('../../../lib/userProfile', () => ({ setDisplayName: vi.fn() }))

beforeEach(() => {
  authMock.currentUser = null
  localStorage.clear()
})
afterEach(cleanup)

const renderTab = (): void => {
  render(
    <SettingsSearchProvider>
      <AccountTab />
    </SettingsSearchProvider>
  )
}

describe('AccountTab — identity from ID-token claims', () => {
  it('shows the claims email/name when currentUser has neither', async () => {
    authMock.currentUser = {
      email: null,
      displayName: null,
      getIdTokenResult: vi.fn().mockResolvedValue({
        claims: { name: 'Luis', email: 'luis@local' }
      })
    }
    renderTab()

    await waitFor(() => expect(screen.getByText('luis@local')).toBeTruthy())
    expect(screen.queryByText('(not signed in)')).toBeNull()
    // The name claim seeds the profile input's placeholder.
    expect(screen.getByPlaceholderText('Luis')).toBeTruthy()
  })

  it('prefers the profile fields and never reads claims when they exist', () => {
    authMock.currentUser = {
      email: 'real@example.com',
      displayName: 'Real Name',
      getIdTokenResult: vi.fn()
    }
    renderTab()

    expect(screen.getByText('real@example.com')).toBeTruthy()
    expect(authMock.currentUser.getIdTokenResult).not.toHaveBeenCalled()
  })

  it('stays at "(not signed in)" when there is no user and no claims', () => {
    renderTab()
    expect(screen.getByText('(not signed in)')).toBeTruthy()
  })
})
