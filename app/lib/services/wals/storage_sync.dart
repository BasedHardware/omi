import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/services.dart';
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

      final storageSub = _storageStream;
      if (storageSub != null) {
        unawaited(storageSub.cancel());
      }
      // The cancelled subscription delivers no more packets, so the data
      // callback never sees _isCancelled. End the file transfer here, or it
      // only ends at its 10-minute timeout.
      final transfer = _activeTransfer;
      if (transfer != null && !transfer.isCompleted) {
        transfer.complete(false);
      }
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
  Future<void> refreshWalsFromDevice() async {
    final device = _device;
    if (device == null) return;
    final attachment = _attachmentGeneration;
    if (_isSyncing) {
      Logger.debug('StorageSync.refreshWalsFromDevice: skipping — sync in progress');
      return;
    }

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
      Logger.debug('StorageSync.refreshWalsFromDevice: Found ${wals.length} files to sync');
    } catch (e) {
      Logger.debug('StorageSync: Error refreshing wals from device: $e');
    }
  }

  @override
  Future deleteWal(Wal wal) async {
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
  Future<void> deleteAllSyncedWals() async {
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
  Future<void> deleteAllPendingWals() async {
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

  /// Deletes files on the device via CMD_DELETE_FILE. Firmware re-indexes files
  /// after each delete (higher indices shift down by 1), so delete highest index
  /// first to keep remaining fileNums valid. Returns the ids whose delete was
  /// sent to the device; a delete that never left the phone (no device, no
  /// connection) attempts nothing and confirms nothing.
  Future<({Set<String> attempted, Set<String> confirmed})> _deleteWalsOnDevice(List<Wal> wals) async {
    final attempted = <String>{}, confirmed = <String>{};
    if (wals.isEmpty || _device == null || _isSyncing) return (attempted: attempted, confirmed: confirmed);
    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(_device!.id);
    if (connection == null) {
      Logger.debug('StorageSync._deleteWalsOnDevice: no connection, skipping firmware delete');
      return (attempted: attempted, confirmed: confirmed);
    }
    final targets = wals.where((w) => w.fileNum >= 0).toList()..sort((a, b) => b.fileNum.compareTo(a.fileNum));
    final deletedIds = targets.map((w) => w.id).toSet();
    int? lowestUnconfirmed;
    for (final wal in targets) {
      attempted.add(wal.id);
      try {
        final ok = await connection.deleteStorageFile(wal.fileNum);
        Logger.debug('StorageSync._deleteWalsOnDevice: deleted fileNum=${wal.fileNum} ok=$ok');
        if (ok) {
          confirmed.add(wal.id);
          // Firmware shifts remaining indices down by 1 for any file above the deleted one.
          for (final other in _wals) {
            if (deletedIds.contains(other.id)) continue;
            if (other.fileNum > wal.fileNum) {
              other.fileNum -= 1;
            }
          }
          await _removeCheckpoint(wal);
        }
      } catch (e) {
        Logger.debug('StorageSync._deleteWalsOnDevice: failed fileNum=${wal.fileNum}: $e');
      }
      if (!confirmed.contains(wal.id)) lowestUnconfirmed = wal.fileNum;
    }
    if (lowestUnconfirmed != null) await _rereadPositions(connection, lowestUnconfirmed);
    return (attempted: attempted, confirmed: confirmed);
  }

  @override
  Future<void> start() => _spoolStartup ??= _removeStaleSpool();

  Future<void>? _spoolStartup;

  static Future<File> _spoolFile() async => File('${(await getTemporaryDirectory()).path}/littlefs_download.spool');

  Future<void> _removeStaleSpool() async {
    try {
      final file = await _spoolFile();
      if (await file.exists()) await file.delete();
    } catch (e) {
      Logger.debug('StorageSync: could not clean up the startup spool: $e');
    }
  }

  @override
  Future stop() async {
    cancelSync();
    await _storageStream?.cancel();
  }

  @override
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress}) async {
    if (_isSyncing) throw StateError('Device transfer already in progress');
    if (_device == null) {
      Logger.debug('StorageSync.syncAll: _device is null, returning');
      return null;
    }

    // Use already-populated _wals from getMissingWals() called earlier by WalSyncs.
    // Do NOT call getMissingWals() here — it creates a BLE subscription on the same
    // characteristic used for data transfer, causing subscription conflicts.
    var wals = _wals.where((w) => w.status == WalStatus.miss && w.storage == WalStorage.sdcard).toList();
    wals.sort((a, b) => a.timerStart.compareTo(b.timerStart));

    Logger.debug('StorageSync.syncAll: ${wals.length} files to sync');

    if (wals.isEmpty) {
      return null;
    }

    _resetSyncState();
    _isSyncing = true;

    DebugLogManager.logInfo('StorageSync: Starting sync of ${wals.length} files');

    var resp = SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);

    try {
      for (int i = 0; i < wals.length; i++) {
        if (_isCancelled) break;

        final wal = wals[i];
        if (wal.fileNum < 0) throw Exception('Recording position unknown; list the device files again');
        Logger.debug(
          'StorageSync: Downloading file ${i + 1}/${wals.length} (index=${wal.fileNum}, size=${wal.storageTotalBytes})',
        );
        bool complete = await _syncSingleFile(wal, progress: progress, fileIndex: i, totalFiles: wals.length);

        // If transfer was interrupted (BLE disconnect), save what we have and stop
        if (!complete) {
          Logger.debug('StorageSync: File ${wal.fileNum} incomplete, stopping download phase');
          listener.onWalUpdated();
          if (_isCancelled) break;
          throw Exception('Device transfer incomplete; recording kept on device');
        }

        wal.status = WalStatus.synced;
        wal.deviceDownloadFraction = null;

        await _deleteTransferredFile(wal, wals);

        // The recording is on the phone now, so it leaves the device list. After
        // a delete the firmware re-indexes its files, so wal.fileNum then names
        // another recording, which deleteAllSyncedWals would delete. A delete
        // that timed out here can still finish on the device, so drop it either
        // way; a file the device kept is listed again by the next refresh.
        _wals = _wals.where((w) => !identical(w, wal)).toList();
        listener.onWalUpdated();
      }
    } catch (e) {
      Logger.debug('StorageSync: Error during sync: $e');
      DebugLogManager.logError(e, null, 'StorageSync failed', {'device': _device?.id});
      if (!_isCancelled) rethrow;
    } finally {
      _isSyncing = false;
    }

    if (!_isCancelled) progress?.onWalSyncedProgress(1.0, speedKBps: _currentSpeedKBps);
    return resp;
  }

  /// Delete the file from device after successful BLE transfer (per PR #5905),
  /// only on the connection that served it, then shift [remaining] down.
  /// Returns whether the device deleted the file.
  Future<bool> _deleteTransferredFile(Wal wal, List<Wal> remaining) async {
    if (wal.fileNum < 0) return false;
    try {
      final srcConn = _activeSyncConnection;
      final srcDeviceId = _activeSyncDeviceId;
      var sameSource = srcConn != null && srcDeviceId != null && _device?.id == srcDeviceId && !_isCancelled;
      if (sameSource && _activeSyncEpoch != null) {
        try {
          sameSource = srcConn.connectionEpoch == _activeSyncEpoch;
        } catch (_) {}
      }
      if (!sameSource) {
        Logger.debug(
          'StorageSync: device/connection changed during persistence — keeping fileNum ${wal.fileNum} on device',
        );
      } else if (srcConn != null) {
        Logger.debug("StorageSync: Deleting file index ${wal.fileNum} after successful BLE sync");
        bool deleted = await srcConn.deleteStorageFile(wal.fileNum);
        Logger.debug("StorageSync: Delete file ${wal.fileNum} result: $deleted");

        // After deletion, firmware shifts indices — decrement remaining WALs (per PR #5905)
        if (deleted) {
          for (final other in remaining) {
            if (identical(other, wal)) continue;
            if (other.fileNum > wal.fileNum) {
              other.fileNum = other.fileNum - 1;
            }
          }
          await _removeCheckpoint(wal);
        } else {
          await _rereadPositions(srcConn, wal.fileNum);
        }
        return deleted;
      }
    } catch (e) {
      Logger.debug("StorageSync: Failed to delete file ${wal.fileNum}: $e (data is safe on phone)");
    }
    return false;
  }

  /// A delete with no success reply can still finish on the device, which then moves every file above
  /// [deletedAt] down one place, so a cached position may name another recording. The device answers a
  /// listing only once a running delete is over: take the positions from that listing, and drop the
  /// rows it does not show (all of them when it never answers) until the next refresh lists them.
  Future<void> _rereadPositions(DeviceConnection connection, int deletedAt) async {
    if (!_wals.any((w) => w.fileNum > deletedAt)) return;
    var files = <StorageFileInfo>[];
    try {
      for (var attempt = 0; attempt < 3 && files.isEmpty; attempt++) {
        // The late delete reply reads as an empty listing; let the real one pass before asking again.
        if (attempt > 0) await Future.delayed(const Duration(milliseconds: 700));
        files = await connection.listStorageFiles();
      }
    } catch (e) {
      Logger.debug('StorageSync: could not list the files after an unconfirmed delete: $e');
    }
    final positions = {for (final file in files) file.timestamp: file.index};
    for (final wal in _wals) {
      wal.fileNum = positions[wal.timerStart] ?? -1;
    }
    _wals = _wals.where((w) => w.fileNum >= 0).toList();
  }

  Future<void> _removeCheckpoint(Wal wal) async {
    try {
      final checkpoint = await StorageDownloadCheckpoint.forWal(wal);
      if (checkpoint != null) await StorageDownloadCheckpoint.remove(checkpoint);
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
      final complete = await _syncSingleFile(wal, progress: progress);
      if (!complete) {
        // Same as an interrupted syncAll: keep the file on the device and the
        // recording pending, but tell the caller nothing was transferred.
        throw Exception('Device transfer incomplete; recording kept on device');
      }
      wal.status = WalStatus.synced;
      if (await _deleteTransferredFile(wal, _wals)) {
        // Its index now belongs to the next file, so it must not stay listed
        // for deleteAllSyncedWals to delete again.
        _wals = _wals.where((w) => !identical(w, wal)).toList();
      }
      progress?.onWalSyncedProgress(1.0, speedKBps: _currentSpeedKBps);
    } catch (e) {
      Logger.debug('StorageSync: Error syncing file: $e');
      rethrow;
    } finally {
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.deviceDownloadFraction = null;
      _isSyncing = false;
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
  /// Returns true if transfer completed fully, false if interrupted (BLE disconnect, timeout).
  Future<bool> _syncSingleFile(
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
    try {
      _activeSyncEpoch = connection.connectionEpoch;
    } catch (_) {
      _activeSyncEpoch = null;
    }
    _downloadStartTime = DateTime.now();
    _totalBytesDownloaded = 0;

    final nowSeconds = _clock().millisecondsSinceEpoch ~/ 1000;
    final useDeviceTime = useDeviceCaptureTime(wal.timerStart, nowSeconds);
    // An estimated start requires the duration of the entire decoded file.
    // Stage those packets on disk and publish them once the duration is known.
    final owner = SharedPreferencesUtil().uid;
    final checkpoint = useDeviceTime ? await StorageDownloadCheckpoint.forWal(wal) : null;
    if (localSync is LocalWalSyncImpl) await localSync.walReady;
    if (checkpoint != null) {
      await StorageDownloadCheckpoint.recover(checkpoint, (name) async {
        for (final candidate in await localSync.getAllWals()) {
          if (candidate.filePath == name &&
              await localSync.hasDurableWal(candidate, admittedGeneration: admittedGeneration)) {
            return candidate;
          }
        }
        return null;
      });
    }
    final resume = await StorageDownloadCheckpoint.read(checkpoint, wal.storageTotalBytes);
    wal.storageOffset = resume?.offset ?? 0;
    await start();
    if (_isCancelled || attachment != _attachmentGeneration) return false;

    // In the worst case a packet carries one payload byte and needs two spool
    // header bytes. The cap is enforced before any part of a packet is written.
    final capacity = 3 * (wal.storageTotalBytes - wal.storageOffset);
    final release = await localSync.reserveStorageSpool(capacity, admittedGeneration: admittedGeneration);
    if (release == null) throw StateError('Storage admission refused for LittleFS packet spool');

    File? spoolFile;
    StoragePacketSpool? spool;
    try {
      spoolFile = await _spoolFile();
      spool = await StoragePacketSpool.open(spoolFile,
          offset: wal.storageOffset, skipFrames: resume?.skipFrames ?? 0, capacity: capacity);
      if (_isCancelled || attachment != _attachmentGeneration || localSync.sessionGeneration != admittedGeneration) {
        return false;
      }
      return await _receiveFile(
        wal,
        connection,
        spool,
        resume: resume,
        checkpoint: checkpoint,
        owner: owner,
        admittedGeneration: admittedGeneration,
        nowSeconds: nowSeconds,
        useDeviceTime: useDeviceTime,
        progress: progress,
        fileIndex: fileIndex,
        totalFiles: totalFiles,
      );
    } finally {
      try {
        if (spool != null) {
          testPeakRetainedFrameBytes = spool.peakRetainedFrameBytes;
          await spool.close();
        }
      } finally {
        try {
          if (spoolFile != null && await spoolFile.exists()) await spoolFile.delete();
        } on FileSystemException catch (e) {
          Logger.debug('StorageSync: could not delete packet spool: $e');
        } finally {
          release();
        }
      }
    }
  }

  Future<bool> _receiveFile(
    Wal wal,
    DeviceConnection connection,
    StoragePacketSpool spool, {
    required StorageDownloadPosition? resume,
    required File? checkpoint,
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
    var offset = wal.storageOffset;
    var receivedFrames = resume?.frames ?? 0;
    var durableFrames = receivedFrames;
    bool firstDataReceived = false;
    bool hasError = false;
    bool hasParseGap = false;
    bool writeFailed = false;
    bool resumeMismatch = false;
    Timer? timeoutTimer;
    Timer? audioIdleTimer;
    int packetCount = 0;
    Future<void>? writer;

    Future<void> drain({required int start, String? clockRun, bool includeTail = false}) async {
      try {
        while (receivedFrames - durableFrames >= chunkSize || (includeTail && receivedFrames > durableFrames)) {
          final available = receivedFrames - durableFrames;
          final count = available >= chunkSize ? chunkSize : available;
          try {
            StorageDownloadPosition? prepared;
            await _writeChunkDurably(wal, spool.readChunk(count), start + durableFrames ~/ fps, admittedGeneration,
                clockRun: clockRun,
                beforeRegistration: checkpoint == null
                    ? null
                    : (chunk) async {
                        if (hasParseGap) return;
                        final position = (
                          offset: spool.offset,
                          skipFrames: spool.skipFrames,
                          frames: durableFrames + count,
                          packetDigest: spool.packetDigest,
                        );
                        await StorageDownloadCheckpoint.prepare(checkpoint, position, chunk, owner);
                        prepared = position;
                      });
            durableFrames += count;
            final position = prepared;
            if (position != null) {
              await StorageDownloadCheckpoint.commit(checkpoint!, position);
              wal.storageOffset = position.offset;
            }
          } finally {
            spool.releaseChunk();
          }
        }
      } catch (e) {
        Logger.debug('StorageSync: durable write failed for file ${wal.fileNum}: $e');
        writeFailed = true;
        if (!completer.isCompleted) completer.complete(false);
      }
    }

    void writeAvailableChunks() {
      if (!useDeviceTime || writer != null || receivedFrames - durableFrames < chunkSize) return;
      writer = Future<void>(() => drain(start: wal.timerStart)).whenComplete(() => writer = null);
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
          return;
        }
        if (value.isEmpty || hasError || completer.isCompleted) return;

        packetCount++;

        if (_audioLivenessOff && !firstDataReceived) audioReceived();

        // Single byte = status/end signal (matching existing sdcard_wal_sync pattern)
        if (value.length == 1) {
          Logger.debug(
            'StorageSync: Status byte: ${value[0]} for file ${wal.fileNum} offset=$offset frames=$receivedFrames',
          );
          if (value[0] == 0) {
            Logger.debug('StorageSync: Ack received (good to go)');
          } else if (value[0] == 3) {
            Logger.debug('StorageSync: Bad file size / cancel from device');
            hasError = true;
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
            hasError = true;
            if (!completer.isCompleted) {
              completer.complete(false);
            }
          }
          return;
        }

        var packetAudioBytes = 0;
        var parsedFrames = 0;
        if (value.length <= 4) {
          hasParseGap = true;
        } else {
          try {
            final atResumeBoundary = resume != null && offset == resume.offset;
            parsedFrames = spool.addPacket(value);
            if (atResumeBoundary) {
              if (parsedFrames < resume.skipFrames ||
                  StoragePacketSpool.digestPacket(value.sublist(4)) != resume.packetDigest) {
                // The identity or BLE packetization changed. Retry from zero.
                resumeMismatch = true;
                hasError = true;
                completer.complete(false);
                return;
              }
              parsedFrames -= resume.skipFrames;
            }
            packetAudioBytes = value.length - 4;
            offset += packetAudioBytes;
            receivedFrames += parsedFrames;
          } catch (e) {
            Logger.debug('StorageSync: could not stage storage packet: $e');
            hasError = true;
            completer.complete(false);
            return;
          }
        }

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

        // Check if we've received all expected data (per PR #5905)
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
      await _storageStream?.cancel();
      _storageStream = null;
      if (identical(_activeTransfer, completer)) _activeTransfer = null;
      timeoutTimer.cancel();
      audioIdleTimer?.cancel();
      if (!endReached || hasError) wal.deviceDownloadFraction = null;
    }

    await writer;
    if (resumeMismatch) {
      await StorageDownloadCheckpoint.remove(checkpoint!);
      wal.storageOffset = 0;
      return false;
    }
    if (receivedFrames == 0) {
      Logger.debug('StorageSync: No opus frames parsed for file ${wal.fileNum} ($offset raw bytes)');
      return false;
    }

    if (!writeFailed && receivedFrames > durableFrames) {
      final captureClock = deviceFileCaptureClock(
        deviceSeconds: wal.timerStart,
        durationSeconds: receivedFrames ~/ fps,
        nowSeconds: useDeviceTime ? nowSeconds : _clock().millisecondsSinceEpoch ~/ 1000,
        existingRun: wal.clockRun,
      );
      await drain(start: captureClock.start, clockRun: captureClock.run, includeTail: true);
    }

    final transferComplete = endReached &&
        offset >= wal.storageTotalBytes &&
        !hasError &&
        !hasParseGap &&
        !_isCancelled &&
        !writeFailed &&
        durableFrames == receivedFrames &&
        _localSync?.sessionGeneration == admittedGeneration;
    Logger.debug(
      'StorageSync: File ${wal.fileNum} synced ($offset bytes, $receivedFrames frames, complete=$transferComplete)',
    );
    return transferComplete;
  }

  int _storageFileSeq = 0;

  Future<void> _writeChunkDurably(Wal wal, Iterable<List<int>> chunk, int timerStart, int admittedGeneration,
      {String? clockRun, Future<void> Function(Wal)? beforeRegistration}) async {
    final localSync = _localSync;
    if (localSync == null) throw StateError('LocalWalSync unavailable; chunk cannot be proven durable');
    await localSync.persistDeviceChunk(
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
