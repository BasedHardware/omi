import { describe, expect, it } from 'vitest';
import {
  ACK_OK,
  ACK_STORAGE_NOT_READY,
  assertReadOnlyCommand,
  CAP_APP_ACK_RECLAIM,
  CMD_RING_INFO,
  CMD_RING_READ,
  CMD_STOP_SYNC,
  encodeInfoCommand,
  encodeReadCommand,
  encodeStopCommand,
  NOTIFY_ACK,
  NOTIFY_DATA,
  NOTIFY_DONE,
  NOTIFY_INFO,
  NOTIFY_READ_BEGIN,
  parseRingInfo,
  parseRingStatus,
  RECORD_SIZE,
  requiresShortStopWindows,
} from '../protocol';
import {
  buildPlayableOggSegments,
  muxOpusFramesToOgg,
  oggCrc32,
  opusPacketDuration48k,
} from '../oggOpus';
import {
  PendantBleTransport,
  PendantDeviceDetails,
  PendantRecoverySession,
  StorageNotReadyError,
} from '../recoverySession';
import { MemoryChunkStore } from '../webBluetooth';

function makeSyntheticRecord(seq: number, timestampSec: number): Uint8Array {
  const rec = new Uint8Array(RECORD_SIZE);
  const view = new DataView(rec.buffer);
  view.setUint32(0, timestampSec >>> 0, false);

  // Pack 4 valid 20 ms SILK/Hybrid Opus frames (TOC 0x78 -> config 15, 20 ms, 1 frame)
  let offset = 4;
  for (let f = 0; f < 4; f++) {
    const frameLen = 80;
    rec[offset] = frameLen;
    rec[offset + 1] = 0x78; // 20 ms frame TOC
    rec[offset + 2] = (seq >> 8) & 0xff;
    rec[offset + 3] = seq & 0xff;
    rec[offset + 4] = f;
    for (let b = 5; b < frameLen; b++) {
      rec[offset + b] = (seq + f + b) & 0xff;
    }
    offset += 1 + frameLen;
  }
  rec[offset] = 0; // zero-padding terminator
  return rec;
}

function makeInfoNotification(params: {
  readSeq: bigint;
  writeSeq: bigint;
  capacity?: number;
  dropped?: bigint;
  custody?: boolean;
}): Uint8Array {
  const len = params.custody ? 41 : 31;
  const buf = new ArrayBuffer(len);
  const view = new DataView(buf);
  view.setUint8(0, NOTIFY_INFO);
  view.setBigUint64(1, params.readSeq, false);
  view.setBigUint64(9, params.writeSeq, false);
  view.setUint32(17, params.capacity ?? 1_000_000, false);
  view.setBigUint64(21, params.dropped ?? BigInt(0), false);
  view.setUint16(29, RECORD_SIZE, false);
  if (params.custody) {
    view.setUint8(31, CAP_APP_ACK_RECLAIM);
    view.setUint8(32, 1);
    view.setBigUint64(33, BigInt('0x1122334455667788'), false);
  }
  return new Uint8Array(buf);
}

/**
 * Simulates CV1 firmware storage.c behavior (3.0.21 auto-advancing vs 3.0.26
 * custody) so recovery tests exercise the exact wire protocol and failure modes.
 */
class SimulatedPendantTransport implements PendantBleTransport {
  readonly details: PendantDeviceDetails;
  connected = true;
  readSeq: bigint;
  writeSeq: bigint;
  readonly records: Uint8Array[];
  readonly commandsSeen: number[] = [];
  private readonly custody: boolean;
  private readonly recordsPerWindow: number;
  private notifyListeners = new Set<(b: Uint8Array) => void>();
  private disconnectListeners = new Set<() => void>();
  private activeTransfer: { startSeq: bigint; delivered: number } | null = null;
  forceStorageNotReady = false;

  constructor(params: {
    recordCount: number;
    baseSeq?: bigint;
    startTs?: number;
    custody?: boolean;
    recordsPerWindow?: number;
  }) {
    const base = params.baseSeq ?? BigInt(100);
    const startTs = params.startTs ?? 1767312000;
    this.readSeq = base;
    this.writeSeq = base + BigInt(params.recordCount);
    this.custody = params.custody ?? false;
    this.recordsPerWindow = params.recordsPerWindow ?? 220;
    this.records = [];
    for (let i = 0; i < params.recordCount; i++) {
      this.records.push(
        makeSyntheticRecord(Number(base) + i, startTs + Math.floor(i / 12)),
      );
    }
    this.details = {
      deviceId: 'sim-cv1',
      deviceName: 'Omi Sim CV1',
      firmwareRevision: this.custody ? '3.0.26' : '3.0.21',
      modelNumber: 'Omi CV 1',
      serialNumber: this.custody ? 'SIM3026' : null,
      batteryLevel: 85,
    };
  }

  private emit(bytes: Uint8Array): void {
    for (const l of this.notifyListeners) l(bytes);
  }

  async readStatusRaw(): Promise<Uint8Array> {
    const buf = new ArrayBuffer(16);
    const view = new DataView(buf);
    const unread = Number(this.writeSeq - this.readSeq);
    view.setUint32(0, unread * RECORD_SIZE, true);
    view.setUint32(4, unread, true);
    view.setUint32(8, 50_000_000, true);
    view.setUint32(12, 1, true);
    return new Uint8Array(buf);
  }

  async writeControl(command: Uint8Array): Promise<void> {
    this.commandsSeen.push(command[0]);
    const op = command[0];

    if (op === CMD_RING_INFO) {
      if (this.forceStorageNotReady) {
        this.emit(new Uint8Array([NOTIFY_ACK, ACK_STORAGE_NOT_READY]));
        return;
      }
      this.emit(
        makeInfoNotification({
          readSeq: this.readSeq,
          writeSeq: this.writeSeq,
          custody: this.custody,
        }),
      );
      return;
    }

    if (op === CMD_STOP_SYNC) {
      // Exact 3.0.21 storage.c:446 behavior: STOP clears transfer WITHOUT
      // calling sync_checkpoint_advance.
      this.activeTransfer = null;
      this.emit(new Uint8Array([NOTIFY_ACK, ACK_OK]));
      return;
    }

    if (op === CMD_RING_READ) {
      const view = new DataView(command.buffer, command.byteOffset, command.byteLength);
      const startSeq = view.getBigUint64(1, false);
      const reqCount = command.byteLength >= 13 ? view.getUint32(9, false) : 0;
      const available = Number(this.writeSeq - startSeq);
      const count = reqCount === 0 || reqCount > available ? available : reqCount;

      const beginBuf = new ArrayBuffer(13);
      const bv = new DataView(beginBuf);
      bv.setUint8(0, NOTIFY_READ_BEGIN);
      bv.setBigUint64(1, startSeq, false);
      bv.setUint32(9, count, false);
      this.emit(new Uint8Array(beginBuf));

      const base = this.writeSeq - BigInt(this.records.length);
      const sendCount = this.custody ? count : Math.min(count, this.recordsPerWindow);
      this.activeTransfer = { startSeq, delivered: sendCount };

      // Stream in 240-byte BLE MTU chunks (unaligned to 444-byte records, just like real BLE).
      const payload = new Uint8Array(sendCount * RECORD_SIZE);
      for (let i = 0; i < sendCount; i++) {
        const idx = Number(startSeq - base) + i;
        payload.set(this.records[idx], i * RECORD_SIZE);
      }
      for (let off = 0; off < payload.byteLength; off += 240) {
        const slice = payload.subarray(off, Math.min(payload.byteLength, off + 240));
        const notif = new Uint8Array(1 + slice.byteLength);
        notif[0] = NOTIFY_DATA;
        notif.set(slice, 1);
        this.emit(notif);
      }

      if (sendCount >= count) {
        // Reached DONE: on 3.0.21, firmware auto-advances read_seq to startSeq + count!
        const nextSeq = startSeq + BigInt(count);
        if (!this.custody && nextSeq > this.readSeq) {
          this.readSeq = nextSeq;
        }
        this.activeTransfer = null;
        const doneBuf = new ArrayBuffer(10);
        const dv = new DataView(doneBuf);
        dv.setUint8(0, NOTIFY_DONE);
        dv.setUint8(1, ACK_OK);
        dv.setBigUint64(2, nextSeq, false);
        this.emit(new Uint8Array(doneBuf));
      }
      return;
    }

    throw new Error(`Unexpected command opcode 0x${op.toString(16)}`);
  }

  /**
   * Simulates a forced BLE disconnect mid-read on 3.0.21, where firmware calls
   * sync_checkpoint_advance(true) and advances read_seq past in-flight packets.
   */
  simulateLinkDrop(extraInFlightRecords = 14): void {
    if (!this.custody && this.activeTransfer) {
      const advancedTo =
        this.activeTransfer.startSeq +
        BigInt(this.activeTransfer.delivered + extraInFlightRecords);
      this.readSeq = advancedTo > this.writeSeq ? this.writeSeq : advancedTo;
    }
    this.activeTransfer = null;
    this.connected = false;
    for (const l of this.disconnectListeners) l();
  }

  reconnect(): void {
    this.connected = true;
  }

  onNotification(listener: (bytes: Uint8Array) => void): () => void {
    this.notifyListeners.add(listener);
    return () => this.notifyListeners.delete(listener);
  }

  onDisconnect(listener: () => void): () => void {
    this.disconnectListeners.add(listener);
    return () => this.disconnectListeners.delete(listener);
  }

  async disconnect(): Promise<void> {
    this.connected = false;
  }
}

describe('pendant-recovery protocol safety', () => {
  it('refuses ADVANCE, CLEAR, ADVANCE_ID, and unknown opcodes', () => {
    expect(() =>
      assertReadOnlyCommand(new Uint8Array([0x12, 0, 0, 0, 0, 0, 0, 0, 1])),
    ).toThrow();
    expect(() => assertReadOnlyCommand(new Uint8Array([0x13]))).toThrow();
    expect(() => assertReadOnlyCommand(new Uint8Array([0x15]))).toThrow();
    expect(() => assertReadOnlyCommand(new Uint8Array([]))).toThrow();
    expect(encodeInfoCommand()[0]).toBe(CMD_RING_INFO);
    expect(encodeStopCommand()[0]).toBe(CMD_STOP_SYNC);
    expect(encodeReadCommand(BigInt(42), 20000)[0]).toBe(CMD_RING_READ);
  });

  it('distinguishes legacy 3.0.21 INFO (31 B) from custody 3.0.26 INFO (41 B)', () => {
    const legacy = parseRingInfo(
      makeInfoNotification({
        readSeq: BigInt(10),
        writeSeq: BigInt(500),
        custody: false,
      }),
    )!;
    const custody = parseRingInfo(
      makeInfoNotification({ readSeq: BigInt(10), writeSeq: BigInt(500), custody: true }),
    )!;
    expect(requiresShortStopWindows(legacy, '3.0.21')).toBe(true);
    expect(requiresShortStopWindows(custody, '3.0.26')).toBe(false);
    expect(parseRingStatus(new Uint8Array(16))?.usedBytes).toBe(0);
  });
});

describe('pendant-recovery 3.0.21 & 3.0.26 engine', () => {
  it('copies 3.0.21 ring byte-identically without moving read_seq until tail checkpoint', async () => {
    const transport = new SimulatedPendantTransport({
      recordCount: 1500,
      baseSeq: BigInt(1000),
      custody: false,
      recordsPerWindow: 220,
    });
    const storeA = new MemoryChunkStore();
    const sessionA = new PendantRecoverySession('s-a', transport, storeA, {
      tailGuardRecords: 300,
      sleep: async () => {},
    });

    await sessionA.inspect();
    const resA = await sessionA.runCopy({ includeFinalTail: false });

    expect(resA.phase).toBe('tail_checkpoint');
    expect(resA.pointerMovedByPendant).toBe(false);
    expect(resA.gaps).toHaveLength(0);
    expect(transport.readSeq).toBe(BigInt(1000)); // pendant pointer completely untouched!
    expect(resA.savedRecords).toBeGreaterThanOrEqual(1200);
    expect(
      transport.commandsSeen.every(
        (op) => op === CMD_RING_INFO || op === CMD_RING_READ || op === CMD_STOP_SYNC,
      ),
    ).toBe(true);

    // Repeat full copy a second time: must be byte-identical to copy A.
    const storeB = new MemoryChunkStore();
    const sessionB = new PendantRecoverySession('s-b', transport, storeB, {
      tailGuardRecords: 300,
      sleep: async () => {},
    });
    await sessionB.inspect();
    await sessionB.runCopy({ includeFinalTail: false });

    const chunksA = await storeA.listChunks('s-a');
    const chunksB = await storeB.listChunks('s-b');
    const concat = (cs: typeof chunksA) => {
      const total = cs.reduce((n, c) => n + c.bytes.byteLength, 0);
      const out = new Uint8Array(total);
      let off = 0;
      for (const c of cs) {
        out.set(c.bytes, off);
        off += c.bytes.byteLength;
      }
      return out;
    };
    const bytesA = concat(chunksA);
    const bytesB = concat(chunksB);
    expect(bytesA.byteLength).toBe(resA.savedRecords * RECORD_SIZE);
    expect(bytesA).toEqual(bytesB);

    // Verify against ground-truth records.
    for (let i = 0; i < resA.savedRecords; i++) {
      expect(bytesA.subarray(i * RECORD_SIZE, (i + 1) * RECORD_SIZE)).toEqual(
        transport.records[i],
      );
    }

    // Now copy the optional final tail.
    const finalRes = await sessionA.runCopy({ includeFinalTail: true });
    expect(finalRes.phase).toBe('completed');
    expect(finalRes.savedRecords).toBe(1500);
  });

  it('detects and logs the exact gap when a 3.0.21 BLE disconnect advances read_seq', async () => {
    const transport = new SimulatedPendantTransport({
      recordCount: 1000,
      baseSeq: BigInt(500),
      custody: false,
      recordsPerWindow: 200,
    });
    const store = new MemoryChunkStore();
    let windows = 0;
    const session = new PendantRecoverySession('s-drop', transport, store, {
      tailGuardRecords: 100,
      sleep: async () => {
        windows++;
        // Drop link mid-second window (simulating 3.0.21 advancing 14 records in flight).
        if (windows === 3) {
          transport.simulateLinkDrop(14);
        }
      },
    });

    await session.inspect();
    await session.runCopy({ includeFinalTail: false });
    expect(session.getProgress().phase).toBe('disconnected');
    expect(session.getProgress().savedRecords).toBe(200);

    // Reconnect and resume: must detect and log the exact 14-record gap past window 2.
    transport.reconnect();
    await session.inspect();
    const afterInspect = session.getProgress();
    expect(afterInspect.pointerMovedByPendant).toBe(true);
    expect(afterInspect.gaps).toHaveLength(1);
    expect(afterInspect.gaps[0].fromSeq).toBe(BigInt(700));
    expect(afterInspect.gaps[0].toSeq).toBe(BigInt(912)); // overlap 198 + 200 delivered + 14 in-flight
    expect(afterInspect.gaps[0].skippedRecords).toBe(212);
  });

  it('surfaces honest storage_stuck error on code 9 STORAGE_NOT_READY', async () => {
    const transport = new SimulatedPendantTransport({ recordCount: 500 });
    transport.forceStorageNotReady = true;
    const store = new MemoryChunkStore();
    const session = new PendantRecoverySession('s-code9', transport, store, {
      sleep: async () => {},
    });

    await expect(session.inspect()).rejects.toBeInstanceOf(StorageNotReadyError);
    expect(session.getProgress().phase).toBe('storage_stuck');
    expect(session.getProgress().lastMessage).toContain('code 9');
  });

  it('copies 3.0.26 custody firmware read-only without STOP windows', async () => {
    const transport = new SimulatedPendantTransport({
      recordCount: 600,
      baseSeq: BigInt(50),
      custody: true,
    });
    const store = new MemoryChunkStore();
    const session = new PendantRecoverySession('s-3026', transport, store, {
      custodyChunkPackets: 250,
      sleep: async () => {},
    });

    await session.inspect();
    const res = await session.runCopy();
    expect(res.phase).toBe('completed');
    expect(res.savedRecords).toBe(600);
    expect(res.shortStopMode).toBe(false);
    expect(transport.readSeq).toBe(BigInt(50)); // untouched
    expect(transport.commandsSeen).not.toContain(CMD_STOP_SYNC);
  });
});

describe('Ogg Opus muxer and segment splitter', () => {
  it('writes valid OggS pages with matching CRC-32 and accurate Opus duration', () => {
    const frame = new Uint8Array(64);
    frame[0] = 0x78; // 20 ms -> 960 samples @ 48 kHz
    expect(opusPacketDuration48k(frame)).toBe(960);

    const encoded = muxOpusFramesToOgg([frame, frame, frame]);
    expect(encoded.frameCount).toBe(3);
    expect(encoded.durationSeconds).toBeCloseTo(0.06, 5);

    // Walk every Ogg page and verify capture pattern + CRC-32 + BOS/EOS flags.
    let offset = 0;
    let pageCount = 0;
    let sawBos = false;
    let sawEos = false;
    while (offset < encoded.bytes.byteLength) {
      const b = encoded.bytes;
      expect(
        String.fromCharCode(b[offset], b[offset + 1], b[offset + 2], b[offset + 3]),
      ).toBe('OggS');
      const headerType = b[offset + 5];
      if ((headerType & 0x02) !== 0) sawBos = true;
      if ((headerType & 0x04) !== 0) sawEos = true;
      const numSegs = b[offset + 26];
      let bodyLen = 0;
      for (let i = 0; i < numSegs; i++) bodyLen += b[offset + 27 + i];
      const pageLen = 27 + numSegs + bodyLen;
      const pageCopy = new Uint8Array(b.subarray(offset, offset + pageLen));
      const view = new DataView(pageCopy.buffer);
      const storedCrc = view.getUint32(22, true);
      view.setUint32(22, 0, true);
      expect(oggCrc32(pageCopy)).toBe(storedCrc);
      offset += pageLen;
      pageCount++;
    }
    expect(pageCount).toBe(3); // OpusHead, OpusTags, 1 audio data page
    expect(sawBos).toBe(true);
    expect(sawEos).toBe(true);
  });

  it('splits recovered records into separate .ogg segments across >60 s gaps', () => {
    const t0 = 1767312000;
    const chunkBytes = new Uint8Array(4 * RECORD_SIZE);
    chunkBytes.set(makeSyntheticRecord(10, t0), 0);
    chunkBytes.set(makeSyntheticRecord(11, t0 + 1), RECORD_SIZE);
    // 180 s jump -> new recording segment
    chunkBytes.set(makeSyntheticRecord(12, t0 + 181), 2 * RECORD_SIZE);
    chunkBytes.set(makeSyntheticRecord(13, t0 + 182), 3 * RECORD_SIZE);

    const segments = buildPlayableOggSegments([
      { startSeq: BigInt(10), bytes: chunkBytes },
    ]);
    expect(segments).toHaveLength(2);
    expect(segments[0].startSeq).toBe(BigInt(10));
    expect(segments[0].endSeq).toBe(BigInt(12));
    expect(segments[0].recordCount).toBe(2);
    expect(segments[1].startSeq).toBe(BigInt(12));
    expect(segments[1].endSeq).toBe(BigInt(14));
    expect(segments[0].filename).toMatch(/^omi-recording-001-.*\.ogg$/);
    expect(segments[1].filename).toMatch(/^omi-recording-002-.*\.ogg$/);
  });
});
