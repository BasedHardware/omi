/**
 * Auth and input bounds for the onboarding routes that write on a user's behalf
 * (/api/enable-plugins, /api/store-facts). Both take a `uid` in the body, so the
 * caller must prove it is that user with a Firebase ID token.
 */

export const MAX_MEMORIES = 50;
export const MAX_MEMORY_CHARS = 10_000;

/** Returns the Firebase localId for the request's Bearer ID token, or null. */
export async function firebaseUidFromRequest(req, { apiKey, fetchImpl = fetch } = {}) {
  const token = req.headers.get('authorization')?.match(/^Bearer\s+(.+)$/i)?.[1];
  if (!token || !apiKey) return null;

  try {
    const response = await fetchImpl(
      `https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=${encodeURIComponent(
        apiKey,
      )}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ idToken: token }),
      },
    );
    if (!response.ok) return null;
    const data = await response.json();
    return data.users?.[0]?.localId || null;
  } catch {
    return null;
  }
}

/**
 * Null when the request carries a valid ID token for `uid`; otherwise the
 * `{ status, error }` to return.
 */
export async function authorizeUid(req, uid, options) {
  if (!uid || typeof uid !== 'string') return { status: 400, error: 'Missing uid' };
  const callerUid = await firebaseUidFromRequest(req, options);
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
