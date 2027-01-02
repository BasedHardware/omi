/**
 * Build a backend API URL from path segments. Dynamic route params arrive
 * already decoded by Next.js — a share token read from `/tasks/a%2Fb` is the
 * string `a/b` — so interpolating params raw into a fetch URL misroutes the
 * request or corrupts the query. Encoding every segment keeps the wire URL
 * well-formed regardless of what the param contains. Kept as plain JS so
 * node:test can assert without a TS loader.
 *
 * @param {string | undefined | null} base API origin, e.g. envConfig.API_URL
 * @param {...string} segments path pieces; fixed prefixes pass unharmed
 * @returns {string} `${base}/${segments.map(encodeURIComponent).join('/')}`
 */
export function sharedApiUrl(base, ...segments) {
  const trimmed = String(base ?? '').replace(/\/+$/, '');
  const encoded = segments.map((segment) => encodeURIComponent(segment)).join('/');
  return `${trimmed}/${encoded}`;
}

/**
 * Read a shared resource. `undefined` means the server said it is gone or never
 * existed. An outage throws, so the page shows "didn't load, try again" instead of
 * telling the visitor that the share was removed. A 402 means the share exists but
 * needs a paid plan; it returns `locked`.
 *
 * @param {string} url from sharedApiUrl
 * @param {any} [locked] returned for 402
 * @returns {Promise<any>}
 */
export async function fetchShared(url, locked) {
  const response = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    cache: 'no-store',
  });
  if (response.ok) return response.json();
  if (response.status === 402) return locked;
  if (response.status >= 500 || response.status === 429 || response.status === 408)
    throw new Error(`Shared link unavailable (${response.status})`);
  return undefined;
}
