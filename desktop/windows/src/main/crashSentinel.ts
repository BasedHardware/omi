// Clean-shutdown sentinel — crash detection across launches.
//
// Windows cannot tell a crash from a clean exit on the NEXT launch: a hard crash,
// an OS kill, or a main-process death that bypasses uncaughtException all just
// leave the process gone, with nothing recorded. macOS solves this with
// `lastSessionCleanExit` (a UserDefaults bool cleared to dirty at every launch and
// set clean only in applicationWillTerminate) + AnalyticsManager.detectAndReportCrash.
// This mirrors that shape, with no user-visible banner or recovery UI:
//
//   - On boot: read the persisted flag. If the PREVIOUS session left it dirty
//     (wrote "running" but never reached the quit path), count one crash with the
//     last fault that session recorded. Then mark THIS session dirty.
//   - On the real quit path (will-quit) and when Windows ends the session (shutdown,
//     restart, sign-out — no will-quit then): mark the flag clean.
//
// A kill from Task Manager and a power cut also leave the flag dirty, so they count.
//
// The flag is written EAGERLY and synchronously, so a hard crash — which never
// reaches markCleanExit — leaves it dirty and is correctly detected next launch.
// A normal quit writes clean, so the next launch does NOT report: only an actual
// crash (flag left dirty) reports, never a double-count.
import { app } from 'electron'
import { join } from 'path'
import { appendFileSync, readFileSync, writeFileSync } from 'fs'
import { CRASH_CODES, reportCrash, type CrashCode } from './observability/healthEvents'

/** `fault` is the last fault the running session recorded. */
export type Sentinel = { cleanExit: boolean; fault?: CrashCode }

/**
 * Pure: did the previous session crash? A missing sentinel (first launch ever, or
 * a freshly wiped profile) is NOT a crash — only an explicit dirty flag counts
 * (the previous launch wrote "running" but never wrote "clean"). This is what
 * keeps a first run from reporting a phantom crash.
 */
export function previousSessionCrashed(prev: Sentinel | null): boolean {
  return prev?.cleanExit === false
}

export type SentinelDeps = {
  /** Read + parse the persisted sentinel; null when absent/corrupt. */
  read: () => Sentinel | null
  /** Persist the sentinel synchronously. */
  write: (s: Sentinel) => void
  /** Report the detected crash. Called at most once per boot. */
  report: (fault: CrashCode) => void
}

/**
 * Pure orchestration (deps injected for tests): report a crash if the previous
 * session was left dirty, then mark THIS session dirty/running. Returns whether a
 * crash was detected on this boot. Marking dirty eagerly is the whole mechanism —
 * a session that dies before markCleanExit stays dirty and is caught next launch.
 */
export function runCrashDetection(deps: SentinelDeps): boolean {
  const previous = deps.read()
  const crashed = previousSessionCrashed(previous)
  if (crashed) deps.report(previous?.fault ?? 'none')
  deps.write({ cleanExit: false })
  return crashed
}

function sentinelFile(): string {
  return join(app.getPath('userData'), 'clean-exit-sentinel.json')
}

// Exported so a test can feed real garbage / truncated JSON / valid content
// through the REAL parse+degrade path against a real file (not the injected-deps
// mock) — the "corrupt → null → no report" safety is the recurring lesson this
// program keeps relearning, so it's asserted by running I/O, not just reasoning.
export function readSentinelFile(): Sentinel | null {
  try {
    const raw = JSON.parse(readFileSync(sentinelFile(), 'utf-8')) as Partial<Sentinel>
    if (typeof raw?.cleanExit !== 'boolean') return null
    const fault = CRASH_CODES.find((code) => code === raw.fault)
    return fault ? { cleanExit: raw.cleanExit, fault } : { cleanExit: raw.cleanExit }
  } catch {
    // Missing or corrupt → treat as absent (no crash report). Never throw from
    // the crash path.
    return null
  }
}

export function writeSentinelFile(s: Sentinel): void {
  try {
    writeFileSync(sentinelFile(), JSON.stringify(s), 'utf-8')
  } catch {
    /* best-effort; a sentinel we can't write just means the next launch can't
       distinguish this session's exit — never worth throwing over. */
  }
}

let bootCrashDetected = false
/** This process owns the flag: set at boot, cleared by a clean exit. */
let running = false

/**
 * Wire the real deps and run detection once at startup. Must run AFTER the
 * single-instance lock (so a losing duplicate process never reads/rewrites the live
 * instance's sentinel). Returns whether a crash was detected this boot.
 */
export function initCrashSentinel(): boolean {
  running = true
  // Windows shutdown, restart and sign-out end the process without will-quit.
  app.on('browser-window-created', (_e, win) => win.on('session-end', markCleanExit))
  bootCrashDetected = runCrashDetection({
    read: readSentinelFile,
    write: writeSentinelFile,
    report: reportCrash
  })
  return bootCrashDetected
}

/** Whether the previous session was detected as a crash on this boot (E2E/debug). */
export function crashDetectedOnBoot(): boolean {
  return bootCrashDetected
}

/** Remember the last fault, so a crash that follows it can be told apart. Faults
 *  during a clean exit are ignored: the flag must stay clean. */
function noteFault(kind: string): void {
  const fault = CRASH_CODES.find((code) => code === kind)
  if (running && fault) writeSentinelFile({ cleanExit: false, fault })
}

/** Write a fatal event to crash.log and remember it for the next launch.
 *  Best-effort: never throws from a crash handler. */
export function logFatal(kind: string, detail: unknown): void {
  const body = detail instanceof Error ? (detail.stack ?? detail.message) : String(detail)
  try {
    // Resolve the path at call time, not module load: the sandbox block in index.ts
    // re-pins userData, and a path captured at import would send sandbox-mode
    // crash logs to the production profile.
    appendFileSync(
      join(app.getPath('userData'), 'crash.log'),
      `${new Date().toISOString()} [${kind}] ${body}\n`
    )
  } catch {
    /* best-effort; never throw from a crash handler */
  }
  noteFault(kind)
  console.error(`[fatal] ${kind}:`, detail)
}

/** Mark a clean exit on the real quit path. Cheap synchronous write — call early
 *  in will-quit, before the heavier teardown. */
export function markCleanExit(): void {
  if (!running) return
  running = false
  writeSentinelFile({ cleanExit: true })
}
