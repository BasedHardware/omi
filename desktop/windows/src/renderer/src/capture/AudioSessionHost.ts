import { useEffect } from 'react'
import {
  createPcmPipeline,
  createVadGate,
  type PcmPipeline,
  type VadGate
} from '../lib/capture/captureEngine'
import { resolveVadGateMode } from '../lib/capture/vadGate'
import { getPreferences } from '../lib/preferences'
import { getSystemAudioStream } from '../lib/capture/systemAudio'
import {
  createLoopbackMusicFilter,
  type LoopbackMusicFilter
} from '../lib/capture/loopbackMusicFilter'
import { acquireMicStream } from '../lib/audio'
import { assistantGate, wrapFeed } from './assistantGate'
import type { ListenSource } from '../../../shared/types'

// The capture window's continuous-audio engine. Serves audio-start / audio-stop
// commands (from the capture window's own continuous-mic lane and from UI screen
// sessions): acquires the source stream, runs it through the PCM pipeline and the
// VAD gate, and forwards gated PCM to the main-process WebSocket via
// window.omi.listenFeed(sessionId, chunk). The main process routes transcript
// messages back to whichever window opened the listen session (its ownerId), so
// audio origin (here) and transcript destination decouple.
//
// Module-singleton session map keyed by sessionId so the command server is
// idempotent under React StrictMode double-mount / duplicate commands; the
// component only owns the command subscription.

type AudioSession = {
  ownerId: number
  source: ListenSource
  pipeline: PcmPipeline | null
  gate: VadGate | null
  // Loopback lane only: YAMNet speech/music filter between the VAD gate and the
  // WebSocket feed (a confident music verdict drops the audio).
  musicFilter: LoopbackMusicFilter | null
  // Set if audio-stop lands while the source stream is still being acquired, so
  // the resolved stream is torn down instead of leaking.
  stopped: boolean
  // Device-change rebuild (WIN-AUDIO-001): one debounce timer per session, the
  // `ended` listeners on the current stream's tracks, and a flag that makes the
  // `ended` our own teardown causes a no-op.
  rebuildTimer: ReturnType<typeof setTimeout> | null
  detachEnded: (() => void) | null
  replacing: boolean
}

const sessions = new Map<string, AudioSession>()

// Let the OS settle a device swap before reopening (same settle as pttGraph).
const REBUILD_SETTLE_MS = 300
let deviceChangeInstalled = false

function acquireSource(source: ListenSource): Promise<MediaStream> {
  return source === 'mic' ? acquireMicStream() : getSystemAudioStream()
}

function emitSourceError(
  sessionId: string,
  ownerId: number,
  err: { name: string; message: string }
): void {
  // Route the source failure back to the window that opened the session so it
  // can surface a mic/loopback error (same shape omiListenClient expects).
  window.omi?.captureEmit(
    { type: 'audio-source-error', sessionId, name: err.name, message: err.message },
    ownerId
  )
}

function onDeviceChange(): void {
  for (const [id, s] of sessions) {
    if (!s.stopped) scheduleRebuild(id)
  }
}

// addEventListener (never ondevicechange =) so this coexists with pttGraph and
// voiceController. Installed while any session exists.
function syncDeviceChangeListener(): void {
  if (sessions.size > 0 && !deviceChangeInstalled) {
    navigator.mediaDevices?.addEventListener?.('devicechange', onDeviceChange)
    deviceChangeInstalled = true
  } else if (sessions.size === 0 && deviceChangeInstalled) {
    navigator.mediaDevices?.removeEventListener?.('devicechange', onDeviceChange)
    deviceChangeInstalled = false
  }
}

function deleteSession(sessionId: string): void {
  const s = sessions.get(sessionId)
  if (s?.rebuildTimer) clearTimeout(s.rebuildTimer)
  s?.detachEnded?.()
  sessions.delete(sessionId)
  syncDeviceChangeListener()
}

function teardownGraph(session: AudioSession): void {
  session.pipeline?.stop() // tears down the graph and stops the stream tracks
  session.gate?.stop()
  session.musicFilter?.stop()
  session.pipeline = null
  session.gate = null
  session.musicFilter = null
}

/** VAD gate, loopback music filter and PCM pipeline on `stream`, feeding the same
 *  listen session. Throws if a stage cannot be created. */
function buildGraph(sessionId: string, session: AudioSession, stream: MediaStream): PcmPipeline {
  const feed = (pcm: Int16Array): void =>
    window.omi?.listenFeed(sessionId, pcm.buffer as ArrayBuffer)
  // Loopback lane: classify VAD-gated windows (YAMNet) so a confident music
  // verdict closes the lane — ambient/meeting capture never transcribes a
  // movie. The mic lane never classifies (the user's own voice always counts).
  let onVoiced = feed
  if (session.source !== 'mic') {
    const filter = createLoopbackMusicFilter(feed)
    session.musicFilter = filter
    onVoiced = filter.push
  }
  // Read the local-VAD-gate preference at session start (Settings → Transcription).
  // Disabled → passthrough, so every frame reaches the backend ungated.
  const gate = createVadGate({
    onVoiced,
    mode: resolveVadGateMode(getPreferences().vadGateEnabled)
  })
  session.gate = gate
  // Echo gate (Phase 6): while Omi's voice plays, drop frames BEFORE the VAD
  // gate so Omi's speech never enters the pre-roll ring either. Applies to both
  // lanes — mic (acoustic echo) and system audio (Omi's voice IS system output).
  const pipeline = createPcmPipeline(
    stream,
    wrapFeed((pcm) => gate.push(pcm))
  )
  session.pipeline = pipeline
  return pipeline
}

/** Open the graph on `stream` and wait for it. Returns false (session deleted,
 *  error emitted) on failure; true when live or when audio-stop won the race. */
async function attachStream(
  sessionId: string,
  session: AudioSession,
  stream: MediaStream
): Promise<boolean> {
  // audio-stop arrived while acquiring — drop the just-opened stream.
  if (session.stopped) {
    stream.getTracks().forEach((t) => t.stop())
    return true
  }

  let pipeline: PcmPipeline
  try {
    pipeline = buildGraph(sessionId, session, stream)
  } catch (e) {
    if (!session.pipeline) stream.getTracks().forEach((t) => t.stop())
    teardownGraph(session)
    deleteSession(sessionId)
    const err = e instanceof Error ? e : new Error(String(e))
    emitSourceError(sessionId, session.ownerId, err)
    return false
  }

  const setup = await pipeline.ready
  if (session.stopped) return true
  if (!setup.ok) {
    teardownGraph(session)
    deleteSession(sessionId)
    emitSourceError(sessionId, session.ownerId, setup.error)
    return false
  }

  // A headset unplug ends the track; a default-device swap may only fire
  // devicechange. Either one reacquires into this same session.
  const onEnded = (): void => scheduleRebuild(sessionId)
  const tracks = stream.getAudioTracks()
  tracks.forEach((t) => t.addEventListener('ended', onEnded))
  session.detachEnded = () => tracks.forEach((t) => t.removeEventListener('ended', onEnded))
  return true
}

async function startAudioSession(
  sessionId: string,
  source: ListenSource,
  ownerId: number
): Promise<void> {
  if (sessions.has(sessionId)) return // idempotent — duplicate/StrictMode command
  const session: AudioSession = {
    ownerId,
    source,
    pipeline: null,
    gate: null,
    musicFilter: null,
    stopped: false,
    rebuildTimer: null,
    detachEnded: null,
    replacing: false
  }
  sessions.set(sessionId, session)
  syncDeviceChangeListener()

  let stream: MediaStream
  try {
    stream = await acquireSource(source)
  } catch (e) {
    deleteSession(sessionId)
    emitSourceError(sessionId, ownerId, e as Error)
    return
  }

  if (!(await attachStream(sessionId, session, stream)) || session.stopped) return
  window.omi?.captureEmit({ type: 'audio-source-ready', sessionId }, ownerId)
}

/** Debounced: a burst of ended/devicechange signals becomes one rebuild. */
function scheduleRebuild(sessionId: string): void {
  const s = sessions.get(sessionId)
  if (!s || s.stopped || s.replacing) return
  if (s.rebuildTimer) clearTimeout(s.rebuildTimer)
  s.rebuildTimer = setTimeout(() => {
    s.rebuildTimer = null
    void rebuildAudioSession(sessionId)
  }, REBUILD_SETTLE_MS)
}

/** WIN-AUDIO-001: reacquire the source into the SAME session. The listen socket,
 *  sessionId and transcript owner stay; no audio-stop / audio-start is sent. A
 *  second acquire failure is the session's fatal audio-source-error. */
async function rebuildAudioSession(sessionId: string): Promise<void> {
  const s = sessions.get(sessionId)
  if (!s || s.stopped) return
  s.replacing = true
  s.detachEnded?.()
  s.detachEnded = null
  teardownGraph(s)

  let stream: MediaStream
  try {
    stream = await acquireSource(s.source)
  } catch (e) {
    s.replacing = false
    if (s.stopped) return
    deleteSession(sessionId)
    emitSourceError(sessionId, s.ownerId, e as Error)
    return
  }
  await attachStream(sessionId, s, stream)
  s.replacing = false
}

/** Test-only (read via the OMI_E2E-gated capture hook): current music-gate
 *  verdict of each active loopback session. Empty when no loopback lane runs. */
export function _loopbackVerdictsForTest(): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [id, s] of sessions) {
    if (s.musicFilter) out[id] = s.musicFilter.verdict()
  }
  return out
}

function stopAudioSession(sessionId: string): void {
  const s = sessions.get(sessionId)
  if (!s) return
  s.stopped = true
  deleteSession(sessionId) // clears the rebuild timer and ended listeners first
  teardownGraph(s)
}

/** Mounted once in CaptureApp. Only owns the command subscription; all session
 *  state lives in the module singleton above. */
export function AudioSessionHost(): null {
  useEffect(() => {
    return window.omi?.onCaptureCommand?.((cmd, ownerId) => {
      if (cmd.type === 'audio-start') {
        void startAudioSession(cmd.sessionId, cmd.source, ownerId)
      } else if (cmd.type === 'audio-stop') {
        stopAudioSession(cmd.sessionId)
      } else if (cmd.type === 'assistant-speaking') {
        // Echo gate: the voice surface owns the timing (incl. the release
        // hangover); this window just enforces the final boolean on all
        // continuous feeds via wrapFeed above.
        assistantGate.setSpeaking(cmd.active)
      }
    })
  }, [])
  return null
}
