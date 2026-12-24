import { ipcMain, WebContents, webContents } from 'electron'
import WebSocket from 'ws'
import { ListenRecovery, sweepRecovery } from './listenRecovery'
import { verifyFirebaseIdToken } from '../auth/firebaseIdToken'
import {
  getBackendSession,
  getSessionEpoch,
  onSessionChange,
  tokenUid
} from '../assistants/core/session'
import type { RecoveryAction, RecoveryState } from '../../shared/types'
import {
  LISTEN_HANDSHAKE_TIMEOUT_MS,
  LISTEN_RECONNECT_MAX_BYTES,
  PCM_PENDING_MAX_BYTES,
  type BackendSegment,
  type ListenEvent,
  type ListenMessage,
  type ListenMode,
  type ListenStartArgs
} from '../../shared/types'
import { translateToGlosses, defaultSignOpts } from '../integrations/signLanguage'
import { isSignLanguageEnabled } from './integrations'
import { ByokKeyStore } from '../agentKernel/byokStore'
import { isByokActive, withByokHeaders } from '../../shared/byok'
import { decodeUidFromIdToken } from '../auth/omiAuth'
import { recordFallback } from '../observability/fallback'

// Lazy so this module stays import-pure (ByokKeyStore's default path needs
// app.getPath('userData'), only ready after the app is).
let byokStore: ByokKeyStore | null = null
function getByokStore(): ByokKeyStore {
  if (!byokStore) byokStore = new ByokKeyStore()
  return byokStore
}

/**
 * The listen socket is the Deepgram STT lane. When the user has a full BYOK key
 * set, attach the four X-BYOK-* headers so transcription runs on their own
 * Deepgram key (matching the macOS client). All-or-none per request: the backend
 * 403s a partial set from an enrolled user, and silently drops headers from a
 * non-enrolled user — so we only attach when all four keys are present. Keys are
 * read fresh per connection (no caching) and never logged.
 */
function byokSttHeaders(base: Record<string, string>): Record<string, string> {
  try {
    const keys = getByokStore().getAllKeys()
    return isByokActive(keys) ? withByokHeaders(base, keys) : base
  } catch {
    // A broken/unavailable key store must never fail the listen socket — fall
    // back to Omi-managed transcription (no BYOK headers) rather than throw.
    return base
  }
}

/**
 * Build the WebSocket endpoint for a listen session by mode.
 *
 * - 'conversation' → `/v4/listen`: the full pipeline (speech profiles, speaker
 *   assignment, memory events) that keeps a per-uid server-side conversation.
 *   Used for continuous MIC-ONLY recording. Codec `pcm16`.
 * - 'ptt' and 'transcribe' → `/v2/voice-message/transcribe-stream`:
 *   transcription-only, NO conversation lifecycle. 'ptt' is the overlay's
 *   hold-to-talk (separate holds never share state — an earlier hold's speech
 *   can't bleed into the next; mirrors the macOS `.ptt` mode). 'transcribe' is
 *   the same endpoint for SCREEN-session lanes (mic + system): two /v4/listen
 *   sockets from one uid coalesce via a racy user-global Redis pointer (verified
 *   splitting/bleeding on prod), so screen lanes stream transcription-only and
 *   the client creates the conversation on stop via from-segments. The distinct
 *   mode value keeps PTT's supersede logic from killing screen sessions.
 *   NOTE: this endpoint requires `codec=linear16` (it rejects `pcm16` with a
 *   1008 close); linear16 is the same little-endian PCM16 bytes we already send,
 *   just the name the endpoint expects.
 *
 * The caller appends `&uid=` for conversation mode only (PTT is header-auth only).
 *
 * `clientConversationId` (conversation mode only): forwarded as
 * `client_conversation_id` so a reconnect resumes the SAME server-side conversation
 * (see ListenStartArgs). Ignored for the transcription-only endpoints.
 */
export function buildListenEndpoint(
  mode: ListenMode,
  language: string,
  clientConversationId?: string
): string {
  const lang = encodeURIComponent(language || 'en')
  if (mode === 'ptt' || mode === 'transcribe') {
    return (
      'wss://api.omi.me/v2/voice-message/transcribe-stream' +
      `?language=${lang}` +
      '&sample_rate=16000' +
      '&codec=linear16' +
      '&channels=1'
    )
  }
  return (
    'wss://api.omi.me/v4/listen' +
    `?language=${lang}` +
    '&sample_rate=16000' +
    '&codec=pcm16' +
    '&channels=1' +
    '&include_speech_profile=true' +
    '&source=desktop' +
    '&speaker_auto_assign=enabled' +
    (clientConversationId
      ? `&client_conversation_id=${encodeURIComponent(clientConversationId)}`
      : '')
  )
}

// ── Silence keepalive (conversation /v4/listen only) ──────────────────────────
// The backend closes a /v4/listen socket after 90s with no received data
// (transcribe.py inactivity_timeout, close 1001). The renderer VAD gate drops
// silence before feeding, so a quiet stretch ≥90s would silently starve the
// socket and kill live transcription. During gated silence we send the documented
// silence keepalive (b'\x00'*320): it resets the backend's last_activity_time
// WITHOUT advancing the conversation's finished_at, so the socket survives long
// pauses while the backend's own VAD/lifecycle still decides conversation
// boundaries (see docs/.../listen_pusher_pipeline.mdx §6). Mac streams ALL audio
// so its socket never starves; we keep the gate (a tested bandwidth optimization —
// see soak.ts / run-vad-playback.mjs) and add the keepalive instead.
const KEEPALIVE_IDLE_MS = 30_000 // send a keepalive after this long with no real audio (well under 90s)
const SERVICE_CHECK_MS = 15_000 // how often to service the socket (keepalive + watchdog)
// A conversation socket that receives nothing (not even the ~10s ping) for this
// long is a dead/half-open connection TCP hasn't reset — force-close it so the
// client reconnects. Matches the macOS reference (60s stale threshold).
const WATCHDOG_STALE_MS = 60_000
// 320 zero bytes = 10ms of 16kHz mono s16le silence — the exact frame the pipeline
// contract names. Kept as a fresh Buffer per session send is unnecessary (ws copies
// on send); a shared frozen frame is fine.
const KEEPALIVE_FRAME = Buffer.alloc(320)

/** Pure decision: should this session emit a silence keepalive now? Only the
 *  long-lived conversation socket starves on silence (PTT/transcribe are short and
 *  explicitly finalized); only when OPEN; only after the idle threshold. */
export function shouldSendKeepalive(
  mode: ListenMode,
  readyState: number,
  msSinceLastFeed: number
): boolean {
  return (
    mode === 'conversation' && readyState === WebSocket.OPEN && msSinceLastFeed >= KEEPALIVE_IDLE_MS
  )
}

/** Pure decision: has this conversation socket gone silent long enough to be
 *  considered dead (no inbound frame incl. ping)? OPEN conversation sockets only. */
export function isSocketStale(
  mode: ListenMode,
  readyState: number,
  msSinceLastMessage: number
): boolean {
  return (
    mode === 'conversation' &&
    readyState === WebSocket.OPEN &&
    msSinceLastMessage >= WATCHDOG_STALE_MS
  )
}

// ── Reconnect buffer (conversation /v4/listen only) ──────────────────────────
const PCM_BYTES_PER_SECOND = 16000 * 2
// Replay pace. The first few seconds go at once, so a short drop recovers as before;
// the rest goes at twice real time, the rate the server itself catches up at. Sent all
// at once, a long outage would overrun the server's 90s transcription replay window.
const REPLAY_BURST_BYTES = PCM_PENDING_MAX_BYTES
const REPLAY_TICK_MS = 500
const REPLAY_TICK_BYTES = PCM_BYTES_PER_SECOND

type Session = {
  recovery?: ListenRecovery
  checking?: boolean
  copyFailed?: boolean
  ws: WebSocket
  ownerId: number
  source: 'mic' | 'system'
  mode: ListenMode
  closed: boolean
  // Sign-language translation throttle: rolling buffer so re-translation
  // only fires once per semantic unit rather than on every segment.
  transcriptBuffer: string
  lastTranslationTime: number
  translationInFlight: boolean
  // Audio captured before the socket reaches OPEN. The renderer starts streaming
  // PCM the moment the mic is live, but the WS handshake can take a beat (esp. PTT
  // transcribe-stream under load). Without this, a quick hold ("hello") is spoken
  // and released before OPEN, so every chunk is dropped and nothing transcribes.
  // We buffer those pre-OPEN chunks (bounded) and flush them on 'open'.
  pending: Buffer[]
  pendingBytes: number
  // Conversation sessions, unless the kill switch is set: hold audio for the whole
  // reconnect schedule and replay it paced. False = the short buffer, flushed at once.
  longReconnectBuffer: boolean
  // Frames handed to the socket but not yet written out. If the socket dies first
  // they go back to the front of `pending`; written frames are never sent again.
  inFlight: Buffer[]
  // Non-null while a replay is still draining; live audio queues behind it.
  replayTimer: ReturnType<typeof setInterval> | null
  // Since the last report: bytes replayed, and bytes dropped at the memory limit.
  replayedBytes: number
  droppedBytes: number
  // Epoch ms of the last REAL audio chunk fed (not keepalives). Drives the silence
  // keepalive so a gated-silent conversation socket never starves past 90s.
  lastFeedAt: number
  // Epoch ms of the last message RECEIVED from the backend (incl. pings, which
  // arrive ~every 10s). Drives the watchdog: a half-open socket that TCP hasn't
  // reset stops delivering pings, so no message for WATCHDOG_STALE_MS means the
  // socket is dead and must be force-closed so the client reconnects.
  lastMessageAt: number
  // Conversation mode only: periodic idleness check (keepalive + watchdog).
  keepaliveTimer: ReturnType<typeof setInterval> | null
}

const sessions = new Map<string, Session>()
// Ownership outlives the WebSocket itself. A socket can close before the
// renderer sends audio-stop; retaining this record lets the same renderer tear
// down its local capture pipeline without opening control to other windows.
const sessionOwners = new Map<string, number>()
const ownersWithDestroyHook = new Set<number>()

// Base headers every v4/listen WS carries: auth plus the platform/device
// identity the backend's platform normalization reads (X-App-Platform,
// X-Device-Id-Hash). BYOK STT headers are layered on top at the call site.
export function buildListenHeaders(token: string, deviceIdHash: string): Record<string, string> {
  return {
    Authorization: `Bearer ${token}`,
    'X-App-Platform': 'windows',
    'X-Device-Id-Hash': deviceIdHash
  }
}

// Verification counters — monotonic bytes/chunks the renderer has fed per
// `${mode}:${source}`, read by the soak + VAD-playback harnesses via
// getListenStats(). Post-gate audio only (the renderer's VAD gate drops silence
// before feeding), so a flat byte delta across a silent interval proves gating.
// Never reset within a process.
const listenStats = new Map<string, { bytes: number; chunks: number }>()

function recordFed(mode: ListenMode, source: 'mic' | 'system', bytes: number): void {
  const key = `${mode}:${source}`
  const cur = listenStats.get(key) ?? { bytes: 0, chunks: 0 }
  cur.bytes += bytes
  cur.chunks += 1
  listenStats.set(key, cur)
}

/** OMI_E2E only: register a socketless counting session so the VAD-playback
 * harness can assert post-gate byte flow with zero auth/network. feedSession
 * counts via recordFed then drops the bytes (stub is never OPEN/CONNECTING). */
export function startTestListenSession(sessionId: string, source: 'mic' | 'system'): boolean {
  if (process.env.OMI_E2E !== '1') return false
  const stub = {
    readyState: 3, // CLOSED — feedSession counts, then neither sends nor buffers
    close(): void {
      /* no socket */
    },
    send(): void {
      /* no socket */
    }
  } as unknown as WebSocket
  sessions.set(sessionId, {
    ws: stub,
    ownerId: -1,
    source,
    mode: 'conversation',
    closed: false,
    transcriptBuffer: '',
    lastTranslationTime: 0,
    translationInFlight: false,
    pending: [],
    pendingBytes: 0,
    longReconnectBuffer: false,
    inFlight: [],
    replayTimer: null,
    replayedBytes: 0,
    droppedBytes: 0,
    lastFeedAt: Date.now(),
    lastMessageAt: Date.now(),
    keepaliveTimer: null
  })
  return true
}

export function stopTestListenSession(sessionId: string): void {
  const s = sessions.get(sessionId)
  if (!s) return
  s.closed = true
  sessions.delete(sessionId)
}

/** Snapshot of bytes/chunks fed per mode:source since process start. */
export function getListenStats(): Record<string, { bytes: number; chunks: number }> {
  const out: Record<string, { bytes: number; chunks: number }> = {}
  for (const [k, v] of listenStats) out[k] = { bytes: v.bytes, chunks: v.chunks }
  return out
}

function emit(ownerId: number, msg: ListenMessage): void {
  const wc = webContents.fromId(ownerId)
  if (wc && !wc.isDestroyed()) {
    wc.send('omi-listen:message', msg)
  }
}

/** Stop and clear a session's keepalive/watchdog timer, if any. Shared by every
 *  path that tears a session down so the timer can't drift between call sites. */
function stopKeepalive(s: Session): void {
  if (s.keepaliveTimer) {
    clearInterval(s.keepaliveTimer)
    s.keepaliveTimer = null
  }
}

function stopReplayTimer(s: Session): void {
  if (s.replayTimer) clearInterval(s.replayTimer)
  s.replayTimer = null
}

const pcmSeconds = (bytes: number): number => Math.round((bytes / PCM_BYTES_PER_SECOND) * 10) / 10

/** Send one audio chunk on the open socket. */
function sendAudio(s: Session, chunk: Buffer): void {
  if (!s.longReconnectBuffer) {
    s.ws.send(chunk)
    return
  }
  if (s.recovery) {
    s.ws.send(chunk)
    return
  }
  s.inFlight.push(chunk)
  s.ws.send(chunk, (err) => {
    if (!err && s.inFlight[0] === chunk) s.inFlight.shift()
  })
}

/** Drop the oldest buffered audio past the session's memory limit, and count it. */
function trimPending(s: Session): void {
  const limit = s.longReconnectBuffer ? LISTEN_RECONNECT_MAX_BYTES : PCM_PENDING_MAX_BYTES
  while (s.pendingBytes > limit && s.pending.length > 1) {
    const dropped = s.pending.shift()!
    s.pendingBytes -= dropped.byteLength
    if (!s.longReconnectBuffer) continue
    if (s.droppedBytes === 0) {
      console.warn(`[omi-listen] reconnect buffer full at ${limit}B — dropping oldest audio`)
    }
    s.droppedBytes += dropped.byteLength
  }
}

function bufferAudio(s: Session, chunk: Buffer): void {
  s.pending.push(chunk)
  s.pendingBytes += chunk.byteLength
  trimPending(s)
}

/** Send up to `budget` bytes of buffered audio, oldest first. */
function replayPending(s: Session, budget: number): void {
  while (budget > 0 && s.pending.length > 0) {
    const chunk = s.pending.shift()!
    s.pendingBytes -= chunk.byteLength
    s.replayedBytes += chunk.byteLength
    budget -= chunk.byteLength
    sendAudio(s, chunk)
  }
}

/** Replay buffered audio on a socket that just opened, then keep draining it at a
 *  bounded pace. Live audio joins the back of the queue until it is empty. */
function startReplay(id: string, s: Session): void {
  const finishIfDrained = (): boolean => {
    if (s.pending.length > 0) return false
    stopReplayTimer(s)
    const replayedSeconds = pcmSeconds(s.replayedBytes)
    const droppedSeconds = pcmSeconds(s.droppedBytes)
    const report = s.replayedBytes > PCM_PENDING_MAX_BYTES || s.droppedBytes > 0
    s.replayedBytes = 0
    s.droppedBytes = 0
    if (!report) return true
    console.log(`[omi-listen] replayed ${id} ${replayedSeconds}s dropped=${droppedSeconds}s`)
    if (droppedSeconds > 0) recordDropped('buffer_full', droppedSeconds)
    emit(s.ownerId, { sessionId: id, kind: 'replayed', replayedSeconds, droppedSeconds })
    return true
  }
  replayPending(s, REPLAY_BURST_BYTES)
  if (finishIfDrained()) return
  s.replayTimer = setInterval(() => {
    // A slow uplink: leave the audio here, where it is bounded, until the socket catches up.
    if (s.ws.readyState !== WebSocket.OPEN || s.ws.bufferedAmount > REPLAY_BURST_BYTES) return
    replayPending(s, REPLAY_TICK_BYTES)
    finishIfDrained()
  }, REPLAY_TICK_MS)
}

function recordDropped(reason: 'buffer_full' | 'session_stopped', droppedSeconds: number): void {
  recordFallback({
    component: 'stt_live_session',
    from: 'live',
    to: 'none',
    reason,
    outcome: 'degraded',
    droppedSeconds
  })
}

/** The one way a session dies early: mark closed, drop buffers, remove from the
 *  map, close the socket. Shared by replace/supersede/stop so Session cleanup
 *  can't drift between call sites. Returns the seconds of audio lost with it. */
function killSession(id: string, s: Session, why: string): number {
  console.log(`[omi-listen] ${why} ${id} mode=${s.mode} (readyState=${s.ws.readyState})`)
  stopReplayTimer(s)
  s.recovery?.close()
  let lostBytes = 0
  if (s.longReconnectBuffer) {
    lostBytes = s.droppedBytes
    if (!s.closed && s.ws.readyState === WebSocket.OPEN) {
      // Stopped mid-replay: queue the rest ahead of the close frame. Pacing it would
      // keep this socket open beside the next conversation's, which the backend
      // cannot tell apart for one user.
      replayPending(s, Infinity)
    } else {
      lostBytes += s.pendingBytes
      for (const frame of s.inFlight) lostBytes += frame.byteLength
    }
    if (lostBytes > 0) recordDropped('session_stopped', pcmSeconds(lostBytes))
  }
  s.closed = true
  s.pending = []
  s.pendingBytes = 0
  stopKeepalive(s)
  sessions.delete(id)
  try {
    s.ws.close()
  } catch {
    /* ignore */
  }
  return pcmSeconds(lostBytes)
}

function pauseStorage(id: string, s: Session): void {
  if (!s.recovery) return
  s.closed = true
  stopKeepalive(s)
  stopReplayTimer(s)
  // The in-flight tail is ambiguous. It remains playable locally.
  s.inFlight = []
  try {
    s.recovery.pause()
  } catch {
    console.warn('[omi-listen] could not persist storage pause')
  }
  if (s.ws.readyState === WebSocket.OPEN) s.ws.close()
  emit(s.ownerId, { sessionId: id, kind: 'storage-paused' })
}

function startSession(args: ListenStartArgs, owner: WebContents, account?: ListenRecovery): void {
  const registeredOwner = sessionOwners.get(args.sessionId)
  if (registeredOwner !== undefined && registeredOwner !== owner.id) {
    console.warn('[omi-listen] rejected cross-owner session replacement')
    return
  }
  const mode: ListenMode = args.mode ?? 'conversation'
  const existing = sessions.get(args.sessionId)
  // WIN-AUDIO-002: a conversation socket that closed keeps its Session (and the PCM
  // fed since the close) so the renderer's reconnect reopens it in place; the new
  // socket's 'open' flushes that audio in order.
  const resumed =
    existing && existing.closed && existing.mode === 'conversation' && mode === 'conversation'
      ? existing
      : null
  if (existing && !resumed) {
    // Already running under the same id — caller bug; tear down to avoid leaks.
    killSession(args.sessionId, existing, 'replace')
  }
  sessionOwners.set(args.sessionId, owner.id)
  if (!ownersWithDestroyHook.has(owner.id)) {
    ownersWithDestroyHook.add(owner.id)
    owner.once('destroyed', () => {
      ownersWithDestroyHook.delete(owner.id)
      killSessionsForOwner(owner.id)
    })
  }

  // Push-to-talk is a single-at-a-time gesture. When a new PTT hold opens its
  // connection, close any prior PTT session for the same window — a rapid series of
  // holds otherwise leaves several connections handshaking to the same endpoint at
  // once, and they contend (connect times balloon from ~100ms to 4-11s). The
  // superseded hold is NOT lost: its renderer job keeps its locally-retained
  // buffer, sees the stream death, and falls back to batch transcription.
  if (mode === 'ptt') {
    for (const [id, s] of sessions) {
      if (id !== args.sessionId && s.mode === 'ptt' && s.ownerId === owner.id) {
        killSession(id, s, `supersede (new PTT hold ${args.sessionId})`)
      }
    }
  }

  const base = buildListenEndpoint(mode, args.language, args.clientConversationId)
  let url = base
  if (mode === 'conversation') {
    // Decode (not verify) the JWT to derive the uid for the query param; the
    // backend verifies the token from the Authorization header. uid stays empty
    // when the token is undecodable (the backend also reads the Authorization
    // header). Official docs require `uid` as a query param; backend source reads
    // the token from the Authorization header too — send both.
    const uid = decodeUidFromIdToken(args.token)
    if (uid) url = `${base}&uid=${encodeURIComponent(uid)}`
  }
  // PTT is header-auth only (no uid query param, matching the macOS client) since
  // there's no per-uid conversation to key.

  const longReconnectBuffer =
    resumed?.longReconnectBuffer ?? (mode === 'conversation' && args.longReconnectBuffer !== false)
  if (resumed?.copyFailed || resumed?.checking) return
  // Never adopt another session's buffered audio or start copying halfway
  // through a recording when the user changes preferences.
  const recovery = resumed ? resumed.recovery : account
  if (recovery && (!account || recovery.owner !== account.owner)) throw new Error('Account changed')
  recovery?.prepare()
  const paused = recovery?.paused
  const headers = buildListenHeaders(args.token, args.deviceIdHash)
  if (recovery) headers['X-Omi-Storage-Pause'] = '1'
  // A persisted pause still needs a session to receive mic IPC before
  // capacity returns. No WebSocket or watchdog is started for it.
  const ws = paused
    ? ({ readyState: WebSocket.CLOSED, close: () => undefined } as WebSocket)
    : new WebSocket(url, {
        headers: byokSttHeaders(headers),
        ...(longReconnectBuffer ? { handshakeTimeout: LISTEN_HANDSHAKE_TIMEOUT_MS } : {})
      })
  ws.binaryType = 'arraybuffer'
  if (resumed) {
    resumed.ws = ws
    resumed.closed = false
  }
  const session: Session = resumed ?? {
    recovery,
    ws,
    ownerId: owner.id,
    source: args.source,
    mode,
    closed: false,
    transcriptBuffer: '',
    lastTranslationTime: 0,
    translationInFlight: false,
    pending: [],
    pendingBytes: 0,
    longReconnectBuffer,
    inFlight: [],
    replayTimer: null,
    replayedBytes: 0,
    droppedBytes: 0,
    lastFeedAt: Date.now(),
    lastMessageAt: Date.now(),
    keepaliveTimer: null
  }
  sessions.set(args.sessionId, session)
  if (paused && recovery) {
    session.closed = true
    if (!resumed) {
      emit(session.ownerId, { sessionId: args.sessionId, kind: 'storage-paused' })
      return
    }
    session.checking = true
    void recovery.check(args.token).then((available) => {
      session.checking = false
      if (sessions.get(args.sessionId) !== session || session.copyFailed) return
      if (available) {
        try {
          startSession(args, owner, recovery)
        } catch {
          session.copyFailed = true
          recovery.close()
          emit(session.ownerId, { sessionId: args.sessionId, kind: 'storage-copy-failed' })
        }
      } else emit(session.ownerId, { sessionId: args.sessionId, kind: 'storage-paused' })
    })
    return
  }
  const t0 = Date.now()
  console.log(
    `[omi-listen] ${resumed ? 'resume' : 'start'} ${args.sessionId} mode=${mode} source=${args.source}`
  )

  ws.on('open', () => {
    if (session.closed || session.ws !== ws) return
    console.log(`[omi-listen] connected ${args.sessionId} mode=${mode} in ${Date.now() - t0}ms`)
    // Flush audio captured while the handshake was in flight, in order, so speech
    // spoken during the connect window (e.g. a quick "hello") isn't lost.
    if (session.pending.length > 0) {
      console.log(
        `[omi-listen] flush ${args.sessionId} ${session.pending.length} pre-connect chunk(s) (${session.pendingBytes}B)`
      )
      if (session.longReconnectBuffer) {
        startReplay(args.sessionId, session)
      } else {
        for (const chunk of session.pending) {
          try {
            ws.send(chunk)
          } catch {
            /* ignore */
          }
        }
        session.pending = []
        session.pendingBytes = 0
      }
    }
    // Reset the idle/liveness clocks at connect (a slow handshake shouldn't count
    // as silence) and start servicing the long-lived conversation socket.
    session.lastFeedAt = Date.now()
    session.lastMessageAt = Date.now()
    if (mode === 'conversation' && !session.keepaliveTimer) {
      session.keepaliveTimer = setInterval(
        () => serviceConversationSocket(session),
        SERVICE_CHECK_MS
      )
      session.keepaliveTimer.unref?.() // never keep the process alive just to service a socket
    }
    emit(session.ownerId, { sessionId: args.sessionId, kind: 'connected' })
  })

  ws.on('message', (data, isBinary) => {
    if (session.closed || session.ws !== ws) return
    // Any inbound frame — including the ~10s heartbeat ping — proves the socket is
    // still alive; stamp it BEFORE filtering pings so the watchdog sees liveness.
    session.lastMessageAt = Date.now()
    if (isBinary) return // both endpoints send text only; ignore stray binary
    const text = data.toString().trim()
    if (text === 'ping' || text === '') return
    let json: unknown
    try {
      json = JSON.parse(text)
    } catch {
      return
    }
    if (Array.isArray(json)) {
      const segments = json as BackendSegment[]
      console.log(`[omi-listen] segments ${args.sessionId} mode=${mode} count=${segments.length}`)
      emit(session.ownerId, {
        sessionId: args.sessionId,
        kind: 'segments',
        segments
      })

      // Live Sign Language translation: accumulate the latest segment text and
      // translate (throttled) so the renderer can drive the sign avatar.
      // Opt-in only — disabled by default until a maintainer confirms consent.
      if (isSignLanguageEnabled()) {
        let textToTranslate = ''
        segments.forEach((seg) => {
          textToTranslate += (textToTranslate ? ' ' : '') + seg.text
        })
        if (textToTranslate) {
          session.transcriptBuffer = `${session.transcriptBuffer} ${textToTranslate}`
            .trim()
            .slice(-256)
          const now = Date.now()
          const lastTranslated = now - session.lastTranslationTime
          if (
            !session.translationInFlight &&
            (lastTranslated > 2000 || session.transcriptBuffer.length > 50)
          ) {
            const limitedText = session.transcriptBuffer
            session.transcriptBuffer = ''
            session.lastTranslationTime = now
            session.translationInFlight = true
            translateToGlosses(limitedText, 'en', 'ase', defaultSignOpts())
              .then((result) => {
                const wc = webContents.fromId(session.ownerId)
                if (wc && !wc.isDestroyed()) wc.send('omi-sign-update', result)
              })
              .catch((e) => console.error('[omi-listen] live translation failed:', e))
              .finally(() => {
                session.translationInFlight = false
              })
          }
        }
      }
      return
    }
    if (json && typeof json === 'object' && 'type' in (json as object)) {
      const obj = json as Record<string, unknown>
      if (session.recovery && obj.type === 'listen_storage_full' && obj.version === 1) {
        pauseStorage(args.sessionId, session)
        return
      }
      const event: ListenEvent = { type: String(obj.type), raw: obj }
      emit(session.ownerId, { sessionId: args.sessionId, kind: 'event', event })
    }
  })

  ws.on('error', (err) => {
    if (session.closed || session.ws !== ws) return
    console.log(
      `[omi-listen] error ${args.sessionId} mode=${mode} after ${Date.now() - t0}ms (readyState=${ws.readyState}): ${err.message}`
    )
    emit(session.ownerId, {
      sessionId: args.sessionId,
      kind: 'error',
      message: err.message,
      fatal: ws.readyState !== WebSocket.OPEN
    })
  })

  ws.on('close', (code, reasonBuf) => {
    // A replaced socket closing late must not touch the session's new socket.
    if (session.closed || session.ws !== ws) return
    if (session.recovery && code === 1011 && reasonBuf.toString() === 'listen_storage_full_v1') {
      pauseStorage(args.sessionId, session)
      return
    }
    session.closed = true
    stopKeepalive(session)
    stopReplayTimer(session)
    // With a local copy, attempted writes of unknown outcome stay local.
    if (session.recovery) session.inFlight = []
    if (session.inFlight.length > 0) {
      // Never written to the socket, so older than everything still pending.
      for (const frame of session.inFlight) session.pendingBytes += frame.byteLength
      session.pending = [...session.inFlight, ...session.pending]
      session.inFlight = []
      trimPending(session)
    }
    // Conversation: keep the Session and its buffered PCM for the reconnect
    // (listenStop / killSession still delete). PTT and transcribe end here.
    if (mode !== 'conversation') sessions.delete(args.sessionId)
    const reason = reasonBuf.toString()
    console.log(
      `[omi-listen] closed ${args.sessionId} mode=${mode} code=${code}${reason ? ` reason=${reason}` : ''}`
    )
    emit(session.ownerId, {
      sessionId: args.sessionId,
      kind: 'closed',
      code,
      reason
    })
  })
}

/** Periodic service for a conversation socket: first the watchdog (force-close a
 *  dead/half-open socket so the client reconnects), then the silence keepalive
 *  (b'\x00'*320 during gated silence so the backend's 90s inactivity timer never
 *  fires). Keepalives are NOT counted in listenStats — they're transport padding,
 *  not fed audio, so the soak/gate harnesses still see a flat byte delta across
 *  silence. */
function serviceConversationSocket(s: Session): void {
  if (s.closed) return
  if (isSocketStale(s.mode, s.ws.readyState, Date.now() - s.lastMessageAt)) {
    console.log(
      `[omi-listen] watchdog: no data for ${Date.now() - s.lastMessageAt}ms — forcing reconnect`
    )
    try {
      // A dead peer never answers a close frame, so close() would hold the reconnect
      // for ws's 30s close timeout.
      if (s.longReconnectBuffer) s.ws.terminate()
      else s.ws.close(1000, 'watchdog: stale')
    } catch {
      /* ignore — close handler still fires */
    }
    return
  }
  if (!shouldSendKeepalive(s.mode, s.ws.readyState, Date.now() - s.lastFeedAt)) return
  try {
    s.ws.send(KEEPALIVE_FRAME)
  } catch {
    /* ignore — a failing send means the socket is already dying; close will fire */
  }
}

function feedSession(sessionId: string, pcm: ArrayBuffer): void {
  const s = sessions.get(sessionId)
  if (!s) return
  if (s.copyFailed) return
  try {
    s.recovery?.append(Buffer.from(pcm))
  } catch {
    s.recovery?.close()
    s.copyFailed = true
    s.closed = true
    stopKeepalive(s)
    stopReplayTimer(s)
    s.ws.close()
    emit(s.ownerId, { sessionId, kind: 'storage-copy-failed' })
    return
  }
  recordFed(s.mode, s.source, pcm.byteLength)
  s.lastFeedAt = Date.now()
  if (!s.closed && s.ws.readyState === WebSocket.OPEN) {
    // Mid-replay, live audio waits its turn behind the older buffered audio.
    if (s.replayTimer) bufferAudio(s, Buffer.from(pcm))
    else sendAudio(s, Buffer.from(pcm))
    return
  }
  // Still connecting, or a closed conversation socket awaiting its reconnect:
  // buffer so that speech isn't dropped. The next 'open' flushes these. Bounded —
  // drop oldest past the cap. (The E2E stub is CLOSED but not `closed`: it counts only.)
  if (
    s.longReconnectBuffer || // includes CLOSING
    s.ws.readyState === WebSocket.CONNECTING ||
    (s.closed && s.mode === 'conversation')
  ) {
    bufferAudio(s, Buffer.from(pcm))
  }
}

/**
 * Transcribe-stream sessions only ('ptt'/'transcribe'): ask the backend to flush
 * buffered audio and finalize Deepgram so the trailing segment is emitted promptly
 * (~0.3s), instead of waiting out silence. PTT CONTRACT: the renderer only calls
 * this after it has observed the 'connected' message — a hold released while still
 * connecting skips the stream lane entirely and batch-transcribes its
 * locally-retained buffer instead, so a not-OPEN call here is simply a no-op.
 * Screen sessions ('transcribe') call it at stop so trailing speech lands before
 * the lanes are merged; a never-connected lane is likewise a no-op.
 */
function finalizeSession(sessionId: string): void {
  const s = sessions.get(sessionId)
  if (!s || s.mode === 'conversation' || s.ws.readyState !== WebSocket.OPEN) return
  console.log(`[omi-listen] finalize ${sessionId}`)
  try {
    s.ws.send('finalize')
  } catch {
    /* ignore */
  }
}

function stopSession(sessionId: string, ownerId?: number): number {
  if (ownerId !== undefined && sessionOwners.get(sessionId) !== ownerId) return 0
  const s = sessions.get(sessionId)
  const lostSeconds = s ? killSession(sessionId, s, 'stop') : 0
  sessionOwners.delete(sessionId)
  return lostSeconds
}

/** Close every session owned by a webContents that no longer exists — a crashed
 * capture window leaves its sessions' WebSockets lingering until server timeout
 * otherwise. Called by captureWindow on respawn. */
export function killSessionsForOwner(ownerId: number): void {
  for (const [id, s] of sessions) {
    if (s.ownerId === ownerId) killSession(id, s, `owner ${ownerId} gone`)
  }
  for (const [id, registeredOwner] of sessionOwners) {
    if (registeredOwner === ownerId) sessionOwners.delete(id)
  }
}

/** Authorization seam for captureBridge: an audio command may only control the
 * listen session opened by that same renderer. */
export function isListenSessionOwnedBy(sessionId: string, ownerId: number): boolean {
  return sessionOwners.get(sessionId) === ownerId
}

async function verifiedRecovery(root: string, expectedUid: string): Promise<ListenRecovery> {
  const session = getBackendSession()
  const epoch = getSessionEpoch()
  const uid = session && (await verifyFirebaseIdToken(session.token))
  if (!uid || uid !== expectedUid || epoch !== getSessionEpoch())
    throw new Error('Sign in required')
  return new ListenRecovery(root, uid)
}

function registerRecovery(canManage: (id: number) => boolean): void {
  const root = process.env.OMI_LISTEN_RECOVERY_DIR
  if (root) {
    const sweep = (): void => {
      try {
        sweepRecovery(root)
      } catch {
        console.warn('[omi-listen] Recovery cleanup failed')
      }
    }
    sweep()
    setInterval(sweep, 60_000).unref()
  }
  onSessionChange(() => {
    const uid = tokenUid(getBackendSession()?.token ?? '')
    for (const [id, s] of sessions) {
      if (!s.recovery || (uid && s.recovery.matches(uid))) continue
      s.closed = true // do not flush the old queue on sign-out
      killSession(id, s, 'account changed')
      sessionOwners.delete(id)
    }
  })
  ipcMain.handle(
    'omi-listen:recovery',
    async (e, uid: string, action: RecoveryAction): Promise<RecoveryState | null> => {
      const root = process.env.OMI_LISTEN_RECOVERY_DIR
      if (!root) return null
      if (!canManage(e.sender.id)) throw new Error('Untrusted window')
      const epoch = getSessionEpoch()
      const store = await verifiedRecovery(root, uid)
      if (epoch !== getSessionEpoch() || !canManage(e.sender.id)) throw new Error('Account changed')
      const recording = [...sessions.values()].some(
        (s) => s.recovery?.matches(uid) && !s.copyFailed
      )
      if (action.type === 'consent') {
        if (recording || typeof action.enabled !== 'boolean')
          throw new Error('Stop recording first')
        store.setEnabled(action.enabled)
      }
      if (action.type === 'delete') store.delete(action.id)
      const audio = action.type === 'play' ? store.recover(action.id) : undefined
      return {
        enabled: store.enabled,
        paused: store.paused,
        recording,
        clips: store.clips(),
        audio
      }
    }
  )
}

export function registerOmiListenHandlers(
  canStartSession: (ownerId: number) => boolean,
  canManage = canStartSession
): void {
  registerRecovery(canManage)
  // Expose the byte counters to the E2E harnesses (VAD-playback / soak) so a
  // Playwright electronApp.evaluate can read them from the main process. Gated on
  // OMI_E2E — inert in production.
  if (process.env.OMI_E2E === '1') {
    ;(globalThis as Record<string, unknown>).__omiGetListenStats = getListenStats
  }
  ipcMain.handle('omi-listen:start', (e, args: ListenStartArgs) => {
    if (!canStartSession(e.sender.id)) {
      throw new Error('listen session is not allowed from this window')
    }
    const root = process.env.OMI_LISTEN_RECOVERY_DIR
    if (root && (args.mode ?? 'conversation') === 'conversation') {
      const epoch = getSessionEpoch()
      const existing = sessions.get(args.sessionId)
      const current = (): boolean =>
        epoch === getSessionEpoch() &&
        canStartSession(e.sender.id) &&
        sessions.get(args.sessionId) === existing
      return verifiedRecovery(root, decodeUidFromIdToken(args.token))
        .then(async (store) => {
          // Turning off local copies must neither bypass the pause nor
          // require opting back in to use cloud capture once space returns.
          if (!store.enabled && store.paused && !(await store.check(args.token, current)))
            throw new Error('Cloud storage is paused')
          if (!current()) throw new Error('Account changed')
          startSession(args, e.sender, store.enabled ? store : undefined)
        })
        .catch(() => {
          // Electron strips custom error types across IPC. Keep filesystem
          // details in main and let the renderer classify this as terminal.
          throw new Error('ListenRecoveryError')
        })
    }
    return startSession(args, e.sender)
  })
  ipcMain.handle('omi-listen:stop', (e, sessionId: string) => {
    return stopSession(sessionId, e.sender.id)
  })
  // `on` (not `handle`) — feed is fire-and-forget to keep audio throughput cheap.
  ipcMain.on('omi-listen:feed', (e, sessionId: string, pcm: ArrayBuffer) => {
    if (!isListenSessionOwnedBy(sessionId, e.sender.id)) return
    feedSession(sessionId, pcm)
  })
  ipcMain.on('omi-listen:finalize', (e, sessionId: string) => {
    if (!isListenSessionOwnedBy(sessionId, e.sender.id)) return
    finalizeSession(sessionId)
  })
}
