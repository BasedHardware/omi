// Zero-dependency RFC 7845 Ogg Opus muxer for CV1 444-byte ring records.
// Turns recovered raw ring records directly into standard .ogg audio files
// playable in Chrome, macOS QuickTime, VLC, and mobile audio players.

import { extractRecordOpusFrames, readRecordTimestamp, RECORD_SIZE } from './protocol';

const OGG_CAPTURE_PATTERN = [0x4f, 0x67, 0x67, 0x53]; // "OggS"
const HEADER_CONTINUATION = 0x01;
const HEADER_BOS = 0x02;
const HEADER_EOS = 0x04;

// RFC 7845 recommends 312 samples (6.5 ms @ 48 kHz) default pre-skip when
// encoder algorithmic delay is unknown; CV1 encodes 16 kHz mono Opus.
const OPUS_PRE_SKIP_48K = 312;
const CV1_INPUT_SAMPLE_RATE = 16000;
const OPUS_CHANNELS = 1;

// Split into separate playable files when consecutive valid wall-clock
// timestamps jump by more than 60 s (matches ringRecordGapBreakSeconds) or
// after 30 minutes of continuous audio so files stay easy to play/verify.
export const RECORDING_GAP_BREAK_SECONDS = 60;
export const MAX_SEGMENT_DURATION_SECONDS = 30 * 60;
// Unix timestamps before 2020-01-01 or with bit 31 set (uptime flag) are not
// trustworthy wall-clock times.
const MIN_VALID_UNIX_TS = 1577836800;
const MAX_VALID_UNIX_TS = 0x7fffffff;

// Standard Ogg CRC-32 lookup table (RFC 3533 polynomial 79764919, MSB-first, no reflect).
const OGG_CRC32_POLY = (0x04c1 << 16) | 0x1db7;
const OGG_CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let r = i << 24;
    for (let j = 0; j < 8; j++) {
      r = (r & 0x80000000) !== 0 ? ((r << 1) ^ OGG_CRC32_POLY) >>> 0 : (r << 1) >>> 0;
    }
    table[i] = r >>> 0;
  }
  return table;
})();

export function oggCrc32(bytes: Uint8Array): number {
  let crc = 0;
  for (let i = 0; i < bytes.byteLength; i++) {
    crc = ((crc << 8) ^ OGG_CRC_TABLE[((crc >>> 24) ^ bytes[i]) & 0xff]) >>> 0;
  }
  return crc >>> 0;
}

/**
 * Computes the duration in 48 kHz samples of one Opus packet from its TOC byte
 * per RFC 6716 §3.1 (exact for SILK, Hybrid, and CELT modes).
 */
export function opusPacketDuration48k(packet: Uint8Array): number {
  if (packet.byteLength === 0) return 0;
  const toc = packet[0];
  const config = toc >> 3;
  const code = toc & 0x03;

  let frameSamples48k: number;
  if (config < 12) {
    // SILK-only: 10, 20, 40, 60 ms
    const durations = [480, 960, 1920, 2880];
    frameSamples48k = durations[config & 0x03];
  } else if (config < 16) {
    // Hybrid: 10, 20 ms
    frameSamples48k = (config & 0x01) === 0 ? 480 : 960;
  } else {
    // CELT-only: 2.5, 5, 10, 20 ms
    const durations = [120, 240, 480, 960];
    frameSamples48k = durations[config & 0x03];
  }

  let frameCount = 1;
  if (code === 1 || code === 2) {
    frameCount = 2;
  } else if (code === 3 && packet.byteLength >= 2) {
    frameCount = packet[1] & 0x3f;
    if (frameCount === 0) frameCount = 1;
  }

  return frameSamples48k * frameCount;
}

function buildOpusHead(): Uint8Array {
  const buf = new ArrayBuffer(19);
  const bytes = new Uint8Array(buf);
  const view = new DataView(buf);
  // "OpusHead"
  bytes.set([0x4f, 0x70, 0x75, 0x73, 0x48, 0x65, 0x61, 0x64], 0);
  view.setUint8(8, 1); // version
  view.setUint8(9, OPUS_CHANNELS);
  view.setUint16(10, OPUS_PRE_SKIP_48K, true);
  view.setUint32(12, CV1_INPUT_SAMPLE_RATE, true);
  view.setInt16(16, 0, true); // output gain
  view.setUint8(18, 0); // channel mapping family 0
  return bytes;
}

function buildOpusTags(vendor = 'Omi Pendant Recovery'): Uint8Array {
  const vendorBytes = new TextEncoder().encode(vendor);
  const buf = new ArrayBuffer(8 + 4 + vendorBytes.byteLength + 4);
  const bytes = new Uint8Array(buf);
  const view = new DataView(buf);
  // "OpusTags"
  bytes.set([0x4f, 0x70, 0x75, 0x73, 0x54, 0x61, 0x67, 0x73], 0);
  view.setUint32(8, vendorBytes.byteLength, true);
  bytes.set(vendorBytes, 12);
  view.setUint32(12 + vendorBytes.byteLength, 0, true); // 0 user comments
  return bytes;
}

function createOggPage(params: {
  headerType: number;
  granulePosition: bigint;
  serialNumber: number;
  pageSequence: number;
  packets: Uint8Array[];
}): Uint8Array {
  const lacingValues: number[] = [];
  let bodyLength = 0;
  for (const pkt of params.packets) {
    bodyLength += pkt.byteLength;
    let remaining = pkt.byteLength;
    while (remaining >= 255) {
      lacingValues.push(255);
      remaining -= 255;
    }
    lacingValues.push(remaining);
  }
  if (lacingValues.length > 255) {
    throw new Error(`Ogg page lacing overflow (${lacingValues.length} segments)`);
  }

  const headerSize = 27 + lacingValues.length;
  const page = new Uint8Array(headerSize + bodyLength);
  const view = new DataView(page.buffer);

  page.set(OGG_CAPTURE_PATTERN, 0);
  view.setUint8(4, 0); // stream_structure_version
  view.setUint8(5, params.headerType);
  view.setBigInt64(6, params.granulePosition, true);
  view.setUint32(14, params.serialNumber >>> 0, true);
  view.setUint32(18, params.pageSequence >>> 0, true);
  view.setUint32(22, 0, true); // CRC placeholder
  view.setUint8(26, lacingValues.length);
  for (let i = 0; i < lacingValues.length; i++) {
    page[27 + i] = lacingValues[i];
  }

  let offset = headerSize;
  for (const pkt of params.packets) {
    page.set(pkt, offset);
    offset += pkt.byteLength;
  }

  view.setUint32(22, oggCrc32(page), true);
  return page;
}

export interface EncodedOggOpus {
  bytes: Uint8Array;
  frameCount: number;
  durationSeconds: number;
}

/**
 * Muxes a sequence of raw Opus frames into a single valid RFC 7845 Ogg Opus
 * file.
 */
export function muxOpusFramesToOgg(
  frames: Uint8Array[],
  serialNumber = 0x4f4d4901,
): EncodedOggOpus {
  const pages: Uint8Array[] = [];
  let pageSeq = 0;

  pages.push(
    createOggPage({
      headerType: HEADER_BOS,
      granulePosition: BigInt(0),
      serialNumber,
      pageSequence: pageSeq++,
      packets: [buildOpusHead()],
    }),
  );

  pages.push(
    createOggPage({
      headerType: 0,
      granulePosition: BigInt(0),
      serialNumber,
      pageSequence: pageSeq++,
      packets: [buildOpusTags()],
    }),
  );

  // Batch up to 50 packets (~1 second of 20 ms frames, well under the 255-segment
  // lacing cap since CV1 Opus frames are <= 160 bytes = 1 lacing value each).
  const maxPacketsPerPage = 50;
  let granule = BigInt(OPUS_PRE_SKIP_48K);
  let totalAudioSamples = BigInt(0);
  let validFrames = 0;

  let batch: Uint8Array[] = [];
  let batchLacing = 0;

  const flushBatch = (isLast: boolean) => {
    if (batch.length === 0) return;
    pages.push(
      createOggPage({
        headerType: isLast ? HEADER_EOS : 0,
        granulePosition: granule,
        serialNumber,
        pageSequence: pageSeq++,
        packets: batch,
      }),
    );
    batch = [];
    batchLacing = 0;
  };

  for (let i = 0; i < frames.length; i++) {
    const frame = frames[i];
    if (frame.byteLength === 0) continue;
    const neededLacing = Math.floor(frame.byteLength / 255) + 1;
    if (batch.length >= maxPacketsPerPage || batchLacing + neededLacing > 255) {
      flushBatch(false);
    }
    const samples = BigInt(opusPacketDuration48k(frame));
    granule += samples;
    totalAudioSamples += samples;
    batch.push(frame);
    batchLacing += neededLacing;
    validFrames++;
  }

  if (batch.length > 0) {
    flushBatch(true);
  } else {
    // Empty audio stream: append a clean EOS page so Ogg framing stays valid.
    pages.push(
      createOggPage({
        headerType: HEADER_EOS | HEADER_CONTINUATION,
        granulePosition: granule,
        serialNumber,
        pageSequence: pageSeq++,
        packets: [],
      }),
    );
  }

  let totalBytes = 0;
  for (const p of pages) totalBytes += p.byteLength;
  const out = new Uint8Array(totalBytes);
  let pos = 0;
  for (const p of pages) {
    out.set(p, pos);
    pos += p.byteLength;
  }

  return {
    bytes: out,
    frameCount: validFrames,
    durationSeconds: Number(totalAudioSamples) / 48000,
  };
}

export interface AudioSegment {
  index: number;
  filename: string;
  startSeq: bigint;
  endSeq: bigint;
  recordCount: number;
  startTimestamp: number | null;
  endTimestamp: number | null;
  durationSeconds: number;
  frameCount: number;
  oggBytes: Uint8Array;
}

function isUsableUnixTimestamp(ts: number): boolean {
  return ts >= MIN_VALID_UNIX_TS && ts <= MAX_VALID_UNIX_TS;
}

function formatSegmentFilename(
  index: number,
  startTs: number | null,
  startSeq: bigint,
): string {
  const num = String(index + 1).padStart(3, '0');
  if (startTs !== null && isUsableUnixTimestamp(startTs)) {
    const iso = new Date(startTs * 1000)
      .toISOString()
      .replace(/[:]/g, '-')
      .replace(/\.\d{3}Z$/, 'Z');
    return `omi-recording-${num}-${iso}.ogg`;
  }
  return `omi-recording-${num}-seq-${startSeq.toString()}.ogg`;
}

export interface RecordChunkInput {
  startSeq: bigint;
  bytes: Uint8Array;
}

/**
 * Splits recovered 444-byte ring record chunks into playable Ogg Opus segments
 * whenever sequence numbers have a gap, wall-clock time jumps by >60 s, or a
 * segment reaches MAX_SEGMENT_DURATION_SECONDS.
 */
export function buildPlayableOggSegments(chunks: RecordChunkInput[]): AudioSegment[] {
  const segments: AudioSegment[] = [];

  let currentFrames: Uint8Array[] = [];
  let segStartSeq: bigint | null = null;
  let segEndSeq: bigint | null = null;
  let segStartTs: number | null = null;
  let segEndTs: number | null = null;
  let segRecordCount = 0;
  let segDurationSamples = 0;
  let prevSeq: bigint | null = null;
  let prevValidTs: number | null = null;

  const flushSegment = () => {
    if (currentFrames.length === 0 || segStartSeq === null || segEndSeq === null) {
      currentFrames = [];
      segStartSeq = null;
      segEndSeq = null;
      segStartTs = null;
      segEndTs = null;
      segRecordCount = 0;
      segDurationSamples = 0;
      return;
    }
    const index = segments.length;
    const encoded = muxOpusFramesToOgg(currentFrames, 0x4f4d4901 + index);
    segments.push({
      index,
      filename: formatSegmentFilename(index, segStartTs, segStartSeq),
      startSeq: segStartSeq,
      endSeq: segEndSeq,
      recordCount: segRecordCount,
      startTimestamp: segStartTs,
      endTimestamp: segEndTs,
      durationSeconds: encoded.durationSeconds,
      frameCount: encoded.frameCount,
      oggBytes: encoded.bytes,
    });
    currentFrames = [];
    segStartSeq = null;
    segEndSeq = null;
    segStartTs = null;
    segEndTs = null;
    segRecordCount = 0;
    segDurationSamples = 0;
  };

  for (const chunk of chunks) {
    const recordCount = Math.floor(chunk.bytes.byteLength / RECORD_SIZE);
    for (let i = 0; i < recordCount; i++) {
      const seq = chunk.startSeq + BigInt(i);
      const offset = i * RECORD_SIZE;
      const ts = readRecordTimestamp(chunk.bytes, offset);
      const validTs = isUsableUnixTimestamp(ts) ? ts : null;

      const seqGap = prevSeq !== null && seq !== prevSeq + BigInt(1);
      const timeGap =
        validTs !== null &&
        prevValidTs !== null &&
        (validTs < prevValidTs || validTs - prevValidTs > RECORDING_GAP_BREAK_SECONDS);
      const durationCap = segDurationSamples / 48000 >= MAX_SEGMENT_DURATION_SECONDS;

      if (currentFrames.length > 0 && (seqGap || timeGap || durationCap)) {
        flushSegment();
      }

      const frames = extractRecordOpusFrames(chunk.bytes, offset);
      if (frames.length > 0) {
        if (segStartSeq === null) {
          segStartSeq = seq;
          segStartTs = validTs;
        }
        segEndSeq = seq + BigInt(1);
        if (validTs !== null) segEndTs = validTs;
        segRecordCount++;
        for (const frame of frames) {
          currentFrames.push(frame);
          segDurationSamples += opusPacketDuration48k(frame);
        }
      }

      prevSeq = seq;
      if (validTs !== null) prevValidTs = validTs;
    }
  }

  flushSegment();
  return segments;
}
