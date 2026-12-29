/**
 * Auth and input bounds for the onboarding routes that write on a user's behalf
 * (/api/enable-plugins, /api/store-facts). Both take a `uid` in the body, so the
 * caller must prove it is that user with a Firebase ID token.
 */

export const MAX_MEMORIES = 50;
export const MAX_MEMORY_CHARS = 10_000;

export const LOOKUP_TIMEOUT_MS = 3000;

/** Thrown when Firebase cannot answer, so a lookup outage is not reported as a bad token. */
export class VerificationUnavailable extends Error {}

/**
 * Returns the Firebase localId for the request's Bearer ID token, or null for a
 * missing, rejected or disabled-account token. Throws VerificationUnavailable when
 * the lookup times out, fails on the network, or Firebase answers 429/5xx.
 */
export async function firebaseUidFromRequest(req, { apiKey, fetchImpl = fetch } = {}) {
  const token = req.headers.get('authorization')?.match(/^Bearer\s+(.+)$/i)?.[1];
  if (!token || !apiKey) return null;

  let response;
  let body;
  try {
    response = await fetchImpl(
      `https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=${encodeURIComponent(
        apiKey,
      )}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ idToken: token }),
        signal: AbortSignal.timeout(LOOKUP_TIMEOUT_MS),
      },
    );
    if (response.status === 429 || response.status >= 500)
      throw new VerificationUnavailable();
    if (!response.ok) return null;
    // The timeout also covers the body; a stalled or failed read is an outage, not a bad token.
    body = await response.json();
  } catch {
    throw new VerificationUnavailable();
  }
  const user = body?.users?.[0];
  if (!user?.localId || user.disabled === true) return null;
  return user.localId;
}

/**
 * Null when the request carries a valid ID token for `uid`; otherwise the
 * `{ status, error }` to return.
 */
export async function authorizeUid(req, uid, options) {
  if (!uid || typeof uid !== 'string') return { status: 400, error: 'Missing uid' };
  let callerUid;
  try {
    callerUid = await firebaseUidFromRequest(req, options);
  } catch (err) {
    if (err instanceof VerificationUnavailable) {
      return { status: 503, error: 'Verification unavailable' };
    }
    throw err;
  }
  if (!callerUid) return { status: 401, error: 'Unauthorized' };
  if (callerUid !== uid) return { status: 403, error: 'Forbidden' };
  return null;
}

/** Validated, length-bounded memories, or null when the input is not acceptable. */
export function boundedMemories(memories) {
  if (
    !Array.isArray(memories) ||
    memories.length === 0 ||
    memories.length > MAX_MEMORIES
  ) {
    return null;
  }
  if (!memories.every((m) => typeof m === 'string')) return null;
  const bounded = memories
    .map((m) => m.trim().slice(0, MAX_MEMORY_CHARS))
    .filter((m) => m.length > 0);
  return bounded.length > 0 ? bounded : null;
}
