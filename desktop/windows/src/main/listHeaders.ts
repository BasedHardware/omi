// The Electron session strips Origin, so the API's CORS middleware skips
// Access-Control-Expose-Headers. Chromium would hide the continuation and
// truncation signals that cleanup checks before planning any deletions.
const cursorByPath = new Map([
  ['/v3/memories', 'x-omi-memory-next-cursor'],
  ['/v1/conversations', 'x-omi-next-cursor']
])

export function exposeListHeaders(
  method: string,
  url: string,
  headers: Record<string, string[]>
): void {
  if (method !== 'GET') return
  const { origin, pathname } = new URL(url)
  const cursor = cursorByPath.get(pathname)
  if (origin !== 'https://api.omi.me' || !cursor) return

  const name = 'access-control-expose-headers'
  const key = Object.keys(headers).find((key) => key.toLowerCase() === name) ?? name
  headers[key] = [...(headers[key] ?? []), `${cursor}, x-omi-list-truncated, x-omi-has-more`]
}
