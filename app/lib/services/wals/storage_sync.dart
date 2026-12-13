import 'package:omi/services/wals/local_wal_sync.dart';
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/services.dart';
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
  String? _confirmedInventoryDeviceId;
  String? _inventoryAttemptedDeviceId;
  int _attachmentGeneration = 0;

  StreamSubscription? _storageStream;
  Completer<bool>? _activeTransfer;
  String? _activeSyncDeviceId;
  DeviceConnection? _activeSyncConnection;
  int? _activeSyncEpoch;
  bool _firmwareStopRequested = false;

  bool get _firmwareCannotDeleteMultiFileWals => RingProtocol.hasUnsupportedMultiFileStorageFirmware(
        _device?.firmwareRevision,
      );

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
  static const _audioLivenessOff = bool.fromEnvironment(
    'OMI_STORAGE_AUDIO_LIVENESS_OFF',
  );
  // LittleFS 3.0.17–.19 can spend 500ms queueing + 15s reading, then retry
  // BLE -ENOMEM without a time bound. There is no progress heartbeat. Use a
  // conservative 60s DATA gap, not the ring protocol's 15s value.
  // Firmware evidence: app/docs/offline-storage-liveness.md.
  static const _audioIdleTimeout = Duration(seconds: 60);
  static const _firstAudioTimeout = _audioLivenessOff ? Duration(seconds: 5) : _audioIdleTimeout;

  StorageSyncImpl(
    this.listener, {
    Timer Function(Duration, void Function())? transferTimer,
    DateTime Function()? clock,
  })  : _transferTimer = transferTimer ?? ((delay, callback) => Timer(delay, callback)),
        _clock = clock ?? DateTime.now;

  @visibleForTesting
  set testWals(List<Wal> wals) {
    _wals = wals;
    final deviceId = _device?.id;
    _confirmedInventoryDeviceId = deviceId != null && wals.every((wal) => wal.device == deviceId) ? deviceId : null;
  }

  /// Whether this sync still holds files for [deviceId] that need an
  /// authoritative multi-file inventory before deletion can be confirmed.
  bool hasCachedWalsForDevice(String deviceId) => _wals.any((wal) => wal.device == deviceId);

  @visibleForTesting
  set testDevice(BtDevice? device) => setDevice(device);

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
    }
    _device = device;
    _inventoryAttemptedDeviceId = null;
    // A cached index is usable only after this device's current inventory has
    // been read. A device switch or reconnect must not reuse stale indexes.
    _confirmedInventoryDeviceId = null;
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
      connection ??= await ServiceManager.instance().device.ensureConnection(
            deviceId,
          );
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
      var connection = await ServiceManager.instance().device.ensureConnection(
            _device!.id,
          );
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

  /// Returns cached pending WALs from memory. Safe to call during sync — never
  /// touches BLE. Rows remain visible across disconnects and device switches;
  /// sync and delete operations separately require a confirmed owning inventory.
  @override
  Future<List<Wal>> getMissingWals() async {
    final deviceId = _device?.id;
    final inventoryAttempted = deviceId != null && _inventoryAttemptedDeviceId == deviceId;
    return _wals
        .where(
          (w) =>
              w.status == WalStatus.miss &&
              w.storage == WalStorage.sdcard &&
              (!inventoryAttempted || w.device == deviceId),
        )
        .toList();
  }

  /// Whether [wal] is still tracked by this sync. Its recordings share
  /// [WalStorage.sdcard] with the legacy SD card sync, so per-recording actions
  /// use this to reach the right sync. This is cache membership only: the
  /// receiving operation must still validate the active device and inventory.
  bool owns(Wal wal) => _wals.any((w) => identical(w, wal));

  /// Discover files on device via BLE. Must be called BEFORE syncAll() to populate _wals.
  /// Sends STOP command and subscribes to data characteristic — never call during an active sync.
  Future<bool> refreshWalsFromDevice() async {
    final device = _device;
    if (device == null) return false;
    final attachment = _attachmentGeneration;
    if (_isSyncing) {
      Logger.debug(
        'StorageSync.refreshWalsFromDevice: skipping — sync in progress',
      );
      return false;
    }
    _inventoryAttemptedDeviceId = device.id;
    _confirmedInventoryDeviceId = null;

    try {
      final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(device.id);
      if (connection == null || attachment != _attachmentGeneration) return false;

      final status = await connection.getStorageFileStats();
      if (attachment != _attachmentGeneration) return false;
      Logger.debug('StorageSync.refreshWalsFromDevice: status=$status');
      if (status == null || _device?.id != device.id) return false;
      if (status.fileCount == 0) {
        _wals = _wals.where((wal) => wal.device != device.id).toList();
        _confirmedInventoryDeviceId = device.id;
        return true;
      }

      // Stop any active auto-sync before listing (per PR #5905 pattern)
      await connection.stopStorageSync();
      await Future.delayed(const Duration(milliseconds: 500));
      if (attachment != _attachmentGeneration) return false;

      // Retry up to 3 times (per PR #5905 pattern)
      List<StorageFileInfo> files = [];
      for (int attempt = 0; attempt < 3 && files.isEmpty; attempt++) {
        if (attachment != _attachmentGeneration) return false;
        files = await connection.listStorageFiles();
        if (attachment != _attachmentGeneration) return false;
        Logger.debug(
          'StorageSync.refreshWalsFromDevice: listFiles attempt ${attempt + 1} returned ${files.length} files',
        );
        if (files.isEmpty && attempt < 2) {
          await Future.delayed(const Duration(milliseconds: 700));
        }
      }

      if (files.isEmpty) {
        return false;
      }

      BleAudioCodec codec = await connection.getAudioCodec();
      if (attachment != _attachmentGeneration) return false;
      final pd = await device.getDeviceInfo(connection);
      if (attachment != _attachmentGeneration) return false;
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

      _wals = [..._wals.where((wal) => wal.device != device.id), ...wals];
      _confirmedInventoryDeviceId = device.id;
      Logger.debug(
        'StorageSync.refreshWalsFromDevice: Found ${wals.length} files to sync',
      );
      return true;
    } catch (e) {
      Logger.debug('StorageSync: Error refreshing wals from device: $e');
      return false;
    }
  }

  @override
  Future deleteWal(Wal wal) async {
    if (wal.storage != WalStorage.sdcard || !_wals.any((w) => w.id == wal.id)) return;
    final device = _device;
    if (device == null) {
      // Keep the cached row visible while disconnected. The caller can retry
      // after reconnecting and confirming this row's owning device inventory.
      listener.onWalUpdated();
      return;
    }
    if (wal.device != device.id) {
      // Not this device's recording (e.g. left by a device this phone no
      // longer pairs with): drop the stale local row, nothing to delete.
      _wals = _wals.where((w) => w.id != wal.id).toList();
      listener.onWalUpdated();
      if (wal.status != WalStatus.synced)
        throw StateError(
          "Owning device is unavailable; only cached row removed",
        );
      return;
    }
    if (_confirmedInventoryDeviceId != device.id) {
      throw StateError('Current device file indexes have not been confirmed');
    }
    if (_firmwareCannotDeleteMultiFileWals) {
      listener.onWalUpdated();
      throw StateError(
        'Connected firmware does not support multi-file storage deletion',
      );
    }
    // A delete that was attempted drops the row whatever the reply said: the
    // positional file index is potentially burned (FC-deleted-device-file-
    // stays-addressable) and the next listing re-adds a file that survived.
    // Only a delete that never reached the device — no connection — keeps the
    // row, so it cannot resurrect as "new" on the next listing (#14688).
    final outcome = await _deleteWalsOnDevice([wal]);
    if (!outcome.attempted.contains(wal.id)) {
      Logger.debug(
        'StorageSync.deleteWal: delete of ${wal.id} never reached the device, keeping WAL',
      );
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
    if (_firmwareCannotDeleteMultiFileWals && toDelete.isNotEmpty) {
      _wals = _wals.where((w) => !stale.contains(w.id)).toList();
      _logStaleRowsDropped('synced', stale.length);
      listener.onWalUpdated();
      throw StateError(
        'Connected firmware does not support multi-file storage deletion',
      );
    }
    final outcome = await _deleteWalsOnDevice(toDelete);
    _wals = _wals
        .where(
          (w) => !stale.contains(w.id) && (w.status != WalStatus.synced || !outcome.attempted.contains(w.id)),
        )
        .toList();
    _logStaleRowsDropped('synced', stale.length);
    _logNeverAttemptedClear(
      'storage_synced_clear_kept',
      toDelete,
      outcome.attempted,
    );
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
    if (_firmwareCannotDeleteMultiFileWals && toDelete.isNotEmpty) {
      _wals = _wals.where((w) => !stale.contains(w.id)).toList();
      _logStaleRowsDropped('miss', stale.length);
      listener.onWalUpdated();
      throw StateError(
        'Connected firmware does not support multi-file storage deletion',
      );
    }
    final outcome = await _deleteWalsOnDevice(toDelete);
    // Attempted deletes drop their rows whatever the reply said (a positional
    // index a delete may have removed is burned; the listing re-adds
    // survivors). Rows the clear never attempted — no device, no connection —
    // stay listed, so a clear run with the pendant away does not remove rows
    // whose audio is still on the device and resurrect them as "new"
    // recordings on the next scan (#14688).
    _wals = _wals
        .where(
          (w) => !stale.contains(w.id) && (w.status != WalStatus.miss || !outcome.attempted.contains(w.id)),
        )
        .toList();
    _logStaleRowsDropped('miss', stale.length);
    _logNeverAttemptedClear(
      'storage_pending_clear_kept',
      toDelete,
      outcome.attempted,
    );
    listener.onWalUpdated();
    if (stale.isNotEmpty || !outcome.confirmed.containsAll(toDelete.map((w) => w.id))) {
      throw StateError("Some device deletions were not confirmed");
    }
  }

  void _logStaleRowsDropped(String cleared, int count) {
    if (count == 0) return;
    DebugLogManager.logEvent('storage_clear_stale_rows_dropped', {
      'cleared': cleared,
      'stale': count,
    });
  }

  void _logNeverAttemptedClear(
    String event,
    List<Wal> intended,
    Set<String> attempted,
  ) {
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
  Future<({Set<String> attempted, Set<String> confirmed})> _deleteWalsOnDevice(
    List<Wal> wals,
  ) async {
    final attempted = <String>{}, confirmed = <String>{};
    final device = _device;
    if (wals.isEmpty || device == null || _confirmedInventoryDeviceId != device.id || _isSyncing) {
      return (attempted: attempted, confirmed: confirmed);
    }
    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(device.id);
    if (connection == null) {
      Logger.debug(
        'StorageSync._deleteWalsOnDevice: no connection, skipping firmware delete',
      );
      return (attempted: attempted, confirmed: confirmed);
    }
    final targets = wals.where((w) => w.device == device.id && w.fileNum >= 0).toList()
      ..sort((a, b) => b.fileNum.compareTo(a.fileNum));
    final deletedIds = targets.map((w) => w.id).toSet();
    for (final wal in targets) {
      attempted.add(wal.id);
      try {
        final ok = await connection.deleteStorageFile(wal.fileNum);
        Logger.debug(
          'StorageSync._deleteWalsOnDevice: deleted fileNum=${wal.fileNum} ok=$ok',
        );
        if (ok) {
          confirmed.add(wal.id);
          // Firmware shifts remaining indices down by 1 for any file above the deleted one.
          for (final other in _wals) {
            if (deletedIds.contains(other.id)) continue;
            if (other.fileNum > wal.fileNum) {
              other.fileNum -= 1;
            }
          }
        }
      } catch (e) {
        Logger.debug(
          'StorageSync._deleteWalsOnDevice: failed fileNum=${wal.fileNum}: $e',
        );
      }
    }
    if (!confirmed.containsAll(attempted)) _confirmedInventoryDeviceId = null;
    return (attempted: attempted, confirmed: confirmed);
  }

  @override
  void start() {}

  @override
  Future stop() async {
    cancelSync();
    await _storageStream?.cancel();
  }

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    final device = _device;
    if (device == null || _confirmedInventoryDeviceId != device.id) {
      Logger.debug('StorageSync.syncAll: _device is null, returning');
      return null;
    }

    // Use already-populated _wals from getMissingWals() called earlier by WalSyncs.
    // Do NOT call getMissingWals() here — it creates a BLE subscription on the same
    // characteristic used for data transfer, causing subscription conflicts.
    var wals = _wals
        .where(
          (w) => w.device == device.id && w.status == WalStatus.miss && w.storage == WalStorage.sdcard,
        )
        .toList();
    wals.sort((a, b) => a.timerStart.compareTo(b.timerStart));

    Logger.debug('StorageSync.syncAll: ${wals.length} files to sync');

    if (wals.isEmpty) {
      return null;
    }

    _resetSyncState();
    _isSyncing = true;

    DebugLogManager.logInfo(
      'StorageSync: Starting sync of ${wals.length} files',
    );

    var resp = SyncLocalFilesResponse(
      newConversationIds: [],
      updatedConversationIds: [],
    );

    try {
      for (int i = 0; i < wals.length; i++) {
        if (_isCancelled) break;

        final wal = wals[i];
        Logger.debug(
          'StorageSync: Downloading file ${i + 1}/${wals.length} (index=${wal.fileNum}, size=${wal.storageTotalBytes})',
        );
        bool complete = await _syncSingleFile(
          wal,
          progress: progress,
          fileIndex: i,
          totalFiles: wals.length,
        );

        // If transfer was interrupted (BLE disconnect), save what we have and stop
        if (!complete) {
          Logger.debug(
            'StorageSync: File ${wal.fileNum} incomplete, stopping download phase',
          );
          listener.onWalUpdated();
          if (_isCancelled) break;
          throw Exception(
            'Device transfer incomplete; recording kept on device',
          );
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
      DebugLogManager.logError(e, null, 'StorageSync failed', {
        'device': _device?.id,
      });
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
        Logger.debug(
          "StorageSync: Deleting file index ${wal.fileNum} after successful BLE sync",
        );
        bool deleted = await srcConn.deleteStorageFile(wal.fileNum);
        Logger.debug(
          "StorageSync: Delete file ${wal.fileNum} result: $deleted",
        );

        // After deletion, firmware shifts indices — decrement remaining WALs (per PR #5905)
        if (deleted) {
          for (final other in remaining) {
            if (identical(other, wal)) continue;
            if (other.fileNum > wal.fileNum) {
              other.fileNum = other.fileNum - 1;
            }
          }
        }
        return deleted;
      }
    } catch (e) {
      Logger.debug(
        "StorageSync: Failed to delete file ${wal.fileNum}: $e (data is safe on phone)",
      );
    }
    return false;
  }

  @override
  Future<SyncLocalFilesResponse?> syncWal({
    required Wal wal,
    IWalSyncProgressListener? progress,
  }) async {
    // Resetting the sync state here would hijack a drain that is still reading.
    if (_isSyncing) throw Exception('Device transfer already in progress');
    final device = _device;
    if (device == null || _confirmedInventoryDeviceId != device.id || wal.device != device.id) {
      throw StateError('Current device file indexes have not been confirmed');
    }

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

    return SyncLocalFilesResponse(
      newConversationIds: [],
      updatedConversationIds: [],
    );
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
    final admittedGeneration = _localSync?.sessionGeneration ?? -1;
    Logger.debug(
      'StorageSync._syncSingleFile: fileNum=${wal.fileNum} size=${wal.storageTotalBytes} offset=${wal.storageOffset}',
    );
    final device = _device;
    if (device == null || _confirmedInventoryDeviceId != device.id || wal.device != device.id) return false;

    final attachment = _attachmentGeneration;
    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(device.id);
    if (connection == null) throw Exception('Device not connected');
    if (attachment != _attachmentGeneration || _device?.id != device.id || _confirmedInventoryDeviceId != device.id)
      return false;

    _activeSyncDeviceId = device.id;
    _activeSyncConnection = connection;
    try {
      _activeSyncEpoch = connection.connectionEpoch;
    } catch (_) {
      _activeSyncEpoch = null;
    }
    _downloadStartTime = DateTime.now();
    _totalBytesDownloaded = 0;

    final completer = Completer<bool>();
    _activeTransfer = completer;
    List<List<int>> bytesData = [];
    int offset = wal.storageOffset;
    bool firstDataReceived = false;
    bool hasError = false;
    bool hasParseGap = false;
    Timer? timeoutTimer;
    Timer? audioIdleTimer;
    int packetCount = 0;

    void audioReceived() {
      firstDataReceived = true;
      timeoutTimer?.cancel();
      if (_audioLivenessOff) return;
      audioIdleTimer?.cancel();
      audioIdleTimer = _transferTimer(_audioIdleTimeout, () {
        if (completer.isCompleted) return;
        hasError = true;
        Logger.debug(
          'StorageSync: No audio data for file ${wal.fileNum} within ${_audioIdleTimeout.inSeconds}s',
        );
        completer.complete(false);
      });
    }

    // Throttle progress updates to every 200ms (per PR #5905)
    DateTime lastProgressUpdate = DateTime.now();
    const Duration progressInterval = Duration(milliseconds: 200);

    await _storageStream?.cancel();

    _storageStream = await connection.getBleStorageBytesListener(
      onStorageBytesReceived: (List<int> value) {
        if (_isCancelled) {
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
            'StorageSync: Status byte: ${value[0]} for file ${wal.fileNum} offset=$offset frames=${bytesData.length}',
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

        int packetAudioBytes = 0;
        final framesBeforePacket = bytesData.length;

        // Data packet: [timestamp:4 BE][audio_data:440] per notification.
        // Firmware writes 440-byte blocks with packed [size:1][frame:size]... and zero padding.
        // Each BLE notification is one complete block — parse independently.
        if (value.length <= 4) {
          hasParseGap = true;
        }
        if (value.length > 4) {
          var audioData = value.sublist(4);
          var audioLen = audioData.length;

          var packageOffset = 0;
          while (packageOffset < audioLen - 1) {
            var packageSize = audioData[packageOffset];
            if (packageSize == 0) {
              packageOffset += 1;
              continue;
            }
            if (packageOffset + 1 + packageSize >= audioLen) {
              break;
            }
            var frame = audioData.sublist(
              packageOffset + 1,
              packageOffset + 1 + packageSize,
            );
            bytesData.add(frame);
            packageOffset += packageSize + 1;
          }
          packetAudioBytes = audioLen;
          offset += audioLen;
        }

        // A control ACK, timestamp-only packet, padding or undecodable payload
        // proves no audio progress. Only parsed DATA starts/renews liveness.
        if (bytesData.length > framesBeforePacket) audioReceived();

        // Update speed and fire throttled progress
        if (packetAudioBytes > 0) {
          _updateSpeed(packetAudioBytes);

          final now = DateTime.now();
          if (now.difference(lastProgressUpdate) >= progressInterval) {
            lastProgressUpdate = now;
            if (wal.storageTotalBytes > 0) {
              double fileProgress = (offset / wal.storageTotalBytes).clamp(
                0.0,
                1.0,
              );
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

        // Check if we've received all expected data (per PR #5905)
        if (offset >= wal.storageTotalBytes) {
          Logger.debug(
            'StorageSync: File transfer complete: offset=$offset >= totalBytes=${wal.storageTotalBytes}, frames=${bytesData.length} pkts=$packetCount',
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
          'StorageSync: BLE stream closed for file ${wal.fileNum} (offset=$offset/${wal.storageTotalBytes}, frames=${bytesData.length})',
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
      // Send CMD_READ_FILE: writeToStorage(fileIndex, command=0x11, offset=0).
      // Command rejection/throws must settle the subscription and deadlines too.
      final sent = await connection.writeToStorage(wal.fileNum, 0x11, offset);
      if (!sent) throw StateError('Device read command refused');
      endReached = await completer.future.timeout(const Duration(minutes: 10));
    } on TimeoutException {
      Logger.debug(
        'StorageSync: File ${wal.fileNum} OVERALL TIMEOUT. offset=$offset/${wal.storageTotalBytes} frames=${bytesData.length}',
      );
    } catch (e) {
      Logger.debug(
        'StorageSync: File ${wal.fileNum} ERROR: $e. offset=$offset/${wal.storageTotalBytes}',
      );
    } finally {
      if (_isCancelled || !endReached || hasError) {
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

    bool transferComplete = endReached &&
        offset >= wal.storageTotalBytes &&
        !hasError &&
        !hasParseGap &&
        !_isCancelled &&
        bytesData.isNotEmpty;

    if (bytesData.isEmpty) {
      Logger.debug(
        'StorageSync: No opus frames parsed for file ${wal.fileNum} ($offset raw bytes)',
      );
      return false;
    }

    var chunkSize = sdcardChunkSizeSecs * wal.codec.getFramesPerSecond();
    int totalFrames = bytesData.length;
    int accurateDuration = totalFrames ~/ wal.codec.getFramesPerSecond();
    final captureClock = deviceFileCaptureClock(
      deviceSeconds: wal.timerStart,
      durationSeconds: accurateDuration,
      nowSeconds: _clock().millisecondsSinceEpoch ~/ 1000,
      existingRun: wal.clockRun,
    );
    int timerStart = captureClock.start;
    final clockRun = captureClock.run;
    int bytesLeft = 0;

    try {
      while (bytesData.length - bytesLeft >= chunkSize) {
        var chunk = bytesData.sublist(bytesLeft, bytesLeft + chunkSize);
        bytesLeft += chunkSize;
        await _writeChunkDurably(
          wal,
          chunk,
          timerStart,
          admittedGeneration,
          clockRun: clockRun,
        );
        timerStart += chunk.length ~/ wal.codec.getFramesPerSecond();
      }

      if (bytesLeft < bytesData.length) {
        var chunk = bytesData.sublist(bytesLeft);
        await _writeChunkDurably(
          wal,
          chunk,
          timerStart,
          admittedGeneration,
          clockRun: clockRun,
        );
      }
    } catch (e) {
      Logger.debug(
        'StorageSync: durable write failed for file ${wal.fileNum}: $e',
      );
      transferComplete = false;
    }

    Logger.debug(
      'StorageSync: File ${wal.fileNum} synced ($offset bytes, ${bytesData.length} frames, complete=$transferComplete)',
    );
    return transferComplete;
  }

  int _storageFileSeq = 0;

  Future<void> _writeChunkDurably(
    Wal wal,
    List<List<int>> chunk,
    int timerStart,
    int admittedGeneration, {
    String? clockRun,
  }) async {
    final localSync = _localSync;
    if (localSync == null)
      throw StateError(
        'LocalWalSync unavailable; chunk cannot be proven durable',
      );
    await localSync.persistDeviceChunk(
      source: wal,
      frames: chunk,
      timerStart: timerStart,
      admittedGeneration: admittedGeneration,
      clockRun: clockRun,
      nextCollisionSequence: () => _storageFileSeq++,
    );
  }
}
