import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/device_file_log.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/storage_download_checkpoint.dart';
import 'package:omi/services/wals/storage_packet_spool.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

/// Offline storage sync for new multi-file firmware protocol (CMD_LIST_FILES 0x10,
/// CMD_READ_FILE 0x11, CMD_DELETE_FILE 0x12). Downloads individual files from
/// device LittleFS storage to phone, then hands them to LocalWalSync for upload.
///
/// Closely follows the proven BLE sync pattern from PR #5905's sdcard_wal_sync changes.
class StorageSyncImpl implements StorageSync {
  List<Wal> _wals = [];
  BtDevice? _device;
  int _attachmentGeneration = 0;

  StreamSubscription? _storageStream;
  Completer<bool>? _activeTransfer;
  Completer<bool>? _activeEnd;
  String? _activeSyncDeviceId;
  DeviceConnection? _activeSyncConnection;
  int? _activeSyncEpoch;
  bool _firmwareStopRequested = false;

  IWalSyncListener listener;
  LocalWalSync? _localSync;

  bool _isCancelled = false;
  bool _isSyncing = false;
  @override
  bool get isSyncing => _isSyncing;

  int _totalBytesDownloaded = 0;
  DateTime? _downloadStartTime;
  double _currentSpeedKBps = 0.0;
  @override
  double get currentSpeedKBps => _currentSpeedKBps;

  final Timer Function(Duration, void Function()) _transferTimer;
  final DateTime Function() _clock;
  // Restores the 5s any-packet first-data deadline and disables audio idle.
  // Incomplete transfers still throw; custody and cleanup are never rolled back.
  static const _audioLivenessOff = bool.fromEnvironment('OMI_STORAGE_AUDIO_LIVENESS_OFF');
  // LittleFS 3.0.17–.19 can spend 500ms queueing + 15s reading, then retry
  // BLE -ENOMEM without a time bound. There is no progress heartbeat. Use a
  // conservative 60s DATA gap, not the ring protocol's 15s value.
  // Firmware evidence: app/docs/offline-storage-liveness.md.
  static const _audioIdleTimeout = Duration(seconds: 60);
  static const _firstAudioTimeout = _audioLivenessOff ? Duration(seconds: 5) : _audioIdleTimeout;
  // After the last packet the pendant deletes the file, which it allows 30s, and then sends 100.
  static const _ownDeleteTimeout = Duration(seconds: 35);

  StorageSyncImpl(this.listener, {Timer Function(Duration, void Function())? transferTimer, DateTime Function()? clock})
      : _transferTimer = transferTimer ?? ((delay, callback) => Timer(delay, callback)),
        _clock = clock ?? DateTime.now;

  @visibleForTesting
  set testWals(List<Wal> wals) => _wals = wals;

  @visibleForTesting
  set testDevice(BtDevice? device) => _device = device;

  @visibleForTesting
  int testPeakRetainedFrameBytes = 0;

  DeviceConnection? _testConnection;

  @visibleForTesting
  set testConnection(DeviceConnection? connection) => _testConnection = connection;

  @override
  void setLocalSync(LocalWalSync localSync) {
    _localSync = localSync;
  }

  @override
  void setDevice(BtDevice? device) {
    if (_device?.id != device?.id) {
      _attachmentGeneration++;
      _wals = [];
    }
    _device = device;
  }

  @override
  void cancelSync() {
    if (_isSyncing) {
      _isCancelled = true;
      Logger.debug("StorageSync: Cancel requested");

      // End the file transfer here, or it only ends at its 10-minute timeout.
      // It keeps every packet until the pendant has the STOP: one of them can
      // be the last, after which the pendant no longer has the recording.
      final transfer = _activeTransfer;
      if (transfer != null && !transfer.isCompleted) {
        transfer.complete(false);
      }
      final end = _activeEnd;
      if (end != null && !end.isCompleted) end.complete(false);
      unawaited(_requestFirmwareStopSync());
    }
  }

  Future<void> _requestFirmwareStopSync() async {
    if (_firmwareStopRequested) return;
    _firmwareStopRequested = true;

    final deviceId = _activeSyncDeviceId ?? _device?.id;
    if (deviceId == null || deviceId.isEmpty) return;

    try {
      var connection = _activeSyncConnection ?? _testConnection;
      if (connection != null && _activeSyncEpoch != null) {
        try {
          if (connection.connectionEpoch != _activeSyncEpoch) connection = null;
        } catch (_) {}
      }
      connection ??= await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection == null) return;
      await connection.stopStorageSync();
      Logger.debug("StorageSync: STOP command sent to firmware");
    } catch (e) {
      Logger.debug("StorageSync: Failed to send STOP command: $e");
    }
  }

  void _resetSyncState() {
    _isCancelled = false;
    _isSyncing = false;
    _activeSyncDeviceId = null;
    _activeSyncConnection = null;
    _activeSyncEpoch = null;
    _firmwareStopRequested = false;
    _totalBytesDownloaded = 0;
    _downloadStartTime = null;
    _currentSpeedKBps = 0.0;
  }

  void _updateSpeed(int newBytes) {
    _totalBytesDownloaded += newBytes;
    if (_downloadStartTime != null) {
      final elapsedSeconds = DateTime.now().difference(_downloadStartTime!).inMilliseconds / 1000.0;
      if (elapsedSeconds > 0.5) {
        _currentSpeedKBps = (_totalBytesDownloaded / 1024.0) / elapsedSeconds;
      }
    }
  }

  /// Check if the connected device has files to sync using the new protocol.
  /// Returns false for old firmware (getStorageFileStats returns null).
  @override
  Future<bool> hasFilesToSync() async {
    if (_device == null) {
      Logger.debug('StorageSync.hasFilesToSync: _device is null');
      return false;
    }
    try {
      var connection = await ServiceManager.instance().device.ensureConnection(_device!.id);
      if (connection == null) {
        Logger.debug('StorageSync.hasFilesToSync: connection is null');
        return false;
      }
      final status = await connection.getStorageFileStats();
      final result = status != null && status.fileCount > 0;
      Logger.debug('StorageSync.hasFilesToSync: status=$status result=$result');
      return result;
    } catch (e) {
      Logger.debug('StorageSync.hasFilesToSync: error: $e');
      return false;
    }
  }

  /// Returns cached WAL list from memory. Safe to call during sync — never touches BLE.
  /// Call refreshWalsFromDevice() first to populate the list via BLE.
  @override
  Future<List<Wal>> getMissingWals() async {
    return _wals.where((w) => w.status == WalStatus.miss && w.storage == WalStorage.sdcard).toList();
  }

  /// Whether [wal] is one of the device files this sync listed. Its recordings
  /// share [WalStorage.sdcard] with the legacy SD card sync, so per-recording
  /// actions use this to reach the right sync.
  bool owns(Wal wal) => _wals.any((w) => identical(w, wal));

  /// Discover files on device via BLE. Must be called BEFORE syncAll() to populate _wals.
  /// Sends STOP command and subscribes to data characteristic — never call during an active sync.
  Future<void> refreshWalsFromDevice() => _inTurn(_refreshWalsFromDevice);

  /// Lists and deletes of this pendant run one after the other. Each uses file numbers
  /// that the one before may have changed.
  Future<T> _inTurn<T>(Future<T> Function() operation) {
    final turn = _lastTurn.then((_) => operation());
    _lastTurn = turn.then((_) {}, onError: (Object _) {});
    return turn;
  }

  Future<void> _lastTurn = Future.value();

  /// A transfer has the device to itself: it starts after every list and delete asked
  /// for before it, and none starts until it is over.
  bool _transferring = false;

  Future<void> _takeDevice() async {
    for (Future<void>? turn; !identical(turn, _lastTurn);) {
      await (turn = _lastTurn);
    }
    _transferring = true;
  }

  Future<void> _refreshWalsFromDevice() async {
    final device = _device;
    if (device == null) return;
    final attachment = _attachmentGeneration;
    if (_transferring) {
      Logger.debug('StorageSync.refreshWalsFromDevice: skipping — sync in progress');
      return;
    }
    await _trySaveLeftSpools();

    try {
      final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(device.id);
      if (connection == null || attachment != _attachmentGeneration) return;

      final status = await connection.getStorageFileStats();
      if (attachment != _attachmentGeneration) return;
      Logger.debug('StorageSync.refreshWalsFromDevice: status=$status');
      if (status == null || status.fileCount == 0) {
        _wals = [];
        return;
      }

      _listed = null;
      final epoch = _epochOf(connection);
      // Stop any active auto-sync before listing (per PR #5905 pattern)
      await connection.stopStorageSync();
      await Future.delayed(const Duration(milliseconds: 500));

      // Retry up to 3 times (per PR #5905 pattern)
      List<StorageFileInfo> files = [];
      for (int attempt = 0; attempt < 3 && files.isEmpty; attempt++) {
        if (attachment != _attachmentGeneration) return;
        files = await connection.listStorageFiles();
        if (attachment != _attachmentGeneration) return;
        Logger.debug(
          'StorageSync.refreshWalsFromDevice: listFiles attempt ${attempt + 1} returned ${files.length} files',
        );
        if (files.isEmpty && attempt < 2) {
          await Future.delayed(const Duration(milliseconds: 700));
        }
      }

      if (files.isEmpty) {
        _wals = [];
        return;
      }

      BleAudioCodec codec = await connection.getAudioCodec();
      final pd = await device.getDeviceInfo(connection);
      if (attachment != _attachmentGeneration) return;
      String deviceModel = pd.modelNumber.isNotEmpty ? pd.modelNumber : "Omi";

      List<Wal> wals = [];
      for (final file in files) {
        if (file.sizeBytes <= 0) continue;

        int fps = codec.getFramesPerSecond();
        int frameLen = codec.getFramesLengthInBytes();
        int seconds = fps > 0 && frameLen > 0 ? (file.sizeBytes / frameLen) ~/ fps : 0;
        if (seconds < 10) continue; // Skip very small files (<10s), same as PR #5905

        wals.add(
          Wal(
            codec: codec,
            timerStart: file.timestamp,
            status: WalStatus.miss,
            storage: WalStorage.sdcard,
            seconds: seconds,
            storageOffset: 0,
            storageTotalBytes: file.sizeBytes,
            fileNum: file.index,
            device: device.id,
            deviceModel: deviceModel,
            totalFrames: seconds * fps,
            syncedFrameOffset: 0,
          ),
        );
      }

      // Deterministic sync order: oldest -> newest (per PR #5905)
      wals.sort((a, b) => a.timerStart.compareTo(b.timerStart));

      _wals = wals;
      _listed = (connection: connection, epoch: epoch, files: files, complete: files.length == status.fileCount);
      Logger.debug('StorageSync.refreshWalsFromDevice: Found ${wals.length} files to sync');
    } catch (e) {
      Logger.debug('StorageSync: Error refreshing wals from device: $e');
    }
  }

  @override
  Future deleteWal(Wal wal) => _inTurn(() => _deleteWal(wal));

  Future<void> _deleteWal(Wal wal) async {
    if (wal.storage != WalStorage.sdcard || !_wals.any((w) => w.id == wal.id)) return;
    if (_device != null && wal.device != _device!.id) {
      // Not this device's recording (e.g. left by a device this phone no
      // longer pairs with): drop the stale local row, nothing to delete.
      _wals = _wals.where((w) => w.id != wal.id).toList();
      listener.onWalUpdated();
      if (wal.status != WalStatus.synced) throw StateError("Owning device is unavailable; only cached row removed");
      return;
    }
    // A delete that was attempted drops the row whatever the reply said: the
    // positional file index is potentially burned (FC-deleted-device-file-
    // stays-addressable) and the next listing re-adds a file that survived.
    // Only a delete that never reached the device — no connection — keeps the
    // row, so it cannot resurrect as "new" on the next listing (#14688).
    final outcome = await _deleteWalsOnDevice([wal]);
    if (!outcome.attempted.contains(wal.id)) {
      Logger.debug('StorageSync.deleteWal: delete of ${wal.id} never reached the device, keeping WAL');
      listener.onWalUpdated();
      return;
    }
    _wals = _wals.where((w) => w.id != wal.id).toList();
    listener.onWalUpdated();
    if (!outcome.confirmed.contains(wal.id)) throw StateError("Device deletion was not confirmed");
  }

  /// Cached rows of [status] recorded by a device other than the connected
  /// one. setDevice swaps the device without clearing cached rows, and a
  /// refresh that fails before listing keeps them, so after a pendant switch
  /// these rows' file indexes name the NEW pendant's files. Deletes must
  /// never see them; the rows drop locally instead (their audio still lives
  /// on their own device and re-lists when that device reconnects).
  Set<String> _previousDeviceWalIds(WalStatus status) {
    final device = _device;
    if (device == null) return const {};
    return _wals.where((w) => w.status == status && w.device != device.id).map((w) => w.id).toSet();
  }

  @override
  Future<void> deleteAllSyncedWals() => _inTurn(_deleteAllSyncedWals);

  Future<void> _deleteAllSyncedWals() async {
    // Stale previous-device rows get the same drop-only handling as the
    // single-row path: sending their fileNums would delete the current
    // pendant's files at those indexes (#14688). Only the status this clear
    // covers drops; the other device's pending rows keep their local rows.
    final stale = _previousDeviceWalIds(WalStatus.synced);
    final toDelete = _wals.where((w) => w.status == WalStatus.synced && !stale.contains(w.id)).toList();
    final outcome = await _deleteWalsOnDevice(toDelete);
    _wals = _wals
        .where((w) => !stale.contains(w.id) && (w.status != WalStatus.synced || !outcome.attempted.contains(w.id)))
        .toList();
    _logStaleRowsDropped('synced', stale.length);
    _logNeverAttemptedClear('storage_synced_clear_kept', toDelete, outcome.attempted);
    listener.onWalUpdated();
    if (!outcome.confirmed.containsAll(toDelete.map((w) => w.id))) {
      throw StateError("Some device deletions were not confirmed");
    }
  }

  @override
  Future<void> deleteAllPendingWals() => _inTurn(_deleteAllPendingWals);

  Future<void> _deleteAllPendingWals() async {
    // Stale previous-device rows never reach the device delete (see
    // deleteAllSyncedWals); they drop locally like the single-row path.
    final stale = _previousDeviceWalIds(WalStatus.miss);
    final toDelete = _wals.where((w) => w.status == WalStatus.miss && !stale.contains(w.id)).toList();
    final outcome = await _deleteWalsOnDevice(toDelete);
    // Attempted deletes drop their rows whatever the reply said (a positional
    // index a delete may have removed is burned; the listing re-adds
    // survivors). Rows the clear never attempted — no device, no connection —
    // stay listed, so a clear run with the pendant away does not remove rows
    // whose audio is still on the device and resurrect them as "new"
    // recordings on the next scan (#14688).
    _wals = _wals
        .where((w) => !stale.contains(w.id) && (w.status != WalStatus.miss || !outcome.attempted.contains(w.id)))
        .toList();
    _logStaleRowsDropped('miss', stale.length);
    _logNeverAttemptedClear('storage_pending_clear_kept', toDelete, outcome.attempted);
    listener.onWalUpdated();
    if (stale.isNotEmpty || !outcome.confirmed.containsAll(toDelete.map((w) => w.id))) {
      throw StateError("Some device deletions were not confirmed");
    }
  }

  void _logStaleRowsDropped(String cleared, int count) {
    if (count == 0) return;
    DebugLogManager.logEvent('storage_clear_stale_rows_dropped', {'cleared': cleared, 'stale': count});
  }

  void _logNeverAttemptedClear(String event, List<Wal> intended, Set<String> attempted) {
    final kept = intended.where((w) => !attempted.contains(w.id)).length;
    if (kept == 0) return;
    DebugLogManager.logEvent(event, {
      'intended': intended.length,
      'attempted': attempted.length,
      'kept': kept,
      'deviceConnected': _device != null,
    });
  }

  /// The pendant's files as it last listed them, and the link it did so on. A
  /// file number means nothing once a file is deleted or the pendant restarts. One
  /// answer holds about 50 files; the list is complete if there are no more.
  ({DeviceConnection connection, int? epoch, List<StorageFileInfo> files, bool complete})? _listed;

  static int? _epochOf(DeviceConnection connection) {
    try {
      return connection.connectionEpoch;
    } catch (_) {
      return null;
    }
  }

  /// Makes sure [_listed] is current. The pendant answers LIST and DELETE one at
  /// a time but takes a waiting LIST first, so no DELETE may go out before the
  /// answer to a LIST is here.
  Future<bool> _listFiles(DeviceConnection connection) async {
    final epoch = _epochOf(connection);
    if (identical(_listed?.connection, connection) && _listed?.epoch == epoch) return true;
    _listed = null;
    try {
      final files = await connection.listStorageFiles();
      // A LIST without an answer also comes back empty.
      final count = (await connection.getStorageFileStats())?.fileCount;
      if (files.isEmpty && count != 0) return false;
      if (epoch != _epochOf(connection)) return false;
      _listed = (connection: connection, epoch: epoch, files: files, complete: files.length == count);
      for (final wal in _wals) {
        final numbers = _numbersOf(wal);
        if (numbers.length == 1) wal.fileNum = numbers.single;
      }
      return true;
    } catch (e) {
      Logger.debug('StorageSync: could not list the files: $e');
      return false;
    }
  }

  static bool _isFileOf(Wal wal, StorageFileInfo file) =>
      file.timestamp & 0xffffffff == wal.timerStart & 0xffffffff && file.sizeBytes == wal.storageTotalBytes;

  /// Current file numbers of [wal]. More than one when undated files look alike.
  List<int> _numbersOf(Wal wal) => [
        for (final file in _listed!.files)
          if (_isFileOf(wal, file)) file.index
      ];

  /// Deletes recordings the user removed. Each is found by its start and size in
  /// a list read just now, and the highest number goes first because the pendant
  /// shifts the numbers above a deleted file down. Stops at the first DELETE
  /// without a confirmation: later numbers are then unknown.
  ///
  /// Returns the ids whose delete was sent to the device; a delete that never
  /// left the phone (no device, no connection, no list) attempts nothing.
  Future<({Set<String> attempted, Set<String> confirmed})> _deleteWalsOnDevice(List<Wal> wals) async {
    final attempted = <String>{}, confirmed = <String>{};
    final outcome = (attempted: attempted, confirmed: confirmed);
    if (wals.isEmpty || _device == null || _transferring) return outcome;
    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(_device!.id);
    if (connection == null) {
      Logger.debug('StorageSync._deleteWalsOnDevice: no connection, skipping firmware delete');
      return outcome;
    }
    _listed = null;
    if (!await _listFiles(connection)) return outcome;
    final targets = <({int number, Wal wal})>[];
    for (final wal in wals) {
      final alike = wals.where((w) => w.timerStart == wal.timerStart && w.storageTotalBytes == wal.storageTotalBytes);
      final numbers = _numbersOf(wal);
      if (numbers.isEmpty) {
        // Already gone from the pendant.
        attempted.add(wal.id);
        confirmed.add(wal.id);
        await _removeCheckpoint(wal);
      } else if (numbers.length == alike.length) {
        targets.add((number: numbers[alike.toList().indexWhere((w) => identical(w, wal))], wal: wal));
      }
    }
    targets.sort((a, b) => b.number.compareTo(a.number));
    for (final (:number, :wal) in targets) {
      attempted.add(wal.id);
      var ok = false;
      try {
        ok = await connection.deleteStorageFile(number);
      } catch (e) {
        Logger.debug('StorageSync._deleteWalsOnDevice: failed file $number: $e');
      }
      _listed = null;
      Logger.debug('StorageSync._deleteWalsOnDevice: deleted file $number ok=$ok');
      if (!ok) break;
      confirmed.add(wal.id);
      await _removeCheckpoint(wal);
    }
    return outcome;
  }

  @override
  Future<void> start() => _inTurn(_trySaveLeftSpools);

  /// A phone that has room again saves here even when the pendant has nothing to send.
  Future<void> _trySaveLeftSpools() async {
    if (_transferring) return;
    try {
      if (_localSync case final localSync?) await _saveLeftSpools(localSync);
    } catch (e) {
      Logger.debug('StorageSync: could not save an earlier transfer yet: $e');
    }
  }

  /// Saves what earlier transfers received but could not save: the app died or
  /// the disk was full. The pendant may have deleted those files, so nothing new
  /// is read until this has worked.
  Future<void> _saveLeftSpools(LocalWalSync localSync) async {
    if (localSync is LocalWalSyncImpl) await localSync.walReady;
    final owner = SharedPreferencesUtil().uid, generation = localSync.sessionGeneration;
    for (final left in await StorageSpoolFile.leftBy(owner)) {
      if (!await left.file.exists()) {
        await left.delete();
        continue;
      }
      final wal = left.wal;
      final dated = useDeviceCaptureTime(wal.timerStart, left.nowSeconds);
      final checkpoint = dated ? await StorageDownloadCheckpoint.forWal(wal) : null;
      final cursor = checkpoint ?? left.cursor;
      await _recoverCursor(cursor, localSync, generation);
      final (:spool, :savedFrames, :frames) = await StoragePacketSpool.reopen(left,
          saved: await StorageDownloadCheckpoint.read(cursor, wal.storageTotalBytes));
      try {
        if (frames > savedFrames) {
          final clock = deviceFileCaptureClock(
              deviceSeconds: wal.timerStart,
              durationSeconds: frames ~/ wal.codec.getFramesPerSecond(),
              nowSeconds: left.nowSeconds,
              existingRun: wal.clockRun);
          await _SpoolSaver(this, wal, spool,
                  log: await _logOf(owner, wal),
                  cursor: cursor,
                  resumable: checkpoint != null,
                  owner: owner,
                  generation: generation,
                  frames: savedFrames)
              .save(() => frames, start: clock.start, clockRun: clock.run, includeTail: true);
          DebugLogManager.logEvent('storage_spool_saved_late', {'frames': frames - savedFrames});
        }
        if (spool.misplaced) await StorageDownloadCheckpoint.remove(cursor);
      } finally {
        await spool.close();
      }
      await left.delete();
    }
  }

  static Future<DeviceFileLog> _logOf(String owner, Wal wal) async =>
      DeviceFileLog.open(await StorageDownloadCheckpoint.fileFor(owner, wal));

  /// An app version without the log can have saved a part before the update: its chunks are in the
  /// index, one after the other from the start of the recording. Each counts only if its digest fits.
  static Future<void> _noteSavedBefore(DeviceFileLog log, Wal wal, LocalWalSync localSync, String owner) async {
    final rows = [
      for (final row in await localSync.getAllWals())
        if (row.device == wal.device && row.ownerUid == owner && row.timerStart >= wal.timerStart) row
    ]..sort((a, b) => a.timerStart.compareTo(b.timerStart));
    var frames = 0;
    for (final row in rows) {
      if (row.timerStart != wal.timerStart + frames ~/ wal.codec.getFramesPerSecond()) continue;
      if (row.fileSha256 case final digest?
          when await localSync.hasDurableWal(row, admittedGeneration: localSync.sessionGeneration)) {
        await log.saved(frames, row.totalFrames, digest);
        frames += row.totalFrames;
      }
    }
  }

  static Future<void> _recoverCursor(File cursor, LocalWalSync localSync, int generation) =>
      StorageDownloadCheckpoint.recover(cursor, (name) async {
        for (final candidate in await localSync.getAllWals()) {
          if (candidate.filePath == name && await localSync.hasDurableWal(candidate, admittedGeneration: generation)) {
            return candidate;
          }
        }
        return null;
      });

  @override
  Future stop() async {
    cancelSync();
    if (!_isSyncing) await _storageStream?.cancel();
  }

  /// [manual]: the person asked, so files that kept failing are read too.
  @override
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress, bool manual = false}) async {
    if (_isSyncing) throw StateError('Device transfer already in progress');
    if (_device == null) {
      Logger.debug('StorageSync.syncAll: _device is null, returning');
      return null;
    }

    // Use already-populated _wals from getMissingWals() called earlier by WalSyncs.
    // Do NOT call getMissingWals() here — it creates a BLE subscription on the same
    // characteristic used for data transfer, causing subscription conflicts.
    _resetSyncState();
    _isSyncing = true;

    var resp = SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);

    try {
      await _takeDevice();
      final wals = _wals.where((w) => w.status == WalStatus.miss && w.storage == WalStorage.sdcard).toList();
      wals.sort((a, b) => a.timerStart.compareTo(b.timerStart));
      if (wals.isEmpty) return null;
      DebugLogManager.logInfo('StorageSync: Starting sync of ${wals.length} files');
      final session = _localSync?.sessionGeneration;
      var failed = false;
      for (int i = 0; i < wals.length; i++) {
        if (_isCancelled) break;

        final wal = wals[i];
        if (!manual && !(await _logOf(SharedPreferencesUtil().uid, wal)).mayRead(wal.storageTotalBytes)) continue;
        Logger.debug(
          'StorageSync: Downloading file ${i + 1}/${wals.length} (index=${wal.fileNum}, size=${wal.storageTotalBytes})',
        );
        final complete = await _syncSingleFile(wal, progress: progress, fileIndex: i, totalFiles: wals.length);
        if (complete == null) {
          _wals = _wals.where((w) => !identical(w, wal)).toList();
          listener.onWalUpdated();
          continue;
        }

        // A file that fails does not hold up the others, unless the link went with it.
        if (!complete) {
          Logger.debug('StorageSync: File ${wal.fileNum} incomplete');
          listener.onWalUpdated();
          if (_isCancelled) break;
          failed = true;
          if (!_onActiveLink || _localSync?.sessionGeneration != session) break;
          // The answer to the STOP would read as an empty list.
          await Future<void>.delayed(const Duration(milliseconds: 500));
          continue;
        }

        wal.status = WalStatus.synced;
        wal.deviceDownloadFraction = null;

        await _clearTransferredFile(wal);
        listener.onWalUpdated();
      }
      if (failed && !_isCancelled) throw Exception('Device transfer incomplete');
    } catch (e) {
      Logger.debug('StorageSync: Error during sync: $e');
      DebugLogManager.logError(e, null, 'StorageSync failed', {'device': _device?.id});
      if (!_isCancelled) rethrow;
    } finally {
      _isSyncing = _transferring = false;
    }

    if (!_isCancelled) progress?.onWalSyncedProgress(1.0, speedKBps: _currentSpeedKBps);
    return resp;
  }

  bool get _onActiveLink =>
      _activeSyncConnection != null &&
      _device?.id == _activeSyncDeviceId &&
      _epochOf(_activeSyncConnection!) == _activeSyncEpoch;

  /// Runs once [wal] is saved, so it leaves the device list whatever happens here.
  /// The pendant deletes a file it has sent, except the one it is still recording
  /// to and one it failed to delete. Only such a file gets a DELETE, by its number
  /// in a new list: the old number may name the next recording by now.
  Future<void> _clearTransferredFile(Wal wal) async {
    final before = _listed;
    _listed = null;
    _wals = _wals.where((w) => !identical(w, wal)).toList();
    final connection = _activeSyncConnection;
    bool sameSource() => connection != null && !_isCancelled && _onActiveLink;
    try {
      if (before == null || !sameSource() || !await _listFiles(connection!)) return;
      final numbers = _numbersOf(wal);
      if (numbers.isNotEmpty) {
        // A date names one file. Files without one all read as 0: never guess which one
        // was read, nor delete while a list could hide another.
        final named = wal.timerStart > 0 || (before.complete && _listed!.complete);
        if (!named || before.files.where((file) => _isFileOf(wal, file)).length > 1 || !sameSource()) return;
        final deleted = await connection.deleteStorageFile(numbers.single);
        Logger.debug('StorageSync: Delete file ${numbers.single} result: $deleted');
        _listed = null;
        if (!deleted) return;
      }
      await _removeCheckpoint(wal);
    } catch (e) {
      _listed = null;
      Logger.debug('StorageSync: Failed to clear a transferred file: $e (data is safe on phone)');
    }
  }

  Future<void> _removeCheckpoint(Wal wal) async {
    try {
      final checkpoint = await StorageDownloadCheckpoint.fileFor(SharedPreferencesUtil().uid, wal);
      await StorageDownloadCheckpoint.remove(checkpoint);
      await DeviceFileLog.remove(checkpoint);
    } catch (e) {
      Logger.debug('StorageSync: checkpoint cleanup failed after device delete: $e');
    }
  }

  @override
  Future<SyncLocalFilesResponse?> syncWal({required Wal wal, IWalSyncProgressListener? progress}) async {
    // Resetting the sync state here would hijack a drain that is still reading.
    if (_isSyncing) throw Exception('Device transfer already in progress');

    _resetSyncState();
    _isSyncing = true;
    wal.isSyncing = true;
    wal.syncStartedAt = DateTime.now();
    listener.onWalUpdated();

    try {
      progress?.onWalSyncedProgress(0.0);
      await _takeDevice();
      final complete = await _syncSingleFile(wal, progress: progress);
      if (complete != true) {
        // Same as an interrupted syncAll: keep the file on the device and the
        // recording pending, but tell the caller nothing was transferred.
        throw Exception('Device transfer incomplete');
      }
      wal.status = WalStatus.synced;
      await _clearTransferredFile(wal);
      progress?.onWalSyncedProgress(1.0, speedKBps: _currentSpeedKBps);
    } catch (e) {
      Logger.debug('StorageSync: Error syncing file: $e');
      rethrow;
    } finally {
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.deviceDownloadFraction = null;
      _isSyncing = _transferring = false;
      listener.onWalUpdated();
    }

    return SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);
  }

  /// Download a single file from device storage to phone local disk,
  /// then register it with LocalWalSync for cloud upload.
  ///
  /// Follows PR #5905's proven BLE transfer pattern:
  /// - Data: [ts:4 BE][packed_opus:up to 440] per notification
  /// - Packed opus: [size:1][frame:size]... within each notification
  /// - Completion: single-byte [100] = end, [4] = empty, [0] = ack
  /// - Also completes when offset >= storageTotalBytes
  /// Returns true if transfer completed fully, false if interrupted (BLE disconnect, timeout),
  /// null if the pendant no longer has the file.
  Future<bool?> _syncSingleFile(
    Wal wal, {
    IWalSyncProgressListener? progress,
    int fileIndex = 0,
    int totalFiles = 1,
  }) async {
    final localSync = _localSync;
    if (localSync == null) throw StateError('LocalWalSync unavailable for storage download');
    final admittedGeneration = localSync.sessionGeneration;
    Logger.debug(
      'StorageSync._syncSingleFile: fileNum=${wal.fileNum} size=${wal.storageTotalBytes} offset=${wal.storageOffset}',
    );
    final device = _device;
    if (device == null || device.id != wal.device) return false;
    final attachment = _attachmentGeneration;

    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(device.id);
    if (connection == null) throw Exception('Device not connected');
    if (attachment != _attachmentGeneration) return false;

    _activeSyncDeviceId = device.id;
    _activeSyncConnection = connection;
    _activeSyncEpoch = _epochOf(connection);
    _downloadStartTime = DateTime.now();
    _totalBytesDownloaded = 0;

    await _saveLeftSpools(localSync);

    final nowSeconds = _clock().millisecondsSinceEpoch ~/ 1000;
    final useDeviceTime = useDeviceCaptureTime(wal.timerStart, nowSeconds);
    // An estimated start requires the duration of the entire decoded file.
    // Stage those packets on disk and publish them once the duration is known.
    // This throws when the phone has no usable clock either: reading the file
    // would make the pendant delete it.
    if (!useDeviceTime) {
      wal.clockRun = deviceFileCaptureClock(
              deviceSeconds: wal.timerStart, durationSeconds: 0, nowSeconds: nowSeconds, existingRun: wal.clockRun)
          .run;
    }
    final owner = SharedPreferencesUtil().uid;
    final checkpoint = useDeviceTime ? await StorageDownloadCheckpoint.forWal(wal) : null;
    if (checkpoint != null) await _recoverCursor(checkpoint, localSync, admittedGeneration);
    final resume = await StorageDownloadCheckpoint.read(checkpoint, wal.storageTotalBytes);
    wal.storageOffset = resume?.offset ?? 0;
    if (!await _listFiles(connection)) throw Exception('Device file list unavailable; recording kept on device');
    if (_isCancelled || attachment != _attachmentGeneration) return false;
    final numbers = _numbersOf(wal);
    if (numbers.isEmpty) return null;
    wal.fileNum = numbers.first;

    final log = await _logOf(owner, wal);
    if (log.isEmpty && useDeviceTime) await _noteSavedBefore(log, wal, localSync, owner);

    final bytes = wal.storageTotalBytes - wal.storageOffset;
    var release =
        await localSync.reserveStorageSpool(StoragePacketSpool.spaceFor(bytes), admittedGeneration: admittedGeneration);
    if (release == null) {
      Logger.debug('StorageSync: no room for file ${wal.fileNum}');
      return false; // A smaller one may still fit.
    }

    StorageSpoolFile? spoolFile;
    StoragePacketSpool? spool;
    try {
      spoolFile = await StorageSpoolFile.create(wal, owner: owner, resume: resume, nowSeconds: nowSeconds);
      spool = await StoragePacketSpool.open(spoolFile.file, bytes: bytes, resume: resume);
      // The space is taken on the disk itself now.
      release();
      release = null;
      if (_isCancelled || attachment != _attachmentGeneration || localSync.sessionGeneration != admittedGeneration) {
        return false;
      }
      final complete = await _receiveFile(
        wal,
        connection,
        spool,
        log: log,
        resume: resume,
        checkpoint: checkpoint,
        cursor: checkpoint ?? spoolFile.cursor,
        owner: owner,
        admittedGeneration: admittedGeneration,
        nowSeconds: nowSeconds,
        useDeviceTime: useDeviceTime,
        progress: progress,
        fileIndex: fileIndex,
        totalFiles: totalFiles,
      );
      if (!complete) {
        _listed = null; // The pendant may have deleted it all the same.
        if (!_isCancelled) await log.failed(wal.storageTotalBytes);
      }
      return complete;
    } finally {
      try {
        if (spool != null) {
          testPeakRetainedFrameBytes = spool.peakRetainedFrameBytes;
          await spool.close();
        }
      } finally {
        try {
          // Packets that are not saved yet stay: they may be the only copy left.
          if (spool == null ||
              !spool.holdsUnsaved ||
              (localSync.sessionGeneration != admittedGeneration && (await readDeletedAccountUids()).contains(owner))) {
            await spoolFile?.delete();
          }
        } on FileSystemException catch (e) {
          Logger.debug('StorageSync: could not delete packet spool: $e');
        } finally {
          release?.call();
        }
      }
    }
  }

  Future<bool> _receiveFile(
    Wal wal,
    DeviceConnection connection,
    StoragePacketSpool spool, {
    required DeviceFileLog log,
    required StorageDownloadPosition? resume,
    required File? checkpoint,
    required File cursor,
    required String owner,
    required int admittedGeneration,
    required int nowSeconds,
    required bool useDeviceTime,
    required IWalSyncProgressListener? progress,
    required int fileIndex,
    required int totalFiles,
  }) async {
    final fps = wal.codec.getFramesPerSecond();
    final chunkSize = sdcardChunkSizeSecs * fps;
    final completer = Completer<bool>();
    _activeTransfer = completer;
    final end = Completer<bool>(); // True only for the pendant's own end byte.
    _activeEnd = end;
    var offset = wal.storageOffset;
    var receivedFrames = resume?.frames ?? 0;
    final saver = _SpoolSaver(this, wal, spool,
        log: log,
        cursor: cursor,
        resumable: checkpoint != null,
        owner: owner,
        generation: admittedGeneration,
        frames: receivedFrames);
    bool firstDataReceived = false;
    bool hasError = false;
    bool staging = true;
    bool writeFailed = false;
    Timer? timeoutTimer;
    Timer? audioIdleTimer;
    int packetCount = 0;
    final fileStart = wal.timerStart & 0xffffffff;
    Future<void>? writer;

    Future<void> save({required int start, String? clockRun, bool includeTail = false}) async {
      try {
        await saver.save(() => receivedFrames, start: start, clockRun: clockRun, includeTail: includeTail);
      } catch (e) {
        Logger.debug('StorageSync: durable write failed for file ${wal.fileNum}: $e');
        writeFailed = true;
        if (!completer.isCompleted) completer.complete(false);
      }
    }

    void writeAvailableChunks() {
      if (!useDeviceTime || writeFailed || writer != null || receivedFrames - saver.frames < chunkSize) return;
      writer = Future<void>(() => save(start: wal.timerStart)).whenComplete(() => writer = null);
    }

    void audioReceived() {
      firstDataReceived = true;
      timeoutTimer?.cancel();
      if (_audioLivenessOff) return;
      audioIdleTimer?.cancel();
      audioIdleTimer = _transferTimer(_audioIdleTimeout, () {
        if (completer.isCompleted) return;
        hasError = true;
        Logger.debug('StorageSync: No audio data for file ${wal.fileNum} within ${_audioIdleTimeout.inSeconds}s');
        completer.complete(false);
      });
    }

    // Throttle progress updates to every 200ms (per PR #5905)
    DateTime lastProgressUpdate = DateTime.now();
    const Duration progressInterval = Duration(milliseconds: 200);

    await _storageStream?.cancel();

    _storageStream = await connection.getBleStorageBytesListener(
      onStorageBytesReceived: (List<int> value) {
        if (_isCancelled || _localSync?.sessionGeneration != admittedGeneration) {
          unawaited(_requestFirmwareStopSync());
          if (!completer.isCompleted) {
            completer.completeError(Exception('Sync cancelled by user'));
          }
        }
        if (value.isEmpty) return;

        packetCount++;

        if (_audioLivenessOff && !firstDataReceived) audioReceived();

        // Single byte = status/end signal (matching existing sdcard_wal_sync pattern)
        if (value.length == 1) {
          if (value[0] == 100 && !end.isCompleted) {
            if (staging) receivedFrames += spool.finish();
            end.complete(true);
          }
          // Also after the last packet: it still forbids the delete.
          if (!const [0, 4, 100].contains(value[0])) hasError = true;
          if (completer.isCompleted) return;
          Logger.debug(
            'StorageSync: Status byte: ${value[0]} for file ${wal.fileNum} offset=$offset frames=$receivedFrames',
          );
          if (value[0] == 0) {
            Logger.debug('StorageSync: Ack received (good to go)');
          } else if (value[0] == 3) {
            Logger.debug('StorageSync: Bad file size / cancel from device');
            if (!completer.isCompleted) {
              completer.complete(false);
            }
          } else if (value[0] == 4) {
            Logger.debug('StorageSync: File is empty');
            if (!completer.isCompleted) {
              completer.complete(true);
            }
          } else if (value[0] == 100) {
            Logger.debug('StorageSync: Transfer end signal');
            if (!completer.isCompleted) {
              completer.complete(true);
            }
          } else {
            Logger.debug('StorageSync: Error/status byte: ${value[0]}');
            if (!completer.isCompleted) {
              completer.complete(false);
            }
          }
          return;
        }

        if (!staging) return;
        var packetAudioBytes = 0;
        var parsedFrames = 0;
        // Each packet names its recording. Stop at one from another file, and at one
        // cut short: nothing after a gap can be placed, and the pendant keeps a file
        // it has not sent to the end.
        if (value.length <= 4 || (value[0] << 24 | value[1] << 16 | value[2] << 8 | value[3]) != fileStart) {
          Logger.debug('StorageSync: a packet does not belong to file ${wal.fileNum}');
          staging = false;
          hasError = true;
        } else {
          try {
            parsedFrames = spool.addPacket(value);
            packetAudioBytes = value.length - 4;
            offset += packetAudioBytes;
            if (offset >= wal.storageTotalBytes) parsedFrames += spool.finish();
            receivedFrames += parsedFrames;
          } catch (e) {
            Logger.debug('StorageSync: could not stage storage packet: $e');
            hasError = true;
            staging = false;
          }
        }
        // The next read starts at zero, if the STOP comes before the pendant deletes the file.
        // Until then everything is kept: this can be the only copy.
        if (spool.notContinued) hasError = true;
        if ((!staging || hasError) && !completer.isCompleted) completer.complete(false);
        // A packet that arrives before the pendant has the STOP is only kept.
        if (completer.isCompleted) return;

        // A control ACK, timestamp-only packet, padding or undecodable payload
        // proves no audio progress. Only parsed DATA starts/renews liveness.
        if (parsedFrames > 0) audioReceived();

        // Update speed and fire throttled progress
        if (packetAudioBytes > 0) {
          _updateSpeed(packetAudioBytes);

          final now = DateTime.now();
          if (now.difference(lastProgressUpdate) >= progressInterval) {
            lastProgressUpdate = now;
            if (wal.storageTotalBytes > 0) {
              double fileProgress = (offset / wal.storageTotalBytes).clamp(0.0, 1.0);
              double overallProgress = (fileIndex + fileProgress) / totalFiles;
              wal.deviceDownloadFraction = fileProgress;
              progress?.onWalSyncedProgress(
                overallProgress.clamp(0.0, 1.0),
                speedKBps: _currentSpeedKBps,
                phase: SyncPhase.downloadingFromDevice,
                currentFile: fileIndex + 1,
                totalFiles: totalFiles,
              );
            }
          }
        }

        writeAvailableChunks();

        // All expected data is here. More than that is noticed below, when the pendant is done.
        if (offset >= wal.storageTotalBytes) {
          Logger.debug(
            'StorageSync: File transfer complete: offset=$offset >= totalBytes=${wal.storageTotalBytes}, frames=$receivedFrames pkts=$packetCount',
          );
          if (!completer.isCompleted) {
            completer.complete(true);
          }
        }
      },
    );

    if (_storageStream == null) {
      throw Exception('Failed to set up storage listener');
    }

    // Complete immediately on BLE disconnect (stream closes)
    _storageStream!.onDone(() {
      if (!completer.isCompleted) {
        Logger.debug(
          'StorageSync: BLE stream closed for file ${wal.fileNum} (offset=$offset/${wal.storageTotalBytes}, frames=$receivedFrames)',
        );
        completer.complete(true);
      }
      if (!end.isCompleted) end.complete(false);
    });

    timeoutTimer = _transferTimer(_firstAudioTimeout, () {
      if (!firstDataReceived && !completer.isCompleted) {
        hasError = true;
        Logger.debug(
          'StorageSync: No audio data for file ${wal.fileNum} within ${_firstAudioTimeout.inSeconds}s',
        );
        completer.complete(false);
      }
    });

    bool endReached = false;
    try {
      // Send CMD_READ_FILE from the last durable packet boundary.
      // Command rejection/throws must settle the subscription and deadlines too.
      final sent = await connection.writeToStorage(wal.fileNum, 0x11, offset);
      if (!sent) throw StateError('Device read command refused');
      endReached = await completer.future.timeout(const Duration(minutes: 10));
    } on TimeoutException {
      Logger.debug(
        'StorageSync: File ${wal.fileNum} OVERALL TIMEOUT. offset=$offset/${wal.storageTotalBytes} frames=$receivedFrames',
      );
    } catch (e) {
      Logger.debug('StorageSync: File ${wal.fileNum} ERROR: $e. offset=$offset/${wal.storageTotalBytes}');
    } finally {
      if (_isCancelled || !endReached || hasError || writeFailed) {
        try {
          await connection.stopStorageSync();
          Logger.debug('StorageSync: STOP sent on the source connection');
        } catch (e) {
          Logger.debug('StorageSync: STOP failed: $e');
        }
      }
      if (identical(_activeTransfer, completer)) _activeTransfer = null;
      timeoutTimer.cancel();
      audioIdleTimer?.cancel();
      if (!endReached || hasError) wal.deviceDownloadFraction = null;
    }

    Future<void> saveRest() async {
      if (writeFailed || receivedFrames <= saver.frames) return;
      final captureClock = deviceFileCaptureClock(
        deviceSeconds: wal.timerStart,
        durationSeconds: receivedFrames ~/ fps,
        nowSeconds: nowSeconds,
        existingRun: wal.clockRun,
      );
      await save(start: captureClock.start, clockRun: captureClock.run, includeTail: true);
    }

    Timer? endTimer;
    try {
      final complete = endReached && offset >= wal.storageTotalBytes && !hasError && !_isCancelled;
      // The pendant has nothing more to send, unless this is still its delete.
      if (!complete) await _stopListening();
      await writer;
      await saveRest();
      // A command that arrives while the pendant deletes the file it just sent can
      // hit the next recording, so wait for its end byte. A LIST settles it after that.
      var ended = false;
      if (complete && !writeFailed && !_isCancelled) {
        endTimer = _transferTimer(_ownDeleteTimeout, () {
          if (!end.isCompleted) end.complete(false);
        });
        ended = await end.future;
      }
      await _stopListening();
      // In the last block the pendant can have sent, and deleted, what did not arrive.
      if (wal.storageTotalBytes - offset < StoragePacketSpool.blockBytes) receivedFrames += spool.finish();
      await saveRest();
      if (spool.misplaced) {
        if (checkpoint != null) await StorageDownloadCheckpoint.remove(checkpoint);
        wal.storageOffset = 0;
      }
      if (receivedFrames == 0) {
        Logger.debug('StorageSync: No opus frames parsed for file ${wal.fileNum} ($offset raw bytes)');
        return false;
      }
      // Nothing more is heard now, so this also covers what came while saving and before the end byte.
      final transferComplete = ended &&
          offset == wal.storageTotalBytes &&
          !hasError &&
          !spool.misplaced &&
          !_isCancelled &&
          !writeFailed &&
          saver.frames == receivedFrames &&
          _localSync?.sessionGeneration == admittedGeneration;
      Logger.debug(
        'StorageSync: File ${wal.fileNum} synced ($offset bytes, $receivedFrames frames, complete=$transferComplete)',
      );
      return transferComplete;
    } finally {
      endTimer?.cancel();
      if (identical(_activeEnd, end)) _activeEnd = null;
      spool.holdsUnsaved = receivedFrames > saver.frames;
    }
  }

  Future<void> _stopListening() async {
    final stream = _storageStream;
    _storageStream = null;
    await stream?.cancel();
  }

  int _storageFileSeq = 0;

  Future<Wal> _writeChunkDurably(Wal wal, Iterable<List<int>> chunk, int timerStart, int admittedGeneration,
      {String? clockRun, Future<void> Function(Wal)? beforeRegistration}) async {
    final localSync = _localSync;
    if (localSync == null) throw StateError('LocalWalSync unavailable; chunk cannot be proven durable');
    return localSync.persistDeviceChunk(
        source: wal,
        frames: chunk,
        timerStart: timerStart,
        admittedGeneration: admittedGeneration,
        clockRun: clockRun,
        beforeRegistration: beforeRegistration,
        stampFileDigest: beforeRegistration != null,
        nextCollisionSequence: () => _storageFileSeq++);
  }
}

/// Saves the frames of a spool as recording chunks. Each chunk records the
/// packet it ends in, so whoever continues starts exactly there.
class _SpoolSaver {
  _SpoolSaver(this._sync, this._wal, this._spool,
      {required DeviceFileLog log,
      required File cursor,
      required bool resumable,
      required String owner,
      required int generation,
      required this.frames})
      : _log = log,
        _cursor = cursor,
        _resumable = resumable,
        _owner = owner,
        _generation = generation;

  final StorageSyncImpl _sync;
  final Wal _wal;
  final StoragePacketSpool _spool;
  final DeviceFileLog _log;
  final File _cursor;

  /// Whether a later read of the file may start at the position in [_cursor].
  final bool _resumable;
  final String _owner;
  final int _generation;

  /// Frames of this recording that are durable on the phone.
  int frames;

  Future<void> save(int Function() received, {required int start, String? clockRun, bool includeTail = false}) async {
    final fps = _wal.codec.getFramesPerSecond();
    final chunkSize = sdcardChunkSizeSecs * fps;
    while (received() - frames >= chunkSize || (includeTail && received() > frames)) {
      final available = received() - frames;
      try {
        final chunks = _spool.chunksFromHere();
        final known = _log.known(frames, available, chunks);
        final count = known > 0 ? known : math.min(available, chunkSize);
        StorageDownloadPosition? reached() => _spool.packetDigest.isEmpty
            ? null
            : (
                offset: _spool.offset,
                skipFrames: _spool.skipFrames,
                frames: frames + count,
                packetDigest: _spool.packetDigest,
              );
        StorageDownloadPosition? prepared;
        if (known > 0) {
          prepared = reached();
        } else {
          final saved = await _sync._writeChunkDurably(_wal, chunks(count), start + frames ~/ fps, _generation,
              clockRun: clockRun, beforeRegistration: (chunk) async {
            final position = reached();
            if (position == null) return;
            await StorageDownloadCheckpoint.prepare(_cursor, position, chunk, _owner);
            prepared = position;
          });
          await _log.saved(frames, count, saved.fileSha256!);
        }
        frames += count;
        final position = prepared;
        if (position == null) continue;
        await StorageDownloadCheckpoint.commit(_cursor, position);
        if (_resumable) _wal.storageOffset = position.offset;
      } finally {
        _spool.releaseChunk();
      }
    }
  }
}
