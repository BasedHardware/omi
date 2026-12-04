// SCA-6839: writes repaired copies of CV1 legacy-ring WALs that the server
// refused as undecodable. Originals are never opened for write, renamed or
// deleted; they keep their refusal state and stay user-clearable.
part of 'local_wal_sync.dart';

/// Marker beside the WAL index. Groups are recorded before any output is
/// written, so a crash can lose part of one repair but never write it twice.
const cv1WalRepairMarkerFile = 'cv1_wal_repair_v1.json';

/// Files of one read are written seconds apart; a longer gap is another read.
const cv1RepairReadGap = Duration(minutes: 5);

final _cv1RepairInFlight = Expando<bool>('cv1WalRepair');

class Cv1WalRepairReport {
  int candidates = 0, groups = 0, originals = 0, skipped = 0, deferred = 0, resumed = 0;
  int originalFrames = 0, scannedBytes = 0, recoveredFrames = 0, anchors = 0, outputs = 0, outputFrames = 0;
  int failed = 0;

  Map<String, Object?> toFields() => {
        'candidates': candidates,
        'groups': groups,
        'originals': originals,
        'skipped': skipped,
        'deferred': deferred,
        'resumed': resumed,
        'original_frames': originalFrames,
        'scanned_bytes': scannedBytes,
        'recovered_frames': recoveredFrames,
        'anchors': anchors,
        'outputs': outputs,
        'output_frames': outputFrames,
        'failed': failed,
      };
}

/// A refused WAL that a legacy ring read could have written. Content decides
/// the rest: only files holding a frame that is not CV1 Opus are repaired.
bool cv1RepairCandidate(Wal wal) =>
    wal.status == WalStatus.uploadRejected &&
    wal.uploadRejectionReason == WalUploadRejection.serverRefused &&
    wal.uploadRejectionStatusCode == 400 &&
    wal.storage == WalStorage.disk &&
    wal.originalStorage == WalStorage.sdcard &&
    wal.codec == BleAudioCodec.opusFS320 &&
    wal.downloadRingId == null &&
    !wal.onDeviceOnly &&
    !wal.holdForUser &&
    !wal.playbackCopy &&
    (wal.filePath?.isNotEmpty ?? false);

List<List<int>> _cv1WalFrames(Uint8List data) {
  final frames = <List<int>>[];
  final view = ByteData.sublistView(data);
  var offset = 0;
  while (offset + 4 <= data.length) {
    final length = view.getUint32(offset, Endian.little);
    if (offset + 4 + length > data.length) break;
    frames.add(Uint8List.sublistView(data, offset + 4, offset + 4 + length));
    offset += 4 + length;
  }
  return frames;
}

class _Cv1RepairMarker {
  _Cv1RepairMarker(this.file, this.groups);
  final File file;
  final List<Map<String, dynamic>> groups;

  static Future<_Cv1RepairMarker> load(Directory dir) async {
    final file = File('${dir.path}/$cv1WalRepairMarkerFile');
    var groups = <Map<String, dynamic>>[];
    if (await file.exists()) {
      final decoded = jsonDecode(await file.readAsString());
      if (decoded is! Map || decoded['v'] != 1 || decoded['groups'] is! List) {
        throw StateError('cv1 repair marker unreadable');
      }
      groups = [for (final g in decoded['groups'] as List) Map<String, dynamic>.from(g as Map)];
    }
    return _Cv1RepairMarker(file, groups);
  }

  Set<String> get claimed => {
        for (final g in groups)
          for (final o in g['originals'] as List) o as String
      };

  Future<void> save() async {
    final tmp = File('${file.path}.tmp');
    await tmp.writeAsString(jsonEncode({'v': 1, 'groups': groups}), flush: true);
    await tmp.rename(file.path);
  }
}

extension Cv1WalRepair on LocalWalSyncImpl {
  /// One pass over refused WALs. Returns null when there was nothing to do.
  /// Never throws: a failure is logged and the originals are untouched.
  Future<Cv1WalRepairReport?> repairRefusedLegacyRingWals({Cv1FrameDecoder? decode}) async {
    if (!Cv1WalRepairGate.enabled || _cv1RepairInFlight[this] == true) return null;
    final generation = _sessionGeneration;
    final candidates = _wals.where(cv1RepairCandidate).toList();
    if (candidates.isEmpty) return null;
    _cv1RepairInFlight[this] = true;
    final report = Cv1WalRepairReport()..candidates = candidates.length;
    try {
      await _cv1Repair(candidates, generation, report, decode);
    } catch (e) {
      report.failed++;
      Logger.debug('LocalWalSync: cv1 repair failed: $e');
    } finally {
      _cv1RepairInFlight[this] = null;
    }
    if (report.groups + report.skipped + report.deferred + report.resumed + report.failed > 0) {
      DebugLogManager.logEvent('cv1_wal_repair', report.toFields());
    }
    return report;
  }

  Future<void> _cv1Repair(
      List<Wal> candidates, int generation, Cv1WalRepairReport report, Cv1FrameDecoder? decode) async {
    final dir = await getApplicationDocumentsDirectory();
    final marker = await _Cv1RepairMarker.load(dir);

    // Resume a group whose outputs were interrupted cleanly (see _cv1WriteGroup).
    for (final group in marker.groups.where((g) => g['state'] == 'started').toList()) {
      final originals = [for (final o in group['originals'] as List) o as String];
      final wals = [for (final path in originals) ..._wals.where((w) => w.filePath == path)];
      if (wals.length != originals.length) {
        group['state'] = 'abandoned';
        await marker.save();
        continue;
      }
      report.resumed++;
      await _cv1RepairGroup(wals, group, marker, generation, report, decode);
      if (!_isCurrent(generation)) return;
    }

    final claimed = marker.claimed;
    final open = candidates.where((w) => !claimed.contains(w.filePath)).toList();
    if (open.isEmpty) return;
    final modified = <Wal, DateTime>{};
    for (final wal in open) {
      final path = await Wal.getFilePath(wal.filePath);
      if (path == null || !await File(path).exists()) continue;
      modified[wal] = (await File(path).stat()).modified;
    }

    // Index order is read order: chunks are appended as they are persisted and
    // the index is never sorted. Group consecutive same-device files.
    final groups = <List<Wal>>[];
    for (final wal in _wals) {
      final at = modified[wal];
      if (at == null) continue;
      final last = groups.isEmpty ? null : groups.last.last;
      if (last != null && last.device == wal.device && at.difference(modified[last]!).abs() <= cv1RepairReadGap) {
        groups.last.add(wal);
      } else {
        groups.add([wal]);
      }
    }

    for (final group in groups) {
      if (!_isCurrent(generation) || !Cv1WalRepairGate.enabled) return;
      if (await _cv1VerdictPending(group, modified)) {
        report.deferred++;
        continue;
      }
      final entry = <String, dynamic>{
        'originals': [for (final w in group) w.filePath],
        'now': _now().millisecondsSinceEpoch ~/ 1000,
        'state': 'started',
        'next': 0,
      };
      await _cv1RepairGroup(group, entry, marker, generation, report, decode, isNew: true);
    }
  }

  /// A same-device WAL of the same read still waiting for its upload verdict
  /// would land in a later, separate group; wait for it instead.
  Future<bool> _cv1VerdictPending(List<Wal> group, Map<Wal, DateTime> modified) async {
    final first = _wals.indexOf(group.first);
    final last = modified[group.last]!;
    for (final wal in _wals.skip(first)) {
      if (wal.device != group.first.device ||
          wal.originalStorage != WalStorage.sdcard ||
          wal.status != WalStatus.miss ||
          wal.onDeviceOnly ||
          wal.holdForUser) {
        continue;
      }
      final path = await Wal.getFilePath(wal.filePath);
      if (path == null || !await File(path).exists()) continue;
      if ((await File(path).stat()).modified.difference(last) <= cv1RepairReadGap) return true;
    }
    return false;
  }

  Future<void> _cv1RepairGroup(List<Wal> group, Map<String, dynamic> entry, _Cv1RepairMarker marker, int generation,
      Cv1WalRepairReport report, Cv1FrameDecoder? decode,
      {bool isNew = false}) async {
    final read = <List<List<int>>>[];
    final foreign = <bool>[];
    for (final wal in group) {
      final path = await Wal.getFilePath(wal.filePath);
      final frames = path == null ? <List<int>>[] : _cv1WalFrames(await File(path).readAsBytes());
      read.add(frames);
      foreign.add(frames.any(cv1FrameIsForeign));
    }
    if (!_isCurrent(generation)) return;
    // Every refused file of the group is rebuilt: a file with a valid prefix
    // was refused whole, and the scan recovers that prefix as well.
    if (!foreign.contains(true)) {
      report.skipped += group.length;
      entry['state'] = 'skipped';
      if (isNew) marker.groups.add(entry);
      await marker.save();
      return;
    }
    final scan = await cv1RepairScan(read, nowSeconds: entry['now'] as int, decode: decode);
    if (!_isCurrent(generation)) return;
    report
      ..groups += 1
      ..originals += group.length
      ..originalFrames += read.fold<int>(0, (a, f) => a + f.length);
    final chunks = scan == null ? const <Cv1RepairChunk>[] : cv1RepairChunks(scan.frames);
    if (scan != null) {
      report
        ..scannedBytes += scan.scannedBytes
        ..recoveredFrames += scan.frames.length
        ..anchors += scan.anchors;
    }
    entry['chunks'] = chunks.length;
    if (isNew) marker.groups.add(entry);
    if (chunks.isEmpty) entry['state'] = 'done';
    await marker.save();
    if (chunks.isEmpty) return;
    await _cv1WriteGroup(group.first, chunks, entry, marker, generation, report);
  }

  /// Writes chunk k only after the marker already says k is taken. A failure
  /// that left no file (storage admission refused) hands k back for the next
  /// drain; one that left a file keeps it taken, and orphan recovery owns that
  /// file. So a chunk is written at most once.
  Future<void> _cv1WriteGroup(Wal source, List<Cv1RepairChunk> chunks, Map<String, dynamic> entry,
      _Cv1RepairMarker marker, int generation, Cv1WalRepairReport report) async {
    final dir = await getApplicationDocumentsDirectory();
    for (var k = entry['next'] as int; k < chunks.length; k++) {
      if (!_isCurrent(generation)) return;
      final chunk = chunks[k];
      final clockRun = chunk.timerStart > 0 ? null : Wal.newClockRun();
      final canonical = source.getFileNameByTimeStarts(chunk.timerStart, clockRun: clockRun) as String;
      var attempt = 0;
      String? used;
      String nextName() {
        final name = attempt == 0 ? canonical : _cv1CollisionName(canonical, attempt);
        attempt++;
        return used = name;
      }

      entry['next'] = k + 1;
      await marker.save();
      try {
        await persistDeviceChunk(
            source: source,
            frames: chunk.frames,
            timerStart: chunk.timerStart,
            admittedGeneration: generation,
            clockRun: clockRun,
            fileName: nextName,
            nextCollisionSequence: () => attempt,
            originalStorage: WalStorage.sdcard,
            phoneOnly: DrainedAudioCustody.phoneOnlyAtPersist());
        report
          ..outputs += 1
          ..outputFrames += chunk.frames.length;
      } catch (e) {
        report.failed++;
        final name = used;
        if (name == null || !await File('${dir.path}/$name').exists()) {
          entry['next'] = k;
          await marker.save();
        }
        Logger.debug('LocalWalSync: cv1 repair chunk $k not written: $e');
        return;
      }
    }
    entry['state'] = 'done';
    await marker.save();
  }
}

String _cv1CollisionName(String canonical, int nonce) {
  final dot = canonical.lastIndexOf('.');
  final stem = dot > 0 ? canonical.substring(0, dot) : canonical;
  final ext = dot > 0 ? canonical.substring(dot) : '';
  final separator = stem.lastIndexOf('_');
  return '${deviceClockCollisionPrefix(stem.substring(0, separator), nonce)}_${stem.substring(separator + 1)}$ext';
}
