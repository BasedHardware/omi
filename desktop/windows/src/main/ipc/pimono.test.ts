// pimono:setSession handler — the seam that wires the control-plane owner to the
// signed-in user, HOST-DERIVED and SIGNATURE-VERIFIED from the relayed Firebase
// ID token.
//
// This is the regression suite for the cross-account data-sharing fix: the owner
// keys every kernel session/surface row (surfaceSession.ts), and before this
// wiring it stayed the shared DEFAULT_LOCAL_OWNER_ID constant for every account —
// so two accounts under one Windows profile collided on the same rows. The owner
// must now come from the token's VERIFIED `sub` (not a renderer-asserted field, and
// not a mere decode a forged unsigned token could spoof), switch per account, and
// reset to the default on sign-out.
//
// The verifier (auth/firebaseIdToken.ts) is MOCKED here so this suite tests the
// WIRING — verify-result → owner — decoupled from the crypto, which has its own
// hermetic suite (auth/firebaseIdToken.test.ts). The kernel's heavy collaborators
// are mocked too (same pattern as controlPlane.pimono.test.ts); the owner functions
// under test are the REAL ones.

import { mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const dir = mkdtempSync(join(tmpdir(), 'omi-pimono-ipc-'))
const handlers = new Map<string, (event: unknown, ...args: unknown[]) => unknown>()

vi.mock('electron', () => ({
  app: { getPath: (): string => dir },
  ipcMain: {
    handle: (channel: string, fn: (event: unknown, ...args: unknown[]) => unknown): void => {
      handlers.set(channel, fn)
    }
  },
  BrowserWindow: { getAllWindows: (): unknown[] => [] },
  webContents: { getAllWebContents: (): unknown[] => [] }
}))
vi.mock('../agentKernel/store', () => ({ SqliteAgentStore: class {} }))
vi.mock('../agentKernel/kernel', () => ({ AgentRuntimeKernel: class {} }))
vi.mock('../agentKernel/controlMcpBridge', () => ({
  AgentControlMcpBridge: class {
    start = vi.fn(() => Promise.resolve())
    close = vi.fn(() => Promise.resolve())
    register = vi.fn(() => ({ pipePath: 'p', token: 't' }))
  }
}))
vi.mock('../agentKernel/toolRelayBridge', () => ({
  AgentToolRelayBridge: class {
    start = vi.fn(() => Promise.resolve())
    close = vi.fn(() => Promise.resolve())
  }
}))
vi.mock('../codingAgent/piMono', () => ({
  PiMonoAdapter: vi.fn(function (this: Record<string, unknown>) {
    this.updateAuthToken = vi.fn(() => Promise.resolve(true))
    this.updateByokEnv = vi.fn(() => Promise.resolve(true))
    this.revokeAndStop = vi.fn(() => Promise.resolve())
  }),
  PiMonoRuntimeAdapter: vi.fn(function (this: Record<string, unknown>) {
    this.adapterId = 'pi-mono'
  })
}))
// The token verifier: mocked so the wiring test controls "genuine vs forged"
// without real crypto/cert fetches. Its own suite proves it rejects bad tokens.
const requestFreshSessionMock = vi.hoisted(() =>
  vi.fn<() => Promise<{ token: string; desktopApiBase?: string } | null>>(async () => null)
)
vi.mock('../assistants/core/session', () => ({
  requestFreshSession: requestFreshSessionMock
}))
vi.mock('../auth/firebaseIdToken', () => ({
  verifyFirebaseIdToken: vi.fn(() => Promise.resolve(null))
}))
vi.mock('@electron-toolkit/utils', () => ({ is: { dev: false } }))
vi.mock('../assistants/core/notify', () => ({ notifyProactive: vi.fn() }))

import { registerPiMonoHandlers } from './pimono'
import { verifyFirebaseIdToken } from '../auth/firebaseIdToken'
import {
  controlPlaneOwnerId,
  hasKnownControlPlaneOwner,
  resetControlPlaneForTests
} from '../agentKernel/controlPlane'
import { DEFAULT_LOCAL_OWNER_ID } from '../agentKernel/controlTools'
import {
  __resetPiMonoSessionForTests,
  __setByokKeyStoreForTests,
  ensureFreshPiMonoSession
} from '../codingAgent/piMonoSession'
import {
  getAssistantSettingsOwner,
  registerAssistantSettingsHandlers,
  _resetAssistantSettingsForTests
} from './assistantSettings'
import { _resetForTests as _resetAppSettingsForTests } from '../appSettings'
import type { AssistantSettingsView } from '../../shared/types'
import type { ByokKeyStore } from '../agentKernel/byokStore'

const verify = vi.mocked(verifyFirebaseIdToken)
const noByok = { getAllKeys: () => ({}) } as unknown as ByokKeyStore

async function setSession(payload: unknown): Promise<void> {
  const handler = handlers.get('pimono:setSession')
  if (!handler) throw new Error('pimono:setSession was not registered')
  await handler({}, payload)
}

const base = 'https://api.omi.me'

afterAll(() => rmSync(dir, { recursive: true, force: true }))

beforeEach(() => {
  handlers.clear()
  verify.mockReset()
  verify.mockResolvedValue(null)
  requestFreshSessionMock.mockReset()
  requestFreshSessionMock.mockResolvedValue(null)
  _resetAppSettingsForTests()
  rmSync(join(dir, 'app-settings.json'), { force: true })
  resetControlPlaneForTests()
  __resetPiMonoSessionForTests()
  __setByokKeyStoreForTests(noByok)
  _resetAssistantSettingsForTests()
  registerPiMonoHandlers()
  registerAssistantSettingsHandlers()
})

afterEach(() => {
  resetControlPlaneForTests()
  __resetPiMonoSessionForTests()
  _resetAssistantSettingsForTests()
})

describe('pimono:setSession — control-plane owner wiring', () => {
  it('starts at the default constant with no known owner before any relay', () => {
    expect(controlPlaneOwnerId()).toBe(DEFAULT_LOCAL_OWNER_ID)
    expect(hasKnownControlPlaneOwner()).toBe(false)
  })

  it('sets the owner to the uid the verifier returns for a genuine token', async () => {
    verify.mockResolvedValue('uid-A')
    await setSession({ token: 'genuine-A', desktopApiBase: base })
    expect(verify).toHaveBeenCalledWith('genuine-A')
    expect(controlPlaneOwnerId()).toBe('uid-A')
    expect(hasKnownControlPlaneOwner()).toBe(true)
  })

  it('resets the owner to the default on sign-out (null session)', async () => {
    verify.mockResolvedValue('uid-A')
    await setSession({ token: 'genuine-A', desktopApiBase: base })
    await setSession(null)
    expect(controlPlaneOwnerId()).toBe(DEFAULT_LOCAL_OWNER_ID)
    expect(hasKnownControlPlaneOwner()).toBe(false)
  })

  it('switches the owner when a second account signs in — no stale first-account owner', async () => {
    // The account-switch case the fix exists for: signing out A then in as B must
    // scope subsequent kernel work to B, never A and never the shared constant.
    verify.mockResolvedValue('account-A')
    await setSession({ token: 'genuine-A', desktopApiBase: base })
    expect(controlPlaneOwnerId()).toBe('account-A')
    await setSession(null)
    verify.mockResolvedValue('account-B')
    await setSession({ token: 'genuine-B', desktopApiBase: base })
    expect(controlPlaneOwnerId()).toBe('account-B')
  })

  it('does not restore an old verified owner after a newer account finishes signing in', async () => {
    let finish = (_uid: string | null): void => {
      throw new Error('verification not started')
    }
    verify.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const old = setSession({ token: 'old-A', desktopApiBase: base })
    verify.mockResolvedValueOnce('account-B')
    await setSession({ token: 'new-B', desktopApiBase: base })
    finish('account-A')
    await old
    expect(controlPlaneOwnerId()).toBe('account-B')
    expect(getAssistantSettingsOwner()).toBe('account-B')
  })

  it('does not restore an owner when verification finishes after sign-out', async () => {
    let finish = (_uid: string | null): void => {
      throw new Error('verification not started')
    }
    verify.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const old = setSession({ token: 'old-A', desktopApiBase: base })
    await setSession(null)
    finish('account-A')
    await old
    expect(hasKnownControlPlaneOwner()).toBe(false)
    expect(getAssistantSettingsOwner()).toBeNull()
  })

  it('ignores a failed old verification after same-account reauthentication', async () => {
    let finish = (_uid: string | null): void => {
      throw new Error('verification not started')
    }
    verify.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const old = setSession({ token: 'old-A', desktopApiBase: base })
    verify.mockResolvedValueOnce('account-A')
    await setSession({ token: 'fresh-A', desktopApiBase: base })
    finish(null)
    await old
    expect(controlPlaneOwnerId()).toBe('account-A')
    expect(getAssistantSettingsOwner()).toBe('account-A')
  })

  it('keeps the previous verified owner active during a same-account token refresh', async () => {
    const tokenFor = (sub: string, jti: string): string =>
      `h.${Buffer.from(JSON.stringify({ sub, jti })).toString('base64url')}.s`
    verify.mockResolvedValueOnce('account-A')
    await setSession({ token: tokenFor('account-A', '1'), desktopApiBase: base })
    expect(controlPlaneOwnerId()).toBe('account-A')
    expect(getAssistantSettingsOwner()).toBe('account-A')

    let finish = (_uid: string | null): void => {
      throw new Error('verification not started')
    }
    verify.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const refreshing = setSession({ token: tokenFor('account-A', '2'), desktopApiBase: base })
    // Owner must never fall back to default or null while re-verifying the same account.
    expect(hasKnownControlPlaneOwner()).toBe(true)
    expect(controlPlaneOwnerId()).toBe('account-A')
    expect(getAssistantSettingsOwner()).toBe('account-A')

    const setSettingsHandler = handlers.get('assistants:setSettings')
    if (!setSettingsHandler) throw new Error('assistants:setSettings was not registered')
    const duringRefresh = setSettingsHandler(
      {},
      { memoryEnabled: true },
      'account-A'
    ) as AssistantSettingsView
    expect(duringRefresh.memoryEnabled).toBe(true)

    finish('account-A')
    await refreshing
    expect(controlPlaneOwnerId()).toBe('account-A')
    expect(getAssistantSettingsOwner()).toBe('account-A')
  })

  it('keeps verified ownership when ensureFreshPiMonoSession replaces the session object at spawn', async () => {
    const tokenFor = (sub: string, jti: string): string =>
      `h.${Buffer.from(JSON.stringify({ sub, jti })).toString('base64url')}.s`
    let finish = (_uid: string | null): void => {
      throw new Error('verification not started')
    }
    verify.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const initialToken = tokenFor('account-A', 'initial')
    const pulledToken = tokenFor('account-A', 'spawn-pull')
    requestFreshSessionMock.mockResolvedValueOnce({ token: pulledToken, desktopApiBase: base })

    const relay = setSession({ token: initialToken, desktopApiBase: base })
    // Simulate a concurrent pi-mono spawn replacing the session wrapper object in place.
    const refreshed = await ensureFreshPiMonoSession()
    expect(refreshed?.token).toBe(pulledToken)

    finish('account-A')
    await relay
    expect(hasKnownControlPlaneOwner()).toBe(true)
    expect(controlPlaneOwnerId()).toBe('account-A')
    expect(getAssistantSettingsOwner()).toBe('account-A')
  })

  it('revokes the previous control-plane owner while a replacement credential is being verified', async () => {
    verify.mockResolvedValueOnce('account-A')
    await setSession({ token: 'current-A', desktopApiBase: base })
    let finish = (_uid: string | null): void => {
      throw new Error('verification not started')
    }
    verify.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const pending = setSession({ token: 'candidate-B', desktopApiBase: base })
    expect(hasKnownControlPlaneOwner()).toBe(false)
    expect(getAssistantSettingsOwner()).toBeNull()
    finish('account-B')
    await pending
  })

  it('is host-authoritative — a FORGED token the verifier rejects falls back to default, not a leaked owner', async () => {
    // A valid session SHAPE with a token the verifier rejects (bad sig / unsigned /
    // wrong alg / expired / wrong aud-iss): verify → null, so the owner stays the
    // default constant. hasKnownControlPlaneOwner() is false, which the cold-start
    // gate uses to refuse — fail closed, never key rows under a forged owner. This
    // is the core of the access-control fix.
    verify.mockResolvedValue(null)
    await setSession({ token: 'forged-victim-uid', desktopApiBase: base })
    expect(verify).toHaveBeenCalledWith('forged-victim-uid')
    expect(controlPlaneOwnerId()).toBe(DEFAULT_LOCAL_OWNER_ID)
    expect(hasKnownControlPlaneOwner()).toBe(false)
  })

  it('does not even attempt verification for an invalid (coerced-to-null) session payload', async () => {
    await setSession({ token: '', desktopApiBase: base }) // coerces to null → cleared
    expect(verify).not.toHaveBeenCalled()
    expect(controlPlaneOwnerId()).toBe(DEFAULT_LOCAL_OWNER_ID)
  })

  it('does not bind assistant settings to claims from a rejected token', async () => {
    const token = `h.${Buffer.from(JSON.stringify({ uid: 'victim' })).toString('base64url')}.s`
    verify.mockResolvedValue(null)
    await setSession({ token, desktopApiBase: base })
    expect(getAssistantSettingsOwner()).toBeNull()
  })

  it('binds assistant settings owner on session relay and protects against mismatched writes', async () => {
    const fakeToken = `h.${Buffer.from(JSON.stringify({ user_id: 'account-A', sub: 'account-A' })).toString('base64url')}.s`
    verify.mockResolvedValue('account-A')

    await setSession({ token: fakeToken, desktopApiBase: base })
    expect(getAssistantSettingsOwner()).toBe('account-A')

    const setSettingsHandler = handlers.get('assistants:setSettings')
    if (!setSettingsHandler) throw new Error('assistants:setSettings was not registered')

    // Stale write from previous user is dropped
    const staleResult = setSettingsHandler(
      {},
      { memoryEnabled: true },
      'account-old'
    ) as AssistantSettingsView
    expect(staleResult.memoryEnabled).toBe(false)

    // Matching owner write succeeds
    const validResult = setSettingsHandler(
      {},
      { memoryEnabled: true },
      'account-A'
    ) as AssistantSettingsView
    expect(validResult.memoryEnabled).toBe(true)

    // Sign out clears the owner
    await setSession(null)
    expect(getAssistantSettingsOwner()).toBeNull()
  })
})
