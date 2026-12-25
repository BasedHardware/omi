// "Screen Sharing in Chat" over the tools that can return screen data. The refusals
// go through the REAL default registry, which is the one path chat, agents and the
// voice call dispatch through.
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ sharing: false }))
vi.mock('../appSettings', () => ({
  getAppSettings: () => ({ chatScreenshotSharingEnabled: h.sharing })
}))

import { createExecuteSqlExecutor, createGetDailyRecapExecutor } from './productToolExecutors'
import { requireScreenSharing } from './screenSharingPolicy'
import { defaultProductToolExecutors } from './toolRelayBridge'
import type { FocusSessionRecord, InsightRecord } from '../../shared/types'

const ctx = { sessionId: 's1', adapterId: 'pi-mono', signal: new AbortController().signal }

function denial(out: string): Record<string, unknown> {
  expect(out).toMatch(/^POLICY_DENIED: /)
  return JSON.parse(out.slice('POLICY_DENIED: '.length))
}

beforeEach(() => {
  h.sharing = false
})

describe('sharing off', () => {
  it.each(['semantic_search', 'get_work_context', 'capture_screen'])(
    '%s answers that screen sharing is off',
    async (tool) => {
      const out = await defaultProductToolExecutors.get(tool)!({ query: 'invoice' }, ctx)
      expect(denial(out)).toMatchObject({ ok: false, code: 'disabled_by_user_setting', tool })
    }
  )

  describe('execute_sql', () => {
    const run = (query: string, columns = ['n'], rows: unknown[][] = [[1]]) => {
      const runQuery = vi.fn(() => ({ columns, rows }))
      return { runQuery, out: createExecuteSqlExecutor({ runQuery })({ query }, ctx) }
    }

    it.each([
      'SELECT ocr_text FROM rewind_frames',
      'SELECT * FROM main.rewind_frames',
      "SELECT rowid FROM rewind_frames_fts WHERE rewind_frames_fts MATCH 'bank'",
      'WITH t AS (SELECT app FROM rewind_frames) SELECT * FROM t',
      'SELECT a.id FROM action_items a JOIN rewind_frames f ON f.id = a.screenshot_id',
      'SELECT headline FROM insights',
      'SELECT description FROM focus_sessions',
      'SELECT window_title AS t FROM action_items',
      'SELECT "context_summary" FROM memories'
    ])('refuses screen data: %s', async (query) => {
      const { runQuery, out } = run(query)
      expect(denial(await out)).toMatchObject({ tool: 'execute_sql' })
      expect(runQuery).not.toHaveBeenCalled()
    })

    it.each([
      'SELECT description FROM action_items',
      'SELECT content FROM memories',
      'SELECT title FROM local_conversation',
      'SELECT exe_name, total_seconds FROM app_usage'
    ])('still answers: %s', async (query) => {
      const { runQuery, out } = run(query)
      expect(await out).toContain('1 row(s)')
      expect(runQuery).toHaveBeenCalledTimes(1)
    })

    it('drops the screen columns from SELECT *', async () => {
      const { out } = run(
        'SELECT * FROM action_items',
        ['id', 'description', 'window_title', 'context_summary'],
        [[1, 'Send the deck', 'Bank statement', 'Reading a bank page']]
      )
      expect(await out).toContain('Send the deck')
      expect(await out).not.toMatch(/bank/i)
    })

    it('keeps the normal errors for queries that were never allowed', async () => {
      expect(await run('SELECT * FROM app_meta').out).toContain('not queryable')
      expect(await run('DELETE FROM memories').out).toContain('read-only')
      expect(await run('').out).toBe('Error: query is required')
    })
  })

  it('get_daily_recap leaves out what came off the screen and says so', async () => {
    const now = new Date(2026, 5, 15, 12).getTime()
    const deps = {
      now: () => now,
      appActivity: vi.fn(() => [
        { app: 'Chrome', windowTitle: 'Bank', count: 120, firstSeen: now, lastSeen: now }
      ]),
      focusSessions: vi.fn(() => [
        { createdAt: now - 1, status: 'focused', durationSeconds: 60 } as FocusSessionRecord
      ]),
      insights: vi.fn(() => [{ ts: now - 1, headline: 'Bank page' } as InsightRecord]),
      memories: () => [{ content: 'likes tea', category: 'system' }]
    }
    const recap = createGetDailyRecapExecutor(deps)
    const off = await recap({ days_ago: 0 }, ctx)
    expect(off).toContain('"Screen Sharing in Chat" is turned off')
    expect(off).toContain('likes tea')
    expect(off).not.toMatch(/Chrome|Bank|focused/)
    expect(deps.appActivity).not.toHaveBeenCalled()
    expect(deps.focusSessions).not.toHaveBeenCalled()
    expect(deps.insights).not.toHaveBeenCalled()

    h.sharing = true
    const on = await recap({ days_ago: 0 }, ctx)
    expect(on).toContain('**Chrome**')
    expect(on).toContain('## Focus (1 focused, 0 distracted)')
    expect(on).toContain('Bank page')
  })
})

describe('sharing on', () => {
  it('lets the tools run, and reads the setting on every call', async () => {
    const inner = vi.fn(async () => 'result')
    const tool = requireScreenSharing('semantic_search', inner)
    expect(await tool({}, ctx)).toContain('POLICY_DENIED')
    h.sharing = true
    expect(await tool({}, ctx)).toBe('result')
    expect(inner).toHaveBeenCalledTimes(1)
  })

  it('execute_sql reads the screen tables as before', async () => {
    h.sharing = true
    const runQuery = vi.fn(() => ({ columns: ['window_title'], rows: [['Docs']] }))
    const out = await createExecuteSqlExecutor({ runQuery })(
      { query: 'SELECT window_title FROM rewind_frames' },
      ctx
    )
    expect(out).toContain('Docs')
  })
})
