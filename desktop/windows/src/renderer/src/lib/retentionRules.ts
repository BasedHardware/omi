import type { Memory } from '../hooks/useMemories'
import { isAppIndexMemory } from './memoryCleanup'
import { SCREEN_TAG } from './screenTag'

// A conversation normalized for the sweep: its id, where it lives, its kind (local
// only), and the plain transcript text.
export type SweepConvo = {
  id: string
  source: 'local' | 'cloud'
  kind?: string
  text: string
}

// One letter of a script written without spaces between words, plus Hangul.
const UNSPACED_LETTER =
  /(?=\p{L})[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}\p{scx=Thai}\p{scx=Lao}\p{scx=Khmer}\p{scx=Myanmar}\p{scx=Tibetan}]/u

// The server's text_word_count: each such letter counts, and so does each spaced word.
function wordsInToken(token: string): number {
  const parts = token.normalize('NFC').split(UNSPACED_LETTER)
  if (parts.length === 1) return 1
  return parts.length - 1 + parts.filter((part) => /[\p{L}\p{N}]/u.test(part)).length
}

// Drop the section/speaker scaffolding the recorder adds ("Microphone:",
// "System audio:", "You:", "Speaker 1:") and split on whitespace.
function transcriptTokens(transcript: string): string[] {
  const cleaned = (transcript ?? '')
    .replace(/^(microphone|system audio):/gim, ' ')
    .replace(/^[A-Za-z ]{1,20}:/gm, ' ') // leading "You:" / "Speaker 1:" labels
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned ? cleaned.split(' ') : []
}

// Count whitespace-separated words in a transcript. The live split uses this one.
export function transcriptWordCount(transcript: string): number {
  return transcriptTokens(transcript).length
}

// Count speech in any language: decides only whether a recording is kept, so a
// sentence written without spaces must not look empty.
export function spokenWordCount(transcript: string): number {
  return transcriptTokens(transcript).reduce((total, token) => total + wordsInToken(token), 0)
}

// A conversation is "empty" (not worth keeping) under 5 real words.
export function isEmptyConversation(transcript: string): boolean {
  return spokenWordCount(transcript) < 5
}

// Self-referential meta memories the synthesis sometimes writes
// ("The user has N memories stored…"). Anchored on the STORE phrasing
// (stored/saved/in Omi/app/account) so substantive content like "has 5 memories of
// the trip" / "from childhood" is NEVER matched.
export function isMetaJunkMemory(content: string): boolean {
  return /\buser has \d[\d,]* memories\s+(stored|saved|in (the )?(omi|app|application|account))\b/i.test(
    content ?? ''
  )
}

// All memory ids safe to remove: app/file-index synthesis (reused matcher),
// meta-junk, and exact-duplicate content (keep the first occurrence).
export function junkMemoryIds(memories: Memory[]): string[] {
  const ids = new Set<string>()
  const seen = new Set<string>()
  for (const m of memories) {
    const content = (m.content ?? '').trim()
    if (isAppIndexMemory(m) || isMetaJunkMemory(content)) {
      ids.add(m.id)
      continue
    }
    const norm = content.toLowerCase().replace(/\s+/g, ' ')
    if (norm) {
      if (seen.has(norm)) ids.add(m.id)
      else seen.add(norm)
    }
  }
  return [...ids]
}

// Why each junk memory is flagged — so a dry-run can show the user what would be
// removed (e.g. "mostly screen-synth") before they trust it. Categories are
// mutually exclusive and sum to `total` (== junkMemoryIds length).
export type RetentionMemoryBreakdown = {
  total: number
  screenSynth: number // SCREEN_TAG (screen-synthesis memories)
  appIndex: number // app/file-index synthesis (non-screen)
  meta: number // "user has N memories stored" self-referential
  duplicate: number // exact-duplicate content
}

export function memoryJunkBreakdown(memories: Memory[]): RetentionMemoryBreakdown {
  const b: RetentionMemoryBreakdown = {
    total: 0,
    screenSynth: 0,
    appIndex: 0,
    meta: 0,
    duplicate: 0
  }
  const seen = new Set<string>()
  for (const m of memories) {
    const content = (m.content ?? '').trim()
    if (m.tags?.includes(SCREEN_TAG)) {
      b.screenSynth++
      b.total++
    } else if (isAppIndexMemory(m)) {
      b.appIndex++
      b.total++
    } else if (isMetaJunkMemory(content)) {
      b.meta++
      b.total++
    } else {
      const norm = content.toLowerCase().replace(/\s+/g, ' ')
      if (norm) {
        if (seen.has(norm)) {
          b.duplicate++
          b.total++
        } else {
          seen.add(norm)
        }
      }
    }
  }
  return b
}

export type RetentionPlan = {
  localConvoIds: string[]
  memoryIds: string[]
}

// A missing cloud transcript is not evidence that a recording is empty.
export function planRetention(convos: SweepConvo[], memories: Memory[]): RetentionPlan {
  const localConvoIds = convos
    .filter((c) => c.source === 'local' && c.kind !== 'chat' && isEmptyConversation(c.text))
    .map((c) => c.id)
  return { localConvoIds, memoryIds: junkMemoryIds(memories) }
}
