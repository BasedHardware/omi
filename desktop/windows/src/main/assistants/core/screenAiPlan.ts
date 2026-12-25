// Does the server refuse this account's screen pictures?
//
// Focus, task and memory extraction run on compute the backend only grants to a
// paid plan: it answers 402 when the account resolves to its free plan
// (backend/utils/managed_compute.py). Without this check the picture is uploaded
// first and refused second. So ask for the plan BEFORE anything leaves the PC.
//
// The backend resolves the plan; the only value compared here is the one its rule
// denies. Every other answer, including a plan this build has never heard of, may
// send, and so may an account whose plan could not be read.
import { net } from 'electron'
import { fetchWithFreshToken, getBackendSession, tokenUid } from './session'

/** The plan the backend resolves an account without a paid subscription to. */
const FREE_PLAN = 'basic'
const REQUEST_TIMEOUT_MS = 10_000
/** Short for "refused", so an upgrade brings the features back without a restart. */
const REFUSED_TTL_MS = 5 * 60_000
const ALLOWED_TTL_MS = 30 * 60_000
const RETRY_MS = 60_000
/** How long a "refused" answer still counts while the plan cannot be re-read. */
const REFUSED_MAX_AGE_MS = 10 * 60_000

type Answer = { account: string; refused: boolean; readAt: number; checkAgainAt: number }

let answer: Answer | null = null
let inFlight: { account: string; request: Promise<boolean> } | null = null

/** The account's plan as the backend resolves it, or null when it cannot be read. */
async function readPlan(): Promise<string | null> {
  try {
    const res = await fetchWithFreshToken(
      (s) =>
        net.fetch(`${s.apiBase}/v1/users/me/usage-quota`, {
          headers: { Authorization: `Bearer ${s.token}`, 'X-App-Platform': 'windows' },
          signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
        }),
      'usage-quota'
    )
    if (!res.ok) return null
    const body = (await res.json()) as { plan_type?: unknown }
    return typeof body.plan_type === 'string' && body.plan_type ? body.plan_type : null
  } catch {
    return null
  }
}

async function check(account: string): Promise<boolean> {
  const plan = await readPlan()
  const now = Date.now()
  // The account changed while we were asking: this answer may belong to either one,
  // so ask again for the account that is signed in now.
  if (currentAccount() !== account) return screenAiRefusedByPlan()
  if (plan === null) {
    const last = answer?.account === account ? answer : null
    const refused = !!last?.refused && now - last.readAt < REFUSED_MAX_AGE_MS
    answer = { account, refused, readAt: last?.readAt ?? now, checkAgainAt: now + RETRY_MS }
    return refused
  }
  const refused = plan === FREE_PLAN
  answer = {
    account,
    refused,
    readAt: now,
    checkAgainAt: now + (refused ? REFUSED_TTL_MS : ALLOWED_TTL_MS)
  }
  return refused
}

function currentAccount(): string | null {
  const token = getBackendSession()?.token
  return token ? (tokenUid(token) ?? token) : null
}

/** True when the backend would answer 402 to this account's screen pictures, so
 *  they must not be sent. False for a paid plan and for a plan nobody could read. */
export async function screenAiRefusedByPlan(): Promise<boolean> {
  const account = currentAccount()
  if (!account) return false
  if (answer?.account === account && Date.now() < answer.checkAgainAt) return answer.refused
  if (inFlight?.account !== account) {
    const request = check(account).finally(() => {
      if (inFlight?.request === request) inFlight = null
    })
    inFlight = { account, request }
  }
  return inFlight.request
}

/** Test seam. */
export function __resetScreenAiPlanForTests(): void {
  answer = null
  inFlight = null
}
