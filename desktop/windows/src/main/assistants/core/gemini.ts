// The single-shot structured Gemini call shared by the Focus, Memory and Goals
// assistants (prompt, optionally an image → structured JSON). NOT a tool loop.
//
// It goes through the Rust desktop backend's proxy, never Gemini directly: the
// API key lives on the server and never touches the device. The proxy's body cap
// is 5 MB and its own comment sizes it for "base64 JPEG + prompt".
//
// Transport: Electron `net.fetch` (Chromium's stack — proxy- and TLS-aware,
// unlike bare node fetch), the shared relayed session for the bearer token, and a
// timeout + session-abort wrapper.
import { net } from 'electron'
import type { GeminiLane, GeminiWorkload } from '../../../shared/geminiAttribution'
import { geminiClientPlatform, geminiProxyFetch } from '../../../shared/geminiProxy'
import { withTimeout } from './request'
import { getAbortSignal, type BackendSession } from './session'

const REQUEST_TIMEOUT_MS = 30_000
/** 3 attempts total. Mac's backoff, exactly: 2s then 8s. */
const RETRY_DELAYS_MS = [2_000, 8_000]

/** Carries typed response metadata only — never a response body (it can echo the prompt,
 *  which carries the user's profile, memories and window contents). */
class GeminiHttpError extends Error {
  constructor(
    readonly status: number,
    readonly retryable: boolean
  ) {
    super(`gemini proxy HTTP ${status}`)
    this.name = 'GeminiHttpError'
  }
}

/** Replay only when the backend explicitly marks the response retryable. */
function isTransient(e: unknown): boolean {
  // The proxy owns replay safety. Only retry an outcome it explicitly marks as
  // safe; local timeouts and ambiguous transport failures may already have
  // reached the provider.
  return e instanceof GeminiHttpError && e.retryable
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('aborted', 'AbortError'))
    const t = setTimeout(resolve, ms)
    signal?.addEventListener(
      'abort',
      () => {
        clearTimeout(t)
        reject(new DOMException('aborted', 'AbortError'))
      },
      { once: true }
    )
  })
}

/** The text of the first candidate's text parts, '' if the model returned
 *  nothing usable (a safety block, an empty candidate list). */
function extractText(json: unknown): string {
  const parts = (
    json as {
      candidates?: { content?: { parts?: { text?: string }[] } }[]
    }
  )?.candidates?.[0]?.content?.parts
  if (!Array.isArray(parts)) return ''
  return parts
    .map((p) => p.text ?? '')
    .join('')
    .trim()
}

export type StructuredRequest = {
  model: string
  lane: GeminiLane
  workload: GeminiWorkload
  systemPrompt: string
  prompt: string
  /** A JPEG screenshot to judge, base64-encoded. */
  imageBase64?: string
  responseSchema: unknown
  /** Omitted = the model's default. The proxy defaults it to 1024 when absent. */
  thinkingBudget?: number
}

async function attempt(
  session: BackendSession,
  req: StructuredRequest,
  external?: AbortSignal
): Promise<string> {
  return withTimeout(
    REQUEST_TIMEOUT_MS,
    async (signal) => {
      const res = await geminiProxyFetch(net.fetch, {
        baseURL: session.desktopApiBase,
        model: req.model,
        action: 'generateContent',
        token: session.token,
        lane: req.lane,
        workload: req.workload,
        platform: geminiClientPlatform(process.platform),
        signal,
        body: JSON.stringify({
          contents: [
            {
              role: 'user',
              parts: [
                { text: req.prompt },
                // The TRUE encoding. Mac hardcodes `image/webp` here whatever
                // the bytes actually are — a Mac bug we are not porting.
                ...(req.imageBase64 !== undefined
                  ? [{ inlineData: { mimeType: 'image/jpeg', data: req.imageBase64 } }]
                  : [])
              ]
            }
          ],
          systemInstruction: { parts: [{ text: req.systemPrompt }] },
          generationConfig: {
            responseMimeType: 'application/json',
            responseSchema: req.responseSchema,
            ...(req.thinkingBudget !== undefined
              ? { thinkingConfig: { thinkingBudget: req.thinkingBudget } }
              : {})
          }
        })
      })
      if (!res.ok)
        throw new GeminiHttpError(res.status, res.headers?.get?.('x-omi-retryable') === 'true')
      return extractText(await res.json())
    },
    external
  )
}

/** One structured completion, with Mac's retry policy. Returns the raw JSON text,
 *  or '' if the model returned nothing usable. Throws on transport/HTTP failure
 *  after all attempts are spent. */
export async function generateStructured(
  session: BackendSession,
  req: StructuredRequest
): Promise<string> {
  // The session's signal: a sign-out or token refresh kills the request in
  // flight instead of leaving it running for 30s with a dead token.
  const external = getAbortSignal()
  let lastError: unknown

  for (let i = 0; i <= RETRY_DELAYS_MS.length; i++) {
    try {
      return await attempt(session, req, external)
    } catch (e) {
      lastError = e
      if (i === RETRY_DELAYS_MS.length || !isTransient(e)) break
      await sleep(RETRY_DELAYS_MS[i], external)
    }
  }
  throw lastError
}
