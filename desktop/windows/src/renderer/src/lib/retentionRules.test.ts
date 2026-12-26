import { it, expect } from 'vitest'
import {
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
