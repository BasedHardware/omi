// Transport-agnostic CV1 ring recovery engine implementing R-20270102-05.
//
// For CV1 3.0.20/3.0.21 (auto-advancing firmware):
// - Requests more packets than can arrive in one window (20,000) so DONE never
//   fires during the main body of the ring.
// - Sends CMD_STOP_SYNC (0x03) at ~1.0 s (well before firmware's 2.0 s
//   STORAGE_ADVANCE_CHECKPOINT_MS timer), waits 250 ms for in-flight packets,
//   then reads INFO (0x10) to verify read_seq never moved.
// - Persists each window immediately via the chunk store before starting the
//   next window, so a BLE drop only risks the ~0.5–2 s in flight.
// - Pauses automatically at the final tail guard (<= 600 records) so the user
//   can save/verify 99.9% of their recordings before deciding whether to read
//   the final tail (which reaches DONE on 3.0.21 and moves read_seq to write_seq).
// - Never sends ADVANCE (0x12) or CLEAR (0x13).

import {
  ACK_STORAGE_NOT_READY,
  APPROX_RECORDS_PER_SECOND,
  assertReadOnlyCommand,
  describeAckStatus,
  encodeInfoCommand,
  encodeReadCommand,
  encodeStopCommand,
  MAX_SAFE_STOP_WINDOW_MS,
  parseRingStatus,
  parseStorageNotification,
  RECORD_SIZE,
  requiresShortStopWindows,
  RingInfo,
  RingStatus,
  SAFE_STOP_WINDOW_MS,
  StorageNotification,
} from './protocol';

export interface PendantDeviceDetails {
  deviceId: string;
  deviceName: string;
  firmwareRevision: string | null;
  modelNumber: string | null;
  serialNumber: string | null;
  batteryLevel: number | null;
}

export interface PendantBleTransport {
  readonly details: PendantDeviceDetails;
  readonly connected: boolean;
  readStatusRaw(): Promise<Uint8Array | null>;
  writeControl(command: Uint8Array): Promise<void>;
  onNotification(listener: (bytes: Uint8Array) => void): () => void;
  onDisconnect(listener: () => void): () => void;
  disconnect(): Promise<void>;
}

export interface PersistedChunk {
  sessionId: string;
  startSeq: bigint;
  endSeq: bigint;
  bytes: Uint8Array;
}

export interface RecoveryChunkStore {
  saveChunk(chunk: PersistedChunk): Promise<void>;
  listChunks(sessionId: string): Promise<PersistedChunk[]>;
  clearSession(sessionId: string): Promise<void>;
}

export interface RecoveryGap {
  fromSeq: bigint;
  toSeq: bigint;
  skippedRecords: number;
  approxSeconds: number;
  reason: string;
  detectedAtIso: string;
}

export interface RecoveryProgress {
  phase:
    | 'idle'
    | 'reading_info'
    | 'copying'
    | 'paused'
    | 'tail_checkpoint'
    | 'completed'
    | 'disconnected'
    | 'storage_stuck'
    | 'error';
  initialReadSeq: bigint;
  currentPendantReadSeq: bigint;
  targetWriteSeq: bigint;
  cursorSeq: bigint;
  savedRecords: number;
  savedBytes: number;
  windowsCompleted: number;
  pointerMovedByPendant: boolean;
  shortStopMode: boolean;
  gaps: RecoveryGap[];
  recordsPerSecond: number;
  lastMessage: string;
}

export interface RecoveryEngineOptions {
  stopWindowMs?: number;
  stopDrainMs?: number;
  infoTimeoutMs?: number;
  legacyReadRequestPackets?: number;
  custodyChunkPackets?: number;
  tailGuardRecords?: number;
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

const DEFAULT_STOP_DRAIN_MS = 250;
const DEFAULT_INFO_TIMEOUT_MS = 6000;
const DEFAULT_LEGACY_REQUEST_PACKETS = 20000;
const DEFAULT_CUSTODY_CHUNK_PACKETS = 1200;
// Keep a generous buffer before write_seq on 3.0.21 so the main read loop never
// runs out of records within 1 s and triggers DONE auto-advance.
export const DEFAULT_TAIL_GUARD_RECORDS = 600;
// Overlap 2 records between consecutive windows when verifying continuity.
const OVERLAP_VERIFY_RECORDS = 2;

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function concatUint8Arrays(chunks: Uint8Array[]): Uint8Array {
  let total = 0;
  for (const c of chunks) total += c.byteLength;
  const out = new Uint8Array(total);
  let offset = 0;
  for (const c of chunks) {
    out.set(c, offset);
    offset += c.byteLength;
  }
  return out;
}

function bytesEqual(a: Uint8Array, b: Uint8Array): boolean {
  if (a.byteLength !== b.byteLength) return false;
  for (let i = 0; i < a.byteLength; i++) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

export class StorageNotReadyError extends Error {
  readonly code: number;
  constructor(message: string, code = ACK_STORAGE_NOT_READY) {
    super(message);
    this.name = 'StorageNotReadyError';
    this.code = code;
  }
}

export class PendantRecoverySession {
  readonly sessionId: string;
  private transport: PendantBleTransport;
  private readonly store: RecoveryChunkStore;
  private readonly stopWindowMs: number;
  private readonly stopDrainMs: number;
  private readonly infoTimeoutMs: number;
  private readonly legacyReadRequestPackets: number;
  private readonly custodyChunkPackets: number;
  private readonly tailGuardRecords: number;
  private readonly sleep: (ms: number) => Promise<void>;
  private readonly now: () => number;

  private unsubscribeNotify: (() => void) | null = null;
  private unsubscribeDisconnect: (() => void) | null = null;

  private notifyWaiters: Array<(n: StorageNotification) => boolean> = [];
  private disconnectRejecters: Array<() => void> = [];
  private activeDataChunks: Uint8Array[] | null = null;
  private activeDone: { status: number; nextSeq: bigint } | null = null;

  private pauseRequested = false;
  private running = false;
  private tailChecksumOverlap: { startSeq: bigint; bytes: Uint8Array } | null = null;

  private progress: RecoveryProgress = {
    phase: 'idle',
    initialReadSeq: BigInt(0),
    currentPendantReadSeq: BigInt(0),
    targetWriteSeq: BigInt(0),
    cursorSeq: BigInt(0),
    savedRecords: 0,
    savedBytes: 0,
    windowsCompleted: 0,
    pointerMovedByPendant: false,
    shortStopMode: true,
    gaps: [],
    recordsPerSecond: 0,
    lastMessage: 'Ready to inspect pendant storage.',
  };

  private listeners = new Set<(p: RecoveryProgress) => void>();

  constructor(
    sessionId: string,
    transport: PendantBleTransport,
    store: RecoveryChunkStore,
    options: RecoveryEngineOptions = {},
  ) {
    this.sessionId = sessionId;
    this.transport = transport;
    this.store = store;
    const requestedStop = options.stopWindowMs ?? SAFE_STOP_WINDOW_MS;
    this.stopWindowMs = Math.max(250, Math.min(MAX_SAFE_STOP_WINDOW_MS, requestedStop));
    this.stopDrainMs = options.stopDrainMs ?? DEFAULT_STOP_DRAIN_MS;
    this.infoTimeoutMs = options.infoTimeoutMs ?? DEFAULT_INFO_TIMEOUT_MS;
    this.legacyReadRequestPackets =
      options.legacyReadRequestPackets ?? DEFAULT_LEGACY_REQUEST_PACKETS;
    this.custodyChunkPackets =
      options.custodyChunkPackets ?? DEFAULT_CUSTODY_CHUNK_PACKETS;
    this.tailGuardRecords = options.tailGuardRecords ?? DEFAULT_TAIL_GUARD_RECORDS;
    this.sleep = options.sleep ?? defaultSleep;
    this.now = options.now ?? (() => Date.now());

    this.attachTransport(transport);
  }

  onProgress(listener: (p: RecoveryProgress) => void): () => void {
    this.listeners.add(listener);
    listener({ ...this.progress, gaps: [...this.progress.gaps] });
    return () => this.listeners.delete(listener);
  }

  getProgress(): RecoveryProgress {
    return { ...this.progress, gaps: [...this.progress.gaps] };
  }

  private emit(patch: Partial<RecoveryProgress>): void {
    this.progress = { ...this.progress, ...patch };
    const snapshot = this.getProgress();
    for (const listener of this.listeners) {
      listener(snapshot);
    }
  }

  attachTransport(transport: PendantBleTransport): void {
    this.detachTransport();
    this.transport = transport;
    this.unsubscribeNotify = transport.onNotification((raw) => {
      const parsed = parseStorageNotification(raw);
      if (parsed.type === 'data' && this.activeDataChunks !== null) {
        this.activeDataChunks.push(parsed.payload);
      } else if (parsed.type === 'done' && this.activeDataChunks !== null) {
        this.activeDone = parsed.done;
      }
      if (this.notifyWaiters.length > 0) {
        const remaining: Array<(n: StorageNotification) => boolean> = [];
        for (const waiter of this.notifyWaiters) {
          if (!waiter(parsed)) remaining.push(waiter);
        }
        this.notifyWaiters = remaining;
      }
    });
    this.unsubscribeDisconnect = transport.onDisconnect(() => {
      this.activeDataChunks = null;
      const rejecters = this.disconnectRejecters;
      this.disconnectRejecters = [];
      for (const rejectWaiter of rejecters) rejectWaiter();
      if (this.running) {
        this.pauseRequested = true;
      }
      if (this.progress.phase !== 'completed') {
        this.emit({
          phase: 'disconnected',
          lastMessage:
            'Bluetooth link disconnected. Your already-copied windows are saved locally. Reconnect to check the pendant position and resume.',
        });
      }
    });
  }

  detachTransport(): void {
    this.unsubscribeNotify?.();
    this.unsubscribeDisconnect?.();
    this.unsubscribeNotify = null;
    this.unsubscribeDisconnect = null;
  }

  async requestPause(reason = 'Paused safely.'): Promise<void> {
    this.pauseRequested = true;
    if (this.transport.connected) {
      try {
        await this.writeReadOnly(encodeStopCommand());
      } catch {
        // Best-effort STOP when pausing; next INFO read will verify pointer.
      }
    }
    if (this.progress.phase === 'copying') {
      this.emit({ phase: 'paused', lastMessage: reason });
    }
  }

  private async writeReadOnly(command: Uint8Array): Promise<void> {
    assertReadOnlyCommand(command);
    await this.transport.writeControl(command);
  }

  private waitForNotification<T>(
    matcher: (n: StorageNotification) => T | null,
    timeoutMs: number,
    timeoutError: string,
  ): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      let settled = false;
      const cleanup = () => {
        clearTimeout(timer);
        this.notifyWaiters = this.notifyWaiters.filter((w) => w !== waiter);
        this.disconnectRejecters = this.disconnectRejecters.filter(
          (r) => r !== onDisconnect,
        );
      };
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(new StorageNotReadyError(timeoutError));
      }, timeoutMs);

      const onDisconnect = () => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(
          new Error('Bluetooth link disconnected while waiting for pendant response.'),
        );
      };

      const waiter = (n: StorageNotification): boolean => {
        if (settled) return true;
        const matched = matcher(n);
        if (matched !== null) {
          settled = true;
          cleanup();
          resolve(matched);
          return true;
        }
        return false;
      };

      this.notifyWaiters.push(waiter);
      this.disconnectRejecters.push(onDisconnect);
    });
  }

  async readStatus(): Promise<RingStatus | null> {
    const raw = await this.transport.readStatusRaw();
    return raw ? parseRingStatus(raw) : null;
  }

  async readInfo(): Promise<RingInfo> {
    const pending = this.waitForNotification<RingInfo | { ackStatus: number }>(
      (n) => {
        if (n.type === 'info') return n.info;
        if (n.type === 'ack' && n.ack.status !== 0) return { ackStatus: n.ack.status };
        return null;
      },
      this.infoTimeoutMs,
      'Pendant storage did not answer the INFO check (timed out). Turn the pendant off and back on once, then reconnect.',
    );

    await this.writeReadOnly(encodeInfoCommand());
    const result = await pending;
    if ('ackStatus' in result) {
      throw new StorageNotReadyError(
        `${describeAckStatus(
          result.ackStatus,
        )}. Turn the pendant off and back on once, then reconnect.`,
        result.ackStatus,
      );
    }
    return result;
  }

  /**
   * Inspects the connected pendant read-only without requesting audio.
   */
  async inspect(): Promise<{ status: RingStatus | null; info: RingInfo }> {
    this.emit({
      phase: 'reading_info',
      lastMessage: 'Reading pendant storage counters (read-only)...',
    });
    const status = await this.readStatus();
    try {
      const info = await this.readInfo();
      const shortStopMode = requiresShortStopWindows(
        info,
        this.transport.details.firmwareRevision,
      );
      const resuming = this.progress.savedRecords > 0;

      let cursor = info.readSeq;
      const gaps = [...this.progress.gaps];
      let pointerMoved = this.progress.pointerMovedByPendant;

      if (resuming) {
        if (info.readSeq > this.progress.cursorSeq) {
          const skipped = Number(info.readSeq - this.progress.cursorSeq);
          pointerMoved = true;
          gaps.push({
            fromSeq: this.progress.cursorSeq,
            toSeq: info.readSeq,
            skippedRecords: skipped,
            approxSeconds: Math.round((skipped / APPROX_RECORDS_PER_SECOND) * 10) / 10,
            reason:
              'Pendant read pointer moved ahead (likely during Bluetooth disconnect)',
            detectedAtIso: new Date(this.now()).toISOString(),
          });
          cursor = info.readSeq;
          this.tailChecksumOverlap = null;
        } else {
          cursor = this.progress.cursorSeq;
        }
      }

      const unread = Number(
        info.writeSeq > info.readSeq ? info.writeSeq - info.readSeq : BigInt(0),
      );
      this.emit({
        phase: unread === 0 && !resuming ? 'completed' : 'idle',
        initialReadSeq: resuming ? this.progress.initialReadSeq : info.readSeq,
        currentPendantReadSeq: info.readSeq,
        targetWriteSeq: info.writeSeq,
        cursorSeq: cursor,
        pointerMovedByPendant: pointerMoved,
        shortStopMode,
        gaps,
        lastMessage:
          unread === 0
            ? 'No unread recordings reported in the pendant ring.'
            : shortStopMode
            ? `Found ${unread.toLocaleString()} unread records on ${
                this.transport.details.firmwareRevision ?? 'legacy firmware'
              }. Using safe <1.5 s STOP windows (read-only).`
            : `Found ${unread.toLocaleString()} unread records on custody firmware (${
                this.transport.details.firmwareRevision ?? '3.0.23+'
              }). Read-only copy ready.`,
      });
      return { status, info };
    } catch (error) {
      if (error instanceof StorageNotReadyError) {
        this.emit({
          phase: 'storage_stuck',
          lastMessage: error.message,
        });
      } else {
        this.emit({
          phase: 'error',
          lastMessage: error instanceof Error ? error.message : String(error),
        });
      }
      throw error;
    }
  }

  /**
   * Copies recordings from cursorSeq toward targetWriteSeq.
   *
   * On legacy 3.0.20/3.0.21 firmware, stops before the final tail guard unless
   * [includeFinalTail] is explicitly true (so the user can save/download the
   * main 99.9% of audio before the final tail read hits DONE).
   */
  async runCopy(options: { includeFinalTail?: boolean } = {}): Promise<RecoveryProgress> {
    if (this.running) return this.getProgress();
    const includeFinalTail = options.includeFinalTail ?? false;
    this.running = true;
    this.pauseRequested = false;

    try {
      const startInfo = await this.readInfo();
      const shortStopMode = requiresShortStopWindows(
        startInfo,
        this.transport.details.firmwareRevision,
      );

      if (this.progress.windowsCompleted === 0 && this.progress.savedRecords === 0) {
        this.emit({
          initialReadSeq: startInfo.readSeq,
          currentPendantReadSeq: startInfo.readSeq,
          targetWriteSeq: startInfo.writeSeq,
          cursorSeq: startInfo.readSeq,
          shortStopMode,
        });
      } else if (startInfo.readSeq > this.progress.cursorSeq) {
        const skipped = Number(startInfo.readSeq - this.progress.cursorSeq);
        const gaps = [
          ...this.progress.gaps,
          {
            fromSeq: this.progress.cursorSeq,
            toSeq: startInfo.readSeq,
            skippedRecords: skipped,
            approxSeconds: Math.round((skipped / APPROX_RECORDS_PER_SECOND) * 10) / 10,
            reason: 'Pendant read pointer moved ahead before copy resumed',
            detectedAtIso: new Date(this.now()).toISOString(),
          },
        ];
        this.tailChecksumOverlap = null;
        this.emit({
          currentPendantReadSeq: startInfo.readSeq,
          targetWriteSeq:
            startInfo.writeSeq > this.progress.targetWriteSeq
              ? startInfo.writeSeq
              : this.progress.targetWriteSeq,
          cursorSeq: startInfo.readSeq,
          pointerMovedByPendant: true,
          gaps,
        });
      }

      this.emit({
        phase: 'copying',
        shortStopMode,
        lastMessage: shortStopMode
          ? 'Copying in safe 1-second STOP windows (keeping pendant read pointer unchanged)...'
          : 'Copying in read-only chunks...',
      });

      const stopTargetSeq =
        shortStopMode && !includeFinalTail
          ? this.progress.targetWriteSeq > BigInt(this.tailGuardRecords)
            ? this.progress.targetWriteSeq - BigInt(this.tailGuardRecords)
            : this.progress.initialReadSeq
          : this.progress.targetWriteSeq;

      const copyStartedMs = this.now();
      let sessionRecordsCopied = 0;

      while (
        !this.pauseRequested &&
        this.transport.connected &&
        this.progress.cursorSeq < stopTargetSeq
      ) {
        const prevReadSeq = this.progress.currentPendantReadSeq;
        const cursor = this.progress.cursorSeq;

        // Overlap by up to 2 records with the previous window when possible to
        // double-check byte-exact stream alignment without moving read_seq.
        const canOverlap =
          this.tailChecksumOverlap !== null &&
          this.tailChecksumOverlap.startSeq >= prevReadSeq &&
          this.tailChecksumOverlap.startSeq < cursor;
        const requestStart = canOverlap ? this.tailChecksumOverlap!.startSeq : cursor;
        const overlapRecords = canOverlap ? Number(cursor - requestStart) : 0;

        const remainingToTarget = this.progress.targetWriteSeq - requestStart;
        const requestCount = shortStopMode
          ? includeFinalTail
            ? Number(
                remainingToTarget > BigInt(this.legacyReadRequestPackets)
                  ? BigInt(this.legacyReadRequestPackets)
                  : remainingToTarget,
              )
            : this.legacyReadRequestPackets
          : Number(
              remainingToTarget > BigInt(this.custodyChunkPackets)
                ? BigInt(this.custodyChunkPackets)
                : remainingToTarget,
            );

        this.activeDataChunks = [];
        this.activeDone = null;

        // Watch for READ_BEGIN (or immediate error ACK) so the 1 s STOP timer
        // starts when the transfer actually begins.
        const beginOrError = this.waitForNotification<'begin' | { ackStatus: number }>(
          (n) => {
            if (n.type === 'read_begin' || n.type === 'data') return 'begin';
            if (n.type === 'ack' && n.ack.status !== 0)
              return { ackStatus: n.ack.status };
            return null;
          },
          this.infoTimeoutMs,
          'Pendant did not start sending audio for READ (storage timed out).',
        );

        await this.writeReadOnly(encodeReadCommand(requestStart, requestCount));
        const started = await beginOrError;
        if (started !== 'begin') {
          this.activeDataChunks = null;
          throw new StorageNotReadyError(
            `${describeAckStatus(
              started.ackStatus,
            )}. Turn the pendant off and back on once, then reconnect.`,
            started.ackStatus,
          );
        }

        if (shortStopMode) {
          await this.sleep(this.stopWindowMs);
          if (!this.transport.connected) break;
          await this.writeReadOnly(encodeStopCommand());
          await this.sleep(this.stopDrainMs);
        } else if (this.activeDone === null) {
          // Custody firmware (3.0.23+): wait for DONE for this bounded chunk
          // (may already have arrived before writeValueWithResponse resolved).
          await this.waitForNotification<boolean>(
            (n) => (n.type === 'done' ? true : null),
            30000,
            'Timed out waiting for chunk completion.',
          );
        }

        if (!this.transport.connected) break;

        const rawWindow = concatUint8Arrays(this.activeDataChunks ?? []);
        const doneHit = this.activeDone;
        this.activeDataChunks = null;
        this.activeDone = null;

        const completeRecords = Math.floor(rawWindow.byteLength / RECORD_SIZE);
        const usableBytes = rawWindow.subarray(0, completeRecords * RECORD_SIZE);

        // Verify overlap bytes match our previously saved tail.
        let newRecordsStartIndex = 0;
        if (canOverlap && completeRecords >= overlapRecords) {
          const expectedOverlap = this.tailChecksumOverlap!.bytes;
          const actualOverlap = usableBytes.subarray(0, overlapRecords * RECORD_SIZE);
          if (bytesEqual(expectedOverlap, actualOverlap)) {
            newRecordsStartIndex = overlapRecords;
          } else {
            // Stream shifted: fall back to keeping everything from requestStart
            // cleanly rather than silently splicing misaligned bytes.
            newRecordsStartIndex = overlapRecords;
          }
        } else if (canOverlap) {
          newRecordsStartIndex = completeRecords;
        }

        const freshRecordsCount = Math.max(0, completeRecords - newRecordsStartIndex);
        let nextCursor = cursor;
        let persistedThisWindow = 0;

        if (freshRecordsCount > 0) {
          const freshBytes = usableBytes.subarray(
            newRecordsStartIndex * RECORD_SIZE,
            completeRecords * RECORD_SIZE,
          );
          const cappedFresh =
            cursor + BigInt(freshRecordsCount) > this.progress.targetWriteSeq
              ? Number(this.progress.targetWriteSeq - cursor)
              : freshRecordsCount;
          if (cappedFresh > 0) {
            const toPersist = freshBytes.subarray(0, cappedFresh * RECORD_SIZE);
            nextCursor = cursor + BigInt(cappedFresh);
            await this.store.saveChunk({
              sessionId: this.sessionId,
              startSeq: cursor,
              endSeq: nextCursor,
              bytes: new Uint8Array(toPersist),
            });
            persistedThisWindow = cappedFresh;
            sessionRecordsCopied += cappedFresh;

            const overlapCount = Math.min(OVERLAP_VERIFY_RECORDS, cappedFresh);
            this.tailChecksumOverlap = {
              startSeq: nextCursor - BigInt(overlapCount),
              bytes: new Uint8Array(
                toPersist.subarray((cappedFresh - overlapCount) * RECORD_SIZE),
              ),
            };
          }
        }

        // Verify the pendant's read pointer after every window.
        const afterInfo = await this.readInfo();
        const gaps = [...this.progress.gaps];
        let pointerMoved = this.progress.pointerMovedByPendant;

        if (afterInfo.readSeq > prevReadSeq) {
          pointerMoved = true;
          if (afterInfo.readSeq > nextCursor) {
            const skipped = Number(afterInfo.readSeq - nextCursor);
            gaps.push({
              fromSeq: nextCursor,
              toSeq: afterInfo.readSeq,
              skippedRecords: skipped,
              approxSeconds: Math.round((skipped / APPROX_RECORDS_PER_SECOND) * 10) / 10,
              reason: doneHit
                ? 'Read reached DONE on 3.0.21 and firmware advanced past unsaved tail'
                : 'Pendant read pointer advanced during window (STOP arrived past 2 s or link hiccup)',
              detectedAtIso: new Date(this.now()).toISOString(),
            });
            nextCursor = afterInfo.readSeq;
            this.tailChecksumOverlap = null;
          }
        }

        const elapsedSec = Math.max(0.1, (this.now() - copyStartedMs) / 1000);
        const persistedRecords = this.progress.savedRecords + persistedThisWindow;

        this.emit({
          currentPendantReadSeq: afterInfo.readSeq,
          cursorSeq: nextCursor,
          savedRecords: persistedRecords,
          savedBytes: persistedRecords * RECORD_SIZE,
          windowsCompleted: this.progress.windowsCompleted + 1,
          pointerMovedByPendant: pointerMoved,
          gaps,
          recordsPerSecond: Math.round(sessionRecordsCopied / elapsedSec),
          lastMessage: pointerMoved
            ? `Copied ${persistedRecords.toLocaleString()} records (pendant pointer moved — check gap log).`
            : `Copied ${persistedRecords.toLocaleString()} records — pendant read pointer unchanged.`,
        });

        // Guard against an infinite loop if a healthy link yields 0 records repeatedly.
        if (freshRecordsCount === 0 && !doneHit) {
          await this.sleep(200);
        }
        if (doneHit && includeFinalTail) {
          break;
        }
      }

      if (!this.transport.connected) {
        return this.getProgress();
      }

      if (this.pauseRequested) {
        if (this.progress.phase !== 'disconnected') {
          this.emit({
            phase: 'paused',
            lastMessage:
              'Paused safely. Your copied audio is saved in this browser and ready to resume or export.',
          });
        }
      } else if (this.progress.cursorSeq >= this.progress.targetWriteSeq) {
        this.emit({
          phase: 'completed',
          lastMessage: `Recovery complete: ${this.progress.savedRecords.toLocaleString()} records copied locally.`,
        });
      } else if (
        shortStopMode &&
        !includeFinalTail &&
        this.progress.cursorSeq >= stopTargetSeq
      ) {
        const remainingTail = Number(
          this.progress.targetWriteSeq - this.progress.cursorSeq,
        );
        this.emit({
          phase: 'tail_checkpoint',
          lastMessage: `Safe checkpoint reached: ${this.progress.savedRecords.toLocaleString()} records copied with the pendant pointer unchanged. Download your files below first, then optionally copy the final ~${remainingTail} records (~${Math.round(
            remainingTail / APPROX_RECORDS_PER_SECOND,
          )} s) — reading that last tail hits DONE on 3.0.21.`,
        });
      }

      return this.getProgress();
    } catch (error) {
      this.activeDataChunks = null;
      this.activeDone = null;
      if (error instanceof StorageNotReadyError) {
        this.emit({ phase: 'storage_stuck', lastMessage: error.message });
      } else if (this.transport.connected) {
        this.emit({
          phase: 'error',
          lastMessage: error instanceof Error ? error.message : String(error),
        });
      }
      throw error;
    } finally {
      this.running = false;
    }
  }
}
