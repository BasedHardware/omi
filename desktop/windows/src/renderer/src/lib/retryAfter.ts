/** The wait a server named in Retry-After (seconds or a date), or null when it named none. */
export function retryAfterMs(headers: unknown, now = Date.now()): number | null {
  const value = (headers as Record<string, unknown> | undefined)?.['retry-after']
  if (typeof value !== 'string' && typeof value !== 'number') return null
  const seconds = Number(value)
  const ms = Number.isNaN(seconds) ? Date.parse(String(value)) - now : seconds * 1000
  return Number.isFinite(ms) && ms > 0 ? ms : null
}
