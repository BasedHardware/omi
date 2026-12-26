import { describe, it, expect } from 'vitest'
import type { Conversation } from '../omiApi.generated'
import {
  conversationDuration,
  displayCategory,
  formatDuration,
  unfinishedRecordingTitle
} from './detailFormat'

function conv(over: Partial<Conversation> = {}): Conversation {
  return {
    id: 'c1',
    created_at: '2026-07-01T14:30:00Z',
    started_at: '2026-07-01T14:30:00Z',
    finished_at: '2026-07-01T14:35:30Z',
    structured: {},
    ...over
  } as Conversation
}

describe('formatDuration', () => {
  it('formats as Mac does', () => {
    expect(formatDuration(330)).toBe('5m 30s')
    expect(formatDuration(60)).toBe('1m 0s')
    expect(formatDuration(42)).toBe('42s') // under a minute drops the minutes
    expect(formatDuration(0)).toBe('0s')
    expect(formatDuration(-5)).toBe('0s') // never negative
  })
})

describe('conversationDuration', () => {
  it('uses the recorded window when finished_at is stamped', () => {
    expect(conversationDuration(conv())).toBe(330)
  })

  // Anything still in progress has no finished_at — Mac falls back to how far the
  // transcript actually got rather than showing nothing.
  it('falls back to the last segment end when there is no finished_at', () => {
    const c = conv({
      finished_at: null,
      transcript_segments: [
        { text: 'a', start: 0, end: 4, is_user: false },
        { text: 'b', start: 5, end: 23, is_user: false }
      ]
    })
    expect(conversationDuration(c)).toBe(23)
  })

  it('is null when neither is known', () => {
    expect(conversationDuration(conv({ finished_at: null }))).toBeNull()
  })
})

describe('displayCategory', () => {
  it('hides the catch-all "other" bucket', () => {
    expect(displayCategory(conv({ structured: { category: 'other' } }))).toBeNull()
    expect(displayCategory(conv({ structured: { category: 'work' } }))).toBe('work')
    expect(displayCategory(conv({ structured: {} }))).toBeNull()
  })
})

describe('unfinishedRecordingTitle', () => {
  const now = new Date(2026, 6, 15, 18, 0)
  const at = (day: number, hour: number, over: Partial<Conversation> = {}): Conversation => {
    const start = new Date(2026, 6, day, hour, 2)
    return conv({
      status: 'processing',
      started_at: start.toISOString(),
      finished_at: new Date(start.getTime() + 330_000).toISOString(),
      structured: { title: 'Transcribing…' } as Conversation['structured'],
      ...over
    })
  }
  const time = (day: number, hour: number, opts: Intl.DateTimeFormatOptions = {}): string =>
    new Date(2026, 6, day, hour, 2).toLocaleString(undefined, {
      hour: 'numeric',
      minute: '2-digit',
      ...opts
    })

  it('names it by start time and length, with the day once it is not today', () => {
    expect(unfinishedRecordingTitle(at(15, 6), now)).toBe(`${time(15, 6)} · 5m 30s`)
    expect(unfinishedRecordingTitle(at(14, 6), now)).toBe(
      `${time(14, 6, { weekday: 'short' })} · 5m 30s`
    )
    expect(unfinishedRecordingTitle(at(2, 6), now)).toBe(
      `${time(2, 6, { month: 'short', day: 'numeric' })} · 5m 30s`
    )
  })

  it('also names one with no title, and leaves the length out when unknown', () => {
    const c = at(15, 6, { structured: {} as Conversation['structured'], finished_at: null })
    expect(unfinishedRecordingTitle(c, now)).toBe(time(15, 6))
  })

  it('leaves real titles and finished conversations alone', () => {
    const named = { title: 'Planning sync' } as Conversation['structured']
    expect(unfinishedRecordingTitle(at(15, 6, { structured: named }), now)).toBeNull()
    expect(unfinishedRecordingTitle(at(15, 6, { status: 'completed' }), now)).toBeNull()
  })
})
