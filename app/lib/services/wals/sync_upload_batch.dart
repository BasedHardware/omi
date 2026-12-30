import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/services/capture/end_checkpoint.dart';
import 'package:omi/services/experiments/wal_source_positions.dart';
import 'package:omi/services/wals/recording_inventory.dart' show serverSyncLookbackSeconds;
import 'package:omi/services/wals/silence_arm.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/services/wals/wal_index_inventory.dart';
import 'package:omi/services/wals/wal_ring_position.dart';
import 'package:omi/utils/reliability_experiments.dart';

/// One batch is one server-side sync job, and a job must finish inside the
/// backend's 600s stale guard (backend/database/sync_jobs.py). The job's cost
/// follows its audio, so the batch is bounded by audio seconds: the 300s that
/// five 60s chunks always carried. Pendant ring custody drains audio into
/// ~10s WALs, and a five-file limit then shrank every job to 50s, so the same
/// audio needed six times the jobs against the same rate limiter.
const _syncUploadBatchAudioSeconds = 5 * chunkSizeInSeconds;

/// A batch that claims a live-capture manifest sends every file in it to
/// `/v2/sync-capture-manifest`, whose request accepts at most 20 files
/// (`SyncCaptureManifestRequest.files`, published as `maxItems` in
/// docs/api-reference/app-client-openapi.json). A larger batch would pass the
/// whole-conversation claim check and then be refused by the server. With
/// this ceiling, a conversation too large for one batch never claims at all.
const syncUploadBatchMaxFiles = 20;

bool _batchHasRoom(int batchFiles, int batchSeconds, Wal next) =>
    batchFiles == 0 ||
    (batchFiles < syncUploadBatchMaxFiles && batchSeconds + next.seconds <= _syncUploadBatchAudioSeconds);

const _captureEvidenceHeaderMaxBytes = 4096;

bool _isAsciiHexDigit(int c) =>
    (c >= 0x30 && c <= 0x39) || // 0-9
    (c >= 0x41 && c <= 0x46) || // A-F
    (c >= 0x61 && c <= 0x66); // a-f

/// Exact zero-allocation equivalent of
/// `RegExp(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')`.
bool _isValidCaptureClaimRoot(String root) {
  if (root.length != 36) return false;
  for (var i = 0; i < 36; i++) {
    final c = root.codeUnitAt(i);
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (c != 0x2D) return false; // '-'
    } else if (!_isAsciiHexDigit(c)) {
      return false;
    }
  }
  return true;
}

/// Exact zero-allocation equivalent of `RegExp(r'^[A-Za-z0-9_.\-]{1,255}$')`
/// applied to `s.substring(start)` without allocating a substring.
bool _isValidCaptureClaimNameSlice(String s, int start) {
  final len = s.length - start;
  if (len <= 0 || len > 255) return false;
  for (var i = start; i < s.length; i++) {
    final c = s.codeUnitAt(i);
    final ok = (c >= 0x61 && c <= 0x7A) || // a-z
        (c >= 0x30 && c <= 0x39) || // 0-9
        c == 0x5F || // _
        c == 0x2E || // .
        c == 0x2D || // -
        (c >= 0x41 && c <= 0x5A); // A-Z
    if (!ok) return false;
  }
  return true;
}

int _lastSlashIndex(String s) {
  for (var i = s.length - 1; i >= 0; i--) {
    if (s.codeUnitAt(i) == 0x2F) return i;
  }
  return -1;
}

String _walUploadFileName(Wal wal) {
  final filePath = wal.filePath;
  if (filePath != null && filePath.isNotEmpty) {
    final slash = _lastSlashIndex(filePath);
    return slash < 0 ? filePath : filePath.substring(slash + 1);
  }
  return wal.getFileName();
}

@visibleForTesting
String walUploadFileName(Wal wal) => _walUploadFileName(wal);

bool _legacyCaptureClaimableMeta(Wal wal) {
  final root = wal.captureRoot;
  final start = wal.sourceFrameStart;
  final epoch = wal.sourceClockEpoch;
  return root != null &&
      start != null &&
      start >= 0 &&
      epoch != null &&
      epoch >= 0 &&
      wal.totalFrames > 0 &&
      wal.sampleRate > 0 &&
      wal.channel == 1 &&
      (wal.codec.isOpusSupported() || wal.codec == BleAudioCodec.pcm16) &&
      _isValidCaptureClaimRoot(root);
}

bool _legacyCaptureClaimable(Wal wal, String name) =>
    _legacyCaptureClaimableMeta(wal) && _isValidCaptureClaimNameSlice(name, 0);

Map<String, dynamic>? _legacyCaptureClaim(Wal wal, String name) {
  if (!_legacyCaptureClaimable(wal, name)) return null;
  return {
    'name': name,
    'capture_root': wal.captureRoot!,
    'clock_epoch': wal.sourceClockEpoch!,
    'source_frame_start': wal.sourceFrameStart!,
    'frame_count': wal.totalFrames,
    'rate_hz': wal.sampleRate,
    'codec': wal.codec == BleAudioCodec.pcm16 ? 'pcm16' : 'opus',
    'channel': 'mono',
  };
}

/// [captureEvidenceWalClaimable] calls so far, for tests.
@visibleForTesting
int captureEvidenceClaimChecksForTesting = 0;

bool captureEvidenceWalClaimable(Wal wal) {
  captureEvidenceClaimChecksForTesting++;
  if (!_legacyCaptureClaimableMeta(wal)) return false;
  final filePath = wal.filePath;
  if (filePath != null && filePath.isNotEmpty) {
    return _isValidCaptureClaimNameSlice(filePath, _lastSlashIndex(filePath) + 1);
  }
  return _isValidCaptureClaimNameSlice(wal.getFileName(), 0);
}

Map<String, dynamic>? _captureEvidenceClaim(Wal wal, String name) {
  final legacy = _legacyCaptureClaim(wal, name);
  if (!WalSourcePositions.enabled ||
      wal.fileSha256 == null ||
      wal.totalFrames <= 0 ||
      wal.channel != 1 ||
      !_isValidCaptureClaimNameSlice(name, 0)) {
    return legacy;
  }
  final ring = wal.ringPosition;
  final mic = wal.micSampleStart;
  final Map<String, dynamic> position;
  if (ring != null && wal.codec.isOpusSupported()) {
    position = {
      ...ring.toJson(),
      'device': ringDeviceKey(wal.device),
      'kind': wal.downloadRingId == null ? 'live' : 'drain'
    };
  } else if (mic != null && wal.micEpoch != null && legacy != null && wal.codec == BleAudioCodec.pcm16) {
    position = {'kind': 'mic', 'sample': mic, 'epoch': wal.micEpoch};
  } else {
    return legacy;
  }
  final claim = {
    ...?legacy,
    'name': name,
    'frame_count': wal.totalFrames,
    'rate_hz': wal.sampleRate,
    'channel': 'mono',
    'codec': wal.codec == BleAudioCodec.pcm16 ? 'pcm16' : 'opus',
    'position': {...position, 'sha256': wal.fileSha256, 'samples_per_frame': wal.frameSize},
  };
  // A single oversized record table must still be uploadable.
  return _encodeCaptureEvidenceClaims([claim]) == null ? legacy : claim;
}

/// Completion stops retries. Only stored audio can authorize cleanup.
void applyUploadReceipt(Wal wal, String? digest, {required String? disposition, bool conversationDeleted = false}) {
  if (conversationDeleted) return;
  if (disposition == 'stored' && digest?.length == 64) {
    wal.audioEvidence = WalAudioEvidence.serverAudio;
    wal.custodyDigest = digest;
  } else if (disposition == 'covered') {
    wal.audioEvidence ??= WalAudioEvidence.transcriptOnly;
  }
}

final _syncTimestampTokenPattern = RegExp(r'_([0-9]+(?:\.[0-9]+)?)\.bin$');

const _mobileStandardBatchPrefix = 'audio_omimobilebatch';

bool _startsWithAsciiAt(String s, int start, String prefix) {
  final pLen = prefix.length;
  if (s.length - start < pLen) return false;
  for (var i = 0; i < pLen; i++) {
    if (s.codeUnitAt(start + i) != prefix.codeUnitAt(i)) return false;
  }
  return true;
}

bool _containsAsciiIgnoreCase(String s, int start, String lowerNeedle) {
  final nLen = lowerNeedle.length;
  final limit = s.length - nLen;
  if (limit < start) return false;
  final first = lowerNeedle.codeUnitAt(0);
  for (var i = start; i <= limit; i++) {
    if ((s.codeUnitAt(i) | 0x20) != first) continue;
    var matched = true;
    for (var j = 1; j < nLen; j++) {
      if ((s.codeUnitAt(i + j) | 0x20) != lowerNeedle.codeUnitAt(j)) {
        matched = false;
        break;
      }
    }
    if (matched) return true;
  }
  return false;
}

// The sync endpoint assigns one source per multipart request, including recovered id-less files.
bool _isPhoneMicrophoneUpload(Wal wal) {
  final filePath = wal.filePath;
  final String name;
  final int start;
  if (filePath != null && filePath.isNotEmpty) {
    name = filePath;
    start = _lastSlashIndex(filePath) + 1;
  } else {
    name = wal.getFileName();
    start = 0;
  }
  return _containsAsciiIgnoreCase(name, start, 'phonemic') || _containsAsciiIgnoreCase(name, start, 'omibatchphone');
}

@visibleForTesting
bool isPhoneMicrophoneUpload(Wal wal) => _isPhoneMicrophoneUpload(wal);

bool isMobileStandardBatchWal(Wal wal) {
  final filePath = wal.filePath;
  if (filePath != null && filePath.isNotEmpty) {
    return _startsWithAsciiAt(filePath, _lastSlashIndex(filePath) + 1, _mobileStandardBatchPrefix);
  }
  return _startsWithAsciiAt(wal.getFileName(), 0, _mobileStandardBatchPrefix);
}

double _syncWalAudioStart(Wal wal) {
  if (captureEvidenceWalClaimable(wal) || isMobileStandardBatchWal(wal)) {
    final match = _syncTimestampTokenPattern.firstMatch(_walUploadFileName(wal));
    final parsed = match == null ? null : double.tryParse(match.group(1)!);
    if (parsed != null && parsed.isFinite) return parsed;
  }
  return wal.timerStart.toDouble();
}

({double start, double end}) syncUploadAudioBounds(List<Wal> wals) {
  assert(wals.isNotEmpty);
  var start = double.infinity;
  var end = double.negativeInfinity;
  for (final wal in wals) {
    final walStart = _syncWalAudioStart(wal);
    final walEnd = captureEvidenceWalClaimable(wal) || isMobileStandardBatchWal(wal)
        ? walStart + wal.totalFrames / wal.codec.getFramesPerSecond()
        : (wal.timerStart + wal.seconds).toDouble();
    if (walStart < start) start = walStart;
    if (walEnd > end) end = walEnd;
  }
  return (start: start, end: end);
}

String? _encodeCaptureEvidenceClaims(List<Map<String, dynamic>> claims) {
  final encoded = jsonEncode({'version': 1, 'files': claims});
  return utf8.encode(encoded).length <= _captureEvidenceHeaderMaxBytes ? encoded : null;
}

/// Optional S1 file-position claim. The upload remains valid when a legacy or
/// mixed batch cannot make a single bounded claim; the server then records
/// unknown coverage instead of inventing positions from timestamps.
String? captureEvidenceUploadHeader(List<Wal> wals, List<File> files) {
  if (wals.length != files.length || wals.isEmpty) {
    return null;
  }
  final claims = <Map<String, dynamic>>[];
  for (var i = 0; i < wals.length; i++) {
    final claim = _captureEvidenceClaim(wals[i], WalCoverageWaits.basename(files[i].path));
    if (claim == null) return null;
    claims.add(claim);
  }
  return _encodeCaptureEvidenceClaims(claims);
}

bool _sameDouble(double? a, double? b) =>
    (a == b && (a == null || a != 0.0 || a.isNegative == b!.isNegative)) ||
    (a != null && b != null && a.isNaN && b.isNaN);

bool _sameWalLocation(Wal a, Wal b) {
  final ga = a.geolocation;
  final gb = b.geolocation;
  if (identical(ga, gb)) return true;
  if (ga == null || gb == null) return false;
  if (!_sameDouble(ga.latitude, gb.latitude) || !_sameDouble(ga.longitude, gb.longitude)) return false;
  final ta = ga.time;
  final tb = gb.time;
  if (identical(ta, tb)) return true;
  if (ta == null || tb == null) return false;
  return ta.microsecondsSinceEpoch == tb.microsecondsSinceEpoch;
}

String? _walLocationBatchKey(Wal wal) {
  final geolocation = wal.geolocation;
  if (geolocation == null) return null;
  return '${geolocation.time?.toUtc().toIso8601String()}|${geolocation.latitude}|${geolocation.longitude}';
}

/// The drain's per-recording share cap groups uploads by conversation,
/// recording session, batch family and location.
/// [nextSyncUploadBatch], [SyncUploadDrain.batch] and [SyncUploadDrain.excludeHeld]
/// also separate source devices, except for mobile batches where the device
/// field is a unique file token.
///
/// The drain asks for this key for every pending WAL on every batch turn, so
/// it is memoized per WAL and recomputed whenever any input changed.
String recordingGroupKey(Wal wal) {
  final filePath = wal.filePath;
  final geolocation = wal.geolocation;
  final memo = _recordingGroupKeys[wal];
  if (memo != null && memo.matches(wal, filePath, geolocation)) return memo.key;
  final key =
      '${wal.conversationId}|${wal.recordingSessionId}|${isMobileStandardBatchWal(wal)}|${_walLocationBatchKey(wal) ?? ''}';
  // Without a file path the batch family comes from the WAL's generated name; keep that uncached.
  if (filePath != null && filePath.isNotEmpty) {
    _recordingGroupKeys[wal] = _RecordingGroupKeyMemo(wal, filePath, geolocation, key);
  }
  return key;
}

final _recordingGroupKeys = Expando<_RecordingGroupKeyMemo>('recordingGroupKey');

class _RecordingGroupKeyMemo {
  _RecordingGroupKeyMemo(Wal wal, this.filePath, this.geolocation, this.key)
      : conversationId = wal.conversationId,
        recordingSessionId = wal.recordingSessionId,
        latitude = geolocation?.latitude,
        longitude = geolocation?.longitude,
        timeMicros = geolocation?.time?.microsecondsSinceEpoch;

  final String? conversationId;
  final String? recordingSessionId;
  final String filePath;
  final Geolocation? geolocation;
  final double? latitude;
  final double? longitude;
  final int? timeMicros;
  final String key;

  bool matches(Wal wal, String? currentPath, Geolocation? currentGeolocation) =>
      currentPath == filePath &&
      wal.conversationId == conversationId &&
      wal.recordingSessionId == recordingSessionId &&
      identical(currentGeolocation, geolocation) &&
      currentGeolocation?.latitude == latitude &&
      currentGeolocation?.longitude == longitude &&
      currentGeolocation?.time?.microsecondsSinceEpoch == timeMicros;
}

/// Legacy WALs without a session ID can share a conversation with unrelated
/// audio. The upload gate paces those by the individual submitted file names.
String? recordingWaitGroupKey(Wal wal) => wal.recordingSessionId?.isNotEmpty == true ? recordingGroupKey(wal) : null;

/// Gap at which two id-less recordings on one device count as separate runs.
/// Chunks of one file are exactly contiguous; the chunker's floor division can
/// shave a second off a computed run boundary.
const _deviceRunGapToleranceSeconds = 5;

/// Per-WAL share-cap group keys for [wals]: WALs carrying a conversation or
/// recording-session identity keep [recordingGroupKey]. Id-less WALs — device
/// imports (StorageSync → persistDeviceChunk, and the legacy SD card path)
/// carry neither id, so their tuple key is the same null|null|false| for every
/// recording on every device — instead key by contiguous audio run on one
/// device, which is the recording boundary the cap means to count (#14688).
///
/// Pass the full WAL list, not the drain's candidates: uploaded members stay
/// listed, so a run's key (anchored at its first chunk) stays stable while the
/// run uploads, defers and re-enters later passes. A batch may still span a
/// run boundary — [nextSyncUploadBatch] merges id-less WALs up to its audio
/// budget — but it counts toward its first member's run, and a deferred run
/// never rides along while it waits: the drain drops deferred groups from the
/// candidate list until nothing else is pending, at which point they resume.
Map<Wal, String> recordingGroupKeys(List<Wal> wals) {
  final keys = <Wal, String>{};
  final byDevice = <String, List<Wal>>{};
  for (final wal in wals) {
    if (wal.conversationId != null || wal.recordingSessionId != null) {
      keys[wal] = recordingGroupKey(wal);
    } else {
      byDevice.putIfAbsent(wal.device, () => []).add(wal);
    }
  }
  for (final entry in byDevice.entries) {
    final run = entry.value..sort((a, b) => a.timerStart.compareTo(b.timerStart));
    var runStart = run.first.timerStart;
    var runEnd = run.first.timerStart + run.first.seconds;
    for (final wal in run) {
      if (wal.timerStart > runEnd + _deviceRunGapToleranceSeconds) {
        runStart = wal.timerStart;
        runEnd = wal.timerStart + wal.seconds;
      } else if (wal.timerStart + wal.seconds > runEnd) {
        runEnd = wal.timerStart + wal.seconds;
      }
      keys[wal] = 'device-run|${entry.key}|$runStart';
    }
  }
  return keys;
}

/// Computes the exact same [recordingGroupKeys] entries as
/// `recordingGroupKeys(allWals)` for every WAL in [targets], without computing
/// keys for already-synced/non-target keyed WALs or scanning unrelated devices
/// for id-less runs.
Map<Wal, String> recordingGroupKeysForTargets(List<Wal> allWals, Iterable<Wal> targets) {
  final keys = <Wal, String>{};
  Set<String>? neededIdlessDevices;
  for (final wal in targets) {
    if (wal.conversationId != null || wal.recordingSessionId != null) {
      keys[wal] = recordingGroupKey(wal);
    } else {
      (neededIdlessDevices ??= <String>{}).add(wal.device);
    }
  }
  if (neededIdlessDevices == null) return keys;
  final byDevice = <String, List<Wal>>{};
  for (final wal in allWals) {
    if (wal.conversationId == null && wal.recordingSessionId == null && neededIdlessDevices.contains(wal.device)) {
      byDevice.putIfAbsent(wal.device, () => []).add(wal);
    }
  }
  for (final entry in byDevice.entries) {
    final run = entry.value..sort((a, b) => a.timerStart.compareTo(b.timerStart));
    var runStart = run.first.timerStart;
    var runEnd = run.first.timerStart + run.first.seconds;
    for (final wal in run) {
      if (wal.timerStart > runEnd + _deviceRunGapToleranceSeconds) {
        runStart = wal.timerStart;
        runEnd = wal.timerStart + wal.seconds;
      } else if (wal.timerStart + wal.seconds > runEnd) {
        runEnd = wal.timerStart + wal.seconds;
      }
      keys[wal] = 'device-run|${entry.key}|$runStart';
    }
  }
  return keys;
}

/// Single-WAL equivalent of `recordingGroupKeysForTargets(allWals, [target])[target]!`
/// without allocating a full map across every pending WAL when no group is deferred.
String recordingGroupKeyForTarget(List<Wal> allWals, Wal target) {
  if (target.conversationId != null || target.recordingSessionId != null) {
    return recordingGroupKey(target);
  }
  final device = target.device;
  final run = <Wal>[
    for (final wal in allWals)
      if (wal.conversationId == null && wal.recordingSessionId == null && wal.device == device) wal,
  ];
  if (run.isEmpty) return 'device-run|$device|${target.timerStart}';
  run.sort((a, b) => a.timerStart.compareTo(b.timerStart));
  var runStart = run.first.timerStart;
  var runEnd = run.first.timerStart + run.first.seconds;
  for (final wal in run) {
    if (wal.timerStart > runEnd + _deviceRunGapToleranceSeconds) {
      runStart = wal.timerStart;
      runEnd = wal.timerStart + wal.seconds;
    } else if (wal.timerStart + wal.seconds > runEnd) {
      runEnd = wal.timerStart + wal.seconds;
    }
    if (identical(wal, target)) return 'device-run|$device|$runStart';
  }
  return 'device-run|$device|${target.timerStart}';
}

/// Batches one recording may consume before a drain with other recordings
/// waiting moves on to them (36 × 300s = 3h of audio). Oldest-first ordering
/// is kept for the server's backfill deadline, but a pathological recording
/// (hours of overnight noise) otherwise monopolizes every interrupted pass —
/// each restart re-enters it at the head — and the small recordings behind it
/// starve (#14688). A drain with nothing else pending keeps its full-pass
/// order, so a lone backlog is never throttled.
const maxBatchesPerRecordingPerDrain = 36;

/// Valid audio leads, but continuous arrivals may not starve unknown clocks.
/// The ledger persists this class budget on waiting WALs across drains and
/// restarts, independently of a session containing both trusted and unknown clocks.
const maxValidBatchesBeforeClockRecovery = 36;

/// How long a recording's spent share keeps counting across drain passes. A
/// rate-limit break ends a pass before the cap fires; with a pass-local
/// counter the oldest recording could spend 35 batches of every pass and
/// starve the rest without ever deferring (#14688). The window outlasts the
/// server's rate-limit cooldowns, and entries expire so a share measured
/// days ago stops deferring a backlog that is now alone.
const drainRecordingShareWindowSeconds = 24 * 3600;

/// An End-tagged upload can certify only a committed capture prefix. Leave incomplete
/// prefixes to the existing bounded End wait and late-tail repair while uploading the audio normally.
void clearEndTagForUncommittedPrefix(Wal closing, Iterable<Wal> indexed) {
  final path = closing.filePath;
  if (path == null || EndCheckpointUploads.endIdForPath(path) == null) return;
  if (!hasCommittedEndPrefix(closing, indexed)) EndCheckpointUploads.forget(path);
}

bool hasCommittedEndPrefix(Wal closing, Iterable<Wal> indexed) {
  final session = closing.recordingSessionId;
  return session != null &&
      !indexed.any((wal) =>
          !identical(wal, closing) &&
          wal.filePath != closing.filePath &&
          wal.recordingSessionId == session &&
          isMobileStandardBatchWal(wal) &&
          wal.timerStart <= closing.timerStart &&
          wal.status != WalStatus.synced);
}

/// Upload priority for a pending set: live capture first (newest first), then
/// the historical backlog oldest first, then unknown/future clocks. Untrusted
/// clocks remain eligible for recovery, without spending valid audio's turn or
/// contaminating its request with an invalid-date refusal.
///
/// Live capture keeps newest-first because only it can still claim a capture
/// manifest and reach its still-running conversation. Everything older is
/// racing a hard server deadline — `SYNC_BACKFILL_MAX_AGE_SECONDS` (60 days in
/// prod, 30 on dev; mirrored as `serverSyncLookbackSeconds`), after which the upload is refused with `backfill_lookback_exceeded` and the
/// recording can never sync. A drain that is interrupted (rate-limit break,
/// cancelled run, app backgrounding) truncates from the tail, so ordering
/// history newest-first starved exactly the recordings with the least recovery
/// time left; oldest-first makes every interruption cost the newest audio,
/// which has the most slack, instead.
int _compareSyncPriority(
  int aStart,
  WalCaptureTimeClass aClass,
  int aIndex,
  int bStart,
  WalCaptureTimeClass bClass,
  int bIndex,
) {
  if (aClass != bClass) return aClass.index.compareTo(bClass.index);
  final byStart = aClass == WalCaptureTimeClass.live ? bStart.compareTo(aStart) : aStart.compareTo(bStart);
  return byStart != 0 ? byStart : aIndex.compareTo(bIndex);
}

const _refusedLastChanceSeconds = 3 * Duration.secondsPerDay;

typedef _BatchKey = (String?, String?, String?, bool);

_BatchKey _batchKey(Wal wal) => (
      isMobileStandardBatchWal(wal) ? null : wal.device,
      wal.conversationId,
      wal.recordingSessionId,
      wal.recoveredMobileBatchHold,
    );

class _DrainRow {
  _DrainRow(this.wal, this.index, int now, bool Function(Wal)? refusedBefore)
      : key = _batchKey(wal),
        start = wal.timerStart,
        device = wal.device,
        seconds = wal.seconds,
        clock = walCaptureTimeClass(wal, now) {
    refused = clock != WalCaptureTimeClass.live && (refusedBefore?.call(wal) ?? false);
    final age = now - start;
    final lastChance = clock == WalCaptureTimeClass.historical &&
        age >= serverSyncLookbackSeconds - _refusedLastChanceSeconds &&
        age <= serverSyncLookbackSeconds;
    waitsBehind = refused && !lastChance;
  }

  final Wal wal;
  final int index;
  final _BatchKey key;
  final int start;
  final String device;
  final int seconds;
  final WalCaptureTimeClass clock;

  /// The server has refused this file before, so it never shares a request with audio it has not.
  late final bool refused;

  /// Asking again about a refused file waits for all audio the server has not refused. Refused
  /// files come due every day and are often the oldest, so an interrupted pass would otherwise
  /// spend itself on them and never send the rest. One with a trusted capture time that is close
  /// to the server's age limit, and not past it, does not wait: this may be its last chance.
  late final bool waitsBehind;

  bool retired = false;

  int compareTo(_DrainRow other) => waitsBehind != other.waitsBehind
      ? (waitsBehind ? 1 : -1)
      : _compareSyncPriority(start, clock, index, other.start, other.clock, other.index);
}

/// The sorted scan and the small set of arrivals since it are merged lazily.
/// Only retire an ineligible prefix. A refusal can requeue the entire selected
/// batch and coverage recovery can take just one member from its middle.
class _DrainQueue {
  final _ordered = <_DrainRow>[];
  final _arrivals = <_DrainRow>[];
  int _head = 0;

  void add(_DrainRow row, bool arrival) {
    if (!arrival) {
      _ordered.add(row);
      return;
    }
    // Keep the highest priority arrival at the tail, so it can be popped.
    var i = _arrivals.length;
    while (i > 0 && _arrivals[i - 1].compareTo(row) < 0) {
      i--;
    }
    _arrivals.insert(i, row);
  }

  void sort() {
    if (_ordered.length > 1) _ordered.sort((a, b) => a.compareTo(b));
  }

  Iterable<Wal> pending(bool Function(Wal) eligible) sync* {
    while (_head < _ordered.length && _ordered[_head].retired) {
      _head++;
    }
    while (_arrivals.isNotEmpty && _arrivals.last.retired) {
      _arrivals.removeLast();
    }
    var i = _head;
    var j = _arrivals.length - 1;
    while (i < _ordered.length || j >= 0) {
      final next =
          j < 0 || (i < _ordered.length && _ordered[i].compareTo(_arrivals[j]) < 0) ? _ordered[i++] : _arrivals[j--];
      if (!next.retired && eligible(next.wal)) yield next.wal;
    }
  }
}

/// A drain owns these listeners only until it returns. A WAL's id can collide
/// or change, so both membership and progress belong to object identities.
class SyncUploadDrain {
  SyncUploadDrain({bool Function(Wal)? refusedBefore}) : _refusedBefore = refusedBefore;

  final bool Function(Wal)? _refusedBefore;
  final initial = Set<Wal>.identity();
  final _done = Set<Wal>.identity();
  int get doneCount => _done.length;
  final _observed = Set<Wal>.identity();
  final _changed = Set<Wal>.identity();
  final _rows = Map<Wal, _DrainRow>.identity();
  final _byBatchKey = <_BatchKey, _DrainQueue>{};
  final _byConversation = <String, List<Wal>>{};
  final _unknown = Set<Wal>.identity();
  final _excludedByConversation = <String, Set<Wal>>{};
  final _excluded = Set<Wal>.identity();
  // Excluded rows whose answer can change without a deadline: a field changed, or a hold with no end time.
  final _askAgain = Set<Wal>.identity();
  // Earliest time any excluded row's wait can end by itself.
  int _nextWaitEndMs = untilChanged;
  final _admitted = Set<Wal>.identity();
  var _ordered = _DrainQueue();
  WalTrackedList? _source;
  int _revision = -1;
  int _length = 0;
  int? _lastRefreshNow;
  int? _nextClockChange;
  Map<Wal, String>? _deviceGroups;

  /// Answers of the `hold` callback: send now, ask at every chance, or wait for a change. Any other value is
  /// the epoch millisecond the wait ends.
  static const ready = 0;
  static const unbounded = 1;
  static const untilChanged = 0x7fffffffffffffff;

  // Candidate inspections, including queue skips and sibling lookups. Sorting
  // compares cached priorities, not admission predicates or ledger rows.
  static int candidateVisits = 0;

  void _observe(Wal wal) {
    _changed.add(wal);
    _updateProgress(wal);
  }

  void _updateProgress(Wal wal) {
    if (!initial.contains(wal)) return;
    if (wal.status == WalStatus.uploaded || wal.status == WalStatus.synced) {
      _done.add(wal);
    } else {
      _done.remove(wal);
    }
  }

  void dispose() {
    for (final wal in _observed) {
      wal.removeChangeListener(_observe);
    }
  }

  // A structural change or a changed clock during file preparation also
  // requires the existing durable reservation path to inspect current rows.
  bool needsClockCheck(WalTrackedList active) =>
      _unknown.isNotEmpty || _changed.isNotEmpty || !identical(active, _source) || active.revision != _revision;

  void _trackClock(_DrainRow row) {
    final wal = row.wal;
    if (row.clock == WalCaptureTimeClass.unknown &&
        wal.storage == WalStorage.disk &&
        !wal.onDeviceOnly &&
        !wal.holdForUser &&
        (wal.status == WalStatus.miss || wal.status == WalStatus.uploadRejected)) {
      _unknown.add(wal);
    } else {
      _unknown.remove(wal);
    }
  }

  // Every insertion, removal or replacement bumps revision. Only pure
  // insertions can increase revision and length by the same amount, and
  // only a suffix leaves the old last row in its original position.
  bool _needsReindex(WalTrackedList active, int now) {
    if (!identical(active, _source) ||
        (_lastRefreshNow != null && now < _lastRefreshNow!) ||
        (_nextClockChange != null && now >= _nextClockChange!)) {
      return true;
    }
    if (active.revision != _revision &&
        (active.length <= _length ||
            active.revision - _revision != active.length - _length ||
            (_length > 0 && _rows[active[_length - 1]]?.index != _length - 1))) {
      return true;
    }
    for (final wal in _changed) {
      candidateVisits++;
      final row = _rows[wal];
      if (row == null) continue;
      _trackClock(row);
      if (row.device != wal.device || row.seconds != wal.seconds) _deviceGroups = null;
      if (row.key != _batchKey(wal) ||
          row.start != wal.timerStart ||
          row.clock != walCaptureTimeClass(wal, now) ||
          (!_excluded.contains(wal) && (!_admitted.contains(wal) || row.retired) && wal.canAttemptCloudUpload)) {
        return true;
      }
    }
    return false;
  }

  /// Reindexing preserves the scan's wait decisions. Only a full scan, a
  /// newly eligible row or a lapsed conversation sibling consults waits again.
  void refresh(WalTrackedList active, int now, int Function(Wal) hold, {required bool fullScan}) {
    final rebuild = fullScan || _needsReindex(active, now);
    if (fullScan) {
      _excluded.clear();
      _admitted.clear();
      _askAgain.clear();
      _nextWaitEndMs = untilChanged;
    } else {
      _askAgain.addAll(_changed.where(_excluded.contains));
    }
    if (rebuild) {
      _ordered = _DrainQueue();
      _rows.clear();
      _byBatchKey.clear();
      _byConversation.clear();
      _excludedByConversation.clear();
      _unknown.clear();
      _nextClockChange = null;
      _length = 0;
    }
    if (rebuild || _length != active.length) _deviceGroups = null;
    _source = active;
    _revision = active.revision;
    for (var i = _length; i < active.length; i++) {
      final wal = active[i];
      candidateVisits++;
      if (_observed.add(wal)) {
        wal.addChangeListener(_observe);
        _updateProgress(wal);
      }
      final row = _rows[wal] = _DrainRow(wal, i, now, _refusedBefore);
      final conversation = wal.conversationId;
      if (conversation != null) (_byConversation[conversation] ??= []).add(wal);
      _trackClock(row);
      final transition = row.clock == WalCaptureTimeClass.live ? row.start + liveCaptureMaxAgeSeconds + 1 : row.start;
      if (transition > now && (_nextClockChange == null || transition < _nextClockChange!)) {
        _nextClockChange = transition;
      }
      if (!wal.canAttemptCloudUpload ||
          (wal.status != WalStatus.uploadRejected && wal.retryCount >= walMaxAutoRetries)) {
        // If this row becomes a candidate again, it needs a fresh admission and queue position.
        _admitted.remove(wal);
        _excluded.remove(wal);
        continue;
      }
      if (_excluded.contains(wal)) {
        _exclude(wal);
        continue;
      }
      if (!_admitted.contains(wal)) {
        final until = hold(wal);
        if (until != ready) {
          _exclude(wal, until);
          continue;
        }
      }
      _admitted.add(wal);
      _enqueue(row, !rebuild);
    }
    _length = active.length;
    _lastRefreshNow = now;
    _changed.clear();
    if (rebuild) {
      _ordered.sort();
      for (final queue in _byBatchKey.values) {
        queue.sort();
      }
    }
  }

  void _enqueue(_DrainRow row, bool arrival) {
    _ordered.add(row, arrival);
    (_byBatchKey[row.key] ??= _DrainQueue()).add(row, arrival);
  }

  bool refused(Wal wal) => _rows[wal]!.refused;

  void retire(Wal wal) => _rows[wal]!.retired = true;

  void _exclude(Wal wal, [int? until]) {
    retire(wal);
    if (until == unbounded) {
      _askAgain.add(wal);
    } else if (until != null && until < _nextWaitEndMs) {
      _nextWaitEndMs = until;
    }
    _admitted.remove(wal);
    _excluded.add(wal);
    final id = wal.conversationId;
    if (id != null) (_excludedByConversation[id] ??= Set<Wal>.identity()).add(wal);
  }

  /// Drops every held row of [batch] and of the recording it belongs to. One refusal holds a whole
  /// recording, so the rest of it must not come back one stale batch at a time.
  bool excludeHeld(List<Wal> batch, int Function(Wal) hold) {
    var held = false;
    for (final wal in batch) {
      final until = hold(wal);
      if (until == ready) continue;
      held = true;
      _exclude(wal, until);
    }
    if (!held) return false;
    for (final wal in _byBatchKey[_batchKey(batch.first)]!.pending(_admitted.contains).toList()) {
      candidateVisits++;
      final until = hold(wal);
      if (until != ready) _exclude(wal, until);
    }
    return true;
  }

  /// Whether a row left out so far could be sent now. Asked when nothing else is pending: a scan of the
  /// whole ledger can only find work once a wait has ended or a left-out row has changed.
  bool mayAdmit(int nowMs, int Function(Wal) hold) {
    if (nowMs >= _nextWaitEndMs) return true;
    for (final wal in _askAgain.toList()) {
      candidateVisits++;
      final until = _excluded.contains(wal) ? hold(wal) : untilChanged;
      if (until == ready) return true;
      if (until == unbounded) continue;
      _askAgain.remove(wal);
      if (until < _nextWaitEndMs) _nextWaitEndMs = until;
    }
    return false;
  }

  Iterable<Wal> conversation(String id) sync* {
    for (final wal in _byConversation[id] ?? const <Wal>[]) {
      candidateVisits++;
      yield wal;
    }
  }

  bool rejoinSiblings(String id, int now, int Function(Wal) hold) {
    final siblings = _excludedByConversation[id];
    if (siblings == null || siblings.isEmpty) return false;
    final before = siblings.length;
    siblings.removeWhere((wal) {
      candidateVisits++;
      if (hold(wal) != ready) return false;
      _excluded.remove(wal);
      _admitted.add(wal);
      // The old position may still be in either queue behind a ready WAL.
      // Leave that entry retired and enqueue exactly one fresh position.
      final row = _rows[wal] = _DrainRow(wal, _rows[wal]!.index, now, _refusedBefore);
      _enqueue(row, true);
      return true;
    });
    return siblings.length != before;
  }

  bool recoveryDue(bool Function(Wal) eligible) => _unknown.any((wal) {
        candidateVisits++;
        return wal.clockRecoveryValidBatches >= maxValidBatchesBeforeClockRecovery && eligible(wal);
      });

  String group(Wal wal) {
    if (wal.conversationId != null || wal.recordingSessionId != null) return recordingGroupKey(wal);
    if (_deviceGroups == null) {
      candidateVisits += _source!.length;
      _deviceGroups = recordingGroupKeys(_source!);
    }
    return _deviceGroups![wal]!;
  }

  bool admitted(Wal wal) {
    candidateVisits++;
    return _admitted.contains(wal) && _source!.containsIdentity(wal);
  }

  Iterable<Wal> pending(bool Function(Wal) eligible) => _ordered.pending(eligible);

  List<Wal> batch(
      Wal first, int now, bool Function(Wal) eligible, bool Function(Wal) selected, String Function(Wal)? holdLabel) {
    final siblings = _byBatchKey[_batchKey(first)]!.pending(eligible).where(selected);
    return _takeBatch(first, siblings, holdLabel, now);
  }
}

List<Wal> nextSyncUploadBatch(List<Wal> pending, int nowSeconds, {String Function(Wal)? holdLabel}) {
  if (pending.isEmpty) return const [];
  SyncUploadDrain.candidateVisits += pending.length;
  var first = pending[0];
  var firstClass = walCaptureTimeClass(first, nowSeconds);
  var firstIndex = 0;
  for (var i = 1; i < pending.length; i++) {
    final wal = pending[i];
    final walClass = walCaptureTimeClass(wal, nowSeconds);
    if (_compareSyncPriority(wal.timerStart, walClass, i, first.timerStart, firstClass, firstIndex) < 0) {
      first = wal;
      firstClass = walClass;
      firstIndex = i;
    }
  }
  SyncUploadDrain.candidateVisits += pending.length;
  final key = _batchKey(first);
  final group = <_DrainRow>[];
  for (var i = 0; i < pending.length; i++) {
    final wal = pending[i];
    if (_batchKey(wal) == key) group.add(_DrainRow(wal, i, nowSeconds, null));
  }
  group.sort((a, b) => a.compareTo(b));
  return _takeBatch(first, group.map((row) => row.wal), holdLabel, nowSeconds);
}

// Both the standalone selector and the drain supply priority-ordered siblings.
// Keep the wire compatibility, evidence and size rules in one place. The
// indexed iterator stops as soon as the batch fills, even on a long recording.
List<Wal> _takeBatch(Wal first, Iterable<Wal> siblings, String Function(Wal)? holdLabel, int nowSeconds) {
  final hasEndFiles = EndCheckpointUploads.hasTaggedFiles;
  bool isEndFile(Wal wal) => hasEndFiles && EndCheckpointUploads.endIdForPath(wal.filePath) != null;
  // The backend admission key covers the entire bundle. Keep each positioned
  // safety WAL's identity stable if more audio seals during an ambiguous POST.
  final shared = ReliabilityExperiments.enabled('shared_capture_receipts');
  bool singleJob(Wal wal) =>
      isEndFile(wal) || (shared && wal.conversationId?.isNotEmpty == true && captureEvidenceWalClaimable(wal));
  if (singleJob(first)) return [first];
  final firstClass = walCaptureTimeClass(first, nowSeconds);
  final phone = _isPhoneMicrophoneUpload(first);
  final mobileBatch = isMobileStandardBatchWal(first);
  final hold = holdLabel?.call(first);
  final arm = mobileBatch ? SilenceArm.read(first.filePath) : null;
  bool compatible(Wal wal) =>
      identical(wal, first) ||
      ((walClockPriorityOff || walCaptureTimeClass(wal, nowSeconds) == firstClass) &&
          _sameWalLocation(wal, first) &&
          isMobileStandardBatchWal(wal) == mobileBatch &&
          _isPhoneMicrophoneUpload(wal) == phone &&
          holdLabel?.call(wal) == hold &&
          (!mobileBatch || SilenceArm.read(wal.filePath) == arm) &&
          !singleJob(wal));

  final group = siblings.where(compatible);
  final firstClaim = _captureEvidenceClaim(first, _walUploadFileName(first));
  if (firstClaim == null) {
    final batch = <Wal>[];
    var seconds = 0;
    for (final wal in group) {
      if (!identical(wal, first) && _captureEvidenceClaim(wal, _walUploadFileName(wal)) != null) continue;
      if (!_batchHasRoom(batch.length, seconds, wal)) break;
      batch.add(wal);
      seconds += wal.seconds;
    }
    return batch;
  }
  final batch = <Wal>[];
  final claims = <Map<String, dynamic>>[];
  final names = <String>{};
  var batchSeconds = 0;
  for (final wal in group) {
    if (!_batchHasRoom(batch.length, batchSeconds, wal)) break;
    final name = _walUploadFileName(wal);
    final claim = identical(wal, first) ? firstClaim : _captureEvidenceClaim(wal, name);
    if (claim == null || claim.containsKey('position') != firstClaim.containsKey('position')) continue;
    if (names.contains(name)) break;
    if (_encodeCaptureEvidenceClaims([...claims, claim]) == null) break;
    claims.add(claim);
    names.add(name);
    batch.add(wal);
    batchSeconds += wal.seconds;
  }
  return batch;
}
