import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { it, expect } from 'vitest'
import {
  spokenWordCount,
  transcriptWordCount,
  isEmptyConversation,
  planRetention,
  type SweepConvo
} from './retentionRules'

it('transcriptWordCount ignores speaker/section scaffolding', () => {
  expect(transcriptWordCount('Microphone:\nYou: hello there friend')).toBe(3)
  expect(transcriptWordCount('')).toBe(0)
  expect(transcriptWordCount('System audio:\n')).toBe(0)
})

it('isEmptyConversation is true under 5 real words', () => {
  expect(isEmptyConversation('You: hey ok bye')).toBe(true) // 3 words
  expect(isEmptyConversation('You: this is a real sentence now')).toBe(false) // 6 words
})

it('planRetention selects only short local recordings', () => {
  const convos: SweepConvo[] = [
    { id: 'l1', source: 'local', kind: 'recording', text: 'You: hi bye' }, // empty → drop
    {
      id: 'l2',
      source: 'local',
      kind: 'recording',
      text: 'You: this is clearly a real conversation'
    }, // keep
    { id: 'l3', source: 'local', kind: 'chat', text: 'hi' } // chat → never touch
  ]
  expect(planRetention(convos)).toEqual(['l1'])
})

it('never selects cloud rows for cleanup, even with a blank transcript', () => {
  const convos: SweepConvo[] = [
    { id: 'cShort', source: 'cloud', text: 'You: quick note here' },
    { id: 'cEmpty', source: 'cloud', text: '   ' },
    { id: 'lShort', source: 'local', kind: 'recording', text: 'You: quick note here' }
  ]
  expect(planRetention(convos)).toEqual(['lShort'])
})

// The same 300 invented texts, in 25 languages, that check the Python and Go counters.
type LanguageText = {
  id: string
  lang: string
  text: string
  words: number
  count: number
  supported?: false
}
const languageTexts: LanguageText[] = JSON.parse(
  readFileSync(
    fileURLToPath(
      new URL('../../../../../../backend/tests/fixtures/language_text_rules.json', import.meta.url)
    ),
    'utf8'
  )
).texts

it('counts every language as the server does', () => {
  const wrong = languageTexts.filter((row) => spokenWordCount(row.text) !== row.count)
  expect(wrong.map((row) => row.id)).toEqual([])
})

it('never calls a sentence of five heard words empty', () => {
  const lost = languageTexts.filter(
    (row) => row.supported !== false && row.words >= 5 && isEmptyConversation(row.text)
  )
  expect(lost.map((row) => row.id)).toEqual([])
})

it('keeps the whitespace count for English', () => {
  for (const row of languageTexts.filter((row) => row.lang === 'en'))
    expect(spokenWordCount(row.text)).toBe(row.text.split(/\s+/).length)
})

it('the live split keeps the whitespace count in every language', () => {
  for (const row of languageTexts)
    expect(transcriptWordCount(row.text)).toBe(row.text.split(/\s+/).length)
})
