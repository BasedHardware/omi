import 'live_wal_receipt.dart';
import 'wal_worker_mode.dart';
import 'native_withheld_counts.dart';
import 'orphan_dry_run_metrics.dart';
import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:math' show min;
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:path/path.dart' as path;
import 'package:crypto/crypto.dart';
import 'package:omi/backend/schema/capture_committed_event.dart';
import 'package:omi/services/wals/capture_committed_journal.dart';
import 'package:omi/services/wals/legacy_ring_receipts.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/batch_recording.dart';

import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_index_journal.dart';

part 'orphan_audio_classifier.dart';
part 'orphan_dry_run_counts.dart';
part 'recording_inventory_index_mix.dart';
part 'recording_inventory_sources.dart';

/// Internal metadata only. Paths/owners are used to correlate locally and are
/// NEVER returned by the export. No audio, titles or transcripts are read.
class RecordingInventoryRow {
  const RecordingInventoryRow({
    required this.status,
    required this.captureSeconds,
    required this.audioSeconds,
    required this.indexBytes,
    required this.disk,
    this.filePath,
    this.owner,
    this.rebase = true,
    this.onDeviceOnly = false,
    this.holdForUser = false,
  });
  final String status;
  final int? captureSeconds;
  final double? audioSeconds;
  final int indexBytes;
  final bool disk;
  final String? filePath;
  final String? owner;
  final bool rebase;
  final bool onDeviceOnly, holdForUser;
}

/// What one custody row says about who owns this phone's audio.
enum _OwnerEvidence { same, foreign, unknown }

/// `unknown` is a row with no account recorded: unstamped, or the anonymous
/// `legacy` marker. Only `foreign` names a different account.
_OwnerEvidence _ownerEvidence(String? owner, String currentOwner) {
  if (owner == null || owner.isEmpty || owner == 'legacy') return _OwnerEvidence.unknown;
  return owner == currentOwner ? _OwnerEvidence.same : _OwnerEvidence.foreign;
}

/// Whether [owner] names an account other than [currentOwner]. The census and
/// the adoption commit fence must agree, so both use this rule.
bool ownerIsAnotherAccount(String? owner, String currentOwner) =>
    _ownerEvidence(owner, currentOwner) == _OwnerEvidence.foreign;

/// Concurrent stats per batch while walking a recordings directory.
const _statConcurrency = 64;

class _Metadata {
  _Metadata(this.filePath, this.bytes, this.modifiedUs, this.changedUs);
  final String filePath;
  final int bytes, modifiedUs, changedUs;
  int get modifiedMs => modifiedUs ~/ 1000;
  int get changedMs => changedUs ~/ 1000;
}

class _SourceMetadata extends _Metadata {
  _SourceMetadata(
    super.filePath,
    super.bytes,
    super.modifiedUs,
    super.changedUs,
    this.kind,
  );
  final String kind;
}

class _Decoded {
  _Decoded(this.rows, this.error,
      {this.loaderEvents = const [], this.invalidRows = 0, this.indexMix, this.authoritative = false});
  final bool authoritative;
  final List<RecordingInventoryRow> rows;
  final _IndexMix? indexMix;
  final String? error;
  final List<Map<String, Object?>> loaderEvents;
  final int invalidRows;
}

const _statuses = {
  'inProgress',
  'miss',
  'uploaded',
  'synced',
  'corrupted',
  'outsideRecoveryWindow',
  'unsupportedAudio',
  'uploadRejected',
};

int? _integer(Object? value) => value is int ? value : null;
String? _string(Object? value) => value is String ? value : null;

int? _filenameTime(String name) {
  final token = RegExp(
    r'_(-?\d+(?:\.\d+)?)(?:_u\d{1,9})?\.bin(?:\.part|\.torn)?$',
  ).firstMatch(path.basename(name))?.group(1);
  final value = token == null ? null : double.tryParse(token);
  if (value == null || !value.isFinite) return null;
  return (value >= 100000000000 ? value / 1000 : value).floor();
}

RecordingInventoryRow _row(Map row) {
  final frames = _integer(row['total_frames']) ?? 0;
  final seconds = row['seconds'];
  final codec = _string(row['codec']) ?? '';
  final duration = frames > 0
      ? frames / (codec.contains('320') ? 50 : 100)
      : seconds is num && seconds.isFinite && seconds >= 0
          ? seconds.toDouble()
          : null;
  final reclaimed = _reclaimed(row);
  return RecordingInventoryRow(
    status: _string(row['status']) ?? 'unknown',
    captureSeconds: _integer(row['timer_start']),
    audioSeconds: duration,
    indexBytes: (_integer(row['storage_total_bytes']) ?? 0).clamp(0, 1 << 62),
    disk: row['storage'] == 'disk' && !reclaimed,
    filePath: _string(row['file_path']),
    owner: _string(row['owner_uid']),
    onDeviceOnly: !reclaimed && row['on_device_only'] != null && row['on_device_only'] != false,
    holdForUser: !reclaimed && row['hold_for_user'] != null && row['hold_for_user'] != false,
  );
}

bool _audio(String name) =>
    name.startsWith('audio_') &&
    (name.endsWith('.bin') || name.endsWith('.bin.part') || name.endsWith('.bin.torn') || name.endsWith('.wav'));

String? _reference(RecordingInventoryRow row, String documents) {
  final name = row.filePath;
  if (name == null || name.isEmpty) return null;
  return path.normalize(
    row.rebase
        ? path.join(documents, path.basename(name))
        : path.isAbsolute(name)
            ? name
            : path.join(documents, name),
  );
}

Map<String, Object?> _summarize(
  List<RecordingInventoryRow> rows,
  int phone,
  String uid,
  String documents,
  Map<String, _Metadata> audio,
  _CensusPacer? pace,
) {
  final statuses = <String, int>{}, clocks = <String, int>{}, owners = <String, int>{};
  var seconds = 0.0, bytes = 0, fileBytes = 0, missing = 0, noReference = 0, unknownDuration = 0;
  int? oldest, newest, oldestModified, newestModified;
  for (final row in rows) {
    pace?.checkpoint();
    final status = _statuses.contains(row.status) ? row.status : 'unknown';
    statuses[status] = (statuses[status] ?? 0) + 1;
    final ts = row.captureSeconds;
    final clock = ts == null
        ? 'unknown'
        : ts <= 0
            ? 'zero'
            : ts < 1704067200
                ? 'before_2024'
                : ts > phone + 86400
                    ? 'future'
                    : 'plausible';
    clocks[clock] = (clocks[clock] ?? 0) + 1;
    final owner = row.owner == null || row.owner!.isEmpty
        ? 'unstamped'
        : row.owner == 'legacy'
            ? 'legacy'
            : uid.isEmpty
                ? 'unresolved'
                : row.owner == uid
                    ? 'current'
                    : 'foreign';
    owners[owner] = (owners[owner] ?? 0) + 1;
    if (ts != null) {
      oldest = oldest == null || ts < oldest ? ts : oldest;
      newest = newest == null || ts > newest ? ts : newest;
    }
    final duration = row.audioSeconds;
    if (duration != null && duration.isFinite && duration >= 0) {
      seconds += duration;
    } else {
      unknownDuration++;
    }
    bytes += row.indexBytes;
    if (row.disk || row.filePath != null) {
      final ref = _reference(row, documents);
      if (ref == null) {
        noReference++;
        continue;
      }
      final file = audio[ref];
      if (file == null) {
        missing++;
        continue;
      }
      fileBytes += file.bytes;
      oldestModified = oldestModified == null || file.modifiedMs < oldestModified ? file.modifiedMs : oldestModified;
      newestModified = newestModified == null || file.modifiedMs > newestModified ? file.modifiedMs : newestModified;
    }
  }
  return {
    'rows': rows.length,
    'by_status': statuses,
    'by_capture_time': clocks,
    'by_owner_class': owners,
    'audio_seconds_sum': seconds,
    'unknown_duration_rows': unknownDuration,
    'index_bytes_sum': bytes,
    'existing_file_bytes_sum': fileBytes,
    'rows_with_missing_file': missing,
    'rows_without_file_reference': noReference,
    'oldest_capture_seconds': oldest,
    'newest_capture_seconds': newest,
    'oldest_file_modified_ms': oldestModified,
    'newest_file_modified_ms': newestModified,
    'oldest_creation_ms': null,
    'newest_creation_ms': null,
  };
}

/// Thrown by a paced census worker after its [RecordingCensusCancellation] fires.
/// A cancelled census returns nothing: no partial walk can become custody proof.
class RecordingCensusCancelled implements Exception {
  const RecordingCensusCancelled();

  @override
  String toString() => 'RecordingCensusCancelled';
}

/// Stops a paced census worker when its owner leaves the foreground, and holds
/// it while the user touches the screen. The worker paces with synchronous
/// sleeps, so it cannot receive port messages; it polls native words that both
/// isolates can read. Dispose only after the census future settles: the worker
/// reads the words only until then.
class RecordingCensusCancellation {
  RecordingCensusCancellation()
      : _flag = calloc<Int32>(),
        _holdUntil = calloc<Int64>();

  Pointer<Int32>? _flag;
  Pointer<Int64>? _holdUntil;

  bool get isCancelled => (_flag?.value ?? 0) != 0;

  void cancel() => _flag?.value = 1;

  /// Pauses the worker at its next checkpoint until [until] (wall clock). The
  /// census stats every file and allocates for each one: run alongside a
  /// scroll it competes for the disk, the CPU and the isolate group's GC. A
  /// pause only delays the census, whose result is rechecked at every commit.
  void holdUntil(DateTime until) {
    final hold = _holdUntil;
    if (hold != null && until.millisecondsSinceEpoch > hold.value) hold.value = until.millisecondsSinceEpoch;
  }

  void dispose() {
    final flag = _flag, hold = _holdUntil;
    _flag = null;
    _holdUntil = null;
    if (flag != null) calloc.free(flag);
    if (hold != null) calloc.free(hold);
  }
}

/// Longest a census worker sleeps per hold check, so cancellation stays prompt.
const _censusHoldPoll = Duration(milliseconds: 100);

/// Async metadata reads never acquire the WAL writer/custody locks. JSON decode
/// and all large correlation/aggregation run off the UI isolate. Never call the
/// production loader here: it quarantines, repairs, recovers and writes indexes.
Future<RecordingOrphanCensus> captureRecordingCensus(
    {required String documents,
    required Map<String, List<RecordingInventoryRow>> memoryBuckets,
    required int phoneSeconds,
    String currentOwner = '',
    List<String> additionalDirectories = const [],
    List<String> legacyFiles = const [],
    String legacyJobs = '',
    String corruptLegacyJobs = '',
    bool legacyPreferencesComplete = true,
    OrphanAudioFrameCache frameCache = const OrphanAudioFrameCache.empty(),
    int? freeBytes,
    bool? workerReads,
    bool bounded = const bool.fromEnvironment('OMI_BOUNDED_RECORDING_CENSUS', defaultValue: true),
    OrphanDryRunObservation? dryRunObservation,
    RecordingCensusCancellation? cancellation,
    OrphanShortPass? shortPass,
    Future<FileStat> Function(File)? statForTesting}) async {
  // Cancellation applies to the paced worker, the only census that runs long
  // enough to outlive the foreground. The unbounded path is tests/diagnostics.
  if (cancellation?.isCancelled ?? false) throw const RecordingCensusCancelled();
  final cancelAddress = bounded ? cancellation?._flag?.address : null;
  final holdAddress = bounded ? cancellation?._holdUntil?.address : null;
  final streamRows = workerReads ?? walWorkerEnabled();
  Future<RecordingOrphanCensus> scan() => _captureRecordingCensus(
      streamRows: streamRows,
      documents: documents,
      memoryBuckets: memoryBuckets,
      phoneSeconds: phoneSeconds,
      currentOwner: currentOwner,
      additionalDirectories: additionalDirectories,
      legacyFiles: legacyFiles,
      legacyJobs: legacyJobs,
      corruptLegacyJobs: corruptLegacyJobs,
      legacyPreferencesComplete: legacyPreferencesComplete,
      frameCache: frameCache,
      freeBytes: freeBytes,
      statForTesting: statForTesting,
      dryRunObservation: dryRunObservation,
      shortPass: shortPass,
      pace: bounded ? _CensusPacer(cancelAddress: cancelAddress, holdAddress: holdAddress) : null);
  if (!bounded) return scan();
  // One private worker owns the directory stream, metadata and frame scratch.
  // Isolate.run transfers the final result when the worker exits.
  return Isolate.run(scan, debugName: 'recording_census');
}

class _CensusPacer {
  _CensusPacer({int? cancelAddress, int? holdAddress})
      : _cancel = cancelAddress == null ? null : Pointer<Int32>.fromAddress(cancelAddress),
        _hold = holdAddress == null ? null : Pointer<Int64>.fromAddress(holdAddress);

  final _active = Stopwatch()..start();

  /// Time spent waiting for the user to leave the screen alone.
  final _heldFor = Stopwatch();
  final Pointer<Int32>? _cancel;
  final Pointer<Int64>? _hold;

  /// How long until the owner's hold lapses (zero when not held).
  Duration _held() {
    final hold = _hold;
    if (hold == null) return Duration.zero;
    final left = hold.value - DateTime.now().millisecondsSinceEpoch;
    if (left <= 0) return Duration.zero;
    return Duration(milliseconds: min(left, _censusHoldPoll.inMilliseconds));
  }

  /// Every phase (walk, decode, classify, allocation probe) passes through a
  /// checkpoint, so a backgrounded owner stops the worker within one interval.
  void throwIfCancelled() {
    final cancel = _cancel;
    if (cancel != null && cancel.value != 0) throw const RecordingCensusCancelled();
  }

  // Reserve three idle intervals per active interval: 64 parallel stats and
  // concurrent GC can consume more than one core during the active interval.
  // Include I/O waits in the active time for a conservative duty cycle.
  // sleep only runs on the private census worker, never the caller's isolate.
  void checkpoint() {
    throwIfCancelled();
    for (var wait = _held(); wait > Duration.zero; wait = _held()) {
      _heldFor.start();
      sleep(wait);
      throwIfCancelled();
      _active.reset();
    }
    _heldFor.stop();
    if (_active.elapsedMilliseconds < 8) return;
    sleep(_active.elapsed * 3);
    _active.reset();
    throwIfCancelled();
  }

  Future<void> yieldBatch() async {
    throwIfCancelled();
    await Future<void>.delayed(_active.elapsed * 3);
    for (var wait = _held(); wait > Duration.zero; wait = _held()) {
      await Future<void>.delayed(wait);
      throwIfCancelled();
    }
    _active.reset();
    throwIfCancelled();
  }
}

Future<RecordingOrphanCensus> _captureRecordingCensus(
    {required String documents,
    required Map<String, List<RecordingInventoryRow>> memoryBuckets,
    required int phoneSeconds,
    String currentOwner = '',
    List<String> additionalDirectories = const [],
    List<String> legacyFiles = const [],
    String legacyJobs = '',
    String corruptLegacyJobs = '',
    bool legacyPreferencesComplete = true,
    OrphanAudioFrameCache frameCache = const OrphanAudioFrameCache.empty(),
    int? freeBytes,
    required bool streamRows,
    required _CensusPacer? pace,
    OrphanDryRunObservation? dryRunObservation,
    OrphanShortPass? shortPass,
    Future<FileStat> Function(File)? statForTesting}) async {
  Future<T> compute<T>(T Function() work,
      {required int size, required int threshold, required String debugName}) async {
    if (pace == null) return offUiIsolate(work, size: size, threshold: threshold, debugName: debugName);
    final result = work();
    pace.checkpoint();
    return result;
  }

  final audit = const bool.fromEnvironment('OMI_ORPHAN_RECLAIM_DRY_RUN', defaultValue: true) &&
      dryRunObservation != null &&
      pace != null;
  final cpuStart = audit ? dryRunProcessCpuUs() : null;
  final timer = audit ? (Stopwatch()..start()) : null;
  final started = DateTime.now().millisecondsSinceEpoch;
  final roots = {
    path.normalize(documents),
    ...additionalDirectories.where((p) => p.isNotEmpty).map(path.normalize),
  }.toList();
  final audio = <String, _Metadata>{}, metadata = <_SourceMetadata>[];
  final receiptReferences = <String>{};
  final receiptOwners = <String, _OwnerEvidence>{};
  final directoryErrors = <int>[];
  final sourceDirectories = <String, FileStat>{};
  var statErrors = 0, linksSkipped = 0, receiptScanErrors = 0;
  var receiptScanTruncated = false;

  // A new entry can have the same FileStat millisecond as the last change,
  // including a coarse Android kernel tick. Age the stamp BEFORE listing.
  // Never replace the pre-walk stamp with one sampled after the listing.
  Future<void> stamp(Directory directory) async {
    const tick = Duration(milliseconds: 20);
    for (var attempt = 0;; attempt++) {
      final stat = await directory.stat();
      if (stat.type != FileSystemEntityType.directory) throw const FileSystemException('Missing directory');
      // A short pass checks each file it returns, not the directories.
      if (shortPass != null || DateTime.now().difference(stat.modified) > tick) {
        sourceDirectories[directory.path] = stat;
        return;
      }
      if (attempt == 3) throw const FileSystemException('Directory still changing');
      await Future<void>.delayed(tick);
      pace?.throwIfCancelled();
    }
  }

  const ringSources = {
    'pendant_ring_custody': 'ring_custody',
    'pendant_ring_custody.quarantine': 'ring_quarantine',
  };
  for (var i = 0; i < roots.length; i++) {
    final files = <File>[];
    Future<void> reduce(List<File> batch) async {
      final stats = await Future.wait(
        batch.map(
          (f) => (statForTesting?.call(f) ?? f.stat()).then<FileStat?>(
            (s) => s,
            onError: (_) => null,
          ),
        ),
      );
      for (var j = 0; j < batch.length; j++) {
        final entry = batch[j], stat = stats[j];
        if (stat == null || stat.type != FileSystemEntityType.file) {
          statErrors++;
          continue;
        }
        final name = path.basename(entry.path);
        final kind = ringSources[path.basename(path.dirname(entry.path))] ?? _kind(name);
        final key = path.normalize(entry.path);
        final modified = stat.modified.microsecondsSinceEpoch, changed = stat.changed.microsecondsSinceEpoch;
        final value = kind == null
            ? _Metadata(key, stat.size, modified, changed)
            : _SourceMetadata(key, stat.size, modified, changed, kind);
        // Stat all regular files so a referenced legacy name is not falsely
        // called missing merely because it predates today's audio prefix.
        audio[value.filePath] = value;
        if (value is _SourceMetadata) metadata.add(value);
      }
    }

    bool addToBatch(File file) {
      if (shortPass != null && _kind(path.basename(file.path)) == null && path.dirname(file.path) == roots[i]) {
        // Audio is opened later, and only the oldest lost files.
        final key = path.normalize(file.path);
        audio[key] = _Metadata(key, 0, 0, 0);
        if (audio.length % 256 == 0) pace?.checkpoint();
        return false;
      }
      files.add(file);
      return pace != null && files.length == _statConcurrency;
    }

    Future<void> drainBatch() async {
      await reduce(files);
      files.clear();
      await pace!.yieldBatch();
    }

    try {
      await stamp(Directory(roots[i]));
      await for (final entry in Directory(roots[i]).list(followLinks: false)) {
        if (entry is! File) pace?.checkpoint();
        if (entry is Link) {
          linksSkipped++;
          continue;
        }
        if (entry is File && addToBatch(entry)) await drainBatch();
        if (entry is Directory && ringSources.containsKey(path.basename(entry.path))) {
          await stamp(entry);
          await for (final receipt in entry.list(followLinks: false)) {
            if (receipt is File) {
              if (addToBatch(receipt)) await drainBatch();
            } else {
              pace?.checkpoint();
              linksSkipped++;
            }
          }
        }
      }
    } on RecordingCensusCancelled {
      rethrow;
    } catch (_) {
      directoryErrors.add(i);
    }
    for (var start = 0; start < files.length; start += _statConcurrency) {
      await reduce(
        files.sublist(start, min(start + _statConcurrency, files.length)),
      );
    }
    if (pace != null) await pace.yieldBatch();
  }
  // A receipt can reserve only a managed basename. Scan errors therefore
  // withhold authority for those names (classified receiptless), but cannot
  // hide references to ordinary audio or make unrelated census work unsafe.
  final receipts = LiveWalReceipt.directory(Directory(roots.first));
  try {
    final receiptType = await FileSystemEntity.type(
      receipts.path,
      followLinks: false,
    );
    if (receiptType == FileSystemEntityType.directory) {
      await stamp(receipts);
      var entriesSeen = 0;
      await for (final entry in receipts.list(followLinks: false)) {
        final name = path.basename(entry.path);
        if (entry is Directory && const {'staging', 'retired'}.contains(name)) continue;
        if (++entriesSeen > LiveWalReceipt.maxInventorySourceEntries) {
          // Unscanned sidecars can only belong to managed basenames, which are
          // classified receiptless and never adopted or reclaimed.
          receiptScanTruncated = true;
          break;
        }
        if (entry is! File) {
          receiptScanErrors++;
          continue;
        }
        final receiptName = name.endsWith('.json') ? name.substring(0, name.length - 5) : '';
        if (!LiveWalReceipt.isManagedBasename(receiptName)) {
          receiptScanErrors++;
          continue;
        }
        try {
          final stat = await entry.stat();
          if (stat.type != FileSystemEntityType.file) {
            receiptScanErrors++;
            continue;
          }
          metadata.add(
            _SourceMetadata(
              path.normalize(entry.path),
              stat.size,
              stat.modified.microsecondsSinceEpoch,
              stat.changed.microsecondsSinceEpoch,
              'live_receipt',
            ),
          );
        } catch (_) {
          receiptScanErrors++;
        }
      }
    } else if (receiptType != FileSystemEntityType.notFound) {
      receiptScanErrors++;
    }
  } catch (_) {
    receiptScanErrors++;
  }
  final buckets = {
    for (final e in memoryBuckets.entries) e.key: List<RecordingInventoryRow>.of(e.value),
  };
  final indexFiles = <Map<String, Object?>>[], references = <String>{};
  final loaderEvents = <Map<String, Object?>>[];
  var unreadable = 0, changed = 0, invalidRows = 0;
  _IndexMix? indexMix;
  List<RecordingInventoryRow>? sqliteRows;
  for (final meta in metadata) {
    final details = <String, Object?>{
      'kind': meta.kind,
      'bytes': meta.bytes,
      'modified_ms': meta.modifiedMs,
      'metadata_changed_ms': meta.changedMs,
    };
    _Decoded result;
    var receiptReadError = false;
    try {
      // Bound one allocation; skipped/unreadable sources prevent certainty about orphans.
      if (meta.kind == 'live_receipt') {
        final owner = meta.bytes <= LiveWalReceipt.maxInventoryReceiptBytes
            ? await LiveWalReceipt.pendingReceiptOwner(File(meta.filePath))
            : null;
        final after = await File(meta.filePath).stat();
        final unchanged = after.size == meta.bytes &&
            after.modified.microsecondsSinceEpoch == meta.modifiedUs &&
            after.changed.microsecondsSinceEpoch == meta.changedUs;
        if (owner != null && unchanged) {
          final name = path.basename(meta.filePath).replaceFirst('.json', '');
          receiptReferences.add(path.normalize(path.join(roots.first, name)));
          if (audit) {
            receiptOwners.update(name.toLowerCase(), (_) => _OwnerEvidence.unknown,
                ifAbsent: () => _ownerEvidence(owner, currentOwner));
          }
        } else {
          // An invalid/changed sidecar grants no reference authority; its
          // managed audio is independently classified receiptless and held.
          receiptReadError = true;
          receiptScanErrors++;
        }
        result = _Decoded([], null);
      } else if (meta.kind == 'ring_quarantine') {
        // A torn record may be the only reference to audio. Fence the archive
        // and withhold reclaim without interpreting any bytes as custody proof.
        result = _Decoded([], 'unresolved_quarantine');
      } else if (meta.kind == 'sqlite_companion') {
        // Stamp only. A WAL-mode commit can change just the -wal file.
        result = _Decoded([], null);
      } else if (meta.kind == 'sqlite_index') {
        // One source, two reference sets: index rows here, pendant checkpoints with the other ring custody.
        final file = meta.filePath;
        final decoded = await compute(
            () =>
                (_decodeSqlite(file, 'rows', streamRows: streamRows, pace: pace), _decodeSqlite(file, 'ring_custody')),
            size: 1,
            threshold: 0,
            debugName: 'recording_inventory_sqlite');
        if (audit && decoded.$1.authoritative && path.dirname(file) == roots.first) sqliteRows = decoded.$1.rows;
        buckets.putIfAbsent('ring_custody', () => []).addAll(decoded.$2.rows);
        result = decoded.$2.error == null ? decoded.$1 : _Decoded(decoded.$1.rows, decoded.$2.error);
      } else if (meta.bytes > 128 * 1024 * 1024) {
        result = _Decoded([], 'size_limit');
      } else {
        final bytes = await File(meta.filePath).readAsBytes();
        final name = path.basename(meta.filePath);
        // The index mix rides the daily audit only, for this install's own main index.
        final mix = audit && meta.kind == 'main_index' && path.dirname(meta.filePath) == path.normalize(documents);
        final checkpoint = pace?.checkpoint;
        result = await compute(
            () => _decode(bytes, meta.kind, name, indexMixAt: mix ? phoneSeconds : null, checkpoint: checkpoint),
            size: bytes.length,
            threshold: 0,
            debugName: 'recording_inventory_decode');
        if (result.indexMix != null) indexMix = result.indexMix;
        final after = await File(meta.filePath).stat();
        if (after.size != meta.bytes || after.modified.microsecondsSinceEpoch != meta.modifiedUs) changed++;
      }
    } on RecordingCensusCancelled {
      rethrow;
    } catch (error) {
      if (meta.kind == 'live_receipt') {
        receiptReadError = true;
        receiptScanErrors++;
        result = _Decoded([], null);
      } else {
        if (error is PathNotFoundException) changed++;
        result = _Decoded([], 'unreadable');
      }
    }
    details['read_result'] = receiptReadError ? 'invalid_receipt' : result.error ?? 'readable';
    if (result.error != null) unreadable++;
    details['rows'] = result.error == null && !receiptReadError ? result.rows.length : null;
    details['invalid_minimum_schema_rows'] = result.invalidRows;
    invalidRows += result.invalidRows;
    if (meta.kind != 'live_receipt') indexFiles.add(details);
    loaderEvents.addAll(result.loaderEvents);
    if (meta.kind != 'live_receipt') buckets.putIfAbsent(meta.kind, () => []).addAll(result.rows);
    if (meta.kind == 'capture_committed') {
      final expected = 'capture_committed_${sha256.convert(utf8.encode(currentOwner))}';
      final name = path.basename(meta.filePath).replaceFirst(RegExp(r'\.tmp$'), '');
      buckets[meta.kind]!.add(
        RecordingInventoryRow(
          status: 'unknown',
          captureSeconds: null,
          audioSeconds: null,
          indexBytes: 0,
          disk: false,
          owner: name == '$expected.json' || name == '$expected.jsonl' ? currentOwner : 'unknown-journal-owner',
        ),
      );
    }
  }
  references.addAll(receiptReferences);
  final legacy = <RecordingInventoryRow>[
    for (final file in legacyFiles)
      RecordingInventoryRow(
        status: 'unknown',
        captureSeconds: _filenameTime(file),
        audioSeconds: null,
        indexBytes: 0,
        disk: true,
        filePath: file,
        rebase: false,
      ),
  ];
  buckets['legacy_preference_files'] = legacy;
  for (final item in [
    ('legacy_jobs', legacyJobs),
    ('quarantined_legacy_jobs', corruptLegacyJobs),
  ]) {
    if (item.$2.isEmpty) continue;
    final raw = item.$2;
    final decoded = await compute(
      () {
        try {
          final value = jsonDecode(raw);
          return value is Map
              ? [
                  for (final name in value.keys.whereType<String>())
                    RecordingInventoryRow(
                      status: 'unknown',
                      captureSeconds: _filenameTime(name),
                      audioSeconds: null,
                      indexBytes: 0,
                      disk: true,
                      filePath: name,
                    ),
                ]
              : null;
        } catch (_) {
          return null;
        }
      },
      size: raw.length,
      threshold: 0,
      debugName: 'recording_inventory_legacy',
    );
    if (decoded == null) {
      unreadable++;
    } else {
      buckets[item.$1] = decoded;
    }
  }
  // All output below is constructed from counts, bounded vocabulary and times.
  // Paths, basenames, row IDs, account IDs and raw JSON never leave this function.
  final summary = await compute(
    () {
      final summaries = <String, Object?>{};
      var unresolvedReferences = 0;
      const allowedBuckets = {
        'active',
        'retired',
        'foreign',
        'main_index',
        'backup_index',
        'temporary_index',
        'quarantine_index',
        'index_journal',
        'batch_journal',
        'ownership_receipts',
        'boot_journal',
        'legacy_preference_files',
        'legacy_jobs',
        'quarantined_legacy_jobs',
        'ring_custody',
        'capture_committed',
        'sqlite_index',
      };
      for (final entry in buckets.entries) {
        if (!allowedBuckets.contains(entry.key)) continue;
        final summary = _summarize(
          entry.value,
          phoneSeconds,
          currentOwner,
          documents,
          audio,
          pace,
        );
        final sources = indexFiles.where((f) => f['kind'] == entry.key);
        summary['readable_source_files'] = sources.where((f) => f['read_result'] == 'readable').length;
        summary['unreadable_source_files'] = sources.where((f) => f['read_result'] != 'readable').length;
        summaries[entry.key] = summary;
        unresolvedReferences += summary['rows_without_file_reference']! as int;
        if (entry.key == 'boot_journal' || entry.key == 'capture_committed') continue;
        for (final row in entry.value) {
          final ref = _reference(row, documents);
          if (ref != null) references.add(ref);
        }
      }
      loaderEvents.sort(
        (a, b) => ((a['at_ms'] as int?) ?? 0).compareTo((b['at_ms'] as int?) ?? 0),
      );
      final directories = <Map<String, Object?>>[];
      for (var i = 0; i < roots.length; i++) {
        int regular = 0, count = 0, bytes = 0, working = 0, orphanCount = 0, orphanBytes = 0;
        int? oldest, newest, oldestOrphan, newestOrphan;
        for (final file in audio.values) {
          pace?.checkpoint();
          if (path.dirname(file.filePath) != roots[i]) continue;
          regular++;
          if (!_audio(path.basename(file.filePath))) continue;
          count++;
          bytes += file.bytes;
          final ms = file.modifiedMs;
          if (oldest == null || ms < oldest) oldest = ms;
          if (newest == null || ms > newest) newest = ms;
          if (file.filePath.endsWith('.part') || file.filePath.endsWith('.torn')) working++;
          if (references.contains(file.filePath)) continue;
          orphanCount++;
          orphanBytes += file.bytes;
          if (oldestOrphan == null || ms < oldestOrphan) oldestOrphan = ms;
          if (newestOrphan == null || ms > newestOrphan) newestOrphan = ms;
        }
        directories.add({
          'kind': i == 0 ? 'documents' : 'configured_native',
          'readable': !directoryErrors.contains(i),
          'regular_files_seen': regular,
          'audio_files': count,
          'audio_bytes': bytes,
          'working_audio_files': working,
          'referenced_audio_files': count - orphanCount,
          'unreferenced_audio_files': orphanCount,
          'unreferenced_audio_bytes': orphanBytes,
          'oldest_unreferenced_modified_ms': oldestOrphan,
          'newest_unreferenced_modified_ms': newestOrphan,
          'oldest_file_modified_ms': oldest,
          'newest_file_modified_ms': newest,
          'oldest_creation_ms': null,
          'newest_creation_ms': null,
        });
      }
      return <String, Object?>{
        'schema_version': 1,
        'started_at_ms': started,
        'completed_at_ms': DateTime.now().millisecondsSinceEpoch,
        'snapshot_consistency': 'best_effort_no_writer_lock',
        'memory_snapshot_available': memoryBuckets.containsKey('active'),
        'capture_time_reference_seconds': phoneSeconds,
        'capture_time_reference_plausible': phoneSeconds >= 1704067200 && phoneSeconds <= 0x7fffffff,
        'capture_time_future_tolerance_seconds': 86400,
        'buckets': summaries,
        'index_files': indexFiles,
        'directories': directories,
        'unreadable_metadata_files': unreadable,
        'invalid_minimum_schema_rows': invalidRows,
        'rows_without_file_reference': unresolvedReferences,
        'metadata_changed_during_read': changed,
        'file_stat_errors': statErrors,
        'symlinks_skipped': linksSkipped,
        'orphan_scope': 'unreferenced_by_readable_indexes_journals_preferences_and_memory_snapshot',
        'audio_file_scope': 'audio_prefix_bin_part_torn_and_wav',
        'local_only_history': buckets.values.expand((rows) => rows).any((r) => r.onDeviceOnly || r.holdForUser),
        'legacy_preferences_complete': legacyPreferencesComplete,
        'receipt_scan_errors': receiptScanErrors,
        'receipt_scan_truncated': receiptScanTruncated,
        'orphan_census_complete': legacyPreferencesComplete &&
            unreadable == 0 &&
            invalidRows == 0 &&
            unresolvedReferences == 0 &&
            changed == 0 &&
            statErrors == 0 &&
            linksSkipped == 0 &&
            directoryErrors.isEmpty,
        'missing_file_scope': 'not_observed_as_regular_file_in_scanned_directories',
        'unique_missing_file_references': references.where((ref) => !audio.containsKey(ref)).length,
        'creation_time_availability': 'not_recorded_in_wal_schema_or_portable_dart_filestat',
        'free_disk_bytes': freeBytes,
        'last_recorded_loader_or_recovery': loaderEvents.isEmpty ? null : loaderEvents.last,
        'recorded_loader_events':
            loaderEvents.length > 24 ? loaderEvents.sublist(loaderEvents.length - 24) : loaderEvents,
        'totals_note': 'bucket_rows_and_durations_can_overlap_backups_and_duplicate_audio',
      };
    },
    size: audio.length + buckets.values.fold<int>(0, (n, r) => n + r.length),
    threshold: 0,
    debugName: 'recording_inventory_summary',
  );
  // Keep local identities separate from the aggregate export. Isolate closures
  // receive immutable snapshots, never the ledger or its capture queue.
  final allReferences = <String>{
    ...receiptReferences,
    for (final entry in buckets.entries)
      if (entry.key != 'boot_journal' && entry.key != 'capture_committed')
        for (final row in entry.value)
          if (_reference(row, documents) case final ref?) ref,
  };
  // Ownerless rows (legacy preferences/jobs, pre-upgrade index rows, anonymous
  // capture) are no evidence either way; only a different account's trace
  // blocks adoption (David, 2026-12-09, SCA-7373).
  final ownerBuckets = buckets.entries.where((e) => e.key != 'boot_journal');
  final singleOwner = currentOwner.isNotEmpty &&
      ownerBuckets.expand((e) => e.value).every((r) => !ownerIsAnotherAccount(r.owner, currentOwner)) &&
      buckets.entries
          .where((e) => const {
                'active',
                'retired',
                'foreign',
                'main_index',
                'backup_index',
                'temporary_index',
                'quarantine_index',
                'index_journal',
                'sqlite_index'
              }.contains(e.key))
          .expand((e) => e.value)
          .any((r) => _ownerEvidence(r.owner, currentOwner) == _OwnerEvidence.same);
  final complete = summary['orphan_census_complete'] == true;
  // A reference that differs only in case (or directory alias) can name the same file on
  // case-insensitive storage. Reserve by case-folded basename so such a file is never an orphan.
  final referencedNames = {
    for (final r in allReferences) path.basename(r).toLowerCase(),
  };
  final unreferenced = audio.values.where((m) {
    pace?.checkpoint();
    final name = path.basename(m.filePath);
    return _audio(name) && !allReferences.contains(m.filePath) && !referencedNames.contains(name.toLowerCase());
  });
  if (shortPass != null) {
    final oldest = await _oldestOrphans(
        complete && singleOwner ? unreferenced : const [], shortPass, roots.first, phoneSeconds, frameCache, pace,
        statForTesting: statForTesting);
    summary['orphan_classification'] = orphanClassificationSummary(oldest.files, phoneSeconds);
    return RecordingOrphanCensus(
        summary, oldest.files, sourceDirectories, metadata, currentOwner, const OrphanAudioFrameCache.empty(),
        shortPass: oldest);
  }
  final candidates = pace == null ? unreferenced.toList() : unreferenced;
  final classified = await compute(
    () => _classifyOrphans(
      candidates,
      phoneSeconds,
      singleOwner && complete,
      frameCache,
      pace,
    ),
    size: audio.length,
    threshold: 0,
    debugName: 'orphan_audio_classifier',
  );
  summary['orphan_classification'] = {
    ...orphanClassificationSummary(
      classified.files,
      phoneSeconds,
      checkpoint: pace?.checkpoint,
      receiptlessManagedCount: classified.receiptlessManagedCount,
      receiptlessManagedBytes: classified.receiptlessManagedBytes,
    ),
    'frame_files_read': classified.reads,
    'frame_cache_hits': classified.hits,
  };
  // Audio only a quarantined index names: the loader set that index aside, so no recording row
  // lists the file, while its reference above keeps the file from adoption and reclaim. Listed for
  // the read-only export alone; nothing above changes because of it.
  final liveReferences = <String>{
    ...receiptReferences,
    for (final entry in buckets.entries)
      if (!const {'boot_journal', 'capture_committed', 'quarantine_index'}.contains(entry.key))
        for (final row in entry.value)
          if (_reference(row, documents) case final ref?) ref,
  };
  final liveNames = {for (final r in liveReferences) path.basename(r).toLowerCase()};
  final quarantinedOwners = <String, _OwnerEvidence>{};
  for (final row in buckets['quarantine_index'] ?? const <RecordingInventoryRow>[]) {
    pace?.checkpoint();
    final ref = _reference(row, documents);
    if (ref == null || !audio.containsKey(ref) || !_audio(path.basename(ref))) continue;
    if (liveReferences.contains(ref) || liveNames.contains(path.basename(ref).toLowerCase())) continue;
    // Another account's row wins; then one naming the signed-in account.
    final evidence = {quarantinedOwners[ref], _ownerEvidence(row.owner, currentOwner)};
    quarantinedOwners[ref] = evidence.contains(_OwnerEvidence.foreign)
        ? _OwnerEvidence.foreign
        : evidence.contains(_OwnerEvidence.same)
            ? _OwnerEvidence.same
            : _OwnerEvidence.unknown;
  }
  final census = RecordingOrphanCensus(
      summary, classified.files, sourceDirectories, metadata, currentOwner, classified.cache,
      quarantinedIndexAudio: [
        for (final entry in quarantinedOwners.entries)
          QuarantinedIndexAudio(entry.key, audio[entry.key]!.bytes,
              namesAnotherAccount: entry.value == _OwnerEvidence.foreign,
              namesThisAccount: entry.value == _OwnerEvidence.same),
      ]);
  if (audit) {
    try {
      final journalReadable = await _dryRunJournalReadable(documents);
      final report = withAllocationProbe((probe) => _dryRunCounts(census, audio, journalReadable, dryRunObservation,
          probe, pace.checkpoint, roots.first, sqliteRows, buckets.values, receiptOwners));
      try {
        report['wal_index_mix'] = indexMix?.json(audio, documents);
      } catch (_) {/* Losing the mix must not lose the dry-run report. */}
      final end = dryRunProcessCpuUs();
      report['census_process_cpu_seconds'] =
          cpuStart != null && end != null && end >= cpuStart ? (end - cpuStart) / 1000000 : null;
      report['census_wall_ms'] = timer!.elapsedMilliseconds;
      census._dryRun = report;
    } on RecordingCensusCancelled {
      rethrow;
    } catch (_) {/* Optional measurement must never abort the custody census. */}
  }
  // A cancellation swallowed by a fail-soft branch above still discards the census.
  pace?.throwIfCancelled();
  return census;
}

/// Aggregate-only diagnostics. Local paths/owners in the census never escape.
Future<Map<String, Object?>> captureRecordingInventory({
  required String documents,
  required Map<String, List<RecordingInventoryRow>> memoryBuckets,
  required int phoneSeconds,
  String currentOwner = '',
  List<String> additionalDirectories = const [],
  List<String> legacyFiles = const [],
  String legacyJobs = '',
  String corruptLegacyJobs = '',
  bool legacyPreferencesComplete = true,
  OrphanAudioFrameCache frameCache = const OrphanAudioFrameCache.empty(),
  int? freeBytes,
}) async =>
    (await captureRecordingCensus(
      documents: documents,
      memoryBuckets: memoryBuckets,
      phoneSeconds: phoneSeconds,
      currentOwner: currentOwner,
      additionalDirectories: additionalDirectories,
      legacyFiles: legacyFiles,
      legacyJobs: legacyJobs,
      corruptLegacyJobs: corruptLegacyJobs,
      legacyPreferencesComplete: legacyPreferencesComplete,
      frameCache: frameCache,
      freeBytes: freeBytes,
    ))
        .summary
      ..['native_withheld'] = NativeWithheldCounts.snapshot;
