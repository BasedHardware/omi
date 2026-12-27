import { describe, it, expect } from 'vitest'
import { removeRows, mergeApplied, shouldCommit } from './optimistic'
import type { ConversationRow } from '../pageCache'

function row(id: string, sortAt: number, source: 'cloud' | 'local' = 'cloud'): ConversationRow {
  return { id, title: id, subtitle: '', preview: '', source, sortAt }
}

describe('removeRows (delete undo window)', () => {
  const rows = [row('c', 300), row('b', 200), row('a', 100)] // sortAt-desc

  it('removes the targeted ids (M1: deleted cloud row must disappear immediately)', () => {
    const after = removeRows(rows, ['b'])
    expect(after.map((r) => r.id)).toEqual(['c', 'a'])
  })

  it('accepts a Set and an array interchangeably', () => {
    expect(removeRows(rows, new Set(['c', 'a'])).map((r) => r.id)).toEqual(['b'])
  })

  it('is a no-op for an empty id set (returns same reference)', () => {
    expect(removeRows(rows, [])).toBe(rows)
  })
})

describe('mergeApplied (merge poll early-stop)', () => {
  it('waits for the reserved target to complete even when no sources are listed', () => {
    const other = { id: 'other', status: 'completed' }
    expect(mergeApplied('target', [other])).toBe(false)
    expect(mergeApplied('target', [{ id: 'target', status: 'processing' }])).toBe(false)
    expect(mergeApplied(null, [other])).toBe(false)
    expect(mergeApplied('target', [{ id: 'target', status: 'completed' }])).toBe(true)
  })
})

describe('shouldCommit (stale-response epoch guard)', () => {
  it('lets the newest load commit', () => {
    expect(shouldCommit(2, 2)).toBe(true)
  })

  it('drops a superseded (stale) load so it cannot clobber fresher state', () => {
    // M2: a slow 0s refetch (gen 1) resolving after the 2.5s one (gen 2) must lose.
    expect(shouldCommit(1, 2)).toBe(false)
  })
})
