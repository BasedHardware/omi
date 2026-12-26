// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest'

// Mock only the network boundary (apiClient); the real extractMemories / heuristic
// dedup / batched-import logic runs, so this exercises the shipped orchestration
// rather than a re-declared copy of it.
const { omiPost } = vi.hoisted(() => ({ omiPost: vi.fn() }))
vi.mock('./apiClient', () => ({
  omiApi: { post: omiPost }
}))

import {
  extractPasteMemories,
  importPasteMemories,
  MAX_HEURISTIC_IMPORT_ITEMS
} from './pasteImport'

function extractReply(obj: unknown): { data: unknown } {
  return { data: obj }
}

beforeEach(() => {
  omiPost.mockReset()
  ;(window as unknown as { omi: Record<string, unknown> }).omi = {
    memoryImportParse: vi.fn()
  }
})

describe('extractPasteMemories — AI path', () => {
  it('returns the synthesized memories + profile with via=ai', async () => {
    omiPost.mockResolvedValue(
      extractReply({ memories: ['Likes tea', 'Lives in NY'], profile: 'A summary.' })
    )
    const r = await extractPasteMemories('log', 'chatgpt', [])
    expect(r.via).toBe('ai')
    expect(r.memories).toEqual(['Likes tea', 'Lives in NY'])
    expect(r.profile).toBe('A summary.')
    expect(omiPost).toHaveBeenCalledWith(
      '/v1/memories/extract',
      expect.objectContaining({ text_source: 'chatgpt' }),
      expect.objectContaining({ timeout: 60_000 })
    )
    // The heuristic parser must NOT have been consulted on the AI happy path.
    expect(
      (window as unknown as { omi: { memoryImportParse: ReturnType<typeof vi.fn> } }).omi
        .memoryImportParse
    ).not.toHaveBeenCalled()
  })

  it('drops memories already present (exact-match dedup)', async () => {
    omiPost.mockResolvedValue(extractReply({ memories: ['Likes tea', 'Likes Tea!'], profile: '' }))
    const r = await extractPasteMemories('log', 'claude', ['likes tea'])
    expect(r.memories).toEqual([]) // both normalize to an existing memory
  })
})

describe('extractPasteMemories — heuristic fallback', () => {
  it('falls back to the line split when the AI call throws, deduping existing', async () => {
    omiPost.mockRejectedValue(new Error('gateway down'))
    ;(
      window as unknown as { omi: { memoryImportParse: ReturnType<typeof vi.fn> } }
    ).omi.memoryImportParse.mockResolvedValue(['Fact one', 'Fact two', 'Fact one'])
    const r = await extractPasteMemories('a\nb', 'chatgpt', ['fact two'])
    if (r.via !== 'heuristic') throw new Error('expected heuristic fallback')
    expect(r.fallbackReason).toBe('gateway down')
    // 'Fact two' is filtered (existing); the parser's raw list is passed through as-is
    // otherwise (no within-list dedup — that's the parser's job).
    expect(r.memories).toEqual(['Fact one', 'Fact one'])
    expect(r.truncated).toBe(false)
  })

  it('caps the heuristic list at MAX_HEURISTIC_IMPORT_ITEMS and reports the pre-cap total', async () => {
    omiPost.mockRejectedValue(new Error('boom'))
    const many = Array.from({ length: MAX_HEURISTIC_IMPORT_ITEMS + 25 }, (_, i) => `fact ${i}`)
    ;(
      window as unknown as { omi: { memoryImportParse: ReturnType<typeof vi.fn> } }
    ).omi.memoryImportParse.mockResolvedValue(many)
    const r = await extractPasteMemories('x', 'chatgpt', [])
    if (r.via !== 'heuristic') throw new Error('expected heuristic fallback')
    expect(r.truncated).toBe(true)
    expect(r.memories).toHaveLength(MAX_HEURISTIC_IMPORT_ITEMS)
    expect(r.totalBeforeCap).toBe(MAX_HEURISTIC_IMPORT_ITEMS + 25)
  })
})

describe('importPasteMemories', () => {
  it('batches to /v3/memories/batch and tallies created_count', async () => {
    omiPost.mockResolvedValue({ data: { created_count: 3 } })
    const r = await importPasteMemories(['a', 'b', 'c'], () => true)
    expect(omiPost).toHaveBeenCalledWith(
      '/v3/memories/batch',
      { memories: [{ content: 'a' }, { content: 'b' }, { content: 'c' }] },
      { __canSend: expect.any(Function) }
    )
    expect(r).toEqual({ ok: 3, failed: 0, firstError: undefined })
  })

  it('ends when the account does, between two parts or before a retry, and counts no more', async () => {
    const items = Array.from({ length: 250 }, (_, i) => `Fact ${i}`)
    let same = true
    omiPost.mockImplementation(async () => {
      same = false
      return { data: { created_count: 100 } }
    })
    expect(await importPasteMemories(items, () => same)).toMatchObject({ ok: 100, failed: 0 })
    expect(omiPost).toHaveBeenCalledTimes(1)

    same = true
    omiPost.mockImplementation(async () => {
      same = false
      throw Object.assign(new Error('Request owner changed'), { notSent: true })
    })
    expect(await importPasteMemories(items, () => same)).toMatchObject({ ok: 0, failed: 0 })
  })
})
