// User-scoped local-data teardown for a user-initiated Sign Out. Without it a
// second account signing in on the same machine sees the prior user's cached
// conversations, knowledge graph, rewind frames, insights, and chat thread until
// a re-sync overwrites them. Mirrors the macOS nuclear signOut scope
// (AuthService.signOut): wipe the local SQLite store + in-memory caches +
// user-scoped localStorage. Device/window settings live elsewhere and are kept.
//
// This is the NUCLEAR path. A 401 (dead session) takes the LIGHT path instead
// (authSession.forceReauth) and never wipes data.
import { clearMemoryCache } from './localAgentMemoryCache'
import { clearPendingConversations, invalidateConversationsCache } from './pageCache'
import { clearUserScopedPreferences, resetOnboarding } from './preferences'
import { CHAT_INFINITE_ID_KEY } from './chatStorageKeys'
import { POST_HISTORY_KEY } from './sync/backfillStorageKey'
import { resetByokKeys } from './byokKeys'
import { clearAllPersistedCaches } from './persistentCache'
import { resetMemoriesCache } from './memoriesCache'
import { resetGoalsCache } from './goalsCache'
import { resetKnowledgeGraphCache } from './knowledgeGraphCache'
import { resetTasksCache } from './tasksCache'
import { clearOnboardingGraph } from './onboardingGraph'

// Standalone user-scoped localStorage keys (the device-prefs blob and sidebar
// collapse state are machine-scoped and NOT listed here).
const USER_SCOPED_LOCALSTORAGE_KEYS = [
  CHAT_INFINITE_ID_KEY, // shared chat conversation id (useChat)
  POST_HISTORY_KEY // from-segments post history (backfill dedupe)
]

/** `uid` is the account that is leaving. On 'sign-out' its local history is erased; on
 *  'switch' (its session ended and another account signed in) it is kept for its return.
 *  Resolves to false when the local store could not be wiped. Everything else is
 *  still cleared. */
export async function teardownUserData(
  uid: string | null,
  change: 'sign-out' | 'switch'
): Promise<boolean> {
  let wiped = true
  // 1. Local SQLite: every table holds user data (conversations + outbox,
  //    captions, local KG, rewind frames, app usage, insights, indexed files).
  try {
    await window.omi?.wipeUserData?.(uid, change)
  } catch (e) {
    wiped = false
    console.warn('[auth-teardown] wipeUserData failed:', (e as Error).message)
  }
  // 2. BYOK provider keys: clear the encrypted store (main) AND the in-memory
  //    header cache (this window) so a second account on this install can never
  //    attach the prior user's provider keys to its REST/chat/WS requests. The
  //    store lives outside SQLite, so wipeUserData above doesn't cover it. This
  //    runs on both user sign-out AND the account-switch guard — local only.
  //    Server-side deactivation (DELETE) happens in signOutUser, where the
  //    signing-out user's token is still valid.
  try {
    await window.omi?.byokClearAll?.()
  } catch (e) {
    console.warn('[auth-teardown] byokClearAll failed:', (e as Error).message)
  }
  try {
    await window.omi?.byokClearCodex?.()
  } catch (e) {
    console.warn('[auth-teardown] byokClearCodex failed:', (e as Error).message)
  }
  resetByokKeys()
  // 2b. Hosted MCP export key: same rationale as BYOK — it lives in its own
  //     encrypted store outside SQLite. Belt-and-suspenders with the clear inside
  //     wipeUserData, so an early wipeUserData failure can't leave the prior
  //     account's key on disk for a second account on this install.
  try {
    await window.omi?.mcpClearKey?.()
  } catch (e) {
    console.warn('[auth-teardown] mcpClearKey failed:', (e as Error).message)
  }
  // 2c. Gmail session partition (Option B connector): Google auth cookies live in
  //     an install-wide Electron partition (persist:omi-gmail), NOT a uid-scoped
  //     store — so without this a second account on this machine would see the prior
  //     user's Gmail connected and could fetch their mail. Clear it on sign-out /
  //     account switch (same cross-account-leak class as the BYOK/MCP clears above).
  //     Safe even when the feature is flag-off: disconnect just clears an empty jar.
  try {
    await window.omi?.gmailSessionDisconnect?.()
  } catch (e) {
    console.warn('[auth-teardown] gmailSessionDisconnect failed:', (e as Error).message)
  }
  // 2d. Claude coding-agent OAuth: CLAUDE_CONFIG_DIR is {userData}/claude-agent for
  //     every uid, so the prior user's Claude login would carry to the next account
  //     on this install. Same cross-account-leak class as the clears above.
  try {
    await window.omi?.codingAgentSignOut?.()
  } catch (e) {
    console.warn('[auth-teardown] codingAgentSignOut failed:', (e as Error).message)
  }
  // 3. In-memory module caches so the current window reflects the wipe without a
  //    relaunch (the Conversations list, pending placeholders, the chat-grounding
  //    memory cache, and the Memories page's module-singleton cache).
  invalidateConversationsCache()
  clearPendingConversations()
  clearMemoryCache()
  resetMemoriesCache()
  resetGoalsCache()
  resetKnowledgeGraphCache()
  resetTasksCache()
  clearOnboardingGraph()
  // 4. Per-uid cold-start snapshots (persistentCache): the last-known page data
  //    mirrored to localStorage so surfaces render instantly on the next launch.
  //    Keys are already uid-scoped, but purge them all so a second account on this
  //    install can never read the prior user's snapshot even via devtools.
  clearAllPersistedCaches()
  // 5. User-scoped localStorage keys.
  for (const key of USER_SCOPED_LOCALSTORAGE_KEYS) {
    try {
      localStorage.removeItem(key)
    } catch {
      /* privacy mode / quota */
    }
  }
  // 6. User-identity fields inside the shared prefs blob (name, chosen goal) so
  //    the next account doesn't briefly inherit them. Device settings, consents,
  //    and onboarding state in the same blob are preserved.
  clearUserScopedPreferences()
  return wiped
}

// Machine-scoped: the last uid we hydrated for, used by the account-switch guard
// below. Deliberately NOT in USER_SCOPED_LOCALSTORAGE_KEYS — it must survive
// teardown so the NEXT sign-in can still tell whether the account changed.
export const LAST_UID_KEY = 'omi.lastSignedInUid'

/**
 * Account-switch guard, called on every auth-state change with the resolved user
 * (null while signed out). When a DIFFERENT user signs in than last time, wipe
 * the previous user's local data BEFORE the app hydrates caches for the new one.
 * This closes the gap the LIGHT 401 path leaves open: forceReauth signs out
 * without a wipe, so if a different account then signs in it would otherwise see
 * the prior user's cached data. Same-uid re-auth (the common light-401 recovery)
 * does NOT wipe — that is the whole point of the light path. First-ever sign-in
 * (no stored uid) does not wipe. `await` this before mounting the authed shell so
 * hydration can't race the wipe. Calls run one at a time. Throws when the wipe failed:
 * the stored uid is unchanged, and the caller must not open the app for `uid`.
 */
export async function reconcileAccountForSignIn(uid: string | null): Promise<void> {
  // Sign-out: keep the stored uid so the next DIFFERENT sign-in is still detected.
  if (!uid) return
  const run = reconciling.then(() => reconcileNow(uid))
  reconciling = run.catch(() => {})
  return run
}

let reconciling: Promise<void> = Promise.resolve()

// The account this computer's local data is ready for, and who waits to hear about it.
let readyFor: string | null = null
const readyWaiters = new Set<() => void>()

/** True once local data is set up for `uid`. Its session is handed to the main process
 *  only after that. */
export function accountReady(uid: string): boolean {
  return readyFor === uid
}

/** Resolves when `uid` is ready, and never when it does not get there. */
export async function whenAccountReady(uid: string): Promise<void> {
  while (!accountReady(uid)) await new Promise<void>((r) => readyWaiters.add(r))
}

async function reconcileNow(uid: string): Promise<void> {
  let stored: string | null = null
  try {
    stored = localStorage.getItem(LAST_UID_KEY)
  } catch {
    /* privacy mode */
  }
  if (stored && stored !== uid) {
    readyFor = null
    if (!(await teardownUserData(stored, 'switch'))) throw new Error('local data was not cleared')
    resetOnboarding()
  }
  try {
    localStorage.setItem(LAST_UID_KEY, uid)
  } catch {
    /* privacy mode / quota */
  }
  readyFor = uid
  for (const resolve of readyWaiters) resolve()
  readyWaiters.clear()
}
