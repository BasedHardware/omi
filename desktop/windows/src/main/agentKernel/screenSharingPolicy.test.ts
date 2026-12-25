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
import { defaultProductToolExecutors, executeHostTool } from './toolRelayBridge'
import type { AgentRuntimeKernel } from './kernel'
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

  // What the copy holds and leaves out is proven on real SQLite in screenSqlSeal.test.ts.
  it('execute_sql never runs a query on the real database', async () => {
    const runQuery = vi.fn(() => ({ columns: ['n'], rows: [[1]] }))
    const runWithoutScreen = vi.fn(() => ({ columns: ['n'], rows: [[2]] }))
    const exec = createExecuteSqlExecutor({ runQuery, runWithoutScreen })
    expect(await exec({ query: 'SELECT content AS n FROM memories' }, ctx)).toContain('1 row(s)')
    expect(await exec({ query: 'SELECT * FROM app_meta' }, ctx)).toContain('not queryable')
    expect(await exec({ query: 'DELETE FROM memories' }, ctx)).toContain('read-only')
    expect(await exec({ query: '' }, ctx)).toBe('Error: query is required')
    expect(runQuery).not.toHaveBeenCalled()
    expect(runWithoutScreen).toHaveBeenCalledTimes(1)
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

describe('what a session was given from the screen', () => {
  const dispatch = async (
    tool: string,
    answer: () => Promise<string>
  ): Promise<[string, unknown[]]> => {
    const noteScreenDataShared = vi.fn()
    const out = await executeHostTool(
      tool,
      {},
      {
        kernel: { noteScreenDataShared } as unknown as AgentRuntimeKernel,
        sessionId: 's1',
        adapterId: 'pi-mono',
        productExecutors: new Map([[tool, answer]])
      }
    )
    return [out, noteScreenDataShared.mock.calls]
  }

  it.each([
    'capture_screen',
    'semantic_search',
    'get_work_context',
    'get_daily_recap',
    'execute_sql'
  ])(
    'notes the session after %s answered, and holds the answer back if the switch went off meanwhile',
    async (tool) => {
      h.sharing = true
      expect(await dispatch(tool, async () => 'bank page')).toEqual(['bank page', [['s1']]])
      const [out, noted] = await dispatch(tool, async () => {
        h.sharing = false
        return 'bank page'
      })
      expect(denial(out)).toMatchObject({ tool, code: 'disabled_by_user_setting' })
      expect(noted).toEqual([])
    }
  )

  it('does not note other tools, or an answer given while the switch was off', async () => {
    h.sharing = true
    expect(await dispatch('get_memories', async () => 'tea')).toEqual(['tea', []])
    h.sharing = false
    expect(await dispatch('execute_sql', async () => 'tea')).toEqual(['tea', []])
  })
})
