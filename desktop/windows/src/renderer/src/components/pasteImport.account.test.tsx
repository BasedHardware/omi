// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// The two other places a memory export can be pasted. What A pasted is imported for A only,
// also while the next sign-in is not announced yet.
const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  post: vi.fn(),
  get: vi.fn(async () => ({ data: [] })),
  extract: vi.fn()
}))
vi.mock('../lib/firebase', () => ({ auth: h.auth, onAuthStateChanged: () => () => {} }))
vi.mock('../lib/apiClient', () => ({
  omiApi: { get: h.get, post: h.post },
  desktopApi: { post: vi.fn() }
}))
vi.mock('../lib/memoryExtract', async (original) => ({
  ...(await original<object>()),
  extractMemories: h.extract
}))

import { reconcileAccountForSignIn } from '../lib/authTeardown'
import { getImportedCounts } from '../lib/onboardingImportCounts'
import { PasteImportConnector } from './home/hub/connections/PasteImportConnector'
import { DataSourcesStep } from './onboarding/DataSourcesStep'

const signIn = async (uid: string): Promise<void> => {
  h.auth.currentUser = { uid }
  await reconcileAccountForSignIn(uid)
}
const box = (): HTMLTextAreaElement => screen.getByPlaceholderText(/Paste ChatGPT/)
const click = (name: string | RegExp): Promise<void> =>
  act(async () => void fireEvent.click(screen.getAllByText(name)[0]))
const twoParts = { memories: Array.from({ length: 150 }, (_, i) => `Fact ${i}`), profile: '' }

beforeEach(async () => {
  localStorage.clear()
  h.post.mockReset().mockResolvedValue({ data: { created_count: 100 } })
  h.extract.mockReset().mockResolvedValue(twoParts)
  window.omi = {
    indexFilesStatus: async () => null,
    memoryImportParse: async () => []
  } as unknown as typeof window.omi
  await signIn('A')
})
afterEach(cleanup)

const places = {
  'the connections panel': async (): Promise<string> => {
    render(<PasteImportConnector source="chatgpt" />)
    await click('Connect')
    fireEvent.change(box(), { target: { value: 'export of A' } })
    await click('Extract memories')
    return 'Import 150'
  },
  onboarding: async (): Promise<string> => {
    render(<DataSourcesStep stepIndex={1} totalSteps={2} onContinue={vi.fn()} onSkip={vi.fn()} />)
    // Calendar, ChatGPT and Claude each have one.
    await act(async () => void fireEvent.click(screen.getAllByText('Connect')[1]))
    fireEvent.change(box(), { target: { value: 'export of A' } })
    return 'Import ChatGPT'
  }
}

describe.each(Object.entries(places))('a memory export pasted in %s', (_name, paste) => {
  it('is imported whole while the account stays', async () => {
    const button = await paste()
    await click(button)
    expect(h.post).toHaveBeenCalledTimes(2)
  })

  it('is not imported, and leaves the field, once another account is there', async () => {
    const button = await paste()
    await act(() => signIn('B'))
    await click(button)
    expect(h.post).not.toHaveBeenCalled()
    expect(box().value).toBe('')
  })

  it('ends after the part that was on its way when the account changed', async () => {
    const button = await paste()
    h.post.mockImplementation(async () => {
      h.auth.currentUser = { uid: 'B' }
      return { data: { created_count: 100 } }
    })
    h.get.mockClear()
    await click(button)
    expect(h.post).toHaveBeenCalledTimes(1)
    expect(h.get).not.toHaveBeenCalled()
    expect(getImportedCounts('A').chatgpt).toBe(0)
  })
})
