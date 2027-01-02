'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bluetooth,
  CheckCircle2,
  Download,
  FileAudio,
  HardDrive,
  Pause,
  Play,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import { registerMoonshineRoute } from '@/moonshine/register-client-route';
import {
  APPROX_RECORDS_PER_SECOND,
  formatBytes,
  formatDurationSeconds,
  RECORD_SIZE,
  RingStatus,
} from '@/lib/pendant-recovery/protocol';
import { AudioSegment, buildPlayableOggSegments } from '@/lib/pendant-recovery/oggOpus';
import {
  PendantBleTransport,
  PendantDeviceDetails,
  PendantRecoverySession,
  RecoveryProgress,
} from '@/lib/pendant-recovery/recoverySession';
import {
  connectPendantOverWebBluetooth,
  IndexedDbChunkStore,
  isWebBluetoothSupported,
} from '@/lib/pendant-recovery/webBluetooth';

interface WakeLockSentinelLike {
  release(): Promise<void>;
}

interface PlayableSegmentItem {
  segment: AudioSegment;
  objectUrl: string;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

async function computeSha256Hex(chunks: Uint8Array[]): Promise<string | null> {
  if (typeof crypto === 'undefined' || !crypto.subtle) return null;
  let total = 0;
  for (const c of chunks) total += c.byteLength;
  const combined = new Uint8Array(total);
  let offset = 0;
  for (const c of chunks) {
    combined.set(c, offset);
    offset += c.byteLength;
  }
  const digest = await crypto.subtle.digest('SHA-256', combined);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

export default function PendantRecoveryPage() {
  const [btSupported, setBtSupported] = useState<boolean>(true);
  const [connecting, setConnecting] = useState(false);
  const [connected, setConnected] = useState(false);
  const [deviceDetails, setDeviceDetails] = useState<PendantDeviceDetails | null>(null);
  const [ringStatus, setRingStatus] = useState<RingStatus | null>(null);
  const [progress, setProgress] = useState<RecoveryProgress | null>(null);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [buildingAudio, setBuildingAudio] = useState(false);
  const [exportingRaw, setExportingRaw] = useState(false);
  const [segments, setSegments] = useState<PlayableSegmentItem[]>([]);
  const [confirmClearLocal, setConfirmClearLocal] = useState(false);
  const [activityLog, setActivityLog] = useState<string[]>([]);

  const storeRef = useRef<IndexedDbChunkStore | null>(null);
  const sessionRef = useRef<PendantRecoverySession | null>(null);
  const transportRef = useRef<PendantBleTransport | null>(null);
  const wakeLockRef = useRef<WakeLockSentinelLike | null>(null);

  const appendLog = useCallback((line: string) => {
    const stamp = new Date().toLocaleTimeString();
    setActivityLog((prev) => [`[${stamp}] ${line}`, ...prev].slice(0, 60));
  }, []);

  const revokeSegments = useCallback((items: PlayableSegmentItem[]) => {
    for (const item of items) {
      URL.revokeObjectURL(item.objectUrl);
    }
  }, []);

  useEffect(() => {
    setBtSupported(isWebBluetoothSupported());
    storeRef.current = new IndexedDbChunkStore();
    return () => {
      sessionRef.current?.detachTransport();
      void transportRef.current?.disconnect();
      void wakeLockRef.current?.release();
    };
  }, []);

  useEffect(() => {
    return () => {
      revokeSegments(segments);
    };
  }, [segments, revokeSegments]);

  // Auto-pause on tab hide when running short-STOP mode on 3.0.21 so Chrome
  // background timer throttling cannot push STOP past 2 seconds.
  useEffect(() => {
    const handleVisibility = () => {
      const session = sessionRef.current;
      if (!session || !document.hidden) return;
      const current = session.getProgress();
      if (current.phase === 'copying' && current.shortStopMode) {
        appendLog(
          'Tab moved to background — pausing immediately to protect 3.0.21 STOP timing.',
        );
        void session.requestPause(
          'Paused automatically because this tab was hidden (prevents Chrome from delaying the 1 s STOP timer on 3.0.21). Keep this tab visible and click Resume.',
        );
      }
    };
    document.addEventListener('visibilitychange', handleVisibility);
    return () => document.removeEventListener('visibilitychange', handleVisibility);
  }, [appendLog]);

  const acquireWakeLock = useCallback(async () => {
    try {
      const nav = navigator as Navigator & {
        wakeLock?: { request(type: 'screen'): Promise<WakeLockSentinelLike> };
      };
      if (nav.wakeLock) {
        wakeLockRef.current = await nav.wakeLock.request('screen');
      }
    } catch {
      // Wake lock is best-effort only.
    }
  }, []);

  const releaseWakeLock = useCallback(async () => {
    try {
      await wakeLockRef.current?.release();
    } catch {
      // Ignore release errors.
    } finally {
      wakeLockRef.current = null;
    }
  }, []);

  const handleConnect = useCallback(async () => {
    setConnecting(true);
    setErrorText(null);
    try {
      const transport = await connectPendantOverWebBluetooth();
      transportRef.current = transport;
      setDeviceDetails(transport.details);
      setConnected(true);
      appendLog(
        `Connected to ${transport.details.deviceName} (firmware ${
          transport.details.firmwareRevision ?? 'unknown'
        }).`,
      );

      transport.onDisconnect(() => {
        setConnected(false);
        void releaseWakeLock();
        appendLog('Bluetooth link disconnected.');
      });

      const store = storeRef.current ?? new IndexedDbChunkStore();
      storeRef.current = store;

      if (
        sessionRef.current &&
        sessionRef.current.sessionId === `pendant:${transport.details.deviceId}`
      ) {
        sessionRef.current.attachTransport(transport);
      } else {
        sessionRef.current?.detachTransport();
        const session = new PendantRecoverySession(
          `pendant:${transport.details.deviceId}`,
          transport,
          store,
        );
        session.onProgress((p) => setProgress(p));
        sessionRef.current = session;
      }

      const { status, info } = await sessionRef.current.inspect();
      setRingStatus(status);
      const unread = Number(
        info.writeSeq > info.readSeq ? info.writeSeq - info.readSeq : BigInt(0),
      );
      appendLog(
        `Read-only INFO: read_seq=${info.readSeq.toString()}, write_seq=${info.writeSeq.toString()} (${unread.toLocaleString()} unread records).`,
      );
    } catch (error) {
      const msg = error instanceof Error ? error.message : String(error);
      setErrorText(msg);
      appendLog(`Connection / inspect error: ${msg}`);
    } finally {
      setConnecting(false);
    }
  }, [appendLog, releaseWakeLock]);

  const handleStartOrResume = useCallback(
    async (includeFinalTail = false) => {
      const session = sessionRef.current;
      if (!session) return;
      setErrorText(null);
      setConfirmClearLocal(false);
      await acquireWakeLock();
      appendLog(
        includeFinalTail
          ? 'Starting final-tail copy (will read remaining tail records).'
          : 'Starting read-only windowed copy.',
      );
      try {
        const result = await session.runCopy({ includeFinalTail });
        appendLog(result.lastMessage);
      } catch (error) {
        const msg = error instanceof Error ? error.message : String(error);
        setErrorText(msg);
        appendLog(`Copy stopped: ${msg}`);
      } finally {
        await releaseWakeLock();
      }
    },
    [acquireWakeLock, appendLog, releaseWakeLock],
  );

  const handlePause = useCallback(async () => {
    const session = sessionRef.current;
    if (!session) return;
    await session.requestPause(
      'Paused by user. Your copied audio is safely stored in this browser.',
    );
    await releaseWakeLock();
    appendLog('Copy paused safely.');
  }, [appendLog, releaseWakeLock]);

  const handleBuildPlayableAudio = useCallback(async () => {
    const session = sessionRef.current;
    const store = storeRef.current;
    if (!session || !store) return;
    setBuildingAudio(true);
    setErrorText(null);
    try {
      const chunks = await store.listChunks(session.sessionId);
      if (chunks.length === 0) {
        setErrorText('No copied records are stored in this browser yet.');
        return;
      }
      const built = buildPlayableOggSegments(chunks);
      revokeSegments(segments);
      const nextItems = built.map((segment) => {
        const copy = new Uint8Array(segment.oggBytes);
        return {
          segment,
          objectUrl: URL.createObjectURL(
            new Blob([copy], { type: 'audio/ogg; codecs=opus' }),
          ),
        };
      });
      setSegments(nextItems);
      appendLog(
        `Built ${nextItems.length} playable .ogg audio file(s) from ${chunks.length} saved windows.`,
      );
    } catch (error) {
      const msg = error instanceof Error ? error.message : String(error);
      setErrorText(`Failed to build playable audio: ${msg}`);
    } finally {
      setBuildingAudio(false);
    }
  }, [appendLog, revokeSegments, segments]);

  const handleDownloadAllOgg = useCallback(() => {
    for (const item of segments) {
      const copy = new Uint8Array(item.segment.oggBytes);
      triggerBlobDownload(
        new Blob([copy], { type: 'audio/ogg; codecs=opus' }),
        item.segment.filename,
      );
    }
    appendLog(`Downloaded ${segments.length} .ogg audio file(s).`);
  }, [appendLog, segments]);

  const handleDownloadRawBackup = useCallback(async () => {
    const session = sessionRef.current;
    const store = storeRef.current;
    if (!session || !store) return;
    setExportingRaw(true);
    setErrorText(null);
    try {
      const chunks = await store.listChunks(session.sessionId);
      if (chunks.length === 0) {
        setErrorText('No copied records are stored in this browser yet.');
        return;
      }
      const buffers = chunks.map((c) => new Uint8Array(c.bytes));
      const sha256 = await computeSha256Hex(buffers);
      const current = session.getProgress();
      const stamp = new Date()
        .toISOString()
        .replace(/[:]/g, '-')
        .replace(/\.\d{3}Z$/, 'Z');
      const binName = `omi-pendant-ring-${stamp}.omi-ring.bin`;
      const manifestName = `omi-pendant-ring-${stamp}.manifest.json`;

      triggerBlobDownload(
        new Blob(buffers, { type: 'application/octet-stream' }),
        binName,
      );

      const manifest = {
        format: 'omi-cv1-ring-444b-v1',
        exportedAt: new Date().toISOString(),
        device: deviceDetails,
        readOnly: true,
        shortStopMode: current.shortStopMode,
        initialReadSeq: current.initialReadSeq.toString(),
        finalPendantReadSeq: current.currentPendantReadSeq.toString(),
        targetWriteSeq: current.targetWriteSeq.toString(),
        cursorSeq: current.cursorSeq.toString(),
        savedRecords: current.savedRecords,
        savedBytes: current.savedBytes,
        recordSize: RECORD_SIZE,
        sha256,
        pointerMovedByPendant: current.pointerMovedByPendant,
        gaps: current.gaps.map((g) => ({
          ...g,
          fromSeq: g.fromSeq.toString(),
          toSeq: g.toSeq.toString(),
        })),
      };
      triggerBlobDownload(
        new Blob([JSON.stringify(manifest, null, 2)], { type: 'application/json' }),
        manifestName,
      );
      appendLog(`Exported raw backup (${binName}) and manifest (${manifestName}).`);
    } catch (error) {
      const msg = error instanceof Error ? error.message : String(error);
      setErrorText(`Raw backup export failed: ${msg}`);
    } finally {
      setExportingRaw(false);
    }
  }, [appendLog, deviceDetails]);

  const handleClearLocalCache = useCallback(async () => {
    if (!confirmClearLocal) {
      setConfirmClearLocal(true);
      return;
    }
    const session = sessionRef.current;
    const store = storeRef.current;
    if (session && store) {
      await store.clearSession(session.sessionId);
    }
    revokeSegments(segments);
    setSegments([]);
    setConfirmClearLocal(false);
    appendLog('Cleared temporary browser cache (your pendant was not touched).');
  }, [appendLog, confirmClearLocal, revokeSegments, segments]);

  const totalUnread = useMemo(() => {
    if (!progress) return 0;
    const diff = progress.targetWriteSeq - progress.initialReadSeq;
    return diff > BigInt(0) ? Number(diff) : 0;
  }, [progress]);

  const percentComplete = useMemo(() => {
    if (!progress || totalUnread === 0) return 0;
    const done = Number(progress.cursorSeq - progress.initialReadSeq);
    return Math.max(0, Math.min(100, Math.round((done / totalUnread) * 1000) / 10));
  }, [progress, totalUnread]);

  const isCopying = progress?.phase === 'copying';
  const hasSavedData = (progress?.savedRecords ?? 0) > 0;

  return (
    <div className="min-h-screen bg-[#0B0F17] text-zinc-100">
      <div className="mx-auto max-w-3xl space-y-6 px-4 py-10 sm:px-6">
        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-xs font-medium text-emerald-300">
            <ShieldCheck className="h-3.5 w-3.5" />
            Strictly Read-Only — Never Erases Your Pendant
          </div>
          <h1 className="text-2xl font-semibold tracking-tight text-white sm:text-3xl">
            Omi Pendant Audio Recovery
          </h1>
          <p className="text-sm leading-relaxed text-zinc-400">
            Copies unsynced recordings directly from an Omi CV1 pendant to your computer
            over Chrome Web Bluetooth. Audio stays 100% local in your browser — nothing is
            uploaded and no clear or advance command is ever sent to the pendant.
          </p>
        </header>

        {!btSupported && (
          <section className="space-y-2 rounded-xl border border-amber-500/30 bg-amber-500/10 p-5">
            <div className="flex items-center gap-2 text-sm font-medium text-amber-300">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              Desktop Chrome or Edge required
            </div>
            <p className="text-sm leading-relaxed text-zinc-300">
              This browser does not support Web Bluetooth (Safari, Firefox, and iOS
              browsers block it). Open this page in <strong>Google Chrome</strong> or{' '}
              <strong>Microsoft Edge</strong> on a Mac, Windows, or Linux computer.
            </p>
          </section>
        )}

        <section className="space-y-3 rounded-xl border border-white/10 bg-[#131824] p-5">
          <h2 className="text-sm font-semibold text-white">Before you connect</h2>
          <ul className="list-disc space-y-2 pl-5 text-sm text-zinc-300">
            <li>
              <strong>Keep your pendant right next to this computer</strong> (within ~1
              ft) to avoid Bluetooth drops.
            </li>
            <li>
              <strong>Turn Bluetooth off on your phone</strong> (or close the Omi app)
              while recovering so your phone does not reconnect to the pendant.
            </li>
            <li>
              <strong>Keep this browser tab visible.</strong> On firmware 3.0.21, this
              tool uses 1-second STOP windows to keep the pendant&apos;s read position
              unchanged; if you switch tabs, copying pauses automatically to protect
              timing.
            </li>
            <li>
              <strong>Honest 3.0.21 note:</strong> while this page never deletes or
              advances audio, if Bluetooth drops unexpectedly mid-window on firmware
              3.0.21, the pendant itself may advance up to ~2 seconds of sound. Any
              movement is immediately flagged below.
            </li>
          </ul>
        </section>

        <section className="space-y-4 rounded-xl border border-white/10 bg-[#131824] p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-1">
              <h2 className="text-sm font-semibold text-white">1. Connect Pendant</h2>
              <p className="text-xs text-zinc-400">
                Turn the pendant on, then select it from Chrome&apos;s Bluetooth picker.
              </p>
            </div>
            <button
              type="button"
              disabled={!btSupported || connecting || isCopying}
              onClick={handleConnect}
              className="inline-flex items-center gap-2 rounded-lg bg-white px-4 py-2 text-sm font-medium text-black transition-colors hover:bg-zinc-200 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {connecting ? (
                <RefreshCw className="h-4 w-4 animate-spin" />
              ) : (
                <Bluetooth className="h-4 w-4" />
              )}
              {connected ? 'Reconnect Pendant' : 'Connect Pendant'}
            </button>
          </div>

          {deviceDetails && (
            <div className="grid grid-cols-2 gap-3 border-t border-white/10 pt-2 text-xs sm:grid-cols-4">
              <div className="space-y-1 rounded-lg bg-black/30 p-3">
                <div className="text-zinc-400">Device</div>
                <div className="truncate font-medium text-white">
                  {deviceDetails.deviceName}
                </div>
              </div>
              <div className="space-y-1 rounded-lg bg-black/30 p-3">
                <div className="text-zinc-400">Firmware</div>
                <div className="font-medium text-white">
                  {deviceDetails.firmwareRevision ?? 'Unknown'}
                </div>
              </div>
              <div className="space-y-1 rounded-lg bg-black/30 p-3">
                <div className="text-zinc-400">Battery</div>
                <div className="font-medium text-white">
                  {deviceDetails.batteryLevel !== null
                    ? `${deviceDetails.batteryLevel}%`
                    : '—'}
                </div>
              </div>
              <div className="space-y-1 rounded-lg bg-black/30 p-3">
                <div className="text-zinc-400">Unread Storage</div>
                <div className="font-medium text-white">
                  {ringStatus
                    ? `${formatBytes(ringStatus.usedBytes)} (~${formatDurationSeconds(
                        ringStatus.unreadPackets / APPROX_RECORDS_PER_SECOND,
                      )})`
                    : totalUnread > 0
                    ? `${formatBytes(totalUnread * RECORD_SIZE)}`
                    : '—'}
                </div>
              </div>
            </div>
          )}

          {progress?.phase === 'storage_stuck' && (
            <div className="space-y-1 rounded-lg border border-red-500/40 bg-red-500/10 p-4 text-sm text-red-200">
              <div className="flex items-center gap-2 font-semibold">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                Pendant storage stopped responding (code 9)
              </div>
              <p className="text-xs leading-relaxed text-red-200/90">
                {progress.lastMessage}
              </p>
            </div>
          )}

          {errorText && progress?.phase !== 'storage_stuck' && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-200">
              {errorText}
            </div>
          )}
        </section>

        {progress && (
          <section className="space-y-4 rounded-xl border border-white/10 bg-[#131824] p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <h2 className="text-sm font-semibold text-white">
                  2. Copy Recordings (Read-Only)
                </h2>
                <p className="text-xs text-zinc-400">{progress.lastMessage}</p>
              </div>
              <div className="flex items-center gap-2">
                {!isCopying &&
                  connected &&
                  progress.phase !== 'completed' &&
                  progress.phase !== 'tail_checkpoint' && (
                    <button
                      type="button"
                      onClick={() => void handleStartOrResume(false)}
                      className="inline-flex items-center gap-2 rounded-lg bg-white px-4 py-2 text-sm font-medium text-black transition-colors hover:bg-zinc-200"
                    >
                      <Play className="h-4 w-4" />
                      {hasSavedData ? 'Resume Copy' : 'Start Safe Copy'}
                    </button>
                  )}
                {isCopying && (
                  <button
                    type="button"
                    onClick={() => void handlePause()}
                    className="inline-flex items-center gap-2 rounded-lg border border-white/20 bg-white/10 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-white/20"
                  >
                    <Pause className="h-4 w-4" />
                    Pause Safely
                  </button>
                )}
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex justify-between text-xs text-zinc-400">
                <span>
                  {progress.savedRecords.toLocaleString()} /{' '}
                  {totalUnread.toLocaleString()} records (
                  {formatBytes(progress.savedBytes)})
                </span>
                <span>
                  {percentComplete}%{' '}
                  {progress.recordsPerSecond > 0
                    ? `• ${progress.recordsPerSecond} rec/s`
                    : ''}
                </span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-white/10">
                <div
                  className="h-full bg-white transition-all duration-300"
                  style={{ width: `${percentComplete}%` }}
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3 text-xs">
              {progress.pointerMovedByPendant ? (
                <span className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-amber-300">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  Pendant pointer moved ({progress.gaps.length} gap
                  {progress.gaps.length === 1 ? '' : 's'} logged)
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-300">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Pendant read pointer unchanged ({progress.windowsCompleted} windows)
                </span>
              )}
              <span className="text-zinc-400">
                Mode:{' '}
                {progress.shortStopMode
                  ? '3.0.21 Safe 1 s STOP'
                  : '3.0.23+ Read-Only Chunks'}
              </span>
            </div>

            {progress.phase === 'tail_checkpoint' && (
              <div className="space-y-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4">
                <div className="text-sm font-medium text-amber-200">
                  Safe checkpoint reached — download your main files before copying the
                  final tail
                </div>
                <p className="text-xs leading-relaxed text-zinc-300">
                  Everything copied so far was read without moving your pendant&apos;s
                  saved position. Build and download your files in Step 3 first. Reading
                  the final ~48 seconds reaches the end of the ring (DONE), which causes
                  firmware 3.0.21 to advance its saved read position.
                </p>
                <button
                  type="button"
                  disabled={!connected || isCopying}
                  onClick={() => void handleStartOrResume(true)}
                  className="inline-flex items-center gap-2 rounded-lg border border-amber-400/40 bg-amber-500/20 px-3.5 py-1.5 text-xs font-medium text-amber-100 hover:bg-amber-500/30 disabled:opacity-50"
                >
                  <Play className="h-3.5 w-3.5" />
                  Copy Final Tail Now (After Downloading Main Files)
                </button>
              </div>
            )}

            {progress.gaps.length > 0 && (
              <div className="space-y-2 rounded-lg border border-amber-500/30 bg-black/30 p-3">
                <div className="text-xs font-semibold text-amber-300">Detected gaps</div>
                <ul className="space-y-1 font-mono text-xs text-zinc-300">
                  {progress.gaps.map((gap, idx) => (
                    <li key={`${gap.fromSeq.toString()}-${idx}`}>
                      seq {gap.fromSeq.toString()} → {gap.toSeq.toString()} (
                      {gap.skippedRecords} records, ~{gap.approxSeconds}s): {gap.reason}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>
        )}

        <section className="space-y-4 rounded-xl border border-white/10 bg-[#131824] p-5">
          <div className="space-y-1">
            <h2 className="text-sm font-semibold text-white">3. Verify &amp; Download</h2>
            <p className="text-xs text-zinc-400">
              Preview playable .ogg audio right in your browser, and download both
              playable audio and a lossless raw ring backup.
            </p>
          </div>

          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              disabled={!hasSavedData || buildingAudio}
              onClick={() => void handleBuildPlayableAudio()}
              className="inline-flex items-center gap-2 rounded-lg bg-white px-4 py-2 text-sm font-medium text-black transition-colors hover:bg-zinc-200 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <FileAudio className="h-4 w-4" />
              {buildingAudio ? 'Building .ogg files...' : 'Build Playable Audio (.ogg)'}
            </button>

            <button
              type="button"
              disabled={!hasSavedData || exportingRaw}
              onClick={() => void handleDownloadRawBackup()}
              className="inline-flex items-center gap-2 rounded-lg border border-white/15 bg-white/5 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <HardDrive className="h-4 w-4" />
              {exportingRaw ? 'Exporting...' : 'Download Raw Backup (.bin + .json)'}
            </button>

            {segments.length > 1 && (
              <button
                type="button"
                onClick={handleDownloadAllOgg}
                className="inline-flex items-center gap-2 rounded-lg border border-white/15 bg-white/5 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-white/10"
              >
                <Download className="h-4 w-4" />
                Download All {segments.length} .ogg Files
              </button>
            )}

            {hasSavedData && (
              <button
                type="button"
                disabled={isCopying}
                onClick={() => void handleClearLocalCache()}
                className="ml-auto inline-flex items-center gap-2 rounded-lg border border-white/10 px-3 py-2 text-xs text-zinc-400 transition-colors hover:border-white/25 hover:text-white disabled:opacity-40"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {confirmClearLocal
                  ? 'Click again to clear browser cache'
                  : 'Clear Browser Cache'}
              </button>
            )}
          </div>

          {segments.length > 0 && (
            <div className="space-y-3 border-t border-white/10 pt-2">
              {segments.map(({ segment, objectUrl }) => (
                <div
                  key={segment.filename}
                  className="space-y-2 rounded-lg border border-white/10 bg-black/30 p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="font-mono text-zinc-200">{segment.filename}</div>
                    <div className="flex items-center gap-3 text-zinc-400">
                      <span>{formatDurationSeconds(segment.durationSeconds)}</span>
                      <span>{formatBytes(segment.oggBytes.byteLength)}</span>
                      <a
                        href={objectUrl}
                        download={segment.filename}
                        className="inline-flex items-center gap-1 rounded bg-white px-2.5 py-1 font-medium text-black hover:bg-zinc-200"
                      >
                        <Download className="h-3 w-3" />
                        Download
                      </a>
                    </div>
                  </div>
                  <audio
                    controls
                    preload="metadata"
                    src={objectUrl}
                    className="h-9 w-full"
                  />
                </div>
              ))}
            </div>
          )}
        </section>

        {activityLog.length > 0 && (
          <section className="space-y-2 rounded-xl border border-white/10 bg-[#131824] p-4">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Activity Log
            </h2>
            <div className="max-h-40 space-y-1 overflow-y-auto font-mono text-xs text-zinc-400">
              {activityLog.map((line, i) => (
                <div key={`${i}-${line.slice(0, 16)}`}>{line}</div>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

registerMoonshineRoute('/pendant-recovery', PendantRecoveryPage, 'public');
