import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  sameOwner: true,
  generate: vi.fn(),
  omiApiPost: vi.fn(),
  maybeBuildLocalGraph: vi.fn()
}))

vi.mock('./geminiClient', () => ({ generate: h.generate }))
vi.mock('./ownerGuard', () => ({ captureOwner: () => () => h.sameOwner }))
vi.mock('./apiClient', () => ({ omiApi: { post: h.omiApiPost } }))
vi.mock('./kgSynthesis', () => ({ maybeBuildLocalGraph: h.maybeBuildLocalGraph }))

import { runScreenSynthesisOnce } from './screenSynthesis'
import { GeminiLane } from '../../../shared/geminiAttribution'

const g = globalThis as { window?: { omi?: Record<string, unknown> } }

function stubBridge(over: Record<string, unknown> = {}): void {
  g.window = {
    omi: {
      screenSynthGetState: async () => ({
        enabled: true,
        watermarkTs: 0,
        lastRunAt: null,
        lastCount: 0,
        denylist: []
      }),
      screenSynthFramesSince: async () => [
        { ts: 1, app: 'Code', windowTitle: 'editor', processName: 'code', ocrText: 'func main' }
      ],
      screenSynthAdvanceWatermark: vi.fn(async () => {}),
      screenSynthRecordRun: vi.fn(async () => {}),
      ...over
    }
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  h.sameOwner = true
  h.generate.mockResolvedValue('[]')
  stubBridge()
})

describe('runScreenSynthesisOnce — attribution', () => {
  it('calls generate with the screenSynthesis lane and extraction workload', async () => {
    await runScreenSynthesisOnce()
    expect(h.generate).toHaveBeenCalledTimes(1)
    expect(h.generate.mock.calls[0][0]).toMatchObject({
      model: 'gemini-2.5-flash',
      lane: GeminiLane.screenSynthesis,
      workload: 'extraction'
    })
  })

  it('does not call generate when synthesis is disabled', async () => {
    stubBridge({
      screenSynthGetState: async () => ({
        enabled: false,
        watermarkTs: 0,
        lastRunAt: null,
        lastCount: 0,
        denylist: []
      })
    })
    await runScreenSynthesisOnce()
    expect(h.generate).not.toHaveBeenCalled()
  })
})

describe('runScreenSynthesisOnce — account change', () => {
  const facts = JSON.stringify({
    candidates: [
      { text: 'Works on the billing service', confidence: 0.9 },
      { text: 'Prefers dark mode in every editor', confidence: 0.9 }
    ]
  })

  it('writes both facts while the account stays the same', async () => {
    h.generate.mockResolvedValue(facts)
    expect(await runScreenSynthesisOnce()).toBe(2)
  })

  it('writes nothing and keeps the watermark when the account changed during synthesis', async () => {
    const advance = vi.fn(async () => {})
    stubBridge({ screenSynthAdvanceWatermark: advance })
    h.generate.mockImplementation(async () => {
      h.sameOwner = false
      return facts
    })
    expect(await runScreenSynthesisOnce()).toBe(0)
    expect(h.omiApiPost).not.toHaveBeenCalled()
    expect(advance).not.toHaveBeenCalled()
  })
})
