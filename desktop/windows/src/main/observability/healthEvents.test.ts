import { mkdtempSync, rmSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  app: {
    isPackaged: true,
    getVersion: () => '1.0.36+11036',
    getPath: (): string => h.dir,
    whenReady: async (): Promise<void> => {}
  },
  dir: '',
  fetch: vi.fn()
}))
vi.mock('electron', () => ({ app: h.app, net: { fetch: h.fetch } }))
vi.mock('os', async (original) => ({
  ...(await original<typeof import('os')>()),
  release: () => '10.0.26100'
}))

const load = async (): Promise<typeof import('./healthEvents')> => {
  vi.resetModules() // a new launch
  return import('./healthEvents')
}
const sent = (): Record<string, unknown>[] =>
  h.fetch.mock.calls.map(([, init]) => JSON.parse(init.body as string))

beforeEach(() => {
  vi.stubEnv('GITHUB_ACTIONS', '')
  vi.useFakeTimers()
  h.dir = mkdtempSync(join(tmpdir(), 'omi-health-'))
  h.app.isPackaged = true
  h.fetch.mockReset().mockResolvedValue({ ok: true })
})
afterEach(() => {
  vi.unstubAllEnvs()
  vi.useRealTimers()
  rmSync(h.dir, { recursive: true, force: true })
})

it('drops every field and value that is not on the list', async () => {
  const { healthProperties } = await load()
  expect(
    healthProperties({
      error_code: 'SQLITE_CORRUPT_INDEX',
      outcome: 'damaged',
      app_version: '1.0.36',
      windows_version: '10.0.26100',
      path: 'C:\\Users\\Jane\\omi.db',
      message: 'private phrase'
    })
  ).toEqual({
    error_code: 'SQLITE_CORRUPT_INDEX',
    outcome: 'damaged',
    app_version: '1.0.36',
    windows_version: '10.0.26100'
  })
  expect(
    healthProperties({
      error_code: 'SQLITE_ERROR: private phrase',
      outcome: 'Jane',
      app_version: 'C:\\Users\\Jane',
      windows_version: 'JANE-PC'
    })
  ).toEqual({})
})

it('sends a damaged database without the error text, once per outcome and launch', async () => {
  const { reportDatabase } = await load()
  const err = Object.assign(new Error('near C:\\Users\\Jane'), { code: 'SQLITE_CORRUPT' })
  reportDatabase('damaged', err)
  reportDatabase('damaged', err)
  reportDatabase('repaired', null)
  await vi.waitFor(() => expect(h.fetch).toHaveBeenCalledTimes(2))

  const [damaged, repaired] = sent()
  expect(damaged).toEqual({
    api_key: expect.stringMatching(/^phc_/),
    event: 'Windows Database Damage',
    uuid: expect.any(String),
    timestamp: expect.any(String),
    distinct_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
    properties: {
      error_code: 'SQLITE_CORRUPT',
      outcome: 'damaged',
      app_version: '1.0.36+11036',
      windows_version: '10.0.26100',
      $process_person_profile: false,
      $geoip_disable: true,
      $ip: '0.0.0.0'
    }
  })
  expect(repaired.properties).toMatchObject({ error_code: 'other', outcome: 'repaired' })
  expect(repaired.distinct_id).toBe(damaged.distinct_id)
  expect(h.fetch.mock.calls[0][1]).toMatchObject({
    credentials: 'omit',
    signal: expect.any(AbortSignal)
  })
})

it('replaces a saved id that is not a random UUID', async () => {
  writeFileSync(join(h.dir, 'health-installation-id'), '-'.repeat(36))
  const { reportCrash } = await load()
  reportCrash('none')
  await vi.waitFor(() => expect(h.fetch).toHaveBeenCalledOnce())
  expect(sent()[0].distinct_id).toMatch(/^[0-9a-f]{8}-/)
})

it('keeps the installation id across launches and sends one crash per launch', async () => {
  for (const launch of [1, 2]) {
    const { reportCrash } = await load()
    reportCrash('none')
    reportCrash('unresponsive')
    await vi.waitFor(() => expect(h.fetch).toHaveBeenCalledTimes(launch))
  }
  expect(sent()[0].distinct_id).toBe(sent()[1].distinct_id)
})

it('retries an offline start with the same event id, then stops', async () => {
  h.fetch.mockRejectedValue(new Error('offline'))
  const { reportCrash } = await load()
  reportCrash('none')
  await vi.advanceTimersByTimeAsync(24 * 3600_000)
  expect(h.fetch).toHaveBeenCalledTimes(3)
  expect(new Set(sent().map((event) => event.uuid)).size).toBe(1)
})

it.each(['a development build', 'the CI upgrade check'])('sends nothing from %s', async (where) => {
  if (where === 'a development build') h.app.isPackaged = false
  else vi.stubEnv('GITHUB_ACTIONS', 'true')
  const { reportCrash, reportDatabase } = await load()
  reportCrash('none')
  reportDatabase('damaged', null)
  await vi.advanceTimersByTimeAsync(3600_000)
  expect(h.fetch).not.toHaveBeenCalled()
})
