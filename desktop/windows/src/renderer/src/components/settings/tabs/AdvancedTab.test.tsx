// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import { AdvancedTab } from './AdvancedTab'
import { SettingsSearchProvider } from '../SettingsSearchProvider'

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

vi.mock('../../../lib/firebase', () => ({
  auth: {
    currentUser: { uid: 'u', getIdToken: async () => 'token' },
    onAuthStateChanged: () => () => {}
  }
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

beforeEach(() => {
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

describe('AdvancedTab memory maintenance', () => {
  const memory = (id: string, content: string, extra: object = {}): object => ({
    id,
    uid: 'u',
    content,
    tags: ['omi-app-index'],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...extra
  })
  const apps = Array.from({ length: 12 }, (_, i) => memory(`app${i}`, `Uses App${i}`))
  const own = [
    memory('typed', 'Uses public transport', { tags: [], manually_added: true }),
    memory('rewritten', 'My sister taught me Photoshop'),
    memory('screen', 'Plans a trip', { tags: ['screen/rewind'] })
  ]
  const serve = (list: object[]): void => {
    omiApiGet.mockImplementation(async (_path: string, o?: { params?: { offset?: number } }) => ({
      data: o?.params?.offset ? [] : list
    }))
  }
  const bulkDelete = vi.fn()

  beforeEach(() => {
    bulkDelete.mockReset().mockResolvedValue({ deleted: 0, failed: 0 })
    Object.assign((globalThis as unknown as { window: { omi: object } }).window.omi, {
      memoriesBulkDelete: bulkDelete,
      onMemoriesDeleteProgress: () => () => {}
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
  })

  it('shows every note it deletes, and deletes nothing the person wrote or the screen taught', async () => {
    serve([...apps, ...own])
    renderTab()
    fireEvent.click(screen.getByText('Analyze memories'))
    const button = await screen.findByText('Delete 12 app/file memories')
    for (let i = 0; i < 12; i++) expect(screen.getByText(`• Uses App${i}`)).toBeTruthy()
    expect(screen.queryByText('• Uses public transport')).toBeNull()
    expect(screen.getByText('3 stay, by tag:')).toBeTruthy()
    fireEvent.click(button)
    await waitFor(() => expect(bulkDelete).toHaveBeenCalledTimes(1))
    expect(bulkDelete.mock.calls[0][0].ids).toEqual(apps.map((m) => (m as { id: string }).id))
  })

  it('leaves a note alone that was changed after Analyze', async () => {
    serve(apps.slice(0, 2))
    renderTab()
    fireEvent.click(screen.getByText('Analyze memories'))
    const button = await screen.findByText('Delete 2 app/file memories')
    serve([apps[0], memory('app1', 'Works on App1 with my team')])
    fireEvent.click(button)
    await waitFor(() => expect(bulkDelete).toHaveBeenCalledTimes(1))
    expect(bulkDelete.mock.calls[0][0].ids).toEqual(['app0'])
  })

  it.each(['cancelled', 'list not readable'])('deletes nothing: %s', async (why) => {
    serve(apps)
    renderTab()
    fireEvent.click(screen.getByText('Analyze memories'))
    const button = await screen.findByText('Delete 12 app/file memories')
    if (why === 'cancelled') vi.mocked(window.confirm).mockReturnValue(false)
    else omiApiGet.mockRejectedValue(new Error('offline'))
    const before = omiApiGet.mock.calls.length
    fireEvent.click(button)
    if (why !== 'cancelled')
      await waitFor(() => expect(omiApiGet.mock.calls.length).toBeGreaterThan(before))
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(bulkDelete).not.toHaveBeenCalled()
  })
})
