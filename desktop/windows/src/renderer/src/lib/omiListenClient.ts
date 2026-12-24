import { auth } from './firebase'
import type { BackendSegment, ListenEvent, ListenMode, ListenSource } from '../../../shared/types'
import { getPreferences } from './preferences'
import { getWindowsDeviceIdHash } from './clientDevice'
import { trackEvent } from './analytics'
import { longReconnectBufferEnabled, refreshLongReconnectBuffer } from './longReconnectBuffer'

export type OmiListenCallbacks = {
  /** Fires once both the v4/listen WS and the requested audio source are ready. */
  onLocalCaptureReady?: () => void
  onConnected: () => void
  /** Fires for each batch of finalized segments. */
  onSegments: (segments: BackendSegment[]) => void
  /** Fires for type-tagged status events; renderer just logs. */
  onEvent: (event: ListenEvent) => void
  /** Fires for errors. `fatal` means the session is dead. */
  onError: (err: Error, fatal: boolean) => void
  /**
   * Fires when the WS closes AFTER it had connected (any code — clean 1000,
   * quota 1008, or abnormal 1005/1006). The Omi socket is dead, so no more
   * transcripts will arrive; the caller should fall back to keep recording.
   * `reason` is the backend's close text (e.g. `trial_expired`) — needed to tell
   * a quota/entitlement close apart from a generic drop. Pre-connect closes come
   * through `onError(_, fatal=true)` instead.
   */
  onClosed: (code: number, reason: string) => void
}

export type OmiListenHandle = {
  stop: () => void
  /** Ask a transcribe-stream session ('transcribe' mode) to flush its trailing
   * segment now instead of waiting out silence. No-op for 'conversation'
   * sessions and for lanes that never reached OPEN. */
  finalize: () => void
  /** Reopen the backend socket under the SAME session after a retryable drop.
   * The capture graph keeps feeding; PCM fed while closed is buffered by the main
   * process and flushed on open. A later 'connected' calls `onConnected` again. A
   * failed reopen arrives as `onError(_, true)`. */
  reconnect: () => Promise<void>
  /** The long-reconnect-buffer setting this session opened with; it never changes. */
  longReconnectBuffer: boolean
}

/** `Error.name` of a backend socket failure (a transport error, or a reconnect that
 *  could not reopen). The capture side is unaffected, so the session can be retried
 *  in place; source failures keep their DOMException name. */
export const LISTEN_TRANSPORT_ERROR = 'ListenTransportError'

const transportError = (message: string): Error =>
  Object.assign(new Error(message), { name: LISTEN_TRANSPORT_ERROR })

let nextSessionId = 1

/** Shared fallback shape: `recovered` = a long outage's audio was replayed,
 *  `degraded` = some of it was lost. */
function trackReconnectBuffer(
  outcome: 'recovered' | 'degraded',
  reason: 'offline' | 'buffer_full' | 'session_stopped',
  seconds: { replayed_seconds?: number; dropped_seconds: number }
): void {
  trackEvent('fallback_triggered', {
    component: 'stt_live_session',
    from: 'live',
    to: outcome === 'recovered' ? 'replay' : 'none',
    reason,
    outcome,
    ...seconds
  })
}

/**
 * Open a v4/listen session for one audio source. The main process owns the
 * WebSocket (needed to set the Authorization header) and, since Phase 2, the
 * hidden capture window owns the actual audio capture: this client opens the
 * session and OWNS the transcript flow in the CALLING window (byte-identical to
 * before), but the mic/system stream is acquired + fed remotely — we send an
 * `audio-start` command and the capture window's AudioSessionHost runs the
 * pipeline → VAD gate → listenFeed(sessionId). A source (mic/loopback) failure
 * comes back as a routed `audio-source-error` for this sessionId, surfaced here
 * as a fatal error (same shape as the old in-window capture failure).
 */
export async function startOmiListen(
  source: ListenSource,
  cb: OmiListenCallbacks,
  mode: Extract<ListenMode, 'conversation' | 'transcribe'> = 'conversation',
  clientConversationId?: string
): Promise<OmiListenHandle> {
  const user = auth.currentUser
  if (!user) throw new Error('Omi v4/listen requires sign-in.')
  const token = await user.getIdToken()
  const deviceIdHash = await getWindowsDeviceIdHash()
  const sessionId = `omi-listen-${Date.now()}-${nextSessionId++}`

  let stopped = false
  let probe: ReturnType<typeof setTimeout> | undefined
  const scheduleProbe = (): void => {
    clearTimeout(probe)
    probe = setTimeout(async () => {
      if (stopped || auth.currentUser?.uid !== user.uid) return
      try {
        const refreshed = await user.getIdToken()
        if (!stopped && auth.currentUser?.uid === user.uid) await open(refreshed)
      } catch {
        if (!stopped) scheduleProbe()
      }
    }, 300_000)
  }
  let storagePaused = false
  let backendConnected = false
  let audioSourceReady = false
  let readyNotified = false

  const notifyReady = (): void => {
    if (stopped || readyNotified || !audioSourceReady) return
    if (storagePaused) {
      cb.onLocalCaptureReady?.()
      return
    }
    if (!backendConnected) return
    readyNotified = true
    cb.onConnected()
  }

  const unsubMsg = window.omi.onListenMessage((msg) => {
    if (msg.sessionId !== sessionId) return
    if (msg.kind === 'storage-paused') {
      storagePaused = true
      backendConnected = false
      notifyReady()
      cb.onEvent({ type: 'listen_storage_full', raw: {} })
      scheduleProbe()
    } else if (msg.kind === 'storage-copy-failed') {
      clearTimeout(probe)
      window.omi.captureCommand({ type: 'audio-stop', sessionId })
      cb.onError(
        Object.assign(new Error('Recording stopped. Local recovery storage is unavailable.'), {
          name: 'ListenRecoveryError'
        }),
        true
      )
    } else if (msg.kind === 'connected') {
      clearTimeout(probe)
      storagePaused = false
      backendConnected = true
      // A reconnect of an already-live session: report the backend again.
      if (readyNotified) {
        if (!stopped) cb.onConnected()
        return
      }
      notifyReady()
    } else if (msg.kind === 'segments') {
      cb.onSegments(msg.segments)
    } else if (msg.kind === 'event') {
      cb.onEvent(msg.event)
    } else if (msg.kind === 'replayed') {
      trackReconnectBuffer(
        msg.droppedSeconds > 0 ? 'degraded' : 'recovered',
        msg.droppedSeconds > 0 ? 'buffer_full' : 'offline',
        { replayed_seconds: msg.replayedSeconds, dropped_seconds: msg.droppedSeconds }
      )
    } else if (msg.kind === 'error') {
      cb.onError(transportError(msg.message), msg.fatal)
    } else if (msg.kind === 'closed') {
      if (stopped) return
      if (readyNotified) {
        // Connected then dropped (clean, quota, or abnormal) → let the caller
        // end the session and surface an error. Pass the reason so a 1008
        // entitlement/quota close can be reported as such, not a bare code.
        cb.onClosed(msg.code, msg.reason)
      } else {
        // The full source + transport lane never became usable. Surface this as
        // an initial failure even when the backend socket briefly reached OPEN.
        cb.onError(new Error(`v4/listen closed (${msg.code}) ${msg.reason}`.trim()), true)
      }
    }
  })

  // The audio stream now lives in the capture window. A failure to acquire it (a
  // dead/blocked mic, no loopback track) arrives as a routed audio-source-error
  // for our sessionId — surface it as a fatal source failure.
  const unsubCapture = window.omi.onCaptureEvent((ev) => {
    if (stopped) return
    // The capture window crashed and respawned: its session map is empty, so the
    // still-open WebSocket would silently starve (frozen transcript, no error).
    // Re-issue audio-start — AudioSessionHost re-acquires the source and resumes
    // feeding this session. One seam covers every startOmiListen consumer.
    if (ev.type === 'capture-window-restarted') {
      audioSourceReady = false
      window.omi.captureCommand({ type: 'audio-start', sessionId, source })
      return
    }
    if (ev.type === 'audio-source-ready' && ev.sessionId === sessionId) {
      audioSourceReady = true
      notifyReady()
      return
    }
    if (ev.type !== 'audio-source-error' || ev.sessionId !== sessionId) return
    const error = new Error(ev.message || 'audio source failed')
    if (ev.name) error.name = ev.name
    cb.onError(error, true)
  })

  const language = getPreferences().language
  void refreshLongReconnectBuffer()
  const longReconnectBuffer = mode === 'conversation' && longReconnectBufferEnabled()
  const open = (idToken: string): Promise<void> =>
    window.omi
      .listenStart({
        sessionId,
        source,
        token: idToken,
        deviceIdHash,
        language,
        mode,
        clientConversationId,
        longReconnectBuffer
      })
      .catch((error: unknown) => {
        if (error instanceof Error && error.message.includes('ListenRecoveryError')) {
          throw Object.assign(
            new Error('Recording stopped. Check local audio recovery in Transcription settings.'),
            { name: 'ListenRecoveryError' }
          )
        }
        throw error
      })

  try {
    await open(token)
  } catch (e) {
    unsubMsg()
    unsubCapture()
    throw e
  }

  // Ask the capture window to acquire this source and stream it (VAD-gated) into
  // the session we just opened.
  window.omi.captureCommand({ type: 'audio-start', sessionId, source })

  return {
    longReconnectBuffer,
    stop: (): void => {
      stopped = true
      clearTimeout(probe)
      unsubMsg()
      unsubCapture()
      window.omi.captureCommand({ type: 'audio-stop', sessionId })
      void window.omi.listenStop(sessionId).then((lostSeconds) => {
        if (lostSeconds > 0) {
          trackReconnectBuffer('degraded', 'session_stopped', { dropped_seconds: lostSeconds })
        }
      })
    },
    finalize: (): void => {
      window.omi.listenFinalize(sessionId)
    },
    reconnect: async (): Promise<void> => {
      if (stopped || storagePaused) return
      try {
        // getIdToken refreshes an expired token; the session may be hours old.
        const refreshedToken = await user.getIdToken()
        if (stopped) return
        await open(refreshedToken)
      } catch (e) {
        if (!stopped)
          cb.onError(
            e instanceof Error && e.name === 'ListenRecoveryError'
              ? e
              : transportError(e instanceof Error ? e.message : String(e)),
            true
          )
      }
    }
  }
}
