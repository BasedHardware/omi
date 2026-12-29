import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/native_custody_diagnostics.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/batch_recording.dart';

const String _overflowFilePrefix = 'audio_omibatchoverflow_';
const String _overflowFileSuffix = '.bin';

/// Default minimum interval between full Documents directory scans when the
/// previous scan completed with no unresolved overflow files and nothing
/// invalidated it.
const Duration onDeviceOverflowScanCooldown = Duration(minutes: 2);

/// Returns the basename when [path] names an `audio_omibatchoverflow_*.bin`
/// file, or null otherwise, without splitting [path] or allocating a substring
/// for non-matching entries.
String? overflowFileBasename(String path) {
  if (!path.endsWith(_overflowFileSuffix)) return null;
  final slash = path.lastIndexOf('/');
  final sep = Platform.isWindows ? _maxSeparator(slash, path.lastIndexOf('\\')) : slash;
  final nameStart = sep + 1;
  if (path.length - nameStart < _overflowFilePrefix.length + _overflowFileSuffix.length) {
    return null;
  }
  if (!path.startsWith(_overflowFilePrefix, nameStart)) return null;
  return nameStart == 0 ? path : path.substring(nameStart);
}

int _maxSeparator(int a, int b) => a > b ? a : b;

typedef _DirtyEpoch = (int, int);

class _OverflowIntakeState {
  int dirtyEpoch = 0;

  _DirtyEpoch? lastCleanDirtyEpoch;
  int? lastCleanGeneration;
  String? lastCleanUid;
  DateTime? lastCleanScanAt;

  _DirtyEpoch? lastCompletedDirtyEpoch;
  int? lastCompletedGeneration;
  String? lastCompletedUid;

  Future<void>? inFlight;
  int? inFlightGeneration;
  String? inFlightUid;
}

final Expando<_OverflowIntakeState> _overflowIntakeStates = Expando<_OverflowIntakeState>('onDeviceOverflowIntake');
int _globalOverflowDirtyEpoch = 0;

_OverflowIntakeState _stateFor(LocalWalSyncImpl ledger) => _overflowIntakeStates[ledger] ??= _OverflowIntakeState();

_DirtyEpoch _currentDirtyEpoch(_OverflowIntakeState state) => (state.dirtyEpoch, _globalOverflowDirtyEpoch);

bool _epochAtLeast(_DirtyEpoch? completed, _DirtyEpoch required) {
  if (completed == null) return false;
  return completed.$1 >= required.$1 && completed.$2 >= required.$2;
}

/// Marks overflow discovery dirty so the next [intakeOnDeviceOverflow] call (or
/// an in-flight scan) re-scans Documents without waiting for the cooldown.
///
/// Pass [ledger] when known (e.g. native batch finalization); omit it to
/// invalidate every ledger in this isolate (e.g. when overflow capture turns on).
void invalidateOnDeviceOverflowIntake([LocalWalSyncImpl? ledger]) {
  if (ledger != null) {
    final state = _stateFor(ledger);
    state.dirtyEpoch++;
    state.lastCleanScanAt = null;
  } else {
    _globalOverflowDirtyEpoch++;
  }
}

@visibleForTesting
void resetOnDeviceOverflowIntakeForTesting([LocalWalSyncImpl? ledger]) {
  if (ledger != null) {
    final state = _overflowIntakeStates[ledger];
    if (state != null) {
      state.dirtyEpoch = 0;
      state.lastCleanDirtyEpoch = null;
      state.lastCleanGeneration = null;
      state.lastCleanUid = null;
      state.lastCleanScanAt = null;
      state.lastCompletedDirtyEpoch = null;
      state.lastCompletedGeneration = null;
      state.lastCompletedUid = null;
      state.inFlight = null;
      state.inFlightGeneration = null;
      state.inFlightUid = null;
    }
  } else {
    _globalOverflowDirtyEpoch++;
  }
}

Stream<FileSystemEntity> _defaultListDirectory(Directory dir) => dir.list(followLinks: false);

/// Overflow discovery belongs to on-device custody, including in its background
/// isolate. It no longer depends on Home's view or the retired owners writer.
Future<void> intakeOnDeviceOverflow(
  LocalWalSyncImpl ledger, {
  bool force = false,
  Duration cooldown = onDeviceOverflowScanCooldown,
  DateTime Function()? now,
  Future<Directory> Function()? directory,
  Stream<FileSystemEntity> Function(Directory dir)? listDirectory,
  Future<LegacyRecordingOwners> Function(Directory dir)? readLegacyOwners,
}) async {
  final clock = now ?? DateTime.now;
  final resolveDir = directory ?? nativeRecordingDirectory;
  final listDir = listDirectory ?? _defaultListDirectory;
  final loadOwnersFn = readLegacyOwners ?? LegacyRecordingOwners.read;

  final initialGeneration = ledger.sessionGeneration;
  final initialUid = SharedPreferencesUtil().uid;
  if (initialUid.isEmpty) return;

  final state = _stateFor(ledger);

  // An explicit force invalidates any cached clean scan and ensures an
  // already-running scan that started before this call will follow up with a
  // fresh pass before completing.
  if (force) {
    state.dirtyEpoch++;
    state.lastCleanScanAt = null;
  }

  final requiredEpoch = _currentDirtyEpoch(state);

  while (true) {
    final generation = ledger.sessionGeneration;
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty || generation != initialGeneration || uid != initialUid) {
      return;
    }

    final active = state.inFlight;
    if (active != null) {
      final sameContext = state.inFlightGeneration == generation && state.inFlightUid == uid;
      if (sameContext) {
        await active;
        if (state.lastCompletedGeneration == generation &&
            state.lastCompletedUid == uid &&
            _epochAtLeast(state.lastCompletedDirtyEpoch, requiredEpoch)) {
          return;
        }
        continue;
      }
      // Wait for an unrelated session's scan to wind down so two full
      // Documents listings never overlap.
      try {
        await active;
      } catch (_) {}
      continue;
    }

    if (!force &&
        state.lastCleanScanAt != null &&
        state.lastCleanGeneration == generation &&
        state.lastCleanUid == uid &&
        state.lastCleanDirtyEpoch == _currentDirtyEpoch(state)) {
      final elapsed = clock().difference(state.lastCleanScanAt!);
      if (elapsed >= Duration.zero && elapsed < cooldown) {
        return;
      }
    }

    final drain = _drainOnDeviceOverflow(
      state: state,
      ledger: ledger,
      generation: generation,
      uid: uid,
      clock: clock,
      resolveDir: resolveDir,
      listDir: listDir,
      loadOwnersFn: loadOwnersFn,
    );
    state.inFlight = drain;
    state.inFlightGeneration = generation;
    state.inFlightUid = uid;
    try {
      await drain;
    } finally {
      if (identical(state.inFlight, drain)) {
        state.inFlight = null;
        state.inFlightGeneration = null;
        state.inFlightUid = null;
      }
    }
    return;
  }
}

Future<void> _drainOnDeviceOverflow({
  required _OverflowIntakeState state,
  required LocalWalSyncImpl ledger,
  required int generation,
  required String uid,
  required DateTime Function() clock,
  required Future<Directory> Function() resolveDir,
  required Stream<FileSystemEntity> Function(Directory dir) listDir,
  required Future<LegacyRecordingOwners> Function(Directory dir) loadOwnersFn,
}) async {
  while (true) {
    final scanEpoch = _currentDirtyEpoch(state);
    final clean = await _scanOnDeviceOverflow(
      ledger: ledger,
      generation: generation,
      uid: uid,
      resolveDir: resolveDir,
      listDir: listDir,
      loadOwnersFn: loadOwnersFn,
    );
    final stillCurrent = generation == ledger.sessionGeneration && uid == SharedPreferencesUtil().uid;
    if (!stillCurrent) return;

    state.lastCompletedDirtyEpoch = scanEpoch;
    state.lastCompletedGeneration = generation;
    state.lastCompletedUid = uid;

    final currentEpoch = _currentDirtyEpoch(state);
    if (currentEpoch != scanEpoch) {
      // An invalidation or forced scan landed mid-pass; run a follow-up pass
      // immediately so a mid-scan write can never be missed.
      continue;
    }

    if (clean) {
      state.lastCleanScanAt = clock();
      state.lastCleanGeneration = generation;
      state.lastCleanUid = uid;
      state.lastCleanDirtyEpoch = scanEpoch;
    } else {
      state.lastCleanScanAt = null;
    }
    return;
  }
}

Future<bool> _scanOnDeviceOverflow({
  required LocalWalSyncImpl ledger,
  required int generation,
  required String uid,
  required Future<Directory> Function() resolveDir,
  required Stream<FileSystemEntity> Function(Directory dir) listDir,
  required Future<LegacyRecordingOwners> Function(Directory dir) loadOwnersFn,
}) async {
  final dir = await resolveDir();
  if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
  if (!await dir.exists()) return false;

  LegacyRecordingOwners? owners;
  Future<LegacyRecordingOwners> loadOwners() async =>
      owners ??= (await loadOwnersFn(dir))..queueMatches = ledger.recordingQueueMatches;

  var unresolvedOverflow = false;
  await for (final candidate in listDir(dir)) {
    if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
    if (candidate is! File) continue;
    File entry = candidate;
    // This is a discovery prefix, not a separate marker/codec parser.
    final part = entry.path.endsWith('.bin.part');
    final name = overflowFileBasename(part ? entry.path.substring(0, entry.path.length - 5) : entry.path);
    if (name == null) continue;

    if (ledger.nativeWalForFileName(name) == null) {
      await ledger.readNativeFilesFromHistory([name]);
      if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
    }
    final existing = ledger.nativeWalForFileName(name);
    if (part) {
      if (existing != null) continue;
      final recovered = await recoverLegacyBatchPart(entry, await loadOwners(), uid);
      if (recovered == null) {
        unresolvedOverflow = true;
        continue;
      }
      entry = recovered;
    }
    if (existing != null) {
      var needsPersist = false;
      if (existing.ownerUid == null || existing.ownerUid!.isEmpty || existing.ownerUid == 'legacy') {
        final info = BatchRecordingInfo.fromFileName(name);
        if (info != null) {
          final owner =
              await (await loadOwners()).resolve(entry, name, uid, timerStart: info.timerStart, indexed: true);
          if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
          if (owner != null && owner.isNotEmpty) {
            existing.ownerUid = owner;
            needsPersist = true;
          } else {
            unresolvedOverflow = true;
          }
        }
      }
      if (needsPersist || !await ledger.nativeWalIsDurable(existing, generation)) {
        if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
        await ledger.persistRetryMetadata(existing);
        if (!await ledger.nativeWalIsDurable(existing, generation)) {
          unresolvedOverflow = true;
        }
      }
      continue;
    }
    final info = BatchRecordingInfo.fromFileName(name);
    if (info == null || !info.isOverflow) continue;
    final owner = await (await loadOwners()).resolve(entry, name, uid, timerStart: info.timerStart);
    if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
    if (owner == null || owner.isEmpty) {
      unresolvedOverflow = true;
      continue;
    }
    final bytes = await entry.length();
    if (bytes == 0) {
      unresolvedOverflow = true;
      continue;
    }
    final frames = await countBatchRecordingFrames(entry.path);
    if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
    if (!await ledger.ensureStorageAdmission(bytes: bytes, admittedGeneration: generation)) {
      throw StateError('Overflow custody admission deferred');
    }
    final wal = Wal(
        timerStart: info.timerStart,
        codec: info.codec,
        seconds: info.secondsFromFrameCount(frames),
        sampleRate: info.sampleRate,
        totalFrames: frames,
        storage: WalStorage.disk,
        status: WalStatus.miss,
        device: info.marker,
        filePath: name,
        ownerUid: owner,
        onDeviceOnly: true,
        capturedOnDeviceOnly: true,
        geolocation: await readNativeBatchGeolocation(entry.path))
      ..frameSize = info.frameSize;
    await ledger.addExternalWal(wal, admittedGeneration: generation);
    if (!await ledger.nativeWalIsDurable(wal, generation)) throw StateError('Overflow WAL index is not durable');
  }
  // The headless on-device worker calls this intake without Home/native intake.
  // Re-admit legacy rows whose owner was just resolved into its existing ledger.
  if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return false;
  (owners?.withheld ?? NativeWithheldCounts()).flush(overflowOnly: true);
  await ledger.rehydrateForCurrentUser();
  return !unresolvedOverflow && generation == ledger.sessionGeneration && uid == SharedPreferencesUtil().uid;
}
