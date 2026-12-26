// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { act, render, cleanup, fireEvent, screen, waitFor } from '@testing-library/react'

const { auth, announce } = vi.hoisted(() => {
  const listeners = new Set<(user: unknown) => void>()
  const auth = { currentUser: null as { uid: string } | null }
  return {
    // GoogleCalendarSelectionPanel asks Firebase itself.
    auth: Object.assign(auth, { listeners, onAuthStateChanged: () => () => {} }),
    announce: () => listeners.forEach((fn) => fn(auth.currentUser))
  }
})
vi.mock('../../../lib/firebase', () => ({
  auth,
  onAuthStateChanged: (_: unknown, fn: (user: unknown) => void) => {
    auth.listeners.add(fn)
    return () => auth.listeners.delete(fn)
  }
}))

import { AdvancedTab } from './AdvancedTab'
import { reconcileAccountForSignIn } from '../../../lib/authTeardown'
import { SettingsSearchProvider } from '../SettingsSearchProvider'
import * as toasts from '../../../lib/toast'

// AdvancedTab drives the shared axios `omiApi` instance directly (not the
// generated fetch client) — see apiClient.ts. Stub it so the import-batching
// fix is exercised without a live backend.
const omiApiGet = vi.fn()
const omiApiPost = vi.fn()

vi.mock('../../../lib/apiClient', () => ({
  omiApi: {
    get: (...args: unknown[]) => omiApiGet(...args),
    post: (...args: unknown[]) => omiApiPost(...args),
    patch: vi.fn(),
    delete: vi.fn()
  },
  desktopApi: { get: vi.fn(), post: vi.fn() }
}))

// extractMemories hits an LLM over desktopApi — stub it directly so the test
// controls exactly which "extracted" list feeds the import step.
const extractMemories = vi.fn()
vi.mock('../../../lib/memoryExtract', () => ({
  extractMemories: (...args: unknown[]) => extractMemories(...args)
}))

// Not under test here — avoid touching the real local-KG pipeline.
vi.mock('../../../lib/kgSynthesis', () => ({ buildLocalGraph: vi.fn() }))

const renderTab = (): void => {
  render(
    <SettingsSearchProvider>
      <AdvancedTab />
    </SettingsSearchProvider>
  )
}

const signIn = async (uid: string): Promise<void> => {
  auth.currentUser = { uid }
  await reconcileAccountForSignIn(uid)
}

beforeEach(async () => {
  await signIn('A')
  omiApiGet.mockReset().mockResolvedValue({ data: [] })
  omiApiPost.mockReset()
  extractMemories.mockReset()
  ;(globalThis as unknown as { window: { omi: unknown } }).window.omi = {
    indexFilesStatus: vi.fn().mockResolvedValue(null),
    kgStatus: vi.fn().mockResolvedValue(null),
    memoryImportParse: vi.fn().mockResolvedValue([]),
    memoryExportObsidian: vi.fn(),
    memoryExportFile: vi.fn(),
    memoryExportNotion: vi.fn(),
    // AdvancedTab now embeds the BYOK "Developer API Keys" subsection, which
    // reads stored keys on mount (and would enroll/clear on interaction).
    byokGetAll: vi.fn().mockResolvedValue({}),
    byokValidatedProviders: vi.fn().mockResolvedValue([]),
    byokSet: vi.fn().mockResolvedValue(undefined),
    byokClearAll: vi.fn().mockResolvedValue(undefined),
    byokEnroll: vi.fn().mockResolvedValue({ active: false, results: {} }),
    // AdvancedTab embeds the AI profile subsection, which reads the cloud
    // profile on mount.
    aiProfileGet: vi.fn().mockResolvedValue({ ok: true, value: null }),
    aiProfileRefresh: vi.fn(),
    aiProfileEdit: vi.fn(),
    aiProfileDelete: vi.fn(),
    // SettingsSearchProvider mounts every settings tab (incl. IntegrationsTab) to
    // index its text; with the Gmail-session flag now ON by default, that tab's
    // mount effect reads the session status. Stub it so the effect resolves cleanly.
    gmailSessionStatus: vi.fn().mockResolvedValue({ connected: false })
  }
})

afterEach(cleanup)

describe('AdvancedTab memory import batching (C8)', () => {
  it('chunks a 250-item import into 3 sequential POST /v3/memories/batch calls of 100/100/50', async () => {
    const items = Array.from({ length: 250 }, (_, i) => `Fact number ${i}`)
    extractMemories.mockResolvedValue({ memories: items, profile: '' })
    omiApiPost.mockResolvedValue({ data: { created_count: 100, memories: [] } })

    renderTab()

    fireEvent.change(screen.getByPlaceholderText(/Paste the assistant/), {
      target: { value: 'a pasted export' }
    })
    fireEvent.click(screen.getByText('Extract memories'))

    const importButton = await screen.findByText('Import 250 memories')
    fireEvent.click(importButton)

    await waitFor(() => expect(omiApiPost).toHaveBeenCalledTimes(3))

    // Every call hits the batch endpoint, never the one-memory-per-POST path.
    for (const call of omiApiPost.mock.calls) {
      expect(call[0]).toBe('/v3/memories/batch')
    }
    expect(omiApiPost.mock.calls[0][1].memories).toHaveLength(100)
    expect(omiApiPost.mock.calls[1][1].memories).toHaveLength(100)
    expect(omiApiPost.mock.calls[2][1].memories).toHaveLength(50)
    // Payload shape matches BatchMemoriesRequest: { memories: [{ content }] }.
    expect(omiApiPost.mock.calls[0][1].memories[0]).toEqual({ content: 'Fact number 0' })
  })

  it('never calls the single-memory POST /v3/memories endpoint during import', async () => {
    const items = Array.from({ length: 5 }, (_, i) => `Fact ${i}`)
    extractMemories.mockResolvedValue({ memories: items, profile: '' })
    omiApiPost.mockResolvedValue({ data: { created_count: 5, memories: [] } })

    renderTab()
    fireEvent.change(screen.getByPlaceholderText(/Paste the assistant/), {
      target: { value: 'a pasted export' }
    })
    fireEvent.click(screen.getByText('Extract memories'))

    const importButton = await screen.findByText('Import 5 memories')
    fireEvent.click(importButton)

    await waitFor(() => expect(omiApiPost).toHaveBeenCalledTimes(1))
    expect(omiApiPost).not.toHaveBeenCalledWith('/v3/memories', expect.anything())
  })
})

describe('AdvancedTab — what was pasted belongs to one account', () => {
  const dump = (): HTMLTextAreaElement => screen.getByPlaceholderText(/Paste the assistant/)
  const token = (): HTMLInputElement => screen.getByPlaceholderText(/Notion integration token/)
  const paste = (value: string): void => void fireEvent.change(dump(), { target: { value } })
  async function extract(count: number): Promise<HTMLElement> {
    const items = Array.from({ length: count }, (_, i) => `Fact ${i}`)
    extractMemories.mockResolvedValue({ memories: items, profile: 'About A' })
    renderTab()
    paste('a pasted export')
    fireEvent.click(screen.getByText('Extract memories'))
    return screen.findByText(`Import ${count} memories`)
  }

  it('sends no further part of an import once another account is there', async () => {
    const button = await extract(250)
    omiApiPost.mockImplementation(async (_path, _body, o: { __canSend: () => boolean }) => {
      expect(o.__canSend()).toBe(true)
      auth.currentUser = { uid: 'B' }
      expect(o.__canSend()).toBe(false)
      return { data: { created_count: 100 } }
    })
    omiApiGet.mockClear()
    const toast = vi.spyOn(toasts, 'toast')
    await act(async () => void fireEvent.click(button))
    expect(omiApiPost).toHaveBeenCalledTimes(1)
    expect(omiApiGet).not.toHaveBeenCalled()
    expect(toast).not.toHaveBeenCalled()
    toast.mockRestore()
  })

  it('imports nothing when the other sign-in is not announced yet', async () => {
    const button = await extract(2)
    await act(() => signIn('B'))
    await act(async () => void fireEvent.click(button))
    expect(omiApiPost).not.toHaveBeenCalled()
    expect(dump().value).toBe('')
    expect(screen.queryByText('About A')).toBeNull()
    // What B pastes is B's.
    paste('for B')
    expect(dump().value).toBe('for B')
  })

  it('empties every field when the account changes', async () => {
    await extract(2)
    fireEvent.change(token(), { target: { value: 'secret_a' } })
    fireEvent.change(screen.getByPlaceholderText('Parent page ID'), { target: { value: 'page' } })
    auth.currentUser = { uid: 'B' }
    act(announce)
    expect(dump().value).toBe('')
    expect(token().value).toBe('')
    expect((screen.getByPlaceholderText('Parent page ID') as HTMLInputElement).value).toBe('')
    expect(screen.queryByText('Import 2 memories')).toBeNull()
  })

  it('shows nothing of an extraction that ends after the account changed', async () => {
    let answer = (_: unknown): void => {}
    extractMemories.mockReturnValue(new Promise((r) => (answer = r)))
    renderTab()
    paste('a pasted export')
    fireEvent.click(screen.getByText('Extract memories'))
    auth.currentUser = { uid: 'B' }
    act(announce)
    await act(async () => answer({ memories: ['Fact of A'], profile: 'About A' }))
    expect(screen.queryByText(/Fact of A|About A/)).toBeNull()
  })
})
