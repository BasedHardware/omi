// buildUserPrompt assembly. Pure: inject the app + dedup list, assert the exact
// text. The system prompt is Mac's verbatim (not asserted here).
import { describe, expect, it } from 'vitest'
import { buildUserPrompt } from './prompt'

describe('buildUserPrompt', () => {
  it('names the app and numbers the dedup list', () => {
    const prompt = buildUserPrompt('Notion', [
      { content: 'User lives in Berlin', category: 'system' },
      { content: 'Naval: specific knowledge is learned', category: 'interesting' }
    ])
    expect(prompt).toContain('Analyze this screenshot from Notion.')
    expect(prompt).toContain(
      'RECENTLY EXTRACTED MEMORIES (do not re-extract these or semantically similar ones):\n' +
        '1. [system] User lives in Berlin\n' +
        '2. [interesting] Naval: specific knowledge is learned'
    )
  })

  it('falls back to the generic instruction when there is nothing to dedup', () => {
    const prompt = buildUserPrompt('Slack', [])
    expect(prompt).not.toContain('RECENTLY EXTRACTED MEMORIES')
    expect(prompt).toContain(
      'Look for memories to extract (system facts about the user, or interesting wisdom from others).'
    )
  })

  it('asks for every response key by number — small vision models drop the questions a compound sentence hides', () => {
    const prompt = buildUserPrompt('Slack', [])
    expect(prompt).toContain('Respond with only a JSON object with exactly these keys:')
    expect(prompt).toContain('1) has_new_memory:')
    expect(prompt).toContain('2) memories:')
    expect(prompt).toContain('3) context_summary:')
    expect(prompt).toContain('4) current_activity:')
  })
})
