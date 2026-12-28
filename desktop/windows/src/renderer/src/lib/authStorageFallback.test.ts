import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const fetchMock = vi.fn(async (_url: string, _init: RequestInit) => new Response())

async function load(hash = '#/home', userAgent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)') {
  vi.resetModules()
  vi.stubEnv('VITE_OMI_API_BASE', 'https://api.omi.me')
  vi.stubGlobal('window', { location: { hash } })
  vi.stubGlobal('navigator', { userAgent })
  vi.stubGlobal('fetch', fetchMock)
  return import('./authStorageFallback')
}

beforeEach(() => fetchMock.mockClear())
afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe('reportAuthStorageFallback', () => {
  it('sends one word to our server each time the main window loads, and nothing about the sender', async () => {
    const { reportAuthStorageFallback } = await load()
    reportAuthStorageFallback()
    reportAuthStorageFallback()
    expect(fetchMock.mock.calls).toEqual([
      [
        'https://api.omi.me/v1/telemetry/auth-storage-starts',
        {
          method: 'POST',
          headers: { 'Content-Type': 'text/plain' },
          credentials: 'omit',
          body: 'windows'
        }
      ]
    ])
  })

  it('sends "other" outside Windows', async () => {
    ;(await load('#/home', 'Mozilla/5.0 (X11; Linux x86_64)')).reportAuthStorageFallback()
    expect(fetchMock.mock.calls[0][1].body).toBe('other')
  })

  it('stays silent in secondary windows', async () => {
    ;(await load('#/bar')).reportAuthStorageFallback()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('never throws and does not try again when the call fails', async () => {
    const { reportAuthStorageFallback } = await load()
    fetchMock.mockRejectedValueOnce(new Error('offline'))
    expect(() => reportAuthStorageFallback()).not.toThrow()
    await Promise.resolve()
    reportAuthStorageFallback()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('never throws when the call is blocked at once', async () => {
    const { reportAuthStorageFallback } = await load()
    vi.stubGlobal('fetch', () => {
      throw new Error('blocked')
    })
    expect(() => reportAuthStorageFallback()).not.toThrow()
  })
})
