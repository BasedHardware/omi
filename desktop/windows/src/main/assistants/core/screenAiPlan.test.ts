// The plan check in front of focus / task / memory pictures: refused only when the
// backend resolves the account to its free plan, sent whenever that is not known.
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ fetch: vi.fn() }))
vi.mock('electron', () => ({ net: { fetch: h.fetch } }))

import { __resetScreenAiPlanForTests, screenAiRefusedByPlan } from './screenAiPlan'
import { setBackendSession } from './session'

const MIN = 60_000

function signIn(uid: string): void {
  const claims = Buffer.from(JSON.stringify({ user_id: uid })).toString('base64')
  setBackendSession({
    apiBase: 'https://api.example',
    desktopApiBase: 'https://desktop.example',
    token: `h.${claims}.s`
  })
}

const plan = (plan_type: unknown): Response =>
  ({ ok: true, status: 200, json: async () => ({ plan_type }) }) as unknown as Response
const failure = (status: number): Response =>
  ({ ok: false, status, json: async () => ({}) }) as unknown as Response

beforeEach(() => {
  vi.useFakeTimers()
  h.fetch.mockReset()
  __resetScreenAiPlanForTests()
  signIn('u1')
  return () => vi.useRealTimers()
})

describe('screenAiRefusedByPlan', () => {
  it('is true for the free plan, read with the account token and no picture', async () => {
    h.fetch.mockResolvedValue(plan('basic'))
    expect(await screenAiRefusedByPlan()).toBe(true)
    const [url, init] = h.fetch.mock.calls[0]
    expect(url).toBe('https://api.example/v1/users/me/usage-quota')
    expect(init.headers.Authorization).toMatch(/^Bearer /)
    expect(init.body).toBeUndefined()
  })

  it.each(['unlimited', 'operator', 'architect', 'a_plan_from_the_future'])(
    'is false for %s',
    async (paid) => {
      h.fetch.mockResolvedValue(plan(paid))
      expect(await screenAiRefusedByPlan()).toBe(false)
    }
  )

  it.each([
    ['a server error', () => Promise.resolve(failure(500))],
    ['a refused key check', () => Promise.resolve(failure(403))],
    ['no network', () => Promise.reject(new Error('offline'))],
    ['an answer without a plan', () => Promise.resolve(plan(undefined))]
  ])('is false (send as before) when the plan cannot be read: %s', async (_name, respond) => {
    h.fetch.mockImplementation(respond)
    expect(await screenAiRefusedByPlan()).toBe(false)
  })

  it('lets an upgraded account send again within minutes, with no restart', async () => {
    h.fetch.mockResolvedValue(plan('basic'))
    expect(await screenAiRefusedByPlan()).toBe(true)
    expect(await screenAiRefusedByPlan()).toBe(true)
    expect(h.fetch).toHaveBeenCalledTimes(1) // not one request per frame

    h.fetch.mockResolvedValue(plan('plus'))
    vi.advanceTimersByTime(5 * MIN)
    expect(await screenAiRefusedByPlan()).toBe(false)
  })

  it('asks again every minute when the plan cannot be re-read, so an upgrade counts at once', async () => {
    h.fetch.mockResolvedValue(plan('basic'))
    await screenAiRefusedByPlan()
    h.fetch.mockResolvedValue(failure(503))
    vi.advanceTimersByTime(5 * MIN)
    expect(await screenAiRefusedByPlan()).toBe(true) // one failed read is no upgrade
    h.fetch.mockResolvedValue(plan('plus'))
    vi.advanceTimersByTime(MIN)
    expect(await screenAiRefusedByPlan()).toBe(false)
  })

  it('drops an old refusal within ten minutes while the plan stays unreadable', async () => {
    h.fetch.mockResolvedValue(plan('basic'))
    await screenAiRefusedByPlan()
    h.fetch.mockResolvedValue(failure(503))
    vi.advanceTimersByTime(5 * MIN)
    await screenAiRefusedByPlan()
    vi.advanceTimersByTime(5 * MIN)
    expect(await screenAiRefusedByPlan()).toBe(false)
  })

  it('never applies one account’s answer to the next', async () => {
    h.fetch.mockResolvedValue(plan('basic'))
    expect(await screenAiRefusedByPlan()).toBe(true)
    signIn('u2')
    h.fetch.mockResolvedValue(plan('unlimited'))
    expect(await screenAiRefusedByPlan()).toBe(false)
  })

  it('asks again when the account changes while the answer is on its way', async () => {
    let answerFirst!: (r: Response) => void
    h.fetch.mockReturnValueOnce(new Promise<Response>((r) => (answerFirst = r)))
    const pending = screenAiRefusedByPlan()
    signIn('u2')
    h.fetch.mockResolvedValue(plan('basic'))
    answerFirst(plan('unlimited'))
    expect(await pending).toBe(true)
  })

  it('shares one request between assistants that ask at the same time', async () => {
    h.fetch.mockResolvedValue(plan('basic'))
    expect(await Promise.all([screenAiRefusedByPlan(), screenAiRefusedByPlan()])).toEqual([
      true,
      true
    ])
    expect(h.fetch).toHaveBeenCalledTimes(1)
  })
})
