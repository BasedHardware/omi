import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'package:omi/services/capture/watch_recording_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/watch_live_coverage.dart';
import 'package:omi/services/experiments/watch_copy_dedupe.dart';
import 'package:omi/utils/batch_recording.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'android_recording_publication.dart';
import 'legacy_recording_owners.dart';
import 'native_custody_diagnostics.dart';
import 'native_custody_envelope.dart';
import 'custody_state_machine.dart';
import 'native_recording_directory.dart';

export 'native_recording_directory.dart' show configureNativeRecordingDirectory;

Future<Directory> nativeRecordingDirectory({bool collect = true}) async {
  final uid = SharedPreferencesUtil().uid;
  final documents = await getApplicationDocumentsDirectory();
  await repairNativeRecordingDirectory(documents, uid);
  if (collect) await collectNativeRecordings(documents, uid);
  return documents;
}

const _parkPrefix = 'audio_omibatchpark';

/// A stamp holds one file's live marks besides its owner; larger than this is not a stamp.
const _maxStampBytes = 64 * 1024;

/// What a park's stamp says about the pendant ring, or null when native did not record it completely.
/// [frames] is what the file really holds: the packets must fill the stamped counter range exactly, or a
/// lost packet could hide inside it.
ParkedCutEvidence? _parkedCutEvidence(PendantRingCustody custody, Map stamp, int frames, int start, double duration) {
  if (stamp
      case {
        'deviceId': String deviceId,
        'ringId': int ringId,
        'firstPacketNumber': int first,
        'lastPacketNumber': int last,
        'packetCount': int count,
        'liveMarks': List rawMarks,
      } when deviceId.isNotEmpty && count > 0 && count == frames && count == ((last - first) & 0xFFFF) + 1) {
    final marks = <ParkedLiveMark>[];
    for (final raw in rawMarks) {
      if (raw case {'seq': int seq, 'packet': int packet}) {
        marks.add((seq: seq, packet: packet));
      } else {
        return null;
      }
    }
    return custody.recordParkedCut(
        deviceId: deviceId,
        ringId: ringId,
        ringEpoch: stamp['ringEpoch'] is int ? stamp['ringEpoch'] : null,
        firstPacket: first,
        packetCount: count,
        startSeconds: start.toDouble(),
        endSeconds: start + duration,
        marks: marks);
  }
  return null;
}

String _finalName(String name) => name.endsWith('.part') ? name.substring(0, name.length - 5) : name;

// Native recovery follows the new inbox. A cold start can also leave a
// writer using the old route until the first cut, particularly on Android.
Future<bool> _oldWriterClosed(File part) async {
  final prefs = SharedPreferencesUtil();
  if (!prefs.getString('batchAudioDir').startsWith('${part.parent.path}/.capture-')) return false;
  if (Platform.isIOS || Platform.isMacOS) {
    // An app update relocated Documents, so no writer can use its former path.
    final original = prefs.getString(originalBatchDirectoryKey);
    return original.isNotEmpty && !await Directory(original).exists();
  }
  if (!Platform.isAndroid && !Platform.isLinux) return false;
  // The Android foreground service shares the app process. An idle writer
  // may still have this file open, even if its size has not changed recently.
  await for (final descriptor in Directory('/proc/self/fd').list(followLinks: false)) {
    if (descriptor is! Link) continue;
    try {
      if ((await descriptor.target()).endsWith('/${part.uri.pathSegments.last}')) return false;
    } on PathNotFoundException {
      continue; // A different descriptor closed during the walk.
    }
  }
  return true;
}

/// Recover only unindexed captures from the old Documents route. Both intake
/// paths use their normal ownership and admission checks on the published file.
Future<File?> recoverLegacyBatchPart(File part, LegacyRecordingOwners owners, String uid) async {
  if (!part.path.endsWith('.bin.part')) return null;
  final name = _finalName(part.uri.pathSegments.last);
  final info = BatchRecordingInfo.fromFileName(name);
  if (info == null || !RegExp(r'^audio_omibatch(overflow|limitless)?_(opus|pcm16|pcm8|aac|lc3)_').hasMatch(name)) {
    return null;
  }
  final target = File('${part.parent.path}/$name');
  final prefs = SharedPreferencesUtil();
  final session = prefs.accountSession;
  try {
    if (owners.corruptModified != null) {
      owners.withheld.add(name, NativeWithheldReason.corruptMarker);
      return null;
    }
    if (owners.stamps.containsKey(name) ||
        owners.stamps.containsKey('$name.part') ||
        await WalFileManager.fileIndexed(name) ||
        await FileSystemEntity.type(part.path, followLinks: false) != FileSystemEntityType.file) {
      return null;
    }

    Future<bool> available() async {
      for (final suffix in ['', '.hold', '.part.hold', '.owner.json', '.part.owner.json']) {
        if (await FileSystemEntity.type('${target.path}$suffix', followLinks: false) != FileSystemEntityType.notFound) {
          if (suffix.endsWith('.hold')) {
            owners.withheld
                .add(name, NativeWithheldReason.unknownOwner, publishing: recordingPublicationActive(target.path));
          }
          return false;
        }
      }
      return prefs.uid == uid && prefs.accountSession == session;
    }

    if (!await available()) return null;
    final before = await part.stat();
    if (!await owners.verifyUpgrade(part, name, uid, info.timerStart) || !await _oldWriterClosed(part)) return null;
    final prefix = await _readFraming(part.path);
    final after = await part.stat();
    if (prefix.frames == 0 || before.size != after.size || before.modified != after.modified || !await available()) {
      return null;
    }
    if (prefix.bytes < after.size) {
      if (Platform.isAndroid || Platform.isLinux) {
        final published =
            await publishAndroidRecording(part, target, verifiedOwner: uid, torn: (bytes: prefix.bytes, stat: before));
        return published ? target : null;
      }
      final handle = await part.open(mode: FileMode.append);
      try {
        if (await handle.length() != after.size) return null;
        await handle.truncate(prefix.bytes);
        await handle.flush();
      } finally {
        await handle.close();
      }
    }
    return await available() && await publishNativeFile(part, target, verifiedOwner: uid) ? target : null;
  } on FileSystemException {
    return null;
  }
}

/// A crash can leave a complete prefix and a torn final frame. Only inspect
/// parts after native has released them. Never replace a finalized recording.
Future<void> _recoverParkPart(File part, File target) async {
  if (await target.exists()) return;
  final prefix = await _readFraming(part.path);
  if (prefix.frames == 0) return;
  final handle = await part.open(mode: FileMode.append);
  try {
    if (prefix.bytes < await handle.length()) await handle.truncate(prefix.bytes);
    await handle.flush();
  } finally {
    await handle.close();
  }
  await part.rename(target.path);
}

Future<Map?> _readSidecar(File file) async {
  try {
    if (await FileSystemEntity.type(file.path, followLinks: false) != FileSystemEntityType.file ||
        await file.length() > 4096) {
      return null;
    }
    final raw = jsonDecode(await file.readAsString());
    return raw is Map ? raw : null;
  } on FileSystemException {
    return null;
  } on FormatException {
    return null;
  }
}

/// Only called after the native claimant has stopped and the park stamp matches the owner.
Future<void> _parkReceipt(File file, Wal wal, int now) async {
  for (final suffix in ['.uploaded.json', '.custody.json']) {
    final raw = await _readSidecar(File('${file.path}$suffix'));
    if (raw == null) continue;
    final digest = wal.fileSha256 ?? (await sha256.bind(file.openRead()).first).toString();
    if (NativeCustodyEnvelope.applyToWal(wal, raw, now: now, currentDigest: digest)) return;
  }
}

/// The only native-file discovery and migration path. Serialized scans prevent
/// finalize/resume/receipt races, while the ledger persists file-name identity.
class NativeRecordingIntake {
  NativeRecordingIntake(this.ledger,
      {Future<Directory> Function()? directory,
      this.readLegacyOwners = LegacyRecordingOwners.read,
      Future<bool> Function()? dedupeOff,
      WatchLiveCoverage? coverage,
      PendantRingCustody? custody,
      DateTime Function()? now})
      : _custody = custody ?? PendantRingCustody.shared,
        _now = now ?? DateTime.now,
        directory = directory ?? (() => nativeRecordingDirectory(collect: false)),
        coverage = coverage ?? WatchLiveCoverage(getApplicationDocumentsDirectory),
        dedupeOff = dedupeOff ?? WatchCopyDedupePolicy.keepRecoveryCopies;
  static const unboundWatchReceiptTimeout = Duration(minutes: 30);
  final PendantRingCustody _custody;
  final DateTime Function() _now;
  final LocalWalSyncImpl ledger;
  final Future<Directory> Function() directory;
  final Future<LegacyRecordingOwners> Function(Directory) readLegacyOwners;
  final WatchLiveCoverage coverage;
  final Future<bool> Function() dedupeOff;
  Future<void> _tail = Future.value();
  // The scan queued behind the running one and not started yet. A burst of
  // finalize notifications joins it: one walk runs, one trailing walk sees
  // every file that arrived during it (M6B: 1.8% of locked CPU in directory
  // iteration). Only a request for the same session and account joins.
  ({Future<void> work, int generation, String uid})? _queued;

  /// Directory walks started so far, for tests.
  @visibleForTesting
  int walksForTesting = 0;

  Future<void> scan() {
    final generation = ledger.sessionGeneration;
    final uid = SharedPreferencesUtil().uid;
    final queued = _queued;
    if (queued != null && queued.generation == generation && queued.uid == uid) return queued.work;
    late final Future<void> work;
    work = _tail.then((_) {
      if (identical(_queued?.work, work)) _queued = null;
      return _scan(generation, uid);
    });
    _queued = (work: work, generation: generation, uid: uid);
    _tail = work.catchError((_) {});
    return work;
  }

  Future<void> _scan(int generation, String uid) async {
    if (uid.isEmpty || generation != ledger.sessionGeneration) return;
    final dir = await directory();
    if (!await dir.exists()) return;
    walksForTesting++;
    final ownersFile = File('${dir.path}/omibatch_owners.json');
    final owners = await readLegacyOwners(dir);
    owners.queueMatches = ledger.recordingQueueMatches;
    await collectNativeRecordings(dir, uid, owners: owners);
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString('localRecordingJobs') ?? '';
    Map<String, String> jobs;
    try {
      jobs = raw.isEmpty ? <String, String>{} : await _decodeLegacyMap(raw);
    } catch (_) {
      // Preserve the evidence before retiring the poison pill. Emit only on quarantine.
      await prefs.setString('localRecordingJobsCorrupt', raw);
      await prefs.remove('localRecordingJobs');
      nativeCustodyObserved(NativeCustodyObservedOutcome.legacyJobsQuarantined);
      jobs = {};
    }
    final files = <String, File>{};
    final parked = <String, File>{};
    final listed = await _listBatchFileNames(dir.path);
    final losses = <String, ({Wal wal, CustodyRow row})>{};
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    for (final marker in [
      for (final name in listed)
        if (name.endsWith('.lost.json')) File('${dir.path}/$name'),
      ...await nativeInboxLosses(dir, uid).toList(),
    ]) {
      final raw = await _readSidecar(marker);
      if (raw == null || raw['owner_uid'] != uid) continue;
      final name = raw['file_path'], at = raw['lost_at_ms'];
      if (name is! String ||
          !name.startsWith('audio_omibatch') ||
          at is! int ||
          at <= 0 ||
          marker.uri.pathSegments.last != '$name.$at.lost.json') {
        continue;
      }
      final info = BatchRecordingInfo.fromFileName(_finalName(name));
      if (info == null) continue;
      final loss = NativeCustodyEnvelope.fold(const CustodyRow(CustodyState.capturing),
          NativeCustodyEnvelope.readSidecar(raw, now: now, currentDigest: null));
      if (loss?.next.state != CustodyState.lost) continue;
      // Marker identity is separate even if a later capture reused the same audio name.
      final wal = Wal(
          device: 'loss_${info.marker}_$at',
          codec: info.codec,
          timerStart: info.timerStart,
          seconds: 0,
          storage: WalStorage.mem,
          status: WalStatus.corrupted,
          ownerUid: uid);
      losses[wal.id] = (wal: wal, row: loss!.next);
    }
    if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
    ledger.publishNativeLosses(losses, generation);
    var complete = true;
    // A file whose row is cold history (any owner) keeps that row's ownership:
    // read those rows in before anything below resolves an owner (SCA-6336).
    await ledger.readNativeFilesFromHistory([
      for (final name in [for (final name in listed) _finalName(name), ...jobs.keys])
        if (ledger.nativeWalForFileName(name) == null) name,
    ]);
    if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
    var historyRead = ledger.coldHistoryRevision;
    for (final name in listed) {
      final entry = File('${dir.path}/$name');
      if (name.startsWith(_parkPrefix) && (name.endsWith('.bin') || name.endsWith('.bin.part'))) {
        final finalName = _finalName(name);
        if (ledger.nativeWalForFileName(finalName) == null) {
          parked[finalName] = entry;
        } else if (name == finalName) {
          files[name] = entry; // Retry a failed index save through the ordinary durable-row check.
        }
      } else if (name.startsWith('audio_omibatchoverflow_') && name.endsWith('.bin.part')) {
        complete = false; // Keep the legacy map while the separate overflow scan has outstanding work.
      } else if (name.endsWith('.bin.part') &&
          (name.startsWith('audio_omibatch_') || name.startsWith('audio_omibatchlimitless_'))) {
        final finalName = _finalName(name);
        if (jobs.containsKey(finalName) || ledger.nativeWalForFileName(finalName) != null) continue;
        final recovered = await recoverLegacyBatchPart(entry, owners, uid);
        if (recovered != null) {
          files[finalName] = recovered;
        } else {
          complete = false;
        }
      } else if (name.startsWith('audio_omibatch') && name.endsWith('.bin')) {
        files[name] = entry;
      }
    }
    if (parked.isNotEmpty) {
      // A foreground or headless scan can race a native burst. The native
      // owner cancels outstanding transfers before the Dart uploader may run.
      try {
        const channel = MethodChannel('com.omi/capture_policy');
        if (await channel.invokeMethod<bool>('claimLockedPark', parked.keys.toList()) == true) {
          // Capture order: a live mark in one file closes a ring range that began in the one before.
          int start(String name) => BatchRecordingInfo.fromFileName(name)?.timerStart ?? 0;
          for (final entry in parked.entries.toList()..sort((a, b) => start(a.key).compareTo(start(b.key)))) {
            final target = File('${dir.path}/${entry.key}');
            files[entry.key] = target;
          }
        }
      } on PlatformException {
        // Ownership unresolved. Leave the files untouched for the next scan.
      } on MissingPluginException {
        // An older or headless engine has no authority to take an active cut.
      }
    }
    // A missing local file with a queued job still belongs to the shared poller.
    for (final name in jobs.keys) {
      if (name.startsWith(_parkPrefix)) continue;
      files.putIfAbsent(name, () => File('${dir.path}/$name'));
    }
    var watchCheckpointed = false;
    for (final entry in files.entries) {
      if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
      final name = entry.key, file = entry.value;
      final info = BatchRecordingInfo.fromFileName(name);
      if (info == null) continue;
      if (info.isOverflow) {
        final existingOverflow = ledger.nativeWalForFileName(name);
        if (existingOverflow == null ||
            existingOverflow.ownerUid == null ||
            existingOverflow.ownerUid!.isEmpty ||
            existingOverflow.ownerUid == 'legacy' ||
            !await ledger.nativeWalIsDurable(existingOverflow, generation)) {
          complete = false;
        }
        continue;
      }
      var existing = ledger.nativeWalForFileName(name);
      if (existing == null && ledger.coldHistoryRevision != historyRead) {
        // Rows may have left RAM since the read above.
        await ledger.readNativeFilesFromHistory([name]);
        if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
        historyRead = ledger.coldHistoryRevision;
        existing = ledger.nativeWalForFileName(name);
      }
      if (existing != null) {
        var needsPersist = false;
        if (existing.ownerUid == null || existing.ownerUid!.isEmpty || existing.ownerUid == 'legacy') {
          final owner = info.isWatch
              ? await watchRecordingOwner(dir, name)
              : await owners.resolve(file, name, uid, timerStart: info.timerStart, indexed: true);
          if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
          if (owner == null || owner.isEmpty) {
            complete = false;
            continue;
          } else {
            existing.ownerUid = owner;
            needsPersist = true;
          }
        }
        // A previous save may have failed: migration removes its source only
        // after the ledger confirms this exact entry is durably indexed.
        if (jobs.containsKey(name) && existing.status == WalStatus.miss) {
          existing.status = WalStatus.uploaded;
          // Same stamp as the local upload paths: the catching-up display cap
          // measures a handle's age from this time.
          existing.uploadedAt = DateTime.now().millisecondsSinceEpoch ~/ 1000;
          existing.jobId = jobs[name];
          existing.holdForUser = info.holdForUser;
          needsPersist = true;
        }
        if (needsPersist || !await ledger.nativeWalIsDurable(existing, generation)) {
          if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
          await ledger.persistRetryMetadata(existing);
        }
        if (!await ledger.nativeWalIsDurable(existing, generation)) {
          complete = false;
          continue;
        }
        jobs.remove(name);
        continue;
      }
      String? recording;
      Map? stamp;
      final String? owner;
      if (name.startsWith(_parkPrefix)) {
        try {
          final meta = File('${file.path}.park.json');
          if (await meta.length() > _maxStampBytes) continue;
          stamp = jsonDecode(await meta.readAsString()) as Map;
          if (stamp['uid'] != uid) continue;
          // Only an explicit post-handoff stamp permits time-based binding.
          // Missing or malformed legacy metadata remains unclaimed.
          if (stamp['postHandoff'] != true || stamp.containsKey('recordingSessionId')) {
            recording = stamp['recordingSessionId'] as String;
            if (recording.isEmpty) continue;
          }
        } catch (_) {
          continue; // Never assign an unstamped native cut to the current login.
        }
        owner = uid;
        final part = parked[name];
        if (part != null && part.path.endsWith('.part')) {
          try {
            await _recoverParkPart(part, file);
          } on FileSystemException {
            continue;
          }
        }
      } else {
        // A stored row (any owner) names this file but is not in RAM: it left during this scan.
        // Never resolve an owner over it; the next scan reads that row in first (R2).
        if (await WalFileManager.fileIndexed(name)) {
          complete = false;
          continue;
        }
        owner = info.isWatch
            ? await watchRecordingOwner(dir, name)
            : await owners.resolve(file, name, uid, timerStart: info.timerStart);
      }
      if (owner == null || owner.isEmpty) {
        complete = false;
        continue;
      }
      if (info.isWatch && owner == uid && !watchCheckpointed) {
        await ledger.checkpointWatchAudio();
        await ledger.refreshWatchCoverage(coverage);
        watchCheckpointed = true;
      }
      final exists = await file.exists();
      final size = exists ? await file.length() : 0;
      final frames = exists ? await countBatchRecordingFrames(file.path) : 0;
      if (size == 0 && !jobs.containsKey(name)) continue;
      final duration = frames * info.frameSize / info.sampleRate;
      var reviewWatchCopy = false;
      bool off = true;
      if (info.isWatch && owner == uid && !jobs.containsKey(name)) {
        try {
          off = await dedupeOff();
        } catch (_) {/* keep on flag failure */}
        if (!off &&
            frames > 0 &&
            (await coverage.covers(owner, info.timerStart.toDouble(), info.timerStart + duration) ||
                await ledger.watchLiveCoversPastLookback(
                    owner, info.timerStart.toDouble(), info.timerStart + duration))) {
          if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
          // The live audio may differ even on an exact clock match. Let the owner decide
          // without sending a possible duplicate or removing the recovery original.
          reviewWatchCopy = true;
        } else if (!off &&
            frames > 0 &&
            await coverage.covers(owner, info.timerStart.toDouble(), info.timerStart + duration,
                serverReachable: false)) {
          final receipt = await File('${dir.path}/.watch-receipts/$name').stat();
          if (_now().difference(receipt.modified) < unboundWatchReceiptTimeout) {
            nativeCustodyObserved(NativeCustodyObservedOutcome.watchDeferred);
            complete = false;
            continue;
          }
        }
      }
      if (!await ledger.ensureStorageAdmission(bytes: size, admittedGeneration: generation)) {
        complete = false;
        continue;
      }
      final job = stamp == null ? jobs[name] : null;
      final evidence = stamp == null ? null : _parkedCutEvidence(_custody, stamp, frames, info.timerStart, duration);
      final wal = Wal(
          timerStart: info.timerStart,
          codec: info.codec,
          sampleRate: info.sampleRate,
          seconds: info.secondsFromFrameCount(frames),
          totalFrames: frames,
          storage: WalStorage.disk,
          status: job == null ? WalStatus.miss : WalStatus.uploaded,
          uploadedAt: job == null ? 0 : now,
          recordingSessionId: recording,
          filePath: name,
          device: info.marker,
          ownerUid: owner,
          holdForUser: info.holdForUser || reviewWatchCopy,
          jobId: job,
          geolocation: await readNativeBatchGeolocation(file.path))
        ..frameSize = info.frameSize;
      if (evidence != null) {
        // The ledger reports a durable row with this evidence to ring custody, which checks the bytes again.
        wal
          ..storageTotalBytes = size
          ..fileSha256 = (await sha256.bind(file.openRead()).first).toString()
          ..liveRingId = stamp!['ringId'] as int
          ..liveOrdinalStart = evidence.start
          ..liveOrdinalEnd = evidence.end
          ..batchLiveSession = evidence.session
          ..liveDeviceId = evidence.deviceId;
      }
      try {
        if (stamp != null) await _parkReceipt(file, wal, now);
        await ledger.addExternalWal(wal, admittedGeneration: generation);
        if (!await ledger.nativeWalIsDurable(wal, generation)) {
          complete = false;
          continue;
        }
        jobs.remove(name);
      } catch (_) {
        ledger.releaseStorageAdmission(size);
        rethrow;
      }
    }
    if (generation != ledger.sessionGeneration || uid != SharedPreferencesUtil().uid) return;
    owners.withheld.flush();
    if (complete && jobs.isEmpty && owners.corruptModified == null) {
      await prefs.remove('localRecordingJobs');
      if (await ownersFile.exists()) await ownersFile.delete();
    }
  }
}

/// Android publishes the receipt first and removes the source only after
/// the complete audio is in place. A crash can leave just the empty hold.
/// Account-switch holds in capture directories must never be released here.
Future<bool> finishInterruptedPublication(File file) async {
  if ((!Platform.isAndroid && !Platform.isLinux) ||
      file.parent.path != (await getApplicationDocumentsDirectory()).path ||
      !file.path.endsWith('.bin')) {
    return false;
  }
  final hold = File('${file.path}.hold');
  Future<bool> ready() async =>
      !recordingPublicationActive(file.path) &&
      await FileSystemEntity.type(hold.path, followLinks: false) == FileSystemEntityType.file &&
      await hold.length() == 0 &&
      await FileSystemEntity.type('${file.path}.part', followLinks: false) == FileSystemEntityType.notFound &&
      await FileSystemEntity.type(file.path, followLinks: false) == FileSystemEntityType.file;
  if (!await ready()) return false;
  final before = await file.stat();
  final prefix = await _readFraming(file.path);
  if (prefix.frames == 0 || prefix.bytes != before.size || !await ready()) return false;
  final after = await file.stat();
  if (before.modified != after.modified || before.changed != after.changed || before.size != after.size) return false;
  await hold.delete();
  return true;
}

/// Counts complete length-prefixed frames (`[4-byte LE length][payload]`) in a
/// batch `.bin` file. Reads in fixed 64 KB chunks so a long recording is never
/// loaded whole into memory, and only counts a frame once its full payload is
/// present — a truncated tail frame (e.g. from a crash-recovered file) is not
/// counted, keeping the duration exact.
Future<int> countBatchRecordingFrames(String path) async => (await _readFraming(path)).frames;

Future<({int frames, int bytes})> _readFraming(String path) async {
  final raf = await File(path).open();
  try {
    const chunkSize = 64 * 1024;
    final buf = Uint8List(chunkSize);
    final header = Uint8List(4);
    var headerHave = 0; // bytes of the current 4-byte header collected (0..4)
    var remaining = 0; // payload bytes still to consume for the in-flight frame
    var inPayload = false;
    var frames = 0;
    var completeBytes = 0;
    var readBytes = 0;
    while (true) {
      final read = await raf.readInto(buf, 0, chunkSize);
      if (read <= 0) break;
      var i = 0;
      while (i < read) {
        if (inPayload) {
          final avail = read - i;
          final skip = remaining < avail ? remaining : avail;
          i += skip;
          remaining -= skip;
          if (remaining == 0) {
            frames++; // full payload consumed — frame is complete
            completeBytes = readBytes + i;
            inPayload = false;
          }
        } else {
          header[headerHave++] = buf[i++];
          if (headerHave == 4) {
            headerHave = 0;
            final len = header[0] | (header[1] << 8) | (header[2] << 16) | (header[3] << 24);
            if (len <= 0) return (frames: frames, bytes: completeBytes); // invalid/zero length — stop
            remaining = len;
            inPayload = true;
          }
        }
      }
      readBytes += read;
    }
    return (frames: frames, bytes: completeBytes); // any in-flight (truncated) frame is intentionally not counted
  } finally {
    await raf.close();
  }
}

/// The batch audio names in [dirPath], listed and filtered off the UI isolate: a
/// retained native folder grows with every cut (M8b: per-entry path parsing hung the UI).
Future<List<String>> _listBatchFileNames(String dirPath) => offUiIsolate(
    () => [
          // omi-perf-allow: sync-file-io -- runs on the offUiIsolate worker, never the UI isolate
          for (final entry in Directory(dirPath).listSync(followLinks: false))
            if (entry is File) entry.path.substring(entry.path.lastIndexOf('/') + 1),
        ].where((name) => name.startsWith('audio_omibatch')).toList(),
    size: 1,
    threshold: 0,
    debugName: 'nativeIntakeList');

Future<Map<String, String>> _decodeLegacyMap(String raw) =>
    offUiIsolate(() => Map<String, String>.from(jsonDecode(raw) as Map), size: raw.length, threshold: 16 * 1024);
