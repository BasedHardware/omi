import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const fetchMock = vi.fn(async (_url: string, _init: RequestInit) => new Response())

async function load(hash = '#/home') {
  vi.resetModules()
  vi.stubGlobal('window', { location: { hash } })
  vi.stubGlobal('navigator', { userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)' })
  vi.stubGlobal('fetch', fetchMock)
  return import('./authStorageFallback')
}

beforeEach(() => fetchMock.mockClear())
afterEach(() => vi.unstubAllGlobals())

describe('reportAuthStorageFallback', () => {
  it('sends one event per start with nothing that identifies the person', async () => {
    const { reportAuthStorageFallback } = await load()
    reportAuthStorageFallback()
    reportAuthStorageFallback()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const body = JSON.parse(String(fetchMock.mock.calls[0][1].body))
    expect(Object.keys(body).sort()).toEqual(['api_key', 'distinct_id', 'event', 'properties'])
    expect(body.event).toBe('Windows Auth Storage Fallback')
    expect(body.properties).toEqual({
      platform: 'windows',
      $process_person_profile: false,
      $geoip_disable: true,
      $ip: null
    })
  })

  it('uses a new random value every start', async () => {
    for (let i = 0; i < 2; i++) (await load()).reportAuthStorageFallback()
    const ids = fetchMock.mock.calls.map((c) => JSON.parse(String(c[1].body)).distinct_id)
    expect(new Set(ids).size).toBe(2)
  })

  it('stays silent in secondary windows', async () => {
    ;(await load('#/bar')).reportAuthStorageFallback()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('never throws', async () => {
    const { reportAuthStorageFallback } = await load()
    vi.stubGlobal('fetch', () => {
      throw new Error('blocked')
    })
    expect(() => reportAuthStorageFallback()).not.toThrow()
  })
})
