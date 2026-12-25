import { describe, it, expect } from 'vitest'
import { scrubEmails, scrubEventPii } from './sentryScrub'

describe('scrubEmails', () => {
  it('replaces an email with a placeholder', () => {
    expect(scrubEmails('failed for chris.demian@gmail.com while syncing')).toBe(
      'failed for [email] while syncing'
    )
  })

  it('replaces every email in the string', () => {
    expect(scrubEmails('a@b.co and c.d@e-f.io')).toBe('[email] and [email]')
  })

  it('leaves email-free text untouched', () => {
    expect(scrubEmails('database timeout after 30s')).toBe('database timeout after 30s')
  })
})

describe('scrubEventPii', () => {
  it('omits exception values and duplicate text while retaining the type', () => {
    const event = {
      message: 'login failed for user@example.com',
      exception: {
        values: [{ type: 'Error', value: 'private phrase' }, { value: 'private reply' }]
      }
    }
    const out = scrubEventPii(event)
    expect(out.message).toBeUndefined()
    expect(out.exception.values).toEqual([{ type: 'Error' }, {}])
  })

  it('handles an event with no message or exception', () => {
    expect(() => scrubEventPii({})).not.toThrow()
  })
})
