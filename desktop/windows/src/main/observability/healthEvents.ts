// Two counts from installed builds: the app crashed, and the local database was
// damaged / repaired / not repaired. They carry the fields in HEALTH_FIELDS and
// nothing else: no paths, names, text, account id or memory dumps. A random
// installation id lets PostHog count installations instead of events.
import { app, net } from 'electron'
import { randomUUID } from 'crypto'
import { readFileSync, writeFileSync } from 'fs'
import { release } from 'os'
import { join } from 'path'
import { POSTHOG_HOST, POSTHOG_KEY } from '../../shared/posthog'
import type { DatabaseOutcome } from '../ipc/dbRecovery'

/** The last fault the app recorded before it died; `none` when there was none. */
export const CRASH_CODES = [
  'none',
  'uncaughtException',
  'unhandledRejection',
  'render-process-gone',
  'child-process-gone',
  'unresponsive'
] as const
export type CrashCode = (typeof CRASH_CODES)[number]

type HealthEventName = 'Windows App Crashed' | 'Windows Database Damage'

/** The only fields that may leave the machine, each with the values it may hold. */
const HEALTH_FIELDS: Record<string, RegExp> = {
  error_code: new RegExp(`^(${CRASH_CODES.join('|')}|other|SQLITE_[A-Z0-9_]{1,48})$`),
  outcome: /^(crashed|damaged|repaired|not_repaired)$/,
  app_version: /^\d[0-9A-Za-z.+-]{0,31}$/,
  windows_version: /^\d{1,3}(\.\d{1,6}){1,3}$/
}

/** Drops every field that is not listed, and every value the list does not allow. */
export function healthProperties(input: Record<string, unknown>): Record<string, string> {
  const properties: Record<string, string> = {}
  for (const [name, allowed] of Object.entries(HEALTH_FIELDS)) {
    const value = input[name]
    if (typeof value === 'string' && allowed.test(value)) properties[name] = value
  }
  return properties
}

function installationId(): string {
  const file = join(app.getPath('userData'), 'health-installation-id')
  try {
    const saved = readFileSync(file, 'utf-8').trim()
    if (/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(saved)) return saved
  } catch {
    // First event on this installation.
  }
  const id = randomUUID()
  try {
    writeFileSync(file, id, 'utf-8')
  } catch {
    // Unwritable profile: this event still counts, under its own id.
  }
  return id
}

// Omi starts with Windows, often before the network is up.
const RETRY_DELAYS_MS = [60_000, 600_000]

async function send(event: HealthEventName, input: Record<string, unknown>): Promise<void> {
  await app.whenReady()
  const body = JSON.stringify({
    api_key: POSTHOG_KEY,
    event,
    // The same id on a retry lets PostHog drop the copy.
    uuid: randomUUID(),
    timestamp: new Date().toISOString(),
    distinct_id: installationId(),
    properties: {
      ...healthProperties({
        ...input,
        app_version: app.getVersion(),
        windows_version: release()
      }),
      // No person profile or location. PostHog stores the sender's address unless
      // the event brings one of its own; an empty one counts as missing.
      $process_person_profile: false,
      $geoip_disable: true,
      $ip: '0.0.0.0'
    }
  })
  for (const delay of [...RETRY_DELAYS_MS, null]) {
    try {
      const response = await net.fetch(`${POSTHOG_HOST}/i/v0/e/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'omit',
        signal: AbortSignal.timeout(30_000),
        body
      })
      if (response.ok) return
    } catch {
      // Offline.
    }
    if (delay === null) return
    await new Promise((resolve) => setTimeout(resolve, delay).unref())
  }
}

const reported = new Set<string>()

/** Each event and outcome goes out at most once per launch. */
function reportOnce(event: HealthEventName, input: { outcome: string; error_code: string }): void {
  // The CI upgrade check kills the old app and starts this one on its profile.
  if (!app.isPackaged || process.env.GITHUB_ACTIONS === 'true') return
  if (reported.has(event + input.outcome)) return
  reported.add(event + input.outcome)
  void send(event, input).catch(() => {})
}

export function reportCrash(code: CrashCode): void {
  reportOnce('Windows App Crashed', { outcome: 'crashed', error_code: code })
}

export function reportDatabase(outcome: DatabaseOutcome, err: unknown): void {
  const code = err instanceof Error && 'code' in err ? err.code : undefined
  const known = typeof code === 'string' && HEALTH_FIELDS.error_code.test(code)
  reportOnce('Windows Database Damage', { outcome, error_code: known ? code : 'other' })
}
