// The impure meeting-detection orchestrator: wires the native signal sources
// (ConsentStore watcher, foreground-change hook, process snapshot) into the
// pure detector state machine, and turns its effects into UX — the meeting
// toast and the capture-window auto-capture commands.
//
// Event-driven by design: evaluation runs only on (a) a ConsentStore registry
// change, (b) a foreground-window change, (c) a machine deadline (debounce /
// end-grace expiry), or (d) a settings change — never on a poll. Triggers are
// coalesced through a 250ms timer so a burst (app switch + mic grab) costs one
// snapshot.
import { app, type WebContents } from 'electron'
import { join } from 'path'
import { readFileSync } from 'fs'
import {
  step,
  initialDetectorState,
  type DetectorConfig,
  type DetectorEffect,
  type DetectorSignals,
  type DetectorState
} from './detector'
import {
  bundledPatterns,
  sanitizePatterns,
  matchTier1,
  pickAgreedMatch,
  type MeetingPatterns
} from './patterns'
import { listProcessNames } from './processSnapshot'
import { readMicCaptureEntries, watchMicConsentStore, type MicConsentWatcher } from './micConsentStore'
import { getForegroundExePath, getForegroundWindowTitle, subscribeForegroundChange } from '../usage/nativeForeground'
import { showMeetingToast, hideMeetingToast, getCurrentMeetingToast } from '../insight/toastWindow'
import { onCaptureEventInMain } from '../ipc/captureBridge'
import { getAppSettings, setAppSettings } from '../appSettings'
import { getLocalDataId, getLocalDataOwner, onLocalDataChange } from '../rewind/rewindAccount'
import type { CaptureCommand, MeetingToastAction, MeetingToastPayload } from '../../shared/types'

const DEBOUNCE_MS = 3000
const COALESCE_MS = 250
const CAPTURE_START_TIMEOUT_MS = 5000
const LOST_CHECK_MS = 1000

type Deps = { getCaptureWc: () => WebContents | null }

let deps: Deps | null = null
let patterns: MeetingPatterns | null = null
let state: DetectorState = initialDetectorState
let watcher: MicConsentWatcher | null = null
let unsubForeground: (() => void) | null = null
let unsubCaptureEvents: (() => void) | null = null
let unsubLocalData: (() => void) | null = null
let coalesceTimer: NodeJS.Timeout | null = null
let deadlineTimer: NodeJS.Timeout | null = null
let captureStartupTimer: NodeJS.Timeout | null = null
let running = false

// The meeting currently being surfaced/captured (set on 'meeting-started').
let currentMeeting: {
  id: string
  appName: string
  capturing: boolean
  captureAttemptId: number | null
} | null = null
// A save can fail after its meeting is over, so these outlive currentMeeting: what each
// attempt recorded, and the cards still to be shown for text that was lost. They end with the
// local data the attempt started in. `owner` is known from its first report on.
type Recorded = { meetingId: string; appName: string; localData: number; owner?: string }
const attempts = new Map<number, Recorded>()
let lost: Recorded[] = []
let lostCard: MeetingToastPayload | null = null
// The capture that the card on screen reports on.
let cardOf: { card: MeetingToastPayload; recorded: Recorded } | null = null
let lostTimer: NodeJS.Timeout | null = null
let nextMeetingSeq = 1
let nextCaptureAttemptSeq = 1

// E2E only (OMI_E2E=1): when set, evaluate() uses these signals instead of the
// native sources, so the whole pipeline (machine → toast → capture command) is
// drivable hermetically from the _electron harness.
let injectedSignals: DetectorSignals | null = null
// E2E only: shrink debounce/grace + force mode so tests run in seconds.
let configOverride: Partial<DetectorConfig> | null = null
// E2E only: meeting-capture-status events seen by main (proves the full
// main → capture-window → main round trip without auth or network).
const statusLog: string[] = []

/** Load the pattern list: <userData>/meeting-patterns.json override when valid,
 *  else the bundled default. Read once per process (restart to pick up edits). */
function loadPatterns(): MeetingPatterns {
  if (patterns) return patterns
  try {
    const raw = readFileSync(join(app.getPath('userData'), 'meeting-patterns.json'), 'utf-8')
    const override = sanitizePatterns(JSON.parse(raw))
    if (override) {
      console.log('[meeting] using pattern override from userData/meeting-patterns.json')
      patterns = override
      return patterns
    }
    console.warn('[meeting] invalid meeting-patterns.json override — using bundled patterns')
  } catch {
    /* no override — the normal case */
  }
  patterns = bundledPatterns()
  return patterns
}

function config(): DetectorConfig {
  const m = getAppSettings().meeting
  return {
    debounceMs: DEBOUNCE_MS,
    endGraceMs: m.endGraceMinutes * 60_000,
    mode: m.mode,
    perApp: m.perApp,
    ...configOverride
  }
}

function computeSignals(): DetectorSignals {
  if (injectedSignals) return injectedSignals
  const p = loadPatterns()
  const tier2Ids = readMicCaptureEntries().map((e) => e.id)
  const matches = matchTier1(
    listProcessNames(),
    { exePath: getForegroundExePath(), title: getForegroundWindowTitle() },
    p
  )
  return {
    candidate: matches.length > 0,
    agreed: pickAgreedMatch(matches, tier2Ids, p),
    tier2Ids
  }
}

function sendCaptureCommand(cmd: CaptureCommand): boolean {
  const wc = deps?.getCaptureWc()
  if (!wc || wc.isDestroyed()) {
    console.warn('[meeting] no capture window — cannot send', cmd.type)
    return false
  }
  // Main-originated command: tag with the capture window's own id (same pattern
  // as the E2E VAD hook) — meeting events are broadcast, not owner-routed.
  wc.send('omi-capture:cmd', { cmd, ownerId: wc.id })
  return true
}

function startCapture(): boolean {
  if (!currentMeeting) return false
  if (currentMeeting.capturing) return true
  const attemptId = nextCaptureAttemptSeq++
  // Only mark capturing once the command actually reached a live capture
  // window — otherwise `capturing` would latch true (toast lying "Omi is
  // capturing") with nothing recording when the capture window is absent.
  const sent = sendCaptureCommand({
    type: 'meeting-capture-start',
    meetingId: currentMeeting.id,
    attemptId,
    appName: currentMeeting.appName
  })
  if (sent) {
    currentMeeting.capturing = true
    currentMeeting.captureAttemptId = attemptId
    attempts.set(attemptId, {
      meetingId: currentMeeting.id,
      appName: currentMeeting.appName,
      localData: getLocalDataId()
    })
    armCaptureStartupTimeout(currentMeeting.id, attemptId)
  }
  return sent
}

/** A card about lost text that went away by itself or was dismissed has done its job. */
function settleLostCard(): void {
  if (!lostCard || getCurrentMeetingToast() === lostCard) return
  lost.shift()
  lostCard = null
}

/** Shows a card of a running meeting. A card about lost text it replaces comes back later. */
function showCard(
  payload: MeetingToastPayload,
  recorded = attempts.get(currentMeeting?.captureAttemptId ?? -1)
): void {
  settleLostCard()
  lostCard = null
  const { meetingId, appName, kind } = payload
  // The question whether to record is about this computer, not about a capture.
  cardOf =
    kind === 'ask'
      ? null
      : {
          card: payload,
          recorded: recorded ?? { meetingId, appName, localData: getLocalDataId() }
        }
  showMeetingToast(payload)
}

/** False once the local data was cleared, or is another account's. */
function stillHere(recorded: Recorded): boolean {
  const here = getLocalDataOwner()
  if (recorded.localData !== getLocalDataId()) return false
  return !here || !recorded.owner || recorded.owner === here
}

/** Ends what belongs to local data that is gone: its capture, its reports and its cards. */
function dropEnded(): void {
  const current = attempts.get(currentMeeting?.captureAttemptId ?? -1)
  if (current && !stillHere(current)) stopCapture()
  for (const [id, recorded] of attempts) if (!stillHere(recorded)) attempts.delete(id)
  if (cardOf && !stillHere(cardOf.recorded)) {
    if (getCurrentMeetingToast() === cardOf.card) hideMeetingToast()
    cardOf = null
  }
  settleLostCard()
  lost = lost.filter(stillHere)
  if (!lostTimer) tellLost()
}

/** Shows the cards about lost text one by one, each once no other meeting card is up: a
 *  running capture keeps its Stop button. */
function tellLost(): void {
  settleLostCard()
  // Until the local data is handed over it is not known whose computer this is now.
  const waiting = lost.length > 0 && getLocalDataOwner() !== null
  if (waiting && !getCurrentMeetingToast()) {
    const { meetingId, appName } = lost[0]
    lostCard = { meetingId, appName, kind: 'error', errorKind: 'save' }
    cardOf = { card: lostCard, recorded: lost[0] }
    showMeetingToast(lostCard)
  }
  lostTimer = waiting ? setTimeout(tellLost, LOST_CHECK_MS) : null
}

function clearCaptureStartupTimeout(): void {
  if (captureStartupTimer) clearTimeout(captureStartupTimer)
  captureStartupTimer = null
}

function armCaptureStartupTimeout(meetingId: string, attemptId: number): void {
  clearCaptureStartupTimeout()
  captureStartupTimer = setTimeout(() => {
    captureStartupTimer = null
    if (
      !currentMeeting?.capturing ||
      currentMeeting.id !== meetingId ||
      currentMeeting.captureAttemptId !== attemptId
    )
      return
    console.warn('[meeting] capture startup timed out')
    stopCapture()
    showCard({
      meetingId: currentMeeting.id,
      appName: currentMeeting.appName,
      kind: 'error',
      errorKind: 'startup'
    })
  }, CAPTURE_START_TIMEOUT_MS)
}

function stopCapture(): void {
  if (!currentMeeting?.capturing || currentMeeting.captureAttemptId === null) return
  clearCaptureStartupTimeout()
  const attemptId = currentMeeting.captureAttemptId
  currentMeeting.capturing = false
  currentMeeting.captureAttemptId = null
  sendCaptureCommand({ type: 'meeting-capture-stop', meetingId: currentMeeting.id, attemptId })
}

/** Hide the shared toast window ONLY if the meeting card currently on it belongs
 *  to this meeting — never clobber a proactive insight toast that replaced it. A card
 *  about lost text stays: it matters most once the meeting is over. */
function hideOwnMeetingToast(): void {
  const card = getCurrentMeetingToast()
  if (currentMeeting && card?.meetingId === currentMeeting.id && card !== lostCard) {
    hideMeetingToast()
  }
}

/** Consume the one-time first-run flag (true exactly once). */
function takeFirstRun(): boolean {
  const s = getAppSettings().meeting
  if (s.firstRunToastShown) return false
  setAppSettings({ meeting: { ...s, firstRunToastShown: true } })
  return true
}

function handleEffect(effect: DetectorEffect): void {
  if (effect.type === 'meeting-started') {
    currentMeeting = {
      id: `meeting-${Date.now()}-${nextMeetingSeq++}`,
      appName: effect.match.name,
      capturing: false,
      captureAttemptId: null
    }
    console.log(
      `[meeting] started: ${effect.match.name} (${effect.match.tier2Key}) mode=${effect.mode}`
    )
    const captureSent = effect.mode === 'auto' ? startCapture() : false
    showCard({
      meetingId: currentMeeting.id,
      appName: currentMeeting.appName,
      kind: effect.mode === 'auto' ? (captureSent ? 'starting' : 'error') : 'ask',
      ...(effect.mode === 'auto' && !captureSent ? { errorKind: 'startup' as const } : {}),
      firstRun: takeFirstRun()
    })
  } else {
    // meeting-ended: finalize the session (same stop path as the toast's Stop)
    // and drop the toast if it's still OUR meeting card (not an insight that
    // replaced it).
    console.log(`[meeting] ended: ${effect.match.name}`)
    stopCapture()
    hideOwnMeetingToast()
    currentMeeting = null
  }
}

/** True when detection can do nothing: global mode 'off' with no per-app
 *  override enabling anything. Skips the snapshot/registry work entirely while
 *  idle (injected E2E signals bypass the fast-path so tests stay in control). */
function detectionDisabled(): boolean {
  const m = getAppSettings().meeting
  return m.mode === 'off' && !Object.values(m.perApp).some((v) => v !== 'off')
}

function evaluate(): void {
  if (!running) return
  if (!injectedSignals && !configOverride && detectionDisabled() && state.phase === 'idle') return
  const now = Date.now()
  const result = step(state, computeSignals(), now, config())
  state = result.state
  for (const e of result.effects) handleEffect(e)
  if (deadlineTimer) {
    clearTimeout(deadlineTimer)
    deadlineTimer = null
  }
  if (result.deadline !== null) {
    deadlineTimer = setTimeout(evaluate, Math.max(50, result.deadline - now))
  }
}

/** Coalesce trigger bursts (foreground change + registry change) into one
 *  snapshot+evaluate pass. */
function scheduleEvaluate(): void {
  if (!running || coalesceTimer) return
  coalesceTimer = setTimeout(() => {
    coalesceTimer = null
    evaluate()
  }, COALESCE_MS)
}

/** A meeting-toast button was clicked (wired from ipc/meeting.ts). */
export function meetingToastAction(meetingId: string, action: MeetingToastAction): void {
  if (!currentMeeting || currentMeeting.id !== meetingId) {
    hideMeetingToast() // stale toast for a meeting that already ended
    return
  }
  if (action === 'start') {
    const sent = startCapture()
    showCard({
      meetingId: currentMeeting.id,
      appName: currentMeeting.appName,
      kind: sent ? 'starting' : 'error',
      ...(!sent ? { errorKind: 'startup' as const } : {})
    })
  } else if (action === 'stop') {
    stopCapture()
    hideMeetingToast()
  } else {
    hideMeetingToast()
  }
}

/** Settings changed (mode/grace/overrides) — re-evaluate against the new config. */
export function meetingSettingsChanged(): void {
  if (running) scheduleEvaluate()
}

export function startMeetingMonitor(d: Deps): void {
  if (running || process.platform !== 'win32') return
  deps = d
  running = true
  state = initialDetectorState
  // Tier 2 changes (the primary trigger): an app starting/stopping mic capture.
  watcher = watchMicConsentStore(scheduleEvaluate)
  if (!watcher) console.warn('[meeting] ConsentStore watcher unavailable — Tier 2 is event-blind')
  // Tier 1 title changes: switching to/away from a meeting tab.
  unsubForeground = subscribeForegroundChange(scheduleEvaluate)
  unsubCaptureEvents = onCaptureEventInMain((ev) => {
    // The capture window was recreated (crash/reload): a meeting we were
    // capturing lost its session there. Re-issue meeting-capture-start so the
    // new window resumes recording, instead of silently stopping while the
    // toast keeps claiming capture.
    if (ev.type === 'capture-window-restarted') {
      if (currentMeeting?.capturing) {
        clearCaptureStartupTimeout()
        currentMeeting.capturing = false // startCapture re-sets it on a live send
        currentMeeting.captureAttemptId = null
        const sent = startCapture()
        showCard({
          meetingId: currentMeeting.id,
          appName: currentMeeting.appName,
          kind: sent ? 'starting' : 'error',
          ...(!sent ? { errorKind: 'startup' as const } : {})
        })
      }
      return
    }
    // Keep the toast honest: if the capture window reports an error, drop the
    // "Omi is capturing" notice instead of lying.
    if (ev.type !== 'meeting-capture-status') return
    if (process.env.OMI_E2E === '1') statusLog.push(`${ev.meetingId}:${ev.status}`)
    const attempt = attempts.get(ev.attemptId)
    if (attempt && ev.owner && !attempt.owner) {
      attempt.owner = ev.owner
      dropEnded()
    }
    const recorded = attempts.get(ev.attemptId)
    if (ev.status === 'saved' || ev.status === 'save-error') {
      attempts.delete(ev.attemptId)
      if (ev.status === 'save-error' && recorded?.owner) {
        console.warn('[meeting] the transcript could not be saved:', ev.message)
        lost.push(recorded)
        if (!lostTimer) tellLost()
      }
      return
    }
    if (ev.status === 'startup-error') attempts.delete(ev.attemptId)
    if (!currentMeeting || ev.meetingId !== currentMeeting.id) return
    if (ev.attemptId !== currentMeeting.captureAttemptId) return
    if (ev.status === 'started') {
      clearCaptureStartupTimeout()
      if (currentMeeting.capturing && getCurrentMeetingToast()?.meetingId === currentMeeting.id) {
        // Do not resurrect a success notice the user dismissed, or replace an
        // insight that took over the shared toast while startup was pending.
        showCard({
          meetingId: currentMeeting.id,
          appName: currentMeeting.appName,
          kind: 'capturing'
        })
      }
    } else if (ev.status === 'startup-error' || ev.status === 'runtime-error') {
      clearCaptureStartupTimeout()
      console.warn('[meeting] capture failed:', ev.message)
      // Stop every sibling lane before clearing the state. Otherwise one lane
      // can keep recording after the other fails while the notice is gone.
      stopCapture()
      showCard(
        {
          meetingId: currentMeeting.id,
          appName: currentMeeting.appName,
          kind: 'error',
          errorKind: ev.status === 'startup-error' ? 'startup' : 'runtime'
        },
        recorded
      )
    }
  })
  unsubLocalData = onLocalDataChange(dropEnded)
  // Pick up a meeting already in progress at app start — coalesced, so the
  // first snapshot/registry read stays off the ready-to-show critical path.
  scheduleEvaluate()
  console.log('[meeting] monitor started')
}

export function stopMeetingMonitor(): void {
  if (!running) return
  running = false
  watcher?.stop()
  watcher = null
  unsubForeground?.()
  unsubForeground = null
  unsubCaptureEvents?.()
  unsubCaptureEvents = null
  unsubLocalData?.()
  unsubLocalData = null
  if (coalesceTimer) clearTimeout(coalesceTimer)
  coalesceTimer = null
  if (deadlineTimer) clearTimeout(deadlineTimer)
  deadlineTimer = null
  if (lostTimer) clearTimeout(lostTimer)
  lostTimer = null
  lostCard = null
  cardOf = null
  lost = []
  attempts.clear()
  clearCaptureStartupTimeout()
  stopCapture()
  currentMeeting = null
  state = initialDetectorState
  console.log('[meeting] monitor stopped')
}

/** E2E-only debug surface (guarded by OMI_E2E at the call site in index.ts):
 *  inject fake signals and read the machine phase, so the whole wiring is
 *  testable without Zoom or a real mic user. */
export function meetingDebug(): {
  inject: (sig: DetectorSignals | null) => void
  override: (cfg: Partial<DetectorConfig> | null) => void
  phase: () => string
  capturing: () => boolean
  statusLog: () => string[]
  running: () => boolean
} {
  return {
    // The monitor starts on ready-to-show — tests must wait for this before
    // injecting (an inject against a stopped monitor is dropped).
    running: () => running,
    inject: (sig): void => {
      injectedSignals = sig
      evaluate() // immediate, not coalesced — tests control timing explicitly
    },
    override: (cfg): void => {
      configOverride = cfg
    },
    phase: () => state.phase,
    capturing: () => !!currentMeeting?.capturing,
    statusLog: () => [...statusLog]
  }
}
