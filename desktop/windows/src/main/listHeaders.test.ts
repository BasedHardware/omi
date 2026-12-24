import { describe, expect, it } from 'vitest'
import { exposeListHeaders } from './listHeaders'

describe('list CORS headers', () => {
  it.each([
    ['/v3/memories?limit=500&cursor=a', 'x-omi-memory-next-cursor'],
    ['/v1/conversations?limit=200&offset=0', 'x-omi-next-cursor']
  ])('exposes only the paging signals for GET %s', (path, cursor) => {
    const headers: Record<string, string[]> = {}
    exposeListHeaders('GET', 'https://api.omi.me' + path, headers)
    expect(headers).toEqual({
      'access-control-expose-headers': [`${cursor}, x-omi-list-truncated, x-omi-has-more`]
    })
  })

  it('preserves an existing expose list regardless of casing', () => {
    const headers = { 'Access-Control-Expose-Headers': ['Retry-After'] }
    exposeListHeaders('GET', 'https://api.omi.me/v3/memories', headers)
    expect(headers['Access-Control-Expose-Headers']).toEqual([
      'Retry-After',
      expect.stringContaining('x-omi-list-truncated')
    ])
  })

  it.each([
    ['POST', 'https://api.omi.me/v3/memories'],
    ['OPTIONS', 'https://api.omi.me/v1/conversations'],
    ['GET', 'https://api.omi.me/v3/memories/id'],
    ['GET', 'https://api.omi.me/v1/conversations/id'],
    ['GET', 'https://api.omi.me/v1/conversations/'],
    ['GET', 'https://us.i.posthog.com/v3/memories'],
    ['GET', 'https://desktop-backend-hhibjajaja-uc.a.run.app/v1/conversations'],
    ['GET', 'http://api.omi.me/v3/memories']
  ])('leaves %s %s unchanged', (method, url) => {
    const headers = {}
    exposeListHeaders(method, url, headers)
    expect(headers).toEqual({})
  })
})
