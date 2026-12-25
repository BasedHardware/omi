// Request plumbing shared by the main-process backend and Gemini callers.

/** Carries the status only — never a response body (it can echo user data). */
export class HttpError extends Error {
  constructor(readonly status: number) {
    super(`HTTP ${status}`)
    this.name = 'HttpError'
  }
}

/** Run `fn` with a per-request timeout, composed with an optional external
 *  (session) abort signal, so a sign-out kills every in-flight request at once.
 *  The two abort sources stay DISTINGUISHABLE: a timeout surfaces as a
 *  'TimeoutError', while the external signal surfaces as an 'AbortError'. `fn`
 *  sees a single composed signal and doesn't care which fired. */
export async function withTimeout<T>(
  ms: number,
  fn: (signal: AbortSignal) => Promise<T>,
  external?: AbortSignal
): Promise<T> {
  const ctrl = new AbortController()
  let timedOut = false
  const onAbort = (): void => ctrl.abort(external?.reason)
  const timer = setTimeout(() => {
    timedOut = true
    ctrl.abort(new DOMException('request timed out', 'TimeoutError'))
  }, ms)
  if (external?.aborted) ctrl.abort(external.reason)
  else external?.addEventListener('abort', onAbort, { once: true })
  try {
    return await fn(ctrl.signal)
  } catch (e) {
    // Whatever the request rejected with, classify by WHICH source aborted us: our
    // own timer → TimeoutError; anything else (incl. the external session signal)
    // propagates unchanged so a sign-out stays an AbortError.
    if (timedOut) throw new DOMException('request timed out', 'TimeoutError')
    throw e
  } finally {
    clearTimeout(timer)
    external?.removeEventListener('abort', onAbort)
  }
}
