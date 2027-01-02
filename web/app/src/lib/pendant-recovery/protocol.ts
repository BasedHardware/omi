// Strictly read-only CV1 ring-buffer BLE wire protocol helpers for standalone
// browser recovery (firmware 3.0.20+, including stuck stock-bootloader 3.0.21).
//
// Safety invariant: this module NEVER encodes CMD_RING_ADVANCE (0x12),
// CMD_RING_CLEAR (0x13), or CMD_RING_ADVANCE_ID (0x15). Only INFO (0x10),
// READ (0x11), and STOP (0x03) may ever be written to the pendant.

export const OMI_AUDIO_SERVICE_UUID = '19b10000-e8f2-537e-4f6c-d104768a1214';
export const STORAGE_SERVICE_UUID = '30295780-4301-eabd-2904-2849adfeae43';
export const STORAGE_CONTROL_CHAR_UUID = '30295781-4301-eabd-2904-2849adfeae43';
export const STORAGE_STATUS_CHAR_UUID = '30295782-4301-eabd-2904-2849adfeae43';

export const DEVICE_INFO_SERVICE_UUID = '0000180a-0000-1000-8000-00805f9b34fb';
export const MODEL_NUMBER_CHAR_UUID = '00002a24-0000-1000-8000-00805f9b34fb';
export const SERIAL_NUMBER_CHAR_UUID = '00002a25-0000-1000-8000-00805f9b34fb';
export const FIRMWARE_REVISION_CHAR_UUID = '00002a26-0000-1000-8000-00805f9b34fb';

export const BATTERY_SERVICE_UUID = '0000180f-0000-1000-8000-00805f9b34fb';
export const BATTERY_LEVEL_CHAR_UUID = '00002a19-0000-1000-8000-00805f9b34fb';

export const RECORD_SIZE = 444;
export const TIMESTAMP_BYTES = 4;
export const AUDIO_PAYLOAD_BYTES = RECORD_SIZE - TIMESTAMP_BYTES; // 440

// Read-only commands permitted by this recovery tool.
export const CMD_STOP_SYNC = 0x03;
export const CMD_RING_INFO = 0x10;
export const CMD_RING_READ = 0x11;

// Forbidden mutating opcodes — listed only for explicit fail-closed refusal.
const READ_ONLY_OPCODES = new Set<number>([CMD_STOP_SYNC, CMD_RING_INFO, CMD_RING_READ]);

export const NOTIFY_ACK = 0x01;
export const NOTIFY_INFO = 0x02;
export const NOTIFY_DATA = 0x03;
export const NOTIFY_DONE = 0x04;
export const NOTIFY_READ_BEGIN = 0x05;

export const ACK_OK = 0;
export const ACK_INVALID_COMMAND = 6;
export const ACK_STORAGE_NOT_READY = 9;
export const ACK_SEQ_OUT_OF_RANGE = 10;
export const ACK_RING_ID_MISMATCH = 11;

export const CAP_APP_ACK_RECLAIM = 0x01;

// 3.0.21 auto-advances every 2000 ms (STORAGE_ADVANCE_CHECKPOINT_MS).
export const LEGACY_AUTO_ADVANCE_MS = 2000;
export const SAFE_STOP_WINDOW_MS = 1000;
export const MAX_SAFE_STOP_WINDOW_MS = 1400;

// Measured CV1 3.0.21 recording rate (~12.5 records/s at 32 kbps 20 ms Opus).
export const APPROX_RECORDS_PER_SECOND = 12.5;

export interface RingStatus {
  usedBytes: number;
  unreadPackets: number;
  freeBytes: number;
  rtcValid: boolean;
}

export interface RingInfo {
  readSeq: bigint;
  writeSeq: bigint;
  capacityPackets: number;
  droppedPackets: bigint;
  packetSize: number;
  advertisedCaps: number;
  contractVersion: number;
  ringId: bigint | null;
  infoBytes: number;
}

export interface ReadBeginNotification {
  transferStartSeq: bigint;
  packetCount: number;
}

export interface DoneNotification {
  status: number;
  nextSeq: bigint;
}

export interface AckNotification {
  status: number;
}

export type StorageNotification =
  | { type: 'ack'; ack: AckNotification }
  | { type: 'info'; info: RingInfo }
  | { type: 'data'; payload: Uint8Array }
  | { type: 'done'; done: DoneNotification }
  | { type: 'read_begin'; readBegin: ReadBeginNotification }
  | { type: 'unknown'; opcode: number; raw: Uint8Array };

export function assertReadOnlyCommand(bytes: Uint8Array): Uint8Array {
  if (bytes.length === 0 || !READ_ONLY_OPCODES.has(bytes[0])) {
    const op =
      bytes.length === 0 ? 'empty' : `0x${bytes[0].toString(16).padStart(2, '0')}`;
    throw new Error(`Refused non-read-only pendant command (${op})`);
  }
  return bytes;
}

export function encodeInfoCommand(): Uint8Array {
  return assertReadOnlyCommand(new Uint8Array([CMD_RING_INFO]));
}

export function encodeStopCommand(): Uint8Array {
  return assertReadOnlyCommand(new Uint8Array([CMD_STOP_SYNC]));
}

export function encodeReadCommand(startSeq: bigint, packetCount?: number): Uint8Array {
  if (startSeq < BigInt(0)) {
    throw new RangeError('startSeq must be non-negative');
  }
  const hasCount = packetCount !== undefined && packetCount > 0;
  const buf = new ArrayBuffer(hasCount ? 13 : 9);
  const view = new DataView(buf);
  view.setUint8(0, CMD_RING_READ);
  view.setBigUint64(1, startSeq, false); // big-endian
  if (hasCount) {
    view.setUint32(9, packetCount >>> 0, false);
  }
  return assertReadOnlyCommand(new Uint8Array(buf));
}

export function parseRingStatus(bytes: Uint8Array): RingStatus | null {
  if (bytes.byteLength < 16) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {
    usedBytes: view.getUint32(0, true), // little-endian per firmware storage_read_characteristic
    unreadPackets: view.getUint32(4, true),
    freeBytes: view.getUint32(8, true),
    rtcValid: view.getUint32(12, true) !== 0,
  };
}

export function parseRingInfo(bytes: Uint8Array): RingInfo | null {
  if (bytes.byteLength < 31 || bytes[0] !== NOTIFY_INFO) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {
    readSeq: view.getBigUint64(1, false),
    writeSeq: view.getBigUint64(9, false),
    capacityPackets: view.getUint32(17, false),
    droppedPackets: view.getBigUint64(21, false),
    packetSize: view.getUint16(29, false),
    advertisedCaps: bytes.byteLength >= 32 ? view.getUint8(31) : 0,
    contractVersion: bytes.byteLength >= 33 ? view.getUint8(32) : 0,
    ringId: bytes.byteLength >= 41 ? view.getBigUint64(33, false) : null,
    infoBytes: bytes.byteLength,
  };
}

export function parseStorageNotification(bytes: Uint8Array): StorageNotification {
  if (bytes.byteLength === 0) {
    return { type: 'unknown', opcode: -1, raw: bytes };
  }
  const opcode = bytes[0];
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);

  if (opcode === NOTIFY_ACK && bytes.byteLength >= 2) {
    return { type: 'ack', ack: { status: view.getUint8(1) } };
  }
  if (opcode === NOTIFY_INFO) {
    const info = parseRingInfo(bytes);
    if (info) return { type: 'info', info };
  }
  if (opcode === NOTIFY_DATA) {
    return { type: 'data', payload: bytes.subarray(1) };
  }
  if (opcode === NOTIFY_DONE && bytes.byteLength >= 10) {
    return {
      type: 'done',
      done: { status: view.getUint8(1), nextSeq: view.getBigUint64(2, false) },
    };
  }
  if (opcode === NOTIFY_READ_BEGIN && bytes.byteLength >= 13) {
    return {
      type: 'read_begin',
      readBegin: {
        transferStartSeq: view.getBigUint64(1, false),
        packetCount: view.getUint32(9, false),
      },
    };
  }
  return { type: 'unknown', opcode, raw: bytes };
}

/**
 * Returns true when the pendant uses legacy 3.0.20/3.0.21 auto-advancing
 * semantics (31-byte INFO without CAP_APP_ACK_RECLAIM) and therefore requires
 * short <1.5 s STOP windows to avoid advancing read_seq on the pendant.
 */
export function requiresShortStopWindows(
  info: RingInfo,
  firmwareRevision?: string | null,
): boolean {
  if (info.infoBytes < 41 || (info.advertisedCaps & CAP_APP_ACK_RECLAIM) === 0) {
    return true;
  }
  if (firmwareRevision) {
    const base = baseFirmwareVersion(firmwareRevision);
    if (base === '3.0.20' || base === '3.0.21') return true;
  }
  return false;
}

export function baseFirmwareVersion(version: string | null | undefined): string | null {
  if (!version) return null;
  const match = /^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.+-]+)?$/.exec(version.trim());
  return match ? `${match[1]}.${match[2]}.${match[3]}` : null;
}

export function readRecordTimestamp(record: Uint8Array, offset = 0): number {
  const view = new DataView(record.buffer, record.byteOffset + offset, TIMESTAMP_BYTES);
  return view.getUint32(0, false);
}

/**
 * Extracts all packed [size:1][frame:size] Opus frames from one 444-byte record.
 */
export function extractRecordOpusFrames(record: Uint8Array, offset = 0): Uint8Array[] {
  const frames: Uint8Array[] = [];
  const end = Math.min(record.byteLength, offset + RECORD_SIZE);
  let pos = offset + TIMESTAMP_BYTES;
  while (pos < end) {
    const size = record[pos];
    if (size === 0) break;
    if (pos + 1 + size > end) break;
    frames.push(record.subarray(pos + 1, pos + 1 + size));
    pos += 1 + size;
  }
  return frames;
}

export function describeAckStatus(status: number): string {
  switch (status) {
    case ACK_OK:
      return 'OK';
    case ACK_INVALID_COMMAND:
      return 'Invalid command (code 6)';
    case ACK_STORAGE_NOT_READY:
      return 'Pendant storage not ready (code 9)';
    case ACK_SEQ_OUT_OF_RANGE:
      return 'Sequence out of range (code 10)';
    case ACK_RING_ID_MISMATCH:
      return 'Ring identity changed (code 11)';
    default:
      return `Storage error (code ${status})`;
  }
}

export function formatDurationSeconds(seconds: number): string {
  const clamped = Math.max(0, Math.round(seconds));
  const hrs = Math.floor(clamped / 3600);
  const mins = Math.floor((clamped % 3600) / 60);
  const secs = clamped % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  if (mins > 0) return `${mins}m ${secs}s`;
  return `${secs}s`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
