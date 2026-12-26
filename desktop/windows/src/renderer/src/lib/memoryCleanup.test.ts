import { describe, it, expect } from 'vitest'
import {
  isAppIndexMemory,
  appIndexMemoryIds,
  stillAppIndexIds,
  summarizeMemories,
  APP_INDEX_TAG
} from './memoryCleanup'
import { SCREEN_TAG } from './screenTag'
import type { Memory } from '../hooks/useMemories'

function mem(id: string, content: string, tags?: string[]): Memory {
  return {
    id,
    uid: 'u',
    content,
    tags,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z'
  }
}

describe('isAppIndexMemory', () => {
  it('keeps an app note the person rewrote, although the tag is still on it', () => {
    const rewritten = 'My sister taught me Photoshop'
    expect(isAppIndexMemory(mem('1', rewritten, [APP_INDEX_TAG]))).toBe(false)
    expect(isAppIndexMemory({ ...mem('1', 'Uses Photoshop', [APP_INDEX_TAG]), edited: true })).toBe(
      false
    )
    expect(isAppIndexMemory(mem('1', 'Uses Photoshop', [APP_INDEX_TAG]))).toBe(true)
  })
  it('keeps memories learned from the screen, also when they read like an app note', () => {
    expect(isAppIndexMemory(mem('1', 'The user is working on omi-windows', [SCREEN_TAG]))).toBe(
      false
    )
    expect(isAppIndexMemory(mem('2', 'Uses Figma', [SCREEN_TAG]))).toBe(false)
  })
  it('keeps a memory the person typed, also when it reads like an app note', () => {
    expect(isAppIndexMemory({ ...mem('1', 'Uses public transport'), manually_added: true })).toBe(false)
    expect(isAppIndexMemory({ ...mem('2', 'Uses public transport'), category: 'manual' })).toBe(false)
  })
  it('matches the tight "Uses <App>" template (untagged legacy builds)', () => {
    expect(isAppIndexMemory(mem('1', 'Uses Warp'))).toBe(true)
    expect(isAppIndexMemory(mem('2', 'Uses Visual Studio Code'))).toBe(true)
    expect(isAppIndexMemory(mem('3', 'Uses Google Chrome'))).toBe(true)
  })
  it('does NOT match a genuine memory that merely starts with "Uses …"', () => {
    expect(isAppIndexMemory(mem('1', 'Uses Excel daily for budgeting and taxes.'))).toBe(false)
    expect(isAppIndexMemory(mem('2', 'Used to work at Google before joining Omi'))).toBe(false)
  })
  it('matches file/project-index synthesis sentences (stem + a path)', () => {
    expect(
      isAppIndexMemory(
        mem('1', "The user's local projects include ~/projects/omi-cheap-voice-demo/app/scripts/me")
      )
    ).toBe(true)
    expect(
      isAppIndexMemory(
        mem('2', "The user's local files include C:\\Users\\ander\\Documents\\report.pdf")
      )
    ).toBe(true)
    expect(
      isAppIndexMemory(
        mem('3', "The user's repositories include /home/a/dev/omi and /home/a/dev/sandbox")
      )
    ).toBe(true)
  })
  it('matches the other file-index synthesis sentences (no path required)', () => {
    expect(
      isAppIndexMemory(mem('1', 'A recently modified local file is named PaperPreview-Light.json.'))
    ).toBe(true)
    expect(
      isAppIndexMemory(mem('2', 'The user works on a local project named chatgpt-github-app.'))
    ).toBe(true)
    expect(
      isAppIndexMemory(mem('3', "The user's local files show active work in TypeScript."))
    ).toBe(true)
    expect(
      isAppIndexMemory(mem('4', 'The user has 12,814 local files indexed across their machine.'))
    ).toBe(true)
  })
  it('does NOT match a project mention without a filesystem path', () => {
    // Real knowledge about a project, no path -> keep it.
    expect(
      isAppIndexMemory(mem('1', "The user's projects include a community garden initiative"))
    ).toBe(false)
    expect(
      isAppIndexMemory(mem('2', 'Working on the omi-cheap-voice-demo project this week'))
    ).toBe(false)
  })
  it('does not match unrelated memories', () => {
    expect(isAppIndexMemory(mem('1', 'Lives in Madrid', ['gmail/import/note']))).toBe(false)
    expect(isAppIndexMemory(mem('2', 'Prefers dark mode'))).toBe(false)
    expect(isAppIndexMemory(mem('3', 'The user lives near a local park'))).toBe(false)
  })
})

describe('appIndexMemoryIds', () => {
  it('returns only the matching ids', () => {
    const all = [
      mem('a', 'Uses Warp'),
      mem('b', 'Lives in Madrid'),
      mem('c', 'Uses Slack', [APP_INDEX_TAG]),
      mem('d', 'Prefers tea', [APP_INDEX_TAG])
    ]
    expect(appIndexMemoryIds(all)).toEqual(['a', 'c'])
  })
})

describe('stillAppIndexIds', () => {
  it('drops notes that were rewritten, typed over or removed since they were shown', () => {
    const shown = ['a', 'b', 'c', 'd'].map((id) => mem(id, 'Uses Warp', [APP_INDEX_TAG]))
    const fresh = [
      shown[0],
      mem('b', 'My brother uses Warp', [APP_INDEX_TAG]),
      mem('c', 'Uses Warp Pro', [APP_INDEX_TAG]),
      mem('new', 'Uses Slack', [APP_INDEX_TAG])
    ]
    expect(stillAppIndexIds(shown, fresh)).toEqual(['a'])
  })
})

describe('summarizeMemories', () => {
  it('lists every note that would be deleted, and counts only what stays by tag', () => {
    const apps = Array.from({ length: 12 }, (_, i) => mem(`a${i}`, `Uses App${i}`, [APP_INDEX_TAG]))
    const kept = [
      mem('c', 'Email from boss about Q3', ['gmail/import/note']),
      mem('d', 'Likes hiking'),
      mem('e', 'My sister taught me Photoshop', [APP_INDEX_TAG])
    ]
    const s = summarizeMemories([...apps, ...kept])
    expect(s.total).toBe(15)
    expect(s.appIndex).toEqual(apps)
    expect(s.keptCount).toBe(3)
    expect(Object.fromEntries(s.keptGroups.map((g) => [g.key, g.count]))).toEqual({
      'gmail/import/note': 1,
      '(untagged)': 1,
      [APP_INDEX_TAG]: 1
    })
  })
})
