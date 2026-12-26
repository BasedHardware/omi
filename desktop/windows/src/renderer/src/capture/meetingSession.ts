// One auto-captured meeting session (mic + system-audio lanes), running INSIDE
// the capture window — started/stopped by main's meeting monitor via
// 'meeting-capture-start' / 'meeting-capture-stop' commands.
//
// LANE WIRING (matches useRecorder's screen path):
//  - System (remote) lane: transcription-only ('transcribe'). It is saved LOCALLY
//    only, so it never needs a server-side conversation — riding transcribe-stream
//    keeps it out of the backend's racy per-uid /v4/listen conversation pointer,
//    the same reason the screen recorder uses 'transcribe' for its system lane.
//  - Mic lane: backend-owned /v4/listen ('conversation') — the cloud creates its
//    own titled conversation from the mic stream. Opened here ONLY when no
//    continuous mic session is already running.
//
// C6 (double mic-session race): if the always-on continuous mic session is
// running, it ALREADY streams the mic to /v4/listen. Opening a second mic
// /v4/listen for the same audio spawns a duplicate, racing conversation socket
// (the backend coalesces same-uid conversation sockets). So the mic lane DEFERS
// to the continuous session when `isLiveMicSessionActive()` — the meeting then
// captures only the remote/system side. When nothing else owns the mic, the
// meeting opens the mic lane itself.
//
// LOCAL-SAVE POLICY: the local "Meeting" row saves ONLY the system-audio
// (remote-side) transcript. The mic side is backend-owned (its own cloud
// conversation, via either the continuous session or this meeting's mic lane), so
// saving mic lines here too would duplicate it.
import { auth, onAuthStateChanged } from '../lib/firebase'
import { captureOwner } from '../lib/ownerGuard'
import {
  LISTEN_CLOSED_ERROR,
  LISTEN_TRANSPORT_ERROR,
  startTranscription,
  type TranscriptionHandle
} from '../lib/transcriptionClient'
import {
  canResumeAfterOutage,
  connectionWasStable,
  isRateLimitedDropError,
  MAX_RECONNECT_ATTEMPTS,
  reconnectDelayJitteredMs
} from './liveRescue'
import {
  getLiveMicSessionHealth,
  holdLiveMicResume,
  onLiveMicSessionHealth,
  waitForLiveMicSessionReady
} from './liveMicSession'
import type { ListenSource, TranscriptLine } from '../../../shared/types'

export type MeetingSessionHandle = {
  /** Finalize: stop both lanes and save the conversation. Resolves when saved. */
  stop: () => Promise<void>
}

/** The local "Meeting" conversation carries the system-audio (remote-side)
 *  transcript only; the mic lane is backend-owned (its own cloud conversation),
 *  so including mic lines here would duplicate them. */
export function formatMeetingTranscript(system: TranscriptLine[]): string {
  return system
    .map((l) => (l.speaker ? `${l.speaker}: ${l.text}` : l.text))
    .join('\n')
    .trim()
}

// The transcribe stream closes 1008 `Idle timeout: no audio for 60s` when the
// system lane is quiet (nobody speaking, VAD gate closed). That is not a failure:
// reopen the lane in place a few times before reporting it.
const IDLE_CLOSE = /Idle timeout: no audio for \d+s/
const MAX_IDLE_RESTARTS = 3

export async function startMeetingSession(args: {
  appName: string
  onError: (message: string) => void
  signal?: AbortSignal
}): Promise<MeetingSessionHandle> {
  const startedAt = Date.now()
  const systemLines: TranscriptLine[] = []
  let stopped = args.signal?.aborted ?? false
  const startingHandles = new Set<TranscriptionHandle>()
  let systemHandle: TranscriptionHandle | null = null
  let idleRestarts = 0
  let releaseMicHold = (): void => {}
  let offLiveMicHealth = (): void => {}
  let offSession = (): void => {}
  // A meeting ends with its session: both lanes need the account that started it.
  const startedBy = auth.currentUser?.uid ?? null
  const sameOwner = captureOwner()
  // The system lane's text exists only here, so an expired session saves it too. The main
  // process then decides: it takes the text only into the local data the meeting started in.
  const localDataId = window.omi.localDataId?.().catch(() => undefined)
  const store = async (): Promise<void> => {
    const transcript = formatMeetingTranscript(systemLines)
    const mine = sameOwner()
    if (!transcript || (!mine && auth.currentUser)) return
    const conversation = {
      id: `local-${crypto.randomUUID()}`,
      startedAt,
      endedAt: Date.now(),
      transcript: `Meeting (${args.appName})\n\n${transcript}`,
      createdAt: Date.now()
    }
    const startedIn = await localDataId
    if (mine) await window.omi.insertLocalConversation(conversation, startedIn)
    else if (startedIn === undefined || !startedBy) throw new Error('its account is not known')
    else await window.omi.insertLocalConversation(conversation, startedIn, startedBy)
    window.omi.notifyConversationsChanged()
  }
  // One save per meeting. Stop waits for one that an expired session has begun.
  let saving: Promise<void> | null = null
  const save = (): Promise<void> => (saving ??= store())
  // One server conversation for the meeting's microphone, however often it reconnects.
  const micConversationId = crypto.randomUUID()
  // Reconnect state per lane. `openedAt` stays undefined until the lane first connects.
  type Drops = {
    attempts: number
    openedAt?: number | null
    timer?: ReturnType<typeof setTimeout>
  }
  const drops: Record<ListenSource, Drops> = { mic: { attempts: 0 }, system: { attempts: 0 } }
  let micHandle: TranscriptionHandle | null = null

  // Reopens a lane whose socket dropped, after a pause and a limited number of times.
  // False means the caller must report the error. Audio already sent is never resent.
  const retryDrop = (source: ListenSource, e: Error): boolean => {
    const lane = drops[source]
    if (lane.openedAt === undefined) return false
    const reopening = source === 'system' && systemHandle === null
    const socketLost = e.name === LISTEN_CLOSED_ERROR || e.name === LISTEN_TRANSPORT_ERROR
    if (!socketLost && !reopening) return false
    if (IDLE_CLOSE.test(e.message) || !canResumeAfterOutage(e.message, e.name)) return false
    // One drop can arrive twice: as a transport error, then as the close.
    if (lane.timer) return true
    if (connectionWasStable(lane.openedAt, Date.now())) lane.attempts = 0
    lane.openedAt = null
    if (lane.attempts >= MAX_RECONNECT_ATTEMPTS) return false
    lane.attempts++
    if (source === 'system' && systemHandle) {
      startingHandles.delete(systemHandle)
      systemHandle.stop()
      systemHandle = null
    }
    lane.timer = setTimeout(
      () => {
        lane.timer = undefined
        // The mic reopens its own session. A transcribe session ends with its socket, so
        // the system lane starts a new one; a failed start reports through onError.
        if (source === 'mic') micHandle?.reconnect()
        else startLane('system', 'transcribe').catch(() => {})
      },
      reconnectDelayJitteredMs(lane.attempts, { rateLimited: isRateLimitedDropError(e.message) })
    )
    return true
  }

  const stopStartingHandles = (): void => {
    stopped = true
    clearTimeout(drops.mic.timer)
    clearTimeout(drops.system.timer)
    releaseMicHold()
    offLiveMicHealth()
    offSession()
    for (const handle of startingHandles) {
      try {
        handle.stop()
      } catch {
        /* ignore */
      }
    }
  }
  args.signal?.addEventListener('abort', stopStartingHandles, { once: true })

  // The main window reports a new session before this window's own sign-in state follows.
  const onSession = (uid: string | null): void => {
    if (stopped || uid === startedBy) return
    stopStartingHandles()
    if (uid === null) {
      save().catch((e) => console.warn('[meeting-session] save failed:', (e as Error).message))
    }
    args.onError('the session of this meeting ended')
  }
  const offAuth = onAuthStateChanged(auth, (user) => onSession(user?.uid ?? null))
  const offCommand = window.omi.onCaptureCommand?.((cmd) => {
    if (cmd.type === 'auth-changed') onSession(cmd.uid)
  })
  offSession = () => {
    offAuth()
    offCommand?.()
  }

  // Both lanes ride the normal capture path: startTranscription opens the
  // main-process listen WS and issues the audio-start command that
  // AudioSessionHost (this window) services with a VAD-gated stream. The system
  // lane is transcription-only ('transcribe') and saved locally; the mic lane is
  // backend-owned ('conversation').
  const startLane = (
    source: ListenSource,
    mode: 'conversation' | 'transcribe'
  ): Promise<TranscriptionHandle> =>
    startTranscription(
      source,
      {
        onLine: (line) => {
          drops[source].attempts = 0
          if (!stopped && source === 'system') systemLines.push(line)
        },
        onInterim: () => {},
        onBackend: () => {
          drops[source].openedAt = Date.now()
        },
        onError: (e) => {
          console.warn(`[meeting-session] ${source} lane error:`, e.message)
          if (stopped) return
          if (
            source === 'system' &&
            IDLE_CLOSE.test(e.message) &&
            idleRestarts < MAX_IDLE_RESTARTS
          ) {
            idleRestarts++
            const idle = systemHandle
            systemHandle = null
            if (idle) {
              startingHandles.delete(idle)
              try {
                idle.stop()
              } catch {
                /* ignore */
              }
            }
            // A failed restart reports through this same onError.
            startLane('system', 'transcribe').catch(() => {})
            return
          }
          if (retryDrop(source, e)) return
          args.onError(`${source}: ${e.message}`)
        }
      },
      mode,
      source === 'mic' ? micConversationId : undefined,
      args.signal,
      () => !stopped && sameOwner()
    ).then((handle) => {
      if (stopped) {
        handle.stop()
        const error = new Error('Meeting capture startup cancelled')
        error.name = 'AbortError'
        throw error
      }
      startingHandles.add(handle)
      if (source === 'system') systemHandle = handle
      else micHandle = handle
      return handle
    })

  // The remote/system side is always captured. The mic lane is opened here only
  // if no continuous mic session already owns the mic (C6) — otherwise we'd open a
  // second, racing /v4/listen for the same audio.
  const starts: Promise<TranscriptionHandle | null>[] = [startLane('system', 'transcribe')]
  const liveMicHealth = getLiveMicSessionHealth()
  const delegatedMic = liveMicHealth === 'connecting' || liveMicHealth === 'ready'
  if (liveMicHealth === 'connecting') {
    starts.push(
      waitForLiveMicSessionReady(args.signal).then((ready) => {
        if (!ready) throw new Error('continuous microphone transcription did not become ready')
        return null
      })
    )
  } else if (liveMicHealth !== 'ready') {
    // This meeting owns the mic until it stops, even if always-on capture could resume.
    if (!stopped) releaseMicHold = holdLiveMicResume()
    starts.push(startLane('mic', 'conversation'))
  }

  // allSettled (not all): if one lane fails to start, the sibling lane has
  // ALREADY opened its WS + acquired its stream — Promise.all's reject would
  // strand that resolved handle with no reference (a hot mic with no way to
  // stop it). Collect every fulfilled handle so a failure can tear them ALL
  // down before rethrowing.
  const results = await Promise.allSettled(starts)
  const failed = results.find((r) => r.status === 'rejected') as PromiseRejectedResult | undefined
  if (failed) {
    stopStartingHandles()
    args.signal?.removeEventListener('abort', stopStartingHandles)
    throw failed.reason
  }
  if (delegatedMic && getLiveMicSessionHealth() !== 'ready') {
    stopStartingHandles()
    args.signal?.removeEventListener('abort', stopStartingHandles)
    throw new Error('continuous microphone transcription did not remain ready')
  }
  args.signal?.removeEventListener('abort', stopStartingHandles)
  if (delegatedMic && !stopped) {
    offLiveMicHealth = onLiveMicSessionHealth((health) => {
      // 'connecting' is that session's own limited reconnect; it ends in ready or failed.
      if (!stopped && health !== 'ready' && health !== 'connecting') {
        args.onError('microphone: continuous transcription stopped')
      }
    })
  }

  return {
    stop: async (): Promise<void> => {
      if (stopped) return void (await saving)
      stopStartingHandles()
      // The mic already went to the backend's own conversation pipeline.
      await save()
    }
  }
}
