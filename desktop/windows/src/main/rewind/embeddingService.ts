// Query side of Rewind semantic search.
//
// Screen text is NOT embedded: nothing here (or anywhere else) sends a stored
// frame's text to the embedding API. What remains is the search box's own words,
// matched against vectors that earlier builds already stored on this PC. Those age
// out with their frames under Rewind retention, and once none are left the query
// is not sent either (see `rewindVectorHits`).
//
// INERT until the renderer relays a Firebase session (the token only exists there
// on Windows, same constraint as the AI-profile service).
import { EMBED_DIM } from './embedVector'
import { embedOne, type EmbedSession } from './embeddingClient'
import { requestFreshSession, tokenLooksExpired } from '../assistants/core/session'
import { hasRewindEmbeddings, rewindFramesByIds, searchRewindEmbeddings } from '../ipc/db'
import type { VectorHit } from './vectorSearchMerge'

let session: EmbedSession | null = null
// Firebase uid behind `session.token`, so a user SWITCH is detectable and not
// just a sign-out. See configureRewindEmbedSession.
let sessionUid: string | null = null

// Bumped on sign-out and on a user switch, so a query suspended on a token pull
// cannot go on under the next user's session.
let generation = 0

function isProxyAuthExpired(error: unknown): boolean {
  return error instanceof Error && /\bstatus 401\b/.test(error.message)
}

/** Firebase uid (`sub`) inside an id token, or null if it isn't a readable JWT
 *  (E2E stubs, malformed tokens). Never throws. */
function tokenUid(token: string): string | null {
  const payload = token.split('.')[1]
  if (!payload) return null
  try {
    const json = JSON.parse(Buffer.from(payload, 'base64url').toString('utf8')) as {
      sub?: string
      user_id?: string
    }
    return json.sub ?? json.user_id ?? null
  } catch {
    return null
  }
}

/** Pull a force-refreshed Firebase token into the Rewind session, in place.
 *  Same renderer-pull seam the assistants and pi-mono use. Null pull is a no-op.
 *
 *  Identity: `configureRewindEmbedSession` owns sign-out / account switch. A pull
 *  that started under user A must not resurrect A's token after a sign-out, or
 *  write A's bearer over B's just-pushed session. Generation + object identity
 *  are the seam. */
async function refreshEmbedSession(): Promise<EmbedSession | null> {
  const mine = generation
  const previous = session
  if (!previous) return null
  const pulled = await requestFreshSession()
  if (generation !== mine || session !== previous) return session
  if (!pulled?.token) return session
  const pulledUid = tokenUid(pulled.token)
  if (sessionUid !== null && pulledUid !== null && pulledUid !== sessionUid) {
    return session
  }
  session = {
    token: pulled.token,
    desktopApiBase: pulled.desktopApiBase || session.desktopApiBase
  }
  if (pulledUid) sessionUid = pulledUid
  return session
}

async function liveEmbedSession(): Promise<EmbedSession | null> {
  if (!session) return null
  if (tokenLooksExpired(session.token)) return (await refreshEmbedSession()) ?? session
  return session
}

/**
 * Set (or clear, on sign-out) the backend session used to embed a search query.
 * Relayed from the renderer on sign-in and on every id-token refresh (~hourly).
 */
export function configureRewindEmbedSession(next: EmbedSession | null): void {
  const valid = next && next.token && next.desktopApiBase ? next : null
  const nextUid = valid ? tokenUid(valid.token) : null
  if (!valid || (sessionUid !== null && nextUid !== sessionUid)) generation++
  session = valid
  sessionUid = nextUid
}

/**
 * Embed a search query. Returns null, never throws, when semantic search is
 * unavailable: the caller falls back to keyword-only.
 */
export async function embedRewindQuery(text: string): Promise<Float32Array | null> {
  if (!text.trim()) return null
  const mine = generation
  const first = await liveEmbedSession()
  if (!first || generation !== mine) return null
  try {
    const vec = await embedOne(first, text, 'RETRIEVAL_QUERY')
    return vec.length === EMBED_DIM ? vec : null
  } catch (caught) {
    let error = caught
    if (isProxyAuthExpired(error) && generation === mine) {
      const refreshed = await refreshEmbedSession()
      if (refreshed && generation === mine && refreshed.token !== first.token) {
        try {
          const vec = await embedOne(refreshed, text, 'RETRIEVAL_QUERY')
          return vec.length === EMBED_DIM ? vec : null
        } catch (retryErr) {
          error = retryErr
        }
      }
    }
    console.warn(`[rewind-embed] query embed failed, keyword-only: ${(error as Error).message}`)
    return null
  }
}

/**
 * Frames whose already-stored vector is close to `query`, strongest first, or []
 * when semantic search has nothing to offer (signed out, backend down, or no
 * stored vectors left, in which case the query never leaves the PC). Never throws:
 * keyword results must render regardless.
 */
export async function rewindVectorHits(query: string, limit: number): Promise<VectorHit[]> {
  try {
    if (!hasRewindEmbeddings()) return []
    const vec = await embedRewindQuery(query)
    if (!vec) return []
    const scored = await searchRewindEmbeddings(vec, limit)
    const byId = new Map(rewindFramesByIds(scored.map((s) => s.frameId)).map((f) => [f.id, f]))
    return scored.flatMap((s) => {
      const frame = byId.get(s.frameId)
      return frame ? [{ frame, similarity: s.similarity }] : []
    })
  } catch (e) {
    console.warn(`[rewind-embed] vector search failed, keyword-only: ${(e as Error).message}`)
    return []
  }
}

/** Test seam: reset all module state. */
export function __resetRewindEmbeddingForTests(): void {
  configureRewindEmbedSession(null)
}
