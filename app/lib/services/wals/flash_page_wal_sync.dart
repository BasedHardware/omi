import 'package:omi/services/wals/local_wal_sync.dart';
import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/limitless_clock_drift.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

class FlashPageWalSyncImpl implements FlashPageWalSync {
  static const int pagesPerChunk = 25;
  static const Duration _persistBatchDuration = Duration(seconds: 90);

  List<Wal> _wals = [];
  BtDevice? _device;
  LocalWalSync? _localSync;

  StreamSubscription? _pageStream;

  int _oldestPage = 0;
  int _newestPage = 0;
  int _currentSession = 0;

  bool _isSyncing = false;
  bool _cancelRequested = false;
  bool _storageStatusUnavailable = false;
  bool _storageConfirmedDrained = false;

  FlashSyncStallReason _lastStallReason = FlashSyncStallReason.none;

  @override
  FlashSyncStallReason get lastStallReason => _lastStallReason;

  @override
  bool get isSyncing => _isSyncing;

  IWalSyncListener listener;

  final DateTime Function() _clock;

  @visibleForTesting
  Duration testPollInterval = const Duration(milliseconds: 500);

  @visibleForTesting
  int testMaxEmptyExtractions = 60;

  FlashPageWalSyncImpl(this.listener, {DateTime Function()? clock}) : _clock = clock ?? DateTime.now;

  @visibleForTesting
  set testWals(List<Wal> wals) => _wals = wals;

  @visibleForTesting
  List<Wal> get testWals => List.unmodifiable(_wals);

  @visibleForTesting
  set testDevice(BtDevice? device) => _device = device;

  DeviceConnection? _testConnection;
  Future<DeviceConnection?> Function(String deviceId)? _testEnsureConnection;

  @visibleForTesting
  set testConnection(DeviceConnection? connection) => _testConnection = connection;

  @visibleForTesting
  set testEnsureConnection(
    Future<DeviceConnection?> Function(String deviceId)? ensureConnection,
  ) =>
      _testEnsureConnection = ensureConnection;

  Future<DeviceConnection?> _ensureConnection(String deviceId) async {
    final testEnsureConnection = _testEnsureConnection;
    if (testEnsureConnection != null) return testEnsureConnection(deviceId);
    return ServiceManager.instance().device.ensureConnection(deviceId);
  }

  @override
  void setLocalSync(LocalWalSync localSync) {
    _localSync = localSync;
  }

  @override
  void cancelSync() {
    Logger.debug("FlashPageSync: Cancel requested");
    _cancelRequested = true;
  }

  /// Classifies a drain stall. [statusAfterStall] is the device status read
  /// after the stall fired; [endPageAtEnumeration] is the newest flash page
  /// the device reported when the pass was enumerated.
  ///
  /// `deviceFull`: zero free capture pages. A full pendant halts recording
  /// (red LED flash) but stays armed in recording mode, and in that state the
  /// firmware serves no flash pages — the drain starves until the user presses
  /// the button to leave recording mode. A full pendant cannot mint new pages,
  /// so this case never shows up as newest-page movement; it must be detected
  /// from the free-page counter.
  ///
  /// `recordingSuspected`: the device minted pages beyond the enumerated end
  /// while serving none to the drain — an open recording session is starving
  /// the drain.
  @visibleForTesting
  static FlashSyncStallReason classifyStall({
    required int endPageAtEnumeration,
    required Map<String, int>? statusAfterStall,
  }) {
    final freeAfter = statusAfterStall?['free_capture_pages'];
    if (freeAfter != null && freeAfter <= 0) {
      return FlashSyncStallReason.deviceFull;
    }
    final newestAfter = statusAfterStall?['newest_flash_page'];
    if (newestAfter != null && newestAfter > endPageAtEnumeration) {
      return FlashSyncStallReason.recordingSuspected;
    }
    return FlashSyncStallReason.unknown;
  }

  @visibleForTesting
  static int resumePageAfterDurablePage({
    required int startPage,
    required int lastDurablePageIndex,
  }) =>
      lastDurablePageIndex < startPage ? startPage : lastDurablePageIndex + 1;

  Future<Map<String, int>?> _getStorageStatus(String deviceId) async {
    var connection = _testConnection ?? await _ensureConnection(deviceId);
    if (connection == null) return null;

    try {
      final limitlessConnection = connection as LimitlessDeviceConnection;
      return await limitlessConnection.getStorageStatus();
    } catch (e) {
      Logger.debug(
        'FlashPageSync: Not a Limitless device or getStorageStatus not available: $e',
      );
      return null;
    }
  }

  Future<int?> _acknowledgeProcessedData(String deviceId, int upToIndex) async {
    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
    if (connection is! LimitlessDeviceConnection) throw StateError('Device is unavailable');
    return connection.acknowledgeProcessedData(upToIndex);
  }

  Future<void> _enableRealTimeMode(String deviceId) async {
    var connection = await ServiceManager.instance().device.ensureConnection(
          deviceId,
        );
    if (connection == null) return;

    if (connection is LimitlessDeviceConnection) {
      try {
        await connection.enableRealTimeMode();
      } catch (e) {
        Logger.debug('FlashPageSync: Could not enable real-time mode: $e');
      }
    }
  }

  @override
  Future deleteWal(Wal wal) async {
    if (wal.storage != WalStorage.flashPage || !_wals.any((w) => w.id == wal.id)) return;
    // Flash-page ACK releases processed audio; it is not a targeted erase for
    // pending recordings. Keep unsupported or active deletes visible (#24783).
    if (_isSyncing || wal.isSyncing || wal.status != WalStatus.synced || _device?.id != wal.device) {
      throw StateError('Device deletion is unavailable for this recording');
    }
    final acknowledgedIndex = await _acknowledgeProcessedData(
      wal.device,
      wal.storageTotalBytes,
    );
    if (acknowledgedIndex == null || acknowledgedIndex < wal.storageTotalBytes) {
      throw StateError('Device has not acknowledged this recording');
    }
    _wals.removeWhere((w) => w.id == wal.id);

    listener.onWalUpdated();
  }

  Future<List<Wal>> _getMissingWals() async {
    _storageStatusUnavailable = false;
    // Capture snapshot — setDevice(null) can be called concurrently during awaits
    final device = _device;
    if (device == null) return [];

    if (device.type != DeviceType.limitless) return [];

    // Transcribe Later owns the pendant's flash: the native drain engine writes it
    // to recordings, so the Sync-page WAL surface stands down while batch is on.
    if (SharedPreferencesUtil().batchModeEnabled) return [];

    String deviceId = device.id;
    List<Wal> wals = [];

    var storageStatus = await _getStorageStatus(deviceId);
    if (storageStatus == null || storageStatus.isEmpty) {
      _storageStatusUnavailable = true;
      _storageConfirmedDrained = false;
      _lastStallReason = FlashSyncStallReason.unknown;
      return _wals
          .where(
            (wal) => wal.device == deviceId && wal.storage == WalStorage.flashPage && wal.status == WalStatus.miss,
          )
          .toList();
    }
    _oldestPage = storageStatus['oldest_flash_page'] ?? 0;
    _newestPage = storageStatus['newest_flash_page'] ?? 0;
    _currentSession = storageStatus['current_storage_session'] ?? 0;

    int pageCount = _newestPage - _oldestPage + 1;
    _storageConfirmedDrained = pageCount <= 0;
    if (_storageConfirmedDrained) {
      _lastStallReason = FlashSyncStallReason.none;
      return [];
    }

    // Preserve the durable cursor across a device refresh. The pendant's
    // oldest-page pointer can lag it when an ACK is held, and rebuilding from
    // that pointer would persist the same audio again on auto-resume.
    final listed = _wals
        .where(
          (w) =>
              w.device == deviceId &&
              w.storage == WalStorage.flashPage &&
              w.status == WalStatus.miss &&
              w.storageOffset <= _newestPage + 1 &&
              w.storageTotalBytes >= _oldestPage,
        )
        .fold<Wal?>(
          null,
          (best, wal) => best == null || wal.storageOffset > best.storageOffset ? wal : best,
        );
    final startPage = listed != null && listed.storageOffset > _oldestPage ? listed.storageOffset : _oldestPage;
    final awaitingDurableAck = listed != null && listed.storageOffset == _newestPage + 1;

    // Each flash page contains ~1.4 seconds of audio
    pageCount = _newestPage - startPage + 1;
    if (pageCount <= 0 && !awaitingDurableAck) return [];
    int estimatedSeconds = awaitingDurableAck ? listed.seconds : (pageCount * secondsPerFlashPage).round();

    // The 30-page threshold applies only to newly discovered backlogs. Once a
    // WAL has been offered and advanced, keep its remaining range visible even
    // when a short retry has 30 or fewer pages left.
    if (pageCount > 30 || awaitingDurableAck || (listed != null && pageCount > 0)) {
      // Wal.id is device_timerStart. Reuse the previous recording identity when
      // the refreshed device range overlaps its locally pending page range.
      int timerStart = listed?.timerStart ?? DateTime.now().millisecondsSinceEpoch ~/ 1000 - estimatedSeconds;

      var connection = _testConnection ?? await _ensureConnection(deviceId);
      if (connection == null) {
        _storageStatusUnavailable = true;
        _storageConfirmedDrained = false;
        _lastStallReason = FlashSyncStallReason.unknown;
        return _wals
            .where(
              (wal) => wal.device == deviceId && wal.storage == WalStorage.flashPage && wal.status == WalStatus.miss,
            )
            .toList();
      }
      var pd = await device.getDeviceInfo(connection);
      String deviceModel = pd.modelNumber.isNotEmpty ? pd.modelNumber : "Limitless";

      wals.add(
        Wal(
          codec: BleAudioCodec.opus,
          timerStart: timerStart,
          status: WalStatus.miss,
          storage: WalStorage.flashPage,
          seconds: estimatedSeconds,
          storageOffset: startPage,
          storageTotalBytes: _newestPage,
          fileNum: _currentSession,
          device: device.id,
          deviceModel: deviceModel,
          totalFrames: pageCount * framesPerFlashPage,
          syncedFrameOffset: 0,
        ),
      );
    }

    return wals;
  }

  @override
  Future<List<Wal>> getMissingWals() async {
    return _wals
        .where(
          (w) => w.status == WalStatus.miss && w.storage == WalStorage.flashPage,
        )
        .toList();
  }

  @override
  Future start() async {
    _wals = await _getMissingWals();
    listener.onWalUpdated();
  }

  @override
  Future<bool> refreshWalsFromDevice() async {
    // Re-enumerate from the device's current flash-page pointers. ACKs sent
    // during a previous sync advance oldest_flash_page, so this re-reads the
    // remaining range. Without it, a second in-session Sync tap would reuse the
    // stale cached WAL (possibly already marked synced) and report "no data" —
    // forcing the user to relaunch the app to resume. Skip while a download is
    // in flight so we never swap the list out from under an active sync.
    if (_isSyncing) return false;
    final device = _device;
    if (device == null) return false;
    if (device.type != DeviceType.limitless) return true;
    if (SharedPreferencesUtil().batchModeEnabled) return true;
    _wals = await _getMissingWals();
    listener.onWalUpdated();
    return !_storageStatusUnavailable;
  }

  @override
  Future stop() async {
    _wals = [];
    _lastStallReason = FlashSyncStallReason.none;
    _storageStatusUnavailable = false;
    _storageConfirmedDrained = false;
    await _pageStream?.cancel();
  }

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    // A cached flash backlog can outlive discovery. Transcribe Later owns the
    // pendant in batch mode, so do not let an older cache start a competing
    // Dart drain after the mode toggle.
    if (SharedPreferencesUtil().batchModeEnabled) return null;

    _cancelRequested = false;

    int? globalStartPage;
    int globalEndPage = 0;
    bool drained = false;

    while (!_cancelRequested) {
      final wals = _wals
          .where(
            (w) => w.status == WalStatus.miss && w.storage == WalStorage.flashPage,
          )
          .toList();
      if (wals.isEmpty) {
        Logger.debug("FlashPageSync: All downloaded!");
        if (_storageConfirmedDrained) {
          drained = globalStartPage != null;
          _lastStallReason = FlashSyncStallReason.none;
        }
        break;
      }

      final int passStartPage = wals.map((w) => w.storageOffset).reduce((a, b) => a < b ? a : b);
      globalStartPage ??= passStartPage;
      for (final w in wals) {
        if (w.storageTotalBytes > globalEndPage) globalEndPage = w.storageTotalBytes;
      }

      for (var i = wals.length - 1; i >= 0; i--) {
        var wal = wals[i];

        wal.isSyncing = true;
        wal.syncStartedAt = DateTime.now();
        wal.syncMethod = SyncMethod.ble;
        listener.onWalUpdated();

        final completed = await _syncWal(
          wal,
          progress,
          globalStartPage: globalStartPage,
          globalEndPage: globalEndPage,
        );

        if (completed) {
          wal.status = WalStatus.synced;
        }

        wal.isSyncing = false;
        wal.syncStartedAt = null;
        wal.syncEtaSeconds = null;
        wal.syncSpeedKBps = null;
        wal.deviceDownloadFraction = null;
        listener.onWalUpdated();

        if (!completed && _cancelRequested) {
          Logger.debug("FlashPageSync: Stopping syncAll due to cancellation");
          break;
        }
      }

      if (_cancelRequested) break;

      await refreshWalsFromDevice();
      final resumeWals = _wals
          .where(
            (w) => w.status == WalStatus.miss && w.storage == WalStorage.flashPage,
          )
          .toList();
      if (resumeWals.isEmpty) {
        if (_storageConfirmedDrained) {
          drained = true;
          _lastStallReason = FlashSyncStallReason.none;
        }
        break;
      }

      final int resumeStartPage = resumeWals.map((w) => w.storageOffset).reduce((a, b) => a < b ? a : b);
      if (resumeStartPage <= passStartPage) {
        Logger.debug(
          "FlashPageSync: No forward progress past page $passStartPage; stopping auto-resume",
        );
        DebugLogManager.logWarning(
          'Flash page auto-resume halted: no forward progress',
          {'startPage': passStartPage},
        );
        break;
      }
      Logger.debug(
        "FlashPageSync: Auto-resuming flash-page sync from page $resumeStartPage",
      );
    }

    if (drained && !_cancelRequested) {
      progress?.onWalSyncedProgress(1.0);
    }

    return null;
  }

  @override
  Future<SyncLocalFilesResponse?> syncWal({
    required Wal wal,
    IWalSyncProgressListener? progress,
  }) async {
    _cancelRequested = false;
    // The list is rebuilt with new Wal objects when the pendant connects, on every
    // discovery wake and after each sync pass, while a recording page keeps the Wal
    // it was opened with. Match by id, as deleteWal does; the listing keeps the id.
    final walToSync = _wals.where((w) => w.storage == wal.storage && w.id == wal.id).firstOrNull;
    // Transfer to Phone reports any normal return as complete.
    if (walToSync == null) throw Exception('Device recording list changed; go back and try again');

    walToSync.isSyncing = true;
    walToSync.syncStartedAt = DateTime.now();
    listener.onWalUpdated();

    final completed = await _syncWal(walToSync, progress);

    if (completed) {
      walToSync.status = WalStatus.synced;
    }
    // If cancelled, status remains 'miss' so user can resume later

    walToSync.isSyncing = false;
    walToSync.syncStartedAt = null;
    walToSync.syncEtaSeconds = null;
    walToSync.syncSpeedKBps = null;
    walToSync.deviceDownloadFraction = null;

    listener.onWalUpdated();
    // A stall or error leaves the rest of the audio on the pendant. Only a user
    // cancel may return quietly; anything else would read as a finished transfer.
    if (!completed && !_cancelRequested) {
      throw Exception('Device transfer incomplete; recording kept on device');
    }
    return null;
  }

  /// Downloads flash page data from device and registers chunks with LocalWalSync.
  /// Returns true if sync completed successfully, false if cancelled or failed.
  Future<bool> _syncWal(
    Wal wal,
    IWalSyncProgressListener? progress, {
    int? globalStartPage,
    int? globalEndPage,
  }) async {
    if (_device == null) return false;

    final admittedGeneration = _localSync?.sessionGeneration ?? -1;

    String deviceId = _device!.id;
    LimitlessDeviceConnection? syncingConnection;

    try {
      var connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection == null) {
        Logger.debug("FlashPageSync: Could not get connection");
        DebugLogManager.logWarning(
          'Flash page sync: could not get device connection',
        );
        return false;
      }

      final limitlessConnection = connection as LimitlessDeviceConnection;
      syncingConnection = limitlessConnection;
      limitlessConnection.clearBuffer();
      await limitlessConnection.enableBatchMode();
      Logger.debug("FlashPageSync: Batch mode enabled");
      // Discovery alone cannot clear a stall; only a real new drain can.
      _lastStallReason = FlashSyncStallReason.none;

      _isSyncing = true;
      listener.onWalUpdated();

      final int startPage = wal.storageOffset;
      final int endPage = wal.storageTotalBytes;
      final int totalPages = endPage - startPage + 1;
      DebugLogManager.logEvent('flash_page_download_started', {
        'startPage': startPage,
        'endPage': endPage,
        'totalPages': totalPages,
      });
      int emptyExtractions = 0;
      final maxEmptyExtractions = testMaxEmptyExtractions;
      int? lastProcessedIndex;
      int? lastDurablePageIndex;
      int? lastAcknowledgedIndex;
      int? batchMaxIndex;

      Future<int?> acknowledgePage(int pageIndex) async {
        final acknowledged = await limitlessConnection.acknowledgeProcessedData(
          pageIndex,
        );
        if (acknowledged != null && (lastAcknowledgedIndex == null || acknowledged > lastAcknowledgedIndex!)) {
          lastAcknowledgedIndex = acknowledged;
        }
        return acknowledged;
      }

      // A prior pass may have persisted every page but received only a capped
      // ACK. Retry the ACK from the saved cursor without requesting or saving
      // the same audio again.
      if (wal.storageOffset == endPage + 1) {
        final acknowledgedIndex = await acknowledgePage(endPage);
        await limitlessConnection.enableRealTimeMode();
        _isSyncing = false;
        listener.onWalUpdated();
        if (acknowledgedIndex != null && acknowledgedIndex >= endPage) return true;
        final statusAfterStall = await _getStorageStatus(deviceId);
        _lastStallReason = classifyStall(
          endPageAtEnumeration: endPage,
          statusAfterStall: statusAfterStall,
        );
        return false;
      }

      final DateTime syncStartTime = DateTime.now();

      List<List<int>> accumulatedFrames = [];
      int? batchMinTimestamp;
      DateTime lastSaveTime = DateTime.now();
      int filesSaved = 0;

      bool syncComplete = false;

      while (!syncComplete) {
        final pageData = limitlessConnection.extractFramesWithSessionInfo();
        bool shouldSave = false;

        List<List<int>>? pendingFrames;
        int? pendingTimestamp;
        int? pendingMaxIndex;

        if (pageData != null) {
          emptyExtractions = 0;

          final opusFrames = pageData['opus_frames'] as List<List<int>>? ?? [];
          // Pendant flash pages keep the RTC they were written under. Subtract the
          // connect-time drift so filenames/session gaps match real-time conversations (#5734).
          // Only correct when a real page timestamp was parsed — DateTime.now() fallback
          // is already phone time and must not be double-corrected.
          final rawTimestampMs = pageData['timestamp_ms'] as int?;
          final phoneNowMs = _clock().millisecondsSinceEpoch;
          var timestampMs = LimitlessClockDrift.correctedFlashPageTimestampMs(
            pageTimestampMs: rawTimestampMs,
            clockDriftOffsetMs: limitlessConnection.clockDriftOffsetMs,
            phoneNowMs: phoneNowMs,
          );
          if (!deviceCaptureClockRepairOff &&
              (!LimitlessClockDrift.isUsableDeviceTimestamp(rawTimestampMs) ||
                  !useDeviceCaptureTime(
                    timestampMs ~/ 1000,
                    phoneNowMs ~/ 1000,
                  ))) {
            // Unknown time is not a recording gap. Estimate from this batch's
            // decoded duration at persistence, with its own clock-run token.
            timestampMs = 0;
          }
          final maxIndex = pageData['max_index'] as int?;

          if (maxIndex != null && (lastProcessedIndex == null || maxIndex > lastProcessedIndex)) {
            lastProcessedIndex = maxIndex;

            final pagesProcessed = lastProcessedIndex - startPage;

            final int progStart = globalStartPage ?? startPage;
            final int progEnd = globalEndPage ?? endPage;
            final int progTotal = progEnd - progStart;
            final progressPercent = progTotal > 0 ? (lastProcessedIndex - progStart) / progTotal : 0.0;

            // Calculate speed (pages per second) and ETA
            final elapsedSeconds = DateTime.now().difference(syncStartTime).inMilliseconds / 1000.0;
            double pagesPerSecond = 0;
            if (elapsedSeconds > 0) {
              pagesPerSecond = pagesProcessed / elapsedSeconds;
            }

            // Update WAL with sync progress info
            wal.syncedFrameOffset = pagesProcessed;
            if (pagesPerSecond > 0) {
              final pagesRemaining = progEnd - lastProcessedIndex;
              wal.syncEtaSeconds = (pagesRemaining / pagesPerSecond).round();
              // Convert pages/sec to approx KB/s (each page ~160 bytes of opus data)
              wal.syncSpeedKBps = pagesPerSecond * 0.16;
            }

            final double reportCap = globalStartPage != null ? 0.99 : 0.95;
            wal.deviceDownloadFraction = progressPercent.clamp(0.0, 1.0);
            progress?.onWalSyncedProgress(
              progressPercent.clamp(0.0, reportCap),
              speedKBps: wal.syncSpeedKBps,
            );
            listener.onWalUpdated();
          }

          if (opusFrames.isNotEmpty) {
            const sessionGapThresholdMs = 120000;
            if (batchMinTimestamp != null && accumulatedFrames.isNotEmpty) {
              final gap = (timestampMs - batchMinTimestamp).abs();
              if (gap > sessionGapThresholdMs) {
                shouldSave = true;
                pendingFrames = opusFrames;
                pendingTimestamp = timestampMs;
                pendingMaxIndex = maxIndex;
              }
            }

            if (!shouldSave) {
              if (batchMinTimestamp == null || timestampMs < batchMinTimestamp) {
                batchMinTimestamp = timestampMs;
              }
              accumulatedFrames.addAll(opusFrames);
              if (maxIndex != null && (batchMaxIndex == null || maxIndex > batchMaxIndex)) {
                batchMaxIndex = maxIndex;
              }
            }
          }
        } else {
          emptyExtractions++;
        }

        if (!shouldSave && accumulatedFrames.isNotEmpty) {
          if (DateTime.now().difference(lastSaveTime) >= _persistBatchDuration) {
            shouldSave = true;
          }
        }

        // Send periodic ACK for diagnostic-only pages (no audio accumulated)
        if (pageData != null && !shouldSave && accumulatedFrames.isEmpty && lastDurablePageIndex != null) {
          if (DateTime.now().difference(lastSaveTime) >= _persistBatchDuration) {
            try {
              final acknowledgedIndex = await acknowledgePage(
                lastDurablePageIndex,
              );
              if (acknowledgedIndex != null && acknowledgedIndex >= lastDurablePageIndex) {
                Logger.debug(
                  "FlashPageSync: Diagnostic-only ACK sent for page $lastDurablePageIndex",
                );
              } else {
                Logger.debug(
                  "FlashPageSync: Diagnostic-only ACK held at ${acknowledgedIndex ?? 'none'}",
                );
              }
              lastSaveTime = DateTime.now();
            } catch (e) {
              Logger.debug("FlashPageSync: Diagnostic ACK failed: $e");
            }
          }
        }

        if (shouldSave && accumulatedFrames.isNotEmpty) {
          await _saveBatchToFile(
            accumulatedFrames,
            batchMinTimestamp ?? DateTime.now().millisecondsSinceEpoch,
            wal,
            admittedGeneration,
          );

          filesSaved++;
          Logger.debug(
            "FlashPageSync: Saved batch #$filesSaved to disk (${accumulatedFrames.length} frames, ts=$batchMinTimestamp)",
          );

          if (batchMaxIndex != null) {
            lastDurablePageIndex = batchMaxIndex;
            try {
              final acknowledgedIndex = await acknowledgePage(
                lastDurablePageIndex,
              );
              Logger.debug(
                "FlashPageSync: Incremental ACK confirmed through ${acknowledgedIndex ?? 'none'}",
              );
            } catch (e) {
              Logger.debug("FlashPageSync: Incremental ACK failed: $e");
            }
          }

          accumulatedFrames.clear();
          batchMinTimestamp = null;
          batchMaxIndex = null;
          lastSaveTime = DateTime.now();

          if (pendingFrames != null && pendingFrames.isNotEmpty) {
            accumulatedFrames.addAll(pendingFrames);
            batchMinTimestamp = pendingTimestamp;
            batchMaxIndex = pendingMaxIndex;
          }
        }

        // Authoritative completion is reaching the newest page that existed at
        // enumeration — driven off the device's page pointer, not a transfer
        // lull. A gap in the BLE frame stream (backpressure or a device-side
        // pause between sessions) no longer counts as "fully drained".
        if (lastProcessedIndex != null && lastProcessedIndex >= endPage) {
          Logger.debug(
            "FlashPageSync: Reached newest page $endPage, download complete",
          );
          syncComplete = true;
        } else if (emptyExtractions >= maxEmptyExtractions) {
          Logger.debug(
            "FlashPageSync: Stream stalled at page ${lastProcessedIndex ?? startPage} before end $endPage; pausing for resume",
          );
          syncComplete = true;
        }

        // Check for cancellation request
        if (_cancelRequested) {
          Logger.debug(
            "FlashPageSync: Cancellation requested, saving progress and stopping",
          );

          // Save any accumulated frames before cancelling
          if (accumulatedFrames.isNotEmpty) {
            await _saveBatchToFile(
              accumulatedFrames,
              batchMinTimestamp ?? DateTime.now().millisecondsSinceEpoch,
              wal,
              admittedGeneration,
            );
            filesSaved++;
            Logger.debug(
              "FlashPageSync: Saved batch before cancel #$filesSaved to disk",
            );
            if (batchMaxIndex != null) lastDurablePageIndex = batchMaxIndex;
            accumulatedFrames.clear();
            batchMaxIndex = null;
          }

          // Send ACK for processed data
          if (lastDurablePageIndex != null) {
            try {
              final acknowledgedIndex = await acknowledgePage(
                lastDurablePageIndex,
              );
              if (acknowledgedIndex == null || acknowledgedIndex < lastDurablePageIndex) {
                Logger.debug(
                  "FlashPageSync: Cancel ACK held at ${acknowledgedIndex ?? 'none'}",
                );
              }

              // Update WAL to reflect remaining pages (for next sync attempt)
              final resumePage = resumePageAfterDurablePage(
                startPage: startPage,
                lastDurablePageIndex: lastDurablePageIndex,
              );
              wal.storageOffset = resumePage;
              final remainingPages = endPage >= resumePage ? endPage - resumePage + 1 : 0;
              if (remainingPages > 0) wal.seconds = (remainingPages * secondsPerFlashPage).round();
              Logger.debug(
                "FlashPageSync: Updated WAL - new start page: ${wal.storageOffset}, remaining: $remainingPages pages",
              );
            } catch (e) {
              Logger.debug("FlashPageSync: Cancel ACK failed: $e");
            }
          }

          // Switch back to real-time mode
          _isSyncing = false;
          wal.syncEtaSeconds = null;
          wal.syncSpeedKBps = null;
          wal.deviceDownloadFraction = null;
          listener.onWalUpdated();

          await limitlessConnection.enableRealTimeMode();
          Logger.debug(
            "FlashPageSync: Cancelled. $filesSaved files saved before cancellation",
          );
          DebugLogManager.logWarning('Flash page download cancelled', {
            'filesSaved': filesSaved,
            'lastProcessedIndex': lastProcessedIndex ?? 0,
          });
          return false; // Cancelled, not completed
        }

        await Future.delayed(testPollInterval);
      }

      if (accumulatedFrames.isNotEmpty) {
        await _saveBatchToFile(
          accumulatedFrames,
          batchMinTimestamp ?? DateTime.now().millisecondsSinceEpoch,
          wal,
          admittedGeneration,
        );
        filesSaved++;
        Logger.debug("FlashPageSync: Saved final batch #$filesSaved to disk");
        if (batchMaxIndex != null) lastDurablePageIndex = batchMaxIndex;

        if (lastDurablePageIndex != null) {
          try {
            final acknowledgedIndex = await acknowledgePage(
              lastDurablePageIndex,
            );
            Logger.debug(
              "FlashPageSync: Final ACK confirmed through ${acknowledgedIndex ?? 'none'}",
            );
          } catch (e) {
            Logger.debug("FlashPageSync: Final ACK failed: $e");
          }
        }
      }

      _isSyncing = false;

      // Clear sync progress info
      wal.syncEtaSeconds = null;
      wal.syncSpeedKBps = null;
      wal.deviceDownloadFraction = null;

      listener.onWalUpdated();

      // Final ACK before switching to real-time mode
      if (lastDurablePageIndex != null) {
        try {
          final acknowledgedIndex = await acknowledgePage(lastDurablePageIndex);
          Logger.debug(
            "FlashPageSync: Final cleanup ACK confirmed through ${acknowledgedIndex ?? 'none'}",
          );
        } catch (e) {
          Logger.debug("FlashPageSync: Final cleanup ACK failed: $e");
        }
      }

      final bool reachedEnd = lastProcessedIndex != null &&
          lastProcessedIndex >= endPage &&
          (lastDurablePageIndex == null ||
              (lastAcknowledgedIndex != null && lastAcknowledgedIndex! >= lastDurablePageIndex));

      // On a stall, classify it while still in batch mode (device-status
      // requests are answered in any mode — the RX handler parses them on
      // every notification). The pendant has no mode that serves flash pages
      // while a recording session is being written, so a newest-page pointer
      // that advanced past the enumerated end while the drain starved means
      // the pendant is actively recording.
      if (!reachedEnd && !_cancelRequested) {
        final statusAfterStall = await _getStorageStatus(deviceId);
        _lastStallReason = classifyStall(
          endPageAtEnumeration: endPage,
          statusAfterStall: statusAfterStall,
        );
        // Persist the evidence behind the classification: the post-stall status
        // read is the single signal that decides which message (if any) the user
        // sees. If a real full-pendant stall ever classifies as `unknown`
        // (silent success), this record shows whether the read came back null,
        // lacked `free_capture_pages`, or reported free pages we didn't expect —
        // the difference between "fix didn't engage" and "assumption was wrong".
        DebugLogManager.logEvent('flash_page_stall_classified', {
          'reason': _lastStallReason.name,
          'endPageAtEnumeration': endPage,
          'statusReadNull': statusAfterStall == null,
          'freeCapturePages': statusAfterStall?['free_capture_pages'],
          'newestFlashPage': statusAfterStall?['newest_flash_page'],
        });
      }

      await limitlessConnection.enableRealTimeMode();
      if (reachedEnd) {
        Logger.debug(
          "FlashPageSync: Download complete. $filesSaved files saved and registered with LocalWalSync",
        );
        DebugLogManager.logEvent('flash_page_download_completed', {
          'filesSaved': filesSaved,
        });
        if (globalStartPage == null) {
          progress?.onWalSyncedProgress(1.0);
        }
        return true; // Fully drained — safe for the caller to mark this WAL synced
      }

      // Stalled before the newest page. Advance the WAL to the first page we
      // have NOT pulled and leave it 'miss' (mirrors the cancel path above), so
      // the next sync resumes from here instead of marking the whole range
      // synced after only a partial download. refreshWalsFromDevice() re-reads
      // the device's advanced pointer on the next Sync.
      if (lastDurablePageIndex != null) {
        final resumePage = resumePageAfterDurablePage(
          startPage: startPage,
          lastDurablePageIndex: lastDurablePageIndex,
        );
        wal.storageOffset = resumePage;
        final remainingPages = endPage >= resumePage ? endPage - resumePage + 1 : 0;
        if (remainingPages > 0) wal.seconds = (remainingPages * secondsPerFlashPage).round();
        Logger.debug(
          "FlashPageSync: Partial download — resume start page ${wal.storageOffset}, $remainingPages pages remaining",
        );
      }
      DebugLogManager.logEvent('flash_page_download_partial', {
        'filesSaved': filesSaved,
        'lastProcessedIndex': lastProcessedIndex ?? 0,
        'lastDurablePageIndex': lastDurablePageIndex ?? -1,
        'endPage': endPage,
        'stallReason': _lastStallReason.name,
      });
      return false; // Not fully drained — WAL stays 'miss' for the next sync
    } catch (e) {
      Logger.debug("FlashPageSync: Error: $e");
      DebugLogManager.logError(e, null, 'Flash page download error');
      _isSyncing = false;

      // Clear sync progress info on error
      wal.syncEtaSeconds = null;
      wal.syncSpeedKBps = null;
      wal.deviceDownloadFraction = null;

      listener.onWalUpdated();
      syncingConnection?.releaseBatchDrainAfterSyncFailure();
      try {
        await _enableRealTimeMode(deviceId);
      } catch (_) {}
      return false; // Failed
    }
  }

  Future<String> _saveBatchToFile(
    List<List<int>> frames,
    int timestampMs,
    Wal sourceWal,
    int admittedGeneration,
  ) async {
    final localSync = _localSync;
    if (localSync == null) {
      throw StateError(
        'LocalWalSync unavailable; batch cannot be proven durable',
      );
    }
    // A Limitless drift correction is still device-derived time. Guard the
    // final persisted batch, using decoded audio duration if it is impossible.
    final captureClock = deviceFileCaptureClock(
      deviceSeconds: timestampMs ~/ 1000,
      durationSeconds: (frames.length / 50).ceil(),
      nowSeconds: _clock().millisecondsSinceEpoch ~/ 1000,
    );
    final persistedTimestampMs = captureClock.run == null ? timestampMs : captureClock.start * 1000;
    var seq = 0;
    final saved = await localSync.persistDeviceChunk(
      source: sourceWal,
      frames: frames,
      timerStart: captureClock.start,
      clockRun: captureClock.run,
      admittedGeneration: admittedGeneration,
      nextCollisionSequence: () => seq++,
      originalStorage: WalStorage.flashPage,
      codec: BleAudioCodec.opus,
      channel: 1,
      sampleRate: 16000,
      seconds: (frames.length / 50).ceil().clamp(1, 1 << 31),
      deviceModel: sourceWal.deviceModel ?? 'Limitless',
      fileName: () {
        final random = DateTime.now().microsecondsSinceEpoch % 10000;
        final run = captureClock.run == null ? '' : '_clke${captureClock.run}';
        return 'audio_limitless_opus_16000_1_fs320_r${random}_${seq++}${run}_$persistedTimestampMs.bin';
      },
    );
    return (await Wal.getFilePath(saved.filePath))!;
  }

  @override
  void setDevice(BtDevice? device) async {
    _lastStallReason = FlashSyncStallReason.none;
    _storageStatusUnavailable = false;
    _device = device;
    if (device != null && device.type == DeviceType.limitless) {
      final wals = await _getMissingWals();
      // Only assign if _device hasn't changed during the await (e.g. concurrent setDevice(null))
      if (_device?.id == device.id) {
        _wals = wals;
      }
    } else {
      _wals = [];
    }
    listener.onWalUpdated();
  }

  @override
  Future<void> deleteAllSyncedWals() async {
    final syncedWals = _wals.where((w) => w.status == WalStatus.synced).toList();
    await _deleteEachWal(syncedWals);
  }

  @override
  Future<void> deleteAllPendingWals() async {
    final pendingWals = _wals
        .where(
          (w) => w.status == WalStatus.miss || w.status == WalStatus.corrupted,
        )
        .toList();
    await _deleteEachWal(pendingWals);
  }

  Future<void> _deleteEachWal(List<Wal> wals) async {
    Object? firstError;
    StackTrace? firstStackTrace;
    for (final wal in wals) {
      try {
        await deleteWal(wal);
      } catch (error, stackTrace) {
        firstError ??= error;
        firstStackTrace ??= stackTrace;
      }
    }
    if (firstError != null) Error.throwWithStackTrace(firstError, firstStackTrace!);
  }
}
