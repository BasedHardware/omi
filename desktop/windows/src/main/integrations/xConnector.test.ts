import { beforeEach, describe, expect, it, vi } from 'vitest'

const { fetch } = vi.hoisted(() => ({ fetch: vi.fn() }))
vi.mock('electron', () => ({ net: { fetch } }))

import { xFindAccount, xStatus, xSync } from './xConnector'

const session = { apiBase: 'https://api.test', token: 't' }
const answer = (body: unknown): void => {
  fetch.mockResolvedValueOnce({ ok: true, json: async () => body })
}

beforeEach(() => fetch.mockReset())

describe('X import', () => {
  it('looks a typed name up and reports a name nobody has as no account', async () => {
    answer({ profile: 'ada', name: 'Ada L', desc: 'Engines' })
    expect(await xFindAccount(session, 'a&b')).toEqual({
      handle: 'ada',
      name: 'Ada L',
      bio: 'Engines'
    })
    expect(fetch.mock.calls[0][0]).toBe('https://api.test/v1/personas/twitter/profile?handle=a%26b')

    answer({ profile: '', name: '' })
    expect(await xFindAccount(session, 'nobody')).toBeNull()
  })

  it('sends the confirmed name, and none when reading the saved account again', async () => {
    answer({ success: true, new_posts: 4 })
    answer({ success: false, error: 'no_public_posts' })
    expect((await xSync(session, 'ada')).newPosts).toBe(4)
    expect(await xSync(session)).toMatchObject({ success: false, error: 'no_public_posts' })
    expect(fetch.mock.calls.map((c) => c[0])).toEqual([
      'https://api.test/v1/x/sync?handle=ada',
      'https://api.test/v1/x/sync'
    ])
  })

  it('asks for a name again when an old sign-in saved none', async () => {
    answer({ connected: true })
    expect((await xStatus(session)).connected).toBe(false)
  })
})
