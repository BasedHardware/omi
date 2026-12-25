// The Gemini vision call for memory extraction: one screenshot + prompt → memories.
import { generateStructured } from '../core/gemini'
import type { BackendSession } from '../core/session'
import { GeminiLane } from '../../../shared/geminiAttribution'
import {
  MEMORY_RESPONSE_SCHEMA,
  parseMemoryExtraction,
  type MemoryExtractionResult
} from './models'

// Flash-Lite, deliberately: vision-capable, `shared`/on-demand on Vertex (never burns
// the saturated Flash PT reservation), and measurably more prompt-compliant than Flash
// on this lane (2026-08-17 overflow bakeoff). Mirrors Mac's ModelQoS.Gemini.lightweight.
export const MODEL = 'gemini-2.5-flash-lite'

/**
 * Extract memories from one screenshot. Returns null when the model answered with
 * something we cannot parse (see models.ts) — that is "no extraction", not an
 * error, and must not trip the caller's error handling.
 *
 * Throws on transport/HTTP failure after all attempts are spent.
 */
export async function extractMemory(
  session: BackendSession,
  systemPrompt: string,
  prompt: string,
  imageBase64: string
): Promise<MemoryExtractionResult | null> {
  const text = await generateStructured(session, {
    model: MODEL,
    lane: GeminiLane.memory,
    workload: 'extraction',
    systemPrompt,
    prompt,
    imageBase64,
    responseSchema: MEMORY_RESPONSE_SCHEMA,
    // Flash's minimum (Mac passes 0 for memory extraction). No reasoning budget —
    // it needs to be cheap enough to run every 10 minutes all day.
    thinkingBudget: 0
  })
  return text ? parseMemoryExtraction(text) : null
}
