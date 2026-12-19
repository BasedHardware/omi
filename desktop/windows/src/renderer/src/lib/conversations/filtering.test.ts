import { describe, expect, it, vi } from 'vitest'
import type { ConversationRow } from '../pageCache'
import {
  applyFilters,
  buildConversationQuery,
  fetchAllConversations,
  canMerge,
  endOfLocalDay,
  groupConversationsByDate,
  hasActiveFilters,
  isCloudBacked,
  matchesType,
  mergeableRows,
  startOfLocalDay,
  type ConversationFilters,
  NO_DATE_RANGE
} from './filtering'

function row(over: Partial<ConversationRow> = {}): ConversationRow {
  return {
    id: 'c1',
    title: 'Untitled',
    subtitle: '',
    preview: '',
    source: 'cloud',
    sortAt: 0,
    ...over
  }
}

const ALL: ConversationFilters = {
  folder: { kind: 'all' },
  type: 'all',
  query: '',
  dateRange: NO_DATE_RANGE
}

// A fixed reference "now": 2026-01-15 12:00 local.
const NOW = new Date(2026, 0, 15, 12, 0, 0).getTime()
const DAY = 86_400_000

describe('isCloudBacked', () => {
  it('is true only for non-pending cloud rows', () => {
    expect(isCloudBacked(row({ source: 'cloud' }))).toBe(true)
    expect(isCloudBacked(row({ source: 'cloud', pending: true }))).toBe(false)
    expect(isCloudBacked(row({ source: 'local' }))).toBe(false)
  })
})

describe('matchesType', () => {
  it('recording includes cloud conversations and local recordings, excludes chats', () => {
    expect(matchesType(row({ source: 'cloud' }), 'recording')).toBe(true)
    expect(matchesType(row({ source: 'local', localKind: 'recording' }), 'recording')).toBe(true)
    expect(matchesType(row({ source: 'local', localKind: 'chat' }), 'recording')).toBe(false)
  })
  it('chat matches only chat rows', () => {
    expect(matchesType(row({ localKind: 'chat' }), 'chat')).toBe(true)
    expect(matchesType(row({ source: 'cloud' }), 'chat')).toBe(false)
  })
})

describe('filter composition', () => {
  const rows = [
    row({ id: 'cloud-starred', source: 'cloud', starred: true, folderId: 'f1', preview: 'alpha' }),
    row({ id: 'cloud-plain', source: 'cloud', starred: false, folderId: null, preview: 'beta' }),
    row({ id: 'local-rec', source: 'local', localKind: 'recording', preview: 'alpha' }),
    row({ id: 'chat', source: 'local', localKind: 'chat', preview: 'gamma' })
  ]

  it('all + all shows everything', () => {
    expect(applyFilters(rows, ALL).map((r) => r.id)).toEqual([
      'cloud-starred',
      'cloud-plain',
      'local-rec',
      'chat'
    ])
  })

  it('starred filter shows only starred cloud rows (hides locals/chats)', () => {
    const out = applyFilters(rows, { ...ALL, folder: { kind: 'starred' } })
    expect(out.map((r) => r.id)).toEqual(['cloud-starred'])
  })

  it('folder filter shows only cloud rows in that folder', () => {
    const out = applyFilters(rows, { ...ALL, folder: { kind: 'folder', id: 'f1' } })
    expect(out.map((r) => r.id)).toEqual(['cloud-starred'])
  })

  it('type + folder + query all compose (AND)', () => {
    // starred folder AND recording type AND query 'alpha' → only cloud-starred.
    const out = applyFilters(rows, {
      folder: { kind: 'starred' },
      type: 'recording',
      query: 'alpha',
      dateRange: NO_DATE_RANGE
    })
    expect(out.map((r) => r.id)).toEqual(['cloud-starred'])
  })

  it('query matches title or preview, case-insensitively', () => {
    const out = applyFilters(rows, { ...ALL, query: 'ALPHA' })
    expect(out.map((r) => r.id)).toEqual(['cloud-starred', 'local-rec'])
  })

  it('date range filters by sortAt (both bounds inclusive)', () => {
    const dated = [
      row({ id: 'old', sortAt: NOW - 3 * DAY }),
      row({ id: 'mid', sortAt: NOW - 1 * DAY }),
      row({ id: 'new', sortAt: NOW })
    ]
    const out = applyFilters(dated, {
      ...ALL,
      dateRange: { start: startOfLocalDay(NOW - 1 * DAY), end: endOfLocalDay(NOW) }
    })
    expect(out.map((r) => r.id)).toEqual(['mid', 'new'])
  })
})

describe('hasActiveFilters', () => {
  it('is false for the default filters', () => {
    expect(hasActiveFilters(ALL)).toBe(false)
  })
  it.each([
    ['folder', { ...ALL, folder: { kind: 'starred' as const } }],
    ['type', { ...ALL, type: 'chat' as const }],
    ['query', { ...ALL, query: 'x' }],
    ['date', { ...ALL, dateRange: { start: 1, end: null } }]
  ])('is true when %s is set', (_name, f) => {
    expect(hasActiveFilters(f as ConversationFilters)).toBe(true)
  })
})

describe('merge eligibility', () => {
  it('needs at least two cloud conversations', () => {
    const two = [row({ id: 'a', source: 'cloud' }), row({ id: 'b', source: 'cloud' })]
    expect(canMerge(two)).toBe(true)
    expect(canMerge([row({ id: 'a', source: 'cloud' })])).toBe(false)
  })
  it('ignores local / pending rows', () => {
    const sel = [
      row({ id: 'a', source: 'cloud' }),
      row({ id: 'b', source: 'local', localKind: 'recording' }),
      row({ id: 'c', source: 'cloud', pending: true })
    ]
    expect(mergeableRows(sel).map((r) => r.id)).toEqual(['a'])
    expect(canMerge(sel)).toBe(false)
  })
})

describe('buildConversationQuery', () => {
  it('defaults to limit/offset only', () => {
    expect(buildConversationQuery({ kind: 'all' }, NO_DATE_RANGE)).toEqual({
      limit: 100,
      offset: 0
    })
  })
  it('adds starred=true for the starred chip', () => {
    expect(buildConversationQuery({ kind: 'starred' }, NO_DATE_RANGE)).toMatchObject({
      starred: true
    })
  })
  it('adds folder_id for a folder chip', () => {
    expect(buildConversationQuery({ kind: 'folder', id: 'f9' }, NO_DATE_RANGE)).toMatchObject({
      folder_id: 'f9'
    })
  })
  it('serializes date bounds to ISO strings', () => {
    const q = buildConversationQuery({ kind: 'all' }, { start: NOW, end: NOW + DAY })
    expect(q.start_date).toBe(new Date(NOW).toISOString())
    expect(q.end_date).toBe(new Date(NOW + DAY).toISOString())
  })
})

describe('groupConversationsByDate', () => {
  it('buckets into Today / Yesterday / dated, newest section first', () => {
    const rows = [
      row({ id: 'today-am', sortAt: new Date(2026, 0, 15, 9).getTime() }),
      row({ id: 'today-pm', sortAt: new Date(2026, 0, 15, 18).getTime() }),
      row({ id: 'yday', sortAt: new Date(2026, 0, 14, 10).getTime() }),
      row({ id: 'older', sortAt: new Date(2026, 0, 5, 10).getTime() })
    ]
    const sections = groupConversationsByDate(rows, NOW)
    const olderLabel = new Intl.DateTimeFormat(undefined, {
      month: 'short',
      day: 'numeric',
      year: 'numeric'
    }).format(new Date(2026, 0, 5))
    expect(sections.map((s) => s.label)).toEqual(['Today', 'Yesterday', olderLabel])
    // Within Today, newest first.
    expect(sections[0].rows.map((r) => r.id)).toEqual(['today-pm', 'today-am'])
  })

  it('returns an empty array for no rows', () => {
    expect(groupConversationsByDate([], NOW)).toEqual([])
  })

  it('keys are stable local-midnight epochs', () => {
    const sections = groupConversationsByDate([row({ sortAt: NOW })], NOW)
    expect(sections[0].key).toBe(String(startOfLocalDay(NOW)))
  })
})

describe('fetchAllConversations', () => {
  const cloudRow = (n: number): { id: string } => ({ id: `c${n}` })
  const page = (from: number, count: number) =>
    Array.from({ length: count }, (_, i) => cloudRow(from + i))
  const collect = async <T>(stream: AsyncIterable<T[]>): Promise<T[][]> => {
    const yields: T[][] = []
    for await (const rows of stream) yields.push([...rows])
    return yields
  }

  it('yields each page as it loads and pages until a short one, so nothing older than the first page is lost', async () => {
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page(0, 100))
      .mockResolvedValueOnce(page(100, 16))
    const yields = await collect(fetchAllConversations(fetchPage, { kind: 'all' }, NO_DATE_RANGE))
    expect(yields.map((rows) => rows.length)).toEqual([100, 116])
    expect(yields[1][115]).toEqual({ id: 'c115' })
    expect(fetchPage.mock.calls.map(([query]) => [query.limit, query.offset])).toEqual([
      [100, 0],
      [100, 100]
    ])
  })

  it('stops on the empty page that follows a total that is a multiple of the page size', async () => {
    const fetchPage = vi.fn().mockResolvedValueOnce(page(0, 100)).mockResolvedValueOnce([])
    const yields = await collect(fetchAllConversations(fetchPage, { kind: 'all' }, NO_DATE_RANGE))
    expect(yields.map((rows) => rows.length)).toEqual([100, 100])
    expect(fetchPage).toHaveBeenCalledTimes(2)
  })

  it('treats a non-array page as empty', async () => {
    const fetchPage = vi.fn().mockResolvedValue({ data: [] })
    expect(await collect(fetchAllConversations(fetchPage, { kind: 'all' }, NO_DATE_RANGE))).toEqual(
      [[]]
    )
    expect(fetchPage).toHaveBeenCalledTimes(1)
  })

  it('carries the server-side folder and date filters into every page', async () => {
    const fetchPage = vi.fn().mockResolvedValue([])
    const thatDay = {
      start: Date.parse('2026-07-01T00:00:00Z'),
      end: Date.parse('2026-07-02T00:00:00Z')
    }
    await collect(fetchAllConversations(fetchPage, { kind: 'starred' }, thatDay))
    expect(fetchPage.mock.calls[0][0]).toMatchObject({
      starred: true,
      start_date: '2026-07-01T00:00:00.000Z',
      end_date: '2026-07-02T00:00:00.000Z'
    })
  })

  it('requests the next page only when the caller asks for it', async () => {
    const fetchPage = vi.fn().mockResolvedValue(page(0, 100))
    const stream = fetchAllConversations(fetchPage, { kind: 'all' }, NO_DATE_RANGE)
    await stream.next()
    expect(fetchPage).toHaveBeenCalledTimes(1)
    await stream.next()
    expect(fetchPage).toHaveBeenCalledTimes(2)
  })
})
