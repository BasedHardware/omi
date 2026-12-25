// The Gemini vision call for Focus: one screenshot + prompt → a verdict.
import { generateStructured } from '../core/gemini'
import type { BackendSession } from '../core/session'
import { GeminiLane } from '../../../shared/geminiAttribution'
import { FOCUS_RESPONSE_SCHEMA, parseScreenAnalysis, type ScreenAnalysis } from './models'

// Focus stays on the PT model: small payloads, and the lane earns its cost
// (CTR 1.275%, one of the best) — see modelPins.test.ts for the reservation ratchet.
export const MODEL = 'gemini-2.5-flash'

/**
 * Judge one screenshot. Returns null when the model answered with something we
 * cannot parse (see models.ts) — that is "no verdict", not an error, and must
 * not trip the caller's error backoff.
 *
 * Throws on transport/HTTP failure after all attempts are spent.
 */
export async function analyzeScreenshot(
  session: BackendSession,
  systemPrompt: string,
  prompt: string,
  imageBase64: string
): Promise<ScreenAnalysis | null> {
  const text = await generateStructured(session, {
    model: MODEL,
    lane: GeminiLane.focus,
    workload: 'extraction',
    systemPrompt,
    prompt,
    imageBase64,
    responseSchema: FOCUS_RESPONSE_SCHEMA,
    // Flash's minimum. A focus verdict does not need a reasoning budget — it
    // needs to be cheap enough to run all day.
    thinkingBudget: 0
  })
  return text ? parseScreenAnalysis(text) : null
}
