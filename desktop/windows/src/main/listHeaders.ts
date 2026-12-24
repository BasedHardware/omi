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
  const { origin, pathname, search } = new URL(url)
  if (origin !== 'https://api.omi.me') return
  const cursor = cursorByPath.get(pathname)
  let exposed: string
  if (cursor) {
    exposed = `${cursor}, x-omi-list-truncated, x-omi-has-more`
  } else {
    // Cleanup rechecks one synced conversation before removing the local copy.
    const id = /^\/v1\/conversations\/([A-Za-z0-9_-]+)$/.exec(pathname)?.[1]
    if (search !== '?status_poll=1' || !id || ['live', 'count', 'hidden-noise-counts'].includes(id))
      return
    exposed = 'x-omi-list-truncated'
  }

  const name = 'access-control-expose-headers'
  const key = Object.keys(headers).find((key) => key.toLowerCase() === name) ?? name
  headers[key] = [...(headers[key] ?? []), exposed]
}
