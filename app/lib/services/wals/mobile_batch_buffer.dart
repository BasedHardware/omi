import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;

import 'dart:io';
import 'dart:typed_data';

import 'package:uuid/uuid.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/batch_ring_proof.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/native_batch_file_lock.dart';
import 'package:omi/services/wals/native_custody_envelope.dart';
import 'package:omi/utils/hot_path.dart';
import 'package:omi/utils/off_ui_isolate.dart';

/// A recoverable append journal in the EXISTING WAL wire format. All captured
/// frames, including silence, are written before routing can suppress live send.
/// A sidecar precedes the first write; restart scans it even if the WAL index
/// update was interrupted. Sealed files use the normal sync/retry/job pipeline.
typedef _BatchUsage = ({
  int files,
  int bytes,
  int publishedFiles,
  int publishedBytes,
});

class MobileBatchBuffer {
  MobileBatchBuffer({
    required this.directory,
    required this.publish,
    this.onSealed,
    this.onPublishFailed,
    this.maxBytes = 256 * 1024 * 1024,
    this.maxFiles = 4096,
    this.rescanMinInterval = defaultRescanMinInterval,
    this.pendingPublishedUsage,
    DateTime Function()? now,
    RandomAccessFile Function(File)? openWriter,
    Stream<List<int>> Function(File, [int? start, int? end])? openRead,
  })  : _now = now ?? DateTime.now,
        _openWriter = openWriter ?? _openAppend,
        _openRead = openRead ?? _read;

  static RandomAccessFile _openAppend(File file) => file.openSync(mode: FileMode.append);
  static Stream<List<int>> _read(File file, [int? start, int? end]) => file.openRead(start, end);

  static const defaultMaxFileSeconds = 60;
  static const defaultRescanMinInterval = Duration(minutes: 2);

  /// Longest file this buffer writes before sealing it. Applies from the next
  /// frame, so an open file longer than a newly lowered cap seals at once.
  int get maxFileSeconds => _maxFileSeconds;
  int _maxFileSeconds = defaultMaxFileSeconds;
  set maxFileSeconds(int seconds) {
    if (seconds > 0 && seconds <= defaultMaxFileSeconds) _maxFileSeconds = seconds;
  }

  /// [maxFiles] counts files at the default length. A shorter cap writes
  /// proportionally more files for the same audio, so the limit scales with it
  /// and the buffer admits the same span of capture either way.
  int get _fileLimit => maxFiles * defaultMaxFileSeconds ~/ _maxFileSeconds;

  // One process-wide revision also covers observers recreated for the same
  // directory. It invalidates disk snapshots, never supplies custody proof.
  static int _journalRevision = 0;

  /// Documents enumerations for retained usage, on any isolate (SCA-9455 locked-minute budget).
  @visibleForTesting
  static int usageScansForTesting = 0;
  static int get journalRevision => _journalRevision;

  final Directory directory;
  final Future<void> Function(Wal) publish;
  final void Function(Wal)? onSealed;
  final void Function(Wal)? onPublishFailed;
  final int maxBytes;
  final int maxFiles;
  final Duration rescanMinInterval;

  /// Published batch audio the server has not yet acknowledged, read from the WAL index (production).
  /// The budget bounds unacknowledged audio only: a synced copy the user's retention keeps on the phone
  /// is not this buffer's to count (SCA-9445: a heavy user's 30-day copies held it at budget forever,
  /// refusing every frame and rescanning Documents on the UI isolate every 2 min). Null, or a null
  /// answer, counts every published batch file on disk, as before.
  final ({int files, int bytes})? Function()? pendingPublishedUsage;
  static const _pendingPublishedTtl = Duration(seconds: 10);
  ({int files, int bytes})? _pendingPublished;
  DateTime? _pendingPublishedAt;
  final DateTime Function() _now;
  final RandomAccessFile Function(File) _openWriter;
  final Stream<List<int>> Function(File, [int? start, int? end]) _openRead;
  RandomAccessFile? _writer;
  Wal? _wal;
  File? _journal;
  BatchLiveContext? _liveContext;
  // Unpublished batch audio (a journal still names it) and torn originals.
  int _bytes = 0;
  int _chunkFrames = 0;
  int _files = 0;
  // Published batch files on disk, measured by the last scan plus this buffer's own publications.
  int _publishedFiles = 0;
  int _publishedBytes = 0;

  ({int files, int bytes}) get _published => _publishedAt(_now());

  /// [now]: the caller's clock reading; append passes its own, so admitting a frame reads no clock.
  ({int files, int bytes}) _publishedAt(DateTime now) {
    final read = pendingPublishedUsage;
    if (read != null) {
      final at = _pendingPublishedAt;
      if (at == null || now.isBefore(at) || now.difference(at) >= _pendingPublishedTtl) {
        try {
          _pendingPublished = read();
        } catch (_) {
          _pendingPublished = null;
        }
        _pendingPublishedAt = now;
      }
      final pending = _pendingPublished;
      if (pending != null) return pending;
    }
    return (files: _publishedFiles, bytes: _publishedBytes);
  }

  int get _retainedFiles => _files + _published.files;
  int get _retainedBytes => _bytes + _published.bytes;
  Future<void> _pending = Future.value();
  bool failed = false;
  final _deletedOwners = <String>{};

  /// Fence new frames and queued publications before closing the active writer.
  void blockDeletedOwner(String uid) {
    if (uid.isNotEmpty) _deletedOwners.add(uid);
  }

  void allowRestoredOwner(String uid) => _deletedOwners.remove(uid);

  /// Read durable journals, including failed seals and prior processes. A
  /// recovered journal may overlap the index: over-count until acceptance,
  /// never discard evidence because an in-memory writer/list lost its WAL.
  /// Unreadable metadata counts conservatively; a directory error propagates
  /// so the reporter omits the marker instead of asserting zero. No writes.
  /// With [ownerUid], a journal that names another account is not this
  /// account's pending audio: it can never be uploaded from here, so counting
  /// it would hold the recording open forever after an account switch.
  Future<int> pendingJournalCount(
    String recordingSessionId, {
    String? ownerUid,
    DateTime? through,
    DateTime? now,
    Map<String, int> acceptedFileBytes = const {},
  }) async {
    var count = 0;
    final throughSeconds = through?.millisecondsSinceEpoch;
    final nowSeconds = (now ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
    await for (final entry in directory.list(followLinks: false)) {
      if (!entry.path.endsWith('.batch-journal')) continue;
      if (entry is! File) {
        count++; // A link or unreadable entry cannot prove absence of audio.
        continue;
      }
      final name = entry.uri.pathSegments.last;
      final audioName = name.substring(
        0,
        name.length - '.batch-journal'.length,
      );
      try {
        final acceptedBytes = acceptedFileBytes[audioName];
        // Replay can expose an open journal before its writer seals. A later
        // append is pending even if the server accepted an earlier prefix.
        if (acceptedBytes != null &&
            await File('${directory.path}/$audioName').length() == acceptedBytes &&
            !await File('${directory.path}/$audioName.torn').exists()) {
          continue;
        }
        final metadata = jsonDecode(await entry.readAsString());
        if (metadata is! Map<String, dynamic> ||
            metadata['owner_uid'] is! String ||
            (metadata['owner_uid'] as String).isEmpty ||
            metadata['timer_start'] is! int) {
          count++; // Retained evidence cannot prove this recording has nothing left.
          continue;
        }
        if (metadata['post_handoff'] == true && !metadata.containsKey('recording_session_id')) continue;
        final session = metadata['recording_session_id'];
        if (session is! String || session.isEmpty) {
          count++;
          continue;
        }
        if (session != recordingSessionId) continue;
        if (ownerUid != null && ownerUid.isNotEmpty && metadata['owner_uid'] != ownerUid) continue;
        final start = metadata['timer_start'] as int;
        if (throughSeconds == null || start <= 0 || start <= throughSeconds ~/ 1000 || start > nowSeconds) count++;
      } on FileSystemException {
        count++;
      } on FormatException {
        count++;
      }
    }
    return count;
  }

  /// Initializes retained batch usage from [directory] (Documents, which holds
  /// every WAL). Every scan runs on a worker isolate: Documents can hold tens of
  /// thousands of files, and a synchronous first scan stalled the UI for 1.8 s
  /// (SCA-9445). The lane routes no frame here before this completes, so no
  /// journal-only frame waits on it.
  ///
  /// After the initial scan, [_files] and [_bytes] are maintained incrementally
  /// as conservative upper bounds (writes increment them; external actors only
  /// delete). Later calls skip full-directory rescans while usage is below half
  /// of both budget limits or within [rescanMinInterval] of the last completed
  /// rescan, and coalesce overlapping rescans so at most one worker enumerates
  /// Documents at a time. A budget refusal refreshes inline once per
  /// [rescanMinInterval] (or once during an in-flight rescan) via
  /// [_refreshIfRefused] so skipped or throttled rescans never leave the buffer
  /// permanently stuck at budget after external deletions.
  ///
  /// In the [background] the incremental counts are an upper bound even
  /// after new writes. External deletions matter only on a real refusal,
  /// where [_refreshIfRefused] can still recover space.
  Future<void> initialize({DateTime? now, bool background = false}) async {
    final timestamp = now ?? _now();
    if (!_scanned) {
      await directory.create(recursive: true);
      final path = directory.path;
      usageScansForTesting++;
      final usage = await offUiIsolate(
        () => _retainedBatchAudioUsage(path),
        size: 1,
        threshold: 0,
        debugName: 'mobile_batch_buffer_usage',
      );
      // The lane writes nothing before this completes; an earlier direct write is on disk and counted.
      _setUsage(usage);
      _scanned = true;
      _lastRefusalRefreshAt = timestamp;
      return;
    }
    if (background) return;
    final elapsed = _lastRescanCompletedAt == null ? null : timestamp.difference(_lastRescanCompletedAt!);
    final throttled = elapsed != null && !elapsed.isNegative && elapsed < rescanMinInterval;
    if (!_nearBudgetLimit || throttled) return;
    await _runCoalescedRescan(timestamp);
  }

  bool _scanned = false;
  int _pendingRescans = 0;
  int _rescanGeneration = 0;
  DateTime? _lastRescanCompletedAt;
  DateTime? _lastRefusalRefreshAt;
  static const _maxRefusalBackoff = Duration(minutes: 30);
  // The usage the last refusal scan was started for, and how long the same usage waits before the next.
  (({int files, int bytes}), int, int)? _refusedCounts;
  Duration _refusalBackoff = Duration.zero;
  Future<void>? _activeRescan;
  Future<void>? _queuedRescan;
  DateTime? _queuedRescanTimestamp;
  // Bumped by every count change other than a worker result.
  int _usageVersion = 0;

  bool get _nearBudgetLimit => _retainedFiles * 2 >= _fileLimit || _retainedBytes * 2 >= maxBytes;

  Future<void> _runCoalescedRescan(DateTime timestamp) async {
    _pendingRescans++;
    final generation = ++_rescanGeneration;
    try {
      final active = _activeRescan ?? _queuedRescan;
      if (active == null) {
        final run = _runWorkerScan(generation, timestamp);
        _activeRescan = run;
        try {
          await run;
        } finally {
          if (identical(_activeRescan, run)) _activeRescan = null;
        }
        return;
      }
      _queuedRescanTimestamp = timestamp;
      var queued = _queuedRescan;
      if (queued == null) {
        queued = active.catchError((Object _) {}).then((_) async {
          _queuedRescan = null;
          final trailing = _runWorkerScan(
            _rescanGeneration,
            _queuedRescanTimestamp!,
          );
          _activeRescan = trailing;
          try {
            await trailing;
          } finally {
            if (identical(_activeRescan, trailing)) _activeRescan = null;
          }
        });
        _queuedRescan = queued;
      }
      await queued;
    } finally {
      _pendingRescans--;
    }
  }

  Future<void> _runWorkerScan(int generation, DateTime timestamp) async {
    await directory.create(recursive: true);
    if (generation != _rescanGeneration) return;
    final version = _usageVersion;
    final path = directory.path;
    usageScansForTesting++;
    final usage = await offUiIsolate(
      () => _retainedBatchAudioUsage(path),
      size: 1,
      threshold: 0,
      debugName: 'mobile_batch_buffer_usage',
    );
    if (generation == _rescanGeneration) {
      _lastRescanCompletedAt = timestamp;
      _lastRefusalRefreshAt = timestamp;
      if (_usageVersion == version) {
        _files = usage.files;
        _bytes = usage.bytes;
        _publishedFiles = usage.publishedFiles;
        _publishedBytes = usage.publishedBytes;
      }
    }
  }

  void _setUsage(_BatchUsage usage) {
    _files = usage.files;
    _bytes = usage.bytes;
    _publishedFiles = usage.publishedFiles;
    _publishedBytes = usage.publishedBytes;
    _usageVersion++;
  }

  /// A budget refusal once [rescanMinInterval] has elapsed since the last
  /// scan/refresh may come from counts external deletions have since shrunk:
  /// start one worker re-scan (at most once per interval), never an inline one.
  /// This frame is refused; later frames see the corrected counts.
  ///
  /// With the index's usage a scan can only lower the unpublished counts. It starts none while that usage
  /// alone fills the budget (an upload or deletion shows there within [_pendingPublishedTtl]) or while every
  /// unpublished file is this buffer's own, and waits twice as long after each scan that found the same counts. A locked phone at budget read tens of
  /// thousands of directory entries every two minutes all night for an answer that could not change.
  void _refreshIfRefused(bool Function() refused) {
    if (!_scanned || _pendingRescans > 0) return;
    // Cheap (cached usage) and false for an admitted frame, which so reads no clock.
    if (!refused()) return;
    final timestamp = _now();
    final elapsed = _lastRefusalRefreshAt == null ? null : timestamp.difference(_lastRefusalRefreshAt!);
    if (elapsed != null && !elapsed.isNegative && elapsed < rescanMinInterval) return;
    final indexed = pendingPublishedUsage == null ? null : _pendingPublished;
    if (indexed != null) {
      // Nobody else deletes the file being written or the sealed ones still being published.
      final own = _pendingSeals.length + (_wal == null ? 0 : 1);
      if (_files <= own || indexed.files >= _fileLimit || indexed.bytes >= maxBytes) return;
      final counts = (indexed, _files, _bytes);
      if (counts != _refusedCounts) {
        _refusedCounts = counts;
        _refusalBackoff = rescanMinInterval;
      } else if (elapsed != null && !elapsed.isNegative && elapsed < _refusalBackoff) {
        return;
      }
      _refusalBackoff = _refusalBackoff * 2 > _maxRefusalBackoff ? _maxRefusalBackoff : _refusalBackoff * 2;
    }
    _lastRefusalRefreshAt = timestamp;
    _pendingPublishedAt = null;
    unawaited(
      _runCoalescedRescan(timestamp).catchError((Object _) {
        // No directory, or a file deleted mid-scan: keep the counts; a later scan corrects them.
      }),
    );
  }

  /// Runs on a worker isolate only.
  static _BatchUsage _retainedBatchAudioUsage(String path) {
    var files = 0, bytes = 0, publishedFiles = 0, publishedBytes = 0;
    final prefixEnd = path.endsWith('/') ? path.length : path.length + 1;
    const journalSuffix = '.batch-journal';
    // omi-perf-allow: sync-file-io -- Worker isolate only (offUiIsolate).
    final entries = Directory(path).listSync(followLinks: false);
    final retainedAudio = <String>{};
    final journaled = <String>{};
    for (final entry in entries) {
      if (entry is! File) continue;
      final entryPath = entry.path;
      if (entryPath.endsWith(journalSuffix)) {
        final audioPath = entryPath.substring(
          0,
          entryPath.length - journalSuffix.length,
        );
        final nameStart =
            audioPath.length > prefixEnd && audioPath.codeUnitAt(prefixEnd - 1) == 0x2F ? prefixEnd : null;
        if (_isRetainedBatchAudio(audioPath, nameStart)) {
          journaled.add(audioPath);
        }
      } else {
        final nameStart =
            entryPath.length > prefixEnd && entryPath.codeUnitAt(prefixEnd - 1) == 0x2F ? prefixEnd : null;
        if (_isRetainedBatchAudio(entryPath, nameStart)) {
          retainedAudio.add(entryPath);
        }
      }
    }
    for (final entry in entries) {
      if (entry is! File) continue;
      final entryPath = entry.path;
      final isAudio = retainedAudio.contains(entryPath);
      final isMatchedJournal = !isAudio &&
          entryPath.endsWith(journalSuffix) &&
          retainedAudio.contains(
            entryPath.substring(0, entryPath.length - journalSuffix.length),
          );
      if (!isAudio && !isMatchedJournal) continue;
      try {
        // omi-perf-allow: sync-file-io -- Same worker scan; only matching batch files and sidecars are measured.
        final length = entry.lengthSync();
        if (isMatchedJournal) {
          bytes += length;
        } else if (entryPath.endsWith('.torn') || journaled.contains(entryPath)) {
          bytes += length;
          files++;
        } else {
          publishedBytes += length;
          publishedFiles++;
        }
      } on PathNotFoundException {
        // Uploader or atomic checkpoint deleted/replaced the file between listing and stat.
      }
    }
    return (
      files: files,
      bytes: bytes,
      publishedFiles: publishedFiles,
      publishedBytes: publishedBytes,
    );
  }

  /// Whether [path] names a batch audio file (the budget's subject), for the WAL-index usage reader.
  static bool isBatchAudioPath(String path) => _isBatchAudio(path);

  /// Synchronous ownership boundary: true means these bytes belong ONLY to
  /// batch; false means the caller retains the ordinary live/WAL path.
  /// [preserveAccountChangeFrames] is for the bounded account-change queue.
  /// During a rescan, journal those frames without consulting stale counts or
  /// enumerating Documents on the account cleanup path.
  @hotPath
  bool append(
    List<int> payload, {
    required String uid,
    required BleAudioCodec codec,
    required DateTime now,
    Geolocation? geolocation,
    String? recordingSessionId,
    BatchLiveContext? liveContext,
    int? Function()? observeLiveOrdinal,
    bool microphone = false,
    int? micSampleStart,
    String? micEpoch,
    bool preserveAccountChangeFrames = false,
  }) {
    final enforceBudget = !preserveAccountChangeFrames || _pendingRescans == 0;
    // Account-change frames carry their capture time, not the clock's.
    final clock = preserveAccountChangeFrames ? _now() : now;
    final effectiveLiveContext = batchRingProofEnabled ? liveContext : null;
    bool fileLimitReached() => _files + _publishedAt(clock).files >= _fileLimit;
    var accepted = false;
    try {
      return withNativeBatchBudgetLockSync(directory, () {
        if (enforceBudget) {
          bool overBudget() =>
              (_writer == null && fileLimitReached()) ||
              _bytes + _publishedAt(clock).bytes + payload.length + 4 > maxBytes;
          _refreshIfRefused(overBudget);
          if (overBudget()) return false;
        }
        if (failed || uid.isEmpty || _deletedOwners.contains(uid) || !codec.isOpusSupported()) {
          return false;
        }
        _journalRevision++;
        if (_wal != null &&
            (_wal!.ownerUid != uid ||
                _wal!.codec != codec ||
                (_wal!.deviceModel == 'Phone Microphone') != microphone ||
                _wal!.micEpoch != micEpoch ||
                (micSampleStart != null &&
                    micSampleStart != (_wal!.micSampleStart ?? -1) + _chunkFrames * codec.getFrameSize()) ||
                _wal!.recordingSessionId != recordingSessionId ||
                _liveContext != effectiveLiveContext)) {
          seal();
        }
        if (_writer == null) {
          // A codec/origin change can seal an existing writer above.
          if (enforceBudget) {
            _refreshIfRefused(fileLimitReached);
            if (fileLimitReached()) return false;
          }
          final token = const Uuid().v4().replaceAll('-', '');
          final start = now.microsecondsSinceEpoch / 1000000;
          final origin = microphone ? 'omimobilebatchphonemic' : 'omimobilebatch';
          final name = 'audio_$origin${token}_${codec}_16000_1_fs${codec.getFrameSize()}_$start.bin';
          final wal = Wal(
            timerStart: start.floor(),
            seconds: 0,
            codec: codec,
            sampleRate: 16000,
            channel: 1,
            storage: WalStorage.disk,
            status: WalStatus.miss,
            filePath: name,
            device: '$origin$token',
            micSampleStart: micSampleStart,
            micEpoch: micEpoch,
            deviceModel: microphone ? 'Phone Microphone' : 'Omi',
            ownerUid: uid,
            geolocation: geolocation,
            recordingSessionId: recordingSessionId,
          );
          _journal = File('${directory.path}/$name.batch-journal');
          _journal!.writeAsStringSync(jsonEncode(wal.toJson()), flush: true);
          _writer = _openWriter(File('${directory.path}/$name'));
          _files++;
          _usageVersion++;
          _wal = wal;
          _chunkFrames = 0;
          _liveContext = effectiveLiveContext;
        }
        final bytes = encodeWalFrames([payload]);
        _writer!.writeFromSync(bytes);
        accepted = true;
        // OS-visible writes survive process kill; periodic fsync also bounds
        // power-loss exposure to one second. Seal always fsyncs before publish.
        _bytes += bytes.length;
        _usageVersion++;
        _chunkFrames++;
        _wal!.totalFrames = _chunkFrames;
        _wal!.seconds = (_chunkFrames / codec.getFramesPerSecond()).ceil();
        _wal!.storageTotalBytes += bytes.length;
        if (effectiveLiveContext != null) {
          final ordinal = observeLiveOrdinal?.call();
          final wal = _wal!;
          if (_chunkFrames == 1 && ordinal != null) {
            wal.liveRingId = effectiveLiveContext.ringId;
            wal.liveOrdinalStart = ordinal;
            wal.liveOrdinalEnd = ordinal + 1;
            wal.batchLiveSession = effectiveLiveContext.sessionId;
            wal.liveDeviceId = effectiveLiveContext.deviceId;
          } else if (ordinal != null &&
              wal.liveOrdinalEnd == ordinal &&
              wal.batchLiveSession == effectiveLiveContext.sessionId) {
            wal.liveOrdinalEnd = ordinal + 1;
          } else {
            // Do not bridge a missing, reordered or fragmented packet.
            wal.liveRingId = null;
            wal.liveOrdinalStart = null;
            wal.liveOrdinalEnd = null;
            wal.batchLiveSession = null;
            wal.liveDeviceId = null;
          }
        }
        if (_chunkFrames % codec.getFramesPerSecond() == 0) {
          _writer!.flushSync();
          if (effectiveLiveContext != null) _checkpointJournal();
        }
        if (_chunkFrames >= codec.getFramesPerSecond() * _maxFileSeconds) {
          seal();
        }
        return true;
      }, enabled: enforceBudget);
    } on FileSystemException {
      failed = true;
      // The journal retains any complete writes for startup recovery.
      try {
        _writer?.closeSync();
      } on FileSystemException {
        /* journal retains bytes */
      }
      _writer = null;
      _wal = null;
      return accepted;
    }
  }

  void _checkpointJournal() {
    final journal = _journal!;
    // Freeze the exact fsynced prefix before the writer can append again.
    // Serial async metadata I/O avoids blocking the UI isolate and precedes
    // seal publication in the same queue. An interrupted snapshot keeps the
    // previous conservative prefix; it never supplies reclaim authority.
    final snapshot = _wal!.toJson();
    final metadata = jsonEncode(snapshot);
    final audio = File('${directory.path}/${_wal!.filePath}');
    final prefixBytes = _wal!.storageTotalBytes;
    _pending = _pending.then((_) async {
      final last = _checkpointed;
      // A seal on an exact boundary repeats the checkpoint just written: the
      // journal already holds this prefix, metadata and digest.
      if (last != null &&
          last.journal == journal.path &&
          last.prefixBytes == prefixBytes &&
          last.metadata == metadata) {
        return;
      }
      _checkpointed = null;
      final tmp = File('${journal.path}.tmp');
      final digest = (await sha256.bind(_openRead(audio, 0, prefixBytes)).first).toString();
      snapshot['file_sha256'] = digest;
      await tmp.writeAsString(jsonEncode(snapshot), flush: true);
      await tmp.rename(journal.path);
      _checkpointed = (
        journal: journal.path,
        prefixBytes: prefixBytes,
        metadata: metadata,
        digest: digest,
      );
    }).catchError((Object _) {
      failed = true;
    });
  }

  /// The last checkpoint that reached the journal: the SHA-256 read back from
  /// the first [prefixBytes] of its audio after flush, with the metadata it froze.
  ({String journal, int prefixBytes, String metadata, String digest})? _checkpointed;

  final _pendingSeals = <Wal>[];

  Iterable<Wal> get pendingSeals => _pendingSeals;

  Wal? closingWal(String? recordingId) {
    final candidate = _wal ?? (_pendingSeals.isEmpty ? null : _pendingSeals.last);
    return candidate?.recordingSessionId == recordingId ? candidate : null;
  }

  void seal() {
    final writer = _writer, wal = _wal, journal = _journal;
    if (writer == null || wal == null || journal == null) return;
    try {
      writer.flushSync();
      if (_liveContext != null) _checkpointJournal();
      writer.closeSync();
    } on FileSystemException {
      failed = true;
      try {
        writer.closeSync();
      } on FileSystemException {
        /* journal retains bytes */
      }
      _writer = null;
      _wal = null;
      _journal = null;
      return;
    }
    _writer = null;
    _wal = null;
    _journal = null;
    wal.sealedAtMs = _now().millisecondsSinceEpoch;
    _pendingSeals.add(wal);
    onSealed?.call(wal);
    var published = false;
    _pending = _pending.then((_) async {
      final audio = File('${directory.path}/${wal.filePath}');
      final checkpoint = _checkpointed;
      // The sealing checkpoint already read this exact file back from disk.
      // Anything else, including a failed checkpoint, rereads the whole file.
      wal.fileSha256 = checkpoint != null &&
              checkpoint.journal == journal.path &&
              checkpoint.prefixBytes == wal.storageTotalBytes &&
              await audio.length() == checkpoint.prefixBytes
          ? checkpoint.digest
          : (await sha256.bind(_openRead(audio)).first).toString();
      if (wal.mobileBatchHold != null) {
        try {
          final tmp = File('${journal.path}.tmp');
          await tmp.writeAsString(jsonEncode(wal.toJson()), flush: true);
          await tmp.rename(journal.path);
        } on FileSystemException {
          // The existing journal still protects the audio. The index can
          // carry the hold stamp even if this optional checkpoint failed.
        }
      }
      // An accepted deletion owns this journal. Leave its exact owner record for purge.
      if (_deletedOwners.contains(wal.ownerUid)) {
        onPublishFailed?.call(wal);
        return;
      }
      await publish(wal);
      published = true;
      // publish persists the shared WAL index before removing the journal.
      if (await journal.exists()) await journal.delete();
      // The file is the index's now: counted as published (or by the index's unacknowledged usage).
      final size = wal.storageTotalBytes;
      _files = _files > 0 ? _files - 1 : 0;
      _bytes = _bytes > size ? _bytes - size : 0;
      _publishedFiles++;
      _publishedBytes += size;
      _pendingPublishedAt = null;
      _usageVersion++;
    }).catchError((Object _) {
      // Keep journal + bytes for recovery, and return to the live path.
      failed = true;
      if (!published) onPublishFailed?.call(wal);
    }).whenComplete(() {
      _pendingSeals.removeAt(0);
    });
  }

  Future<void> close() async {
    seal();
    await _pending;
  }

  Future<void> get pending => _pending;

  /// Completes once no usage re-scan is running (a refusal starts one without waiting for it).
  @visibleForTesting
  Future<void> get rescanIdle async {
    while (true) {
      final active = _queuedRescan ?? _activeRescan;
      if (active == null) return;
      await active.catchError((Object _) {});
    }
  }

  bool get hasFrames => _writer != null;

  static const _batchAudioPrefix = 'audio_omimobilebatch';

  // Torn originals are kept for recovery/export and share the same budget.
  static bool _isRetainedBatchAudio(String path, [int? nameStart]) {
    final start = nameStart ?? (path.lastIndexOf('/') + 1);
    return path.startsWith(_batchAudioPrefix, start) && (path.endsWith('.bin') || path.endsWith('.bin.torn'));
  }

  static bool _isBatchAudio(String path, [int? nameStart]) {
    final start = nameStart ?? (path.lastIndexOf('/') + 1);
    return path.startsWith(_batchAudioPrefix, start) && path.endsWith('.bin');
  }

  static final _batchDevice = RegExp(
    r'^omimobilebatch(?:phonemic)?[0-9a-f]{32}$',
  );

  /// Only an exact, owner-stamped batch journal authorizes removing its sibling files.
  /// Remove the journal last so an interrupted purge can retry with the same proof.
  static Future<int> purgeDeletedJournals(
    Directory directory,
    Set<String> owners, {
    required bool Function(String) mayDelete,
    required Future<Set<String>> Function() protectedNames,
    List<String>? journals,
  }) async {
    if (owners.isEmpty || (journals == null && !await directory.exists())) return 0;
    var removed = 0;
    Set<String>? reserved;
    const suffix = '.batch-journal';
    final entries =
        journals == null ? directory.list(followLinks: false) : Stream<File>.fromIterable(journals.map(File.new));
    await for (final entry in entries) {
      if (entry is! File || !entry.path.endsWith(suffix)) continue;
      final basename = entry.uri.pathSegments.last;
      final name = basename.substring(0, basename.length - suffix.length);
      if (!_isBatchAudio(name)) continue;
      Object? metadata;
      try {
        metadata = jsonDecode(await entry.readAsString());
      } on FormatException {
        continue;
      }
      if (metadata is! Map || metadata['file_path'] != name || !owners.contains(metadata['owner_uid'])) continue;
      final device = metadata['device'];
      if (device is! String || !_batchDevice.hasMatch(device) || !name.startsWith('audio_${device}_')) continue;
      reserved ??= await protectedNames();
      if (reserved.contains(name.toLowerCase())) continue;
      final audio = entry.path.substring(0, entry.path.length - suffix.length);
      NativeBatchFileLock? crossEngineLock;
      try {
        crossEngineLock = await acquireNativeBatchFileLock(File(audio));
      } on FileSystemException {
        continue;
      }
      try {
        for (final path in [
          audio,
          '$audio.torn',
          '${entry.path}.tmp',
          entry.path,
        ]) {
          final type = await FileSystemEntity.type(path, followLinks: false);
          if (!mayDelete(name)) break;
          if (type == FileSystemEntityType.notFound) continue;
          if (type != FileSystemEntityType.file) break;
          await File(path).delete();
          if (path == entry.path) removed++;
        }
      } finally {
        await crossEngineLock.release();
      }
    }
    return removed;
  }

  /// Recover only unindexed journals. Never resurrect a completed/indexed WAL
  /// or cross ownership: the existing loader subsequently partitions by uid.
  /// [indexedElsewhere]: rows the caller did not load (cold SQLite history)
  /// still name their audio; a journal whose file one names is not recovered.
  static Future<List<Wal>> recover(
    Directory directory,
    List<Wal> indexed, {
    Future<bool> Function(String fileName)? indexedElsewhere,
  }) async {
    final result = List<Wal>.of(indexed);
    if (!await directory.exists()) return result;
    final indexedByName = <String, Wal>{
      for (final wal in indexed)
        if (wal.filePath?.split('/').last case final String name) name: wal,
    };
    await for (final entry in directory.list()) {
      if (entry is! File || !entry.path.endsWith('.batch-journal')) continue;
      final candidateName = entry.uri.pathSegments.last.substring(
        0,
        entry.uri.pathSegments.last.length - '.batch-journal'.length,
      );
      if (!_isBatchAudio(candidateName)) continue;
      final audio = File('${directory.path}/$candidateName');
      NativeBatchFileLock? crossEngineLock;
      try {
        crossEngineLock = await acquireNativeBatchFileLock(audio);
        final metadata = jsonDecode(await entry.readAsString());
        if (metadata is! Map<String, dynamic> ||
            metadata['owner_uid'] is! String ||
            (metadata['owner_uid'] as String).isEmpty ||
            metadata['timer_start'] is! int ||
            metadata['codec'] is! String) {
          continue;
        }
        // A versioned answer replaces its downgrade fields. Never let an invalid
        // envelope fall through to a legacy job or proof for different bytes.
        final versioned = metadata.containsKey('custody');
        final wal = Wal.fromJson(versioned
            ? {
                ...metadata,
                'status': 'miss',
                'job_id': null,
                'syncJobId': null,
                'uploaded_at': 0,
                'synced_at': 0,
                'audio_evidence': null,
                'custody_sha256': null,
              }
            : metadata);
        final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        final name = wal.filePath;
        if (name == null ||
            entry.uri.pathSegments.last != '$name.batch-journal' ||
            !_isBatchAudio(name) ||
            !wal.codec.isOpusSupported()) {
          continue;
        }
        final existing = indexedByName[name];
        if (existing != null) {
          // Native upload state is durable in this sidecar before its poll. Fold
          // that handle only into a non-terminal, same-owner WAL so a stale
          // sidecar can never demote a synced/terminal row or clear its evidence.
          final canFoldNativeJob = existing.status == WalStatus.miss ||
              existing.status == WalStatus.inProgress ||
              (existing.status == WalStatus.uploaded && (existing.jobId?.isEmpty ?? true));
          if (versioned || metadata.containsKey('conflict_retry_at_ms')) {
            if (existing.ownerUid == wal.ownerUid && existing.status == WalStatus.miss && await audio.exists()) {
              final digest = (await sha256.bind(audio.openRead()).first).toString();
              NativeCustodyEnvelope.applyToWal(existing, metadata, now: now, currentDigest: digest);
            }
            continue;
          }
          if (canFoldNativeJob &&
              existing.ownerUid == wal.ownerUid &&
              wal.status == WalStatus.synced &&
              existing.jobId == null &&
              wal.syncedAt > 0) {
            existing.status = WalStatus.synced;
            existing.syncedAt = wal.syncedAt;
            existing.audioEvidence ??= wal.audioEvidence;
          } else if (canFoldNativeJob &&
              existing.ownerUid == wal.ownerUid &&
              wal.jobId?.isNotEmpty == true &&
              (existing.jobId == null || existing.jobId == wal.jobId)) {
            existing.jobId = wal.jobId;
            if (existing.status != WalStatus.uploaded) {
              existing.status = WalStatus.uploaded;
            }
            if (wal.uploadedAt > 0 && existing.uploadedAt == 0) {
              existing.uploadedAt = wal.uploadedAt;
            }
          }
          continue;
        }
        if (indexedElsewhere != null && await indexedElsewhere(name)) continue;
        if (!await audio.exists()) continue;
        final bytes = await audio.readAsBytes();
        final header = ByteData.sublistView(bytes);
        final claimedFrames = wal.totalFrames;
        final claimedBytes = wal.storageTotalBytes;
        var claimedPrefixBytes = 0;
        var offset = 0, frames = 0;
        while (offset + 4 <= bytes.length) {
          final length = header.getUint32(offset, Endian.little);
          if (length == 0 || length > 1275 || offset + 4 + length > bytes.length) break;
          offset += 4 + length;
          frames++;
          if (frames == claimedFrames) claimedPrefixBytes = offset;
        }
        if (frames == 0) continue;
        if (offset != bytes.length) {
          // Preserve the original torn tail for recovery/export before repair.
          await audio.copy('${audio.path}.torn');
          final repair = await audio.open(mode: FileMode.append);
          await repair.truncate(offset);
          await repair.close();
        }
        // A snapshot can prove only its original complete prefix. Additional
        // on-disk frames are recovered but never given inferred ordinals.
        if (!batchRingProofEnabled ||
            wal.fileSha256 == null ||
            claimedBytes > bytes.length ||
            sha256.convert(bytes.sublist(0, claimedBytes)).toString() != wal.fileSha256 ||
            wal.batchLiveSession == null ||
            wal.liveOrdinalStart == null ||
            wal.liveOrdinalEnd == null ||
            wal.liveOrdinalEnd! - wal.liveOrdinalStart! != claimedFrames ||
            claimedFrames <= 0 ||
            claimedFrames > frames ||
            claimedPrefixBytes != claimedBytes) {
          wal.liveRingId = null;
          wal.liveOrdinalStart = null;
          wal.liveOrdinalEnd = null;
          wal.batchLiveSession = null;
          wal.liveDeviceId = null;
        }
        // A process-kill-visible write is not yet durable custody. This fsync
        // precedes admission of the recovered entry into the shared index.
        final durable = await audio.open(mode: FileMode.append);
        try {
          await durable.flush();
        } finally {
          await durable.close();
        }
        wal.fileSha256 = sha256.convert(bytes.sublist(0, offset)).toString();
        wal.recoveredBatchJournal = true;
        wal.totalFrames = frames;
        wal.seconds = (frames / wal.codec.getFramesPerSecond()).ceil();
        wal.storageTotalBytes = offset;
        if (wal.status != WalStatus.synced || wal.syncedAt == 0) {
          wal.status = wal.jobId?.isNotEmpty == true ? WalStatus.uploaded : WalStatus.miss;
        }
        wal.storage = WalStorage.disk;
        NativeCustodyEnvelope.applyToWal(wal, metadata, now: now, currentDigest: wal.fileSha256!);
        result.add(wal);
        indexedByName[name] = wal;
      } on FileSystemException {
        // Preserve the journal; a later launch can retry the same recovery.
      } on FormatException {
        // Unreadable metadata remains available, never guessed into an owner.
      } on TypeError {
        // Invalid optional fields cannot strand other recoverable recordings.
      } finally {
        if (crossEngineLock != null) {
          await crossEngineLock.release();
        }
      }
    }
    return result;
  }
}
