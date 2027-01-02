import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/audio_backlog.dart';
import 'dart:async';
import 'package:omi/services/wals/ring_custody_diagnostics.dart';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';

import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

import 'package:omi/backend/http/api/users.dart' show DevicePairingState;
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/device_pairing_state.dart';
import 'package:omi/services/experiments/wal_source_positions.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/ring_dropped_baseline.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/legacy_framed_records.dart';
import 'package:omi/services/wals/legacy_ring_read_guard.dart';
import 'package:omi/services/wals/legacy_ring_backoff.dart';
import 'package:omi/services/wals/ring_bulk_pacing.dart';
import 'package:omi/services/wals/ring_framing.dart';
import 'package:omi/services/wals/legacy_ring_windows.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/ring_drain_policy.dart' show waitForRingRead, decodeCustodyRingAudio;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/undecodable_ring_records.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// Ring-buffer storage sync for firmware 3.0.20+ (omi PR #7216).
///
/// Wire layout (per record, packet_size = 444 bytes):
///   [timestamp:4 BE][audio_payload:440]
/// The 440-byte payload uses the same packed [size:1][frame:size]... framing
/// as the multi-file protocol, so the audio parser is reused unchanged.
///
/// Notifications on the control characteristic carry an opcode byte:
///   0x01 ACK             [0x01][status]
///   0x02 INFO            [0x02][read:u64 BE][write:u64 BE][cap:u32 BE][dropped:u64 BE][pkt_size:u16 BE]
///   0x03 DATA            [0x03][raw_bytes...]   <-- not aligned to record boundaries
///   0x04 DONE            [0x04][status][next_seq:u64 BE]
///   0x05 READ_BEGIN      [0x05][transfer_start_seq:u64 BE][packet_count:u32 BE]
///
/// Data-safety invariant: the device-side read frontier is released ONLY for
/// records proven durable on the phone — file bytes fsynced AND the WAL index
/// save completed. With CAP_APP_ACK_RECLAIM an incarnation-scoped ADVANCE_ID
/// may run incrementally per durable chunk; otherwise a single anonymous
/// ADVANCE is sent after a DONE that consumed the expected records. Legacy
/// firmware may reclaim during BLE delivery; interruption can lose its RAM
/// tail. Custody firmware preserves ONLY unadvanced records; already durable
/// chunk advances remain. Interrupted custody reads still commit their exact
/// indexed prefix; an epoch change retains receipts for the next connection.
/// Unproven records remain on the pendant. Legacy completion rules stay intact.
/// Device-clock steps between consecutive ring records above this are a real
/// recording gap (pendant off, or a clock correction), never one recording.
const ringRecordGapBreakSeconds = 60;

/// Where a ring record sits on the recording timeline.
///
/// [breaks]: the record starts a new contiguous recording, so no chunk may span
/// it. [run]: non-null when the record's time is not trustworthy (see
/// [Wal.clockRun]). A backwards step means the pendant restarted with a clock
/// restored from its last phone sync: those times are stale, so the stretch
/// gets its own run until the next discontinuity. Without a valid RTC every
/// record shares one estimated run.
({bool breaks, String? run}) ringRecordClockBoundary({
  required int? previousTs,
  required int ts,
  required bool rtcValid,
  required String? currentRun,
}) {
  if (!rtcValid || ts <= 0) {
    return (breaks: false, run: currentRun ?? Wal.newClockRun());
  }
  if (previousTs == null) return (breaks: false, run: currentRun);
  // A device-clocked record after an untimed one starts a new recording.
  if (previousTs <= 0) return (breaks: true, run: null);
  final step = ts - previousTs;
  if (step < 0) return (breaks: true, run: Wal.newClockRun());
  if (step > ringRecordGapBreakSeconds) return (breaks: true, run: null);
  return (breaks: false, run: currentRun);
}

/// Records fetched per read on firmware where the phone owns reclaim: about
/// 40 seconds of transfer and 1.2 MB in memory. Each read is stored and the
/// pendant advanced past it before the next is requested, so a dropped link
/// costs at most one of these and nothing is downloaded twice.
const int ringReadWindowRecords = 2700;

/// What the reads of one sync pass over the ring share.
class _RingPass {
  _RingPass({
    required this.wal,
    required this.progress,
    required this.connection,
    required this.epoch,
    required this.ringInfo,
    required this.rtcValid,
    required this.phoneNow,
    required this.deviceId,
    required this.effectiveCaps,
    required this.ringId,
    required this.droppedDelta,
    required this.admittedGeneration,
    required this.usesLegacyFraming,
    required this.legacyNoCaptureMute,
    required this.legacyAppReclaim,
    required this.manual,
    required this.custodyCapable,
    required this.isStableHardwareSerial,
    required this.wasLocallyPaired,
    required this.nowUtc,
    this.pairingState,
    this.pairingCheckAttempted = false,
  });

  static const Duration _newAccountSkipWindow = Duration(hours: 24);

  final Wal wal;
  final IWalSyncProgressListener? progress;
  final DeviceConnection connection;
  final int epoch;
  final RingInfo ringInfo;
  final bool rtcValid;
  final int phoneNow;
  final String deviceId;
  final int effectiveCaps;
  final int? ringId;
  final int? droppedDelta;
  final int admittedGeneration;
  final bool usesLegacyFraming;
  final bool legacyNoCaptureMute;
  final bool legacyAppReclaim;
  final bool manual;
  final bool custodyCapable;
  final bool isStableHardwareSerial;
  final bool wasLocallyPaired;
  final DateTime nowUtc;
  DevicePairingState? pairingState;
  bool pairingCheckAttempted;
  bool prePairingPrefixEnded = false;
  int recordsSkippedPrePairing = 0;
  bool sawNonSkippedUptimeRecord = false;

  bool? get shouldSkipLeadingPrePairing {
    if (!custodyCapable || prePairingPrefixEnded) return false;
    if (!isStableHardwareSerial || wasLocallyPaired) return false;
    final state = pairingState;
    if (state == null) return null;
    if (state.previouslyPaired) return false;
    final firstDevicePairedAt = state.firstDevicePairedAt;
    if (firstDevicePairedAt != null && firstDevicePairedAt.isNotEmpty) {
      return true;
    }
    if (state.isFirstTimeBuyer != null) {
      return state.isFirstTimeBuyer!;
    }
    final accountCreatedRaw = state.accountCreatedAt;
    if (accountCreatedRaw == null || accountCreatedRaw.isEmpty) return false;
    final accountCreatedAt = DateTime.tryParse(accountCreatedRaw)?.toUtc();
    if (accountCreatedAt == null) return false;
    return nowUtc.difference(accountCreatedAt) <= _newAccountSkipWindow;
  }

  /// The unread range as it stood when the pass began. The pass does not chase
  /// records written after that.
  int get startSeq => ringInfo.readSeq;
  int get endSeq => ringInfo.writeSeq;

  int recordsCredited = 0;
  int recordsDownloaded = 0;
  int recordsDeduped = 0;
  int held = 0; // Records the last read left unread: what follows them decides who wrote them.
  LegacyRingPassFix? legacy; // Bounded legacy windows, receipts and backoff.
  bool linkLost = false;

  // Recording continuity across the reads of one pass. A recording that spans
  // two reads is still one recording: it keeps its clock run and, when the
  // pendant has no usable clock, one estimated start with frames counted on.
  int? lastRecordTs;
  int? lastRawRecordTs;
  String? clockRun;
  int? firstRecordTs;
  int elapsedFrames = 0;

  /// Records were released without being read, so the next read does not
  /// continue the recording the last one ended in.
  void breakContinuity() {
    lastRecordTs = null;
    lastRawRecordTs = null;
    clockRun = null;
    firstRecordTs = null;
    elapsedFrames = 0;
  }
}

class RingStorageSyncImpl implements RingStorageSync {
  static const minimumDownloadSeconds = 10;
  static const Duration _fullReadTimeout = Duration(minutes: 30);
  static const Duration _windowReadTimeout = Duration(minutes: 5);

  /// The pendant notifies the live mark for a commit just after the INFO that
  /// reported it. How long to let it arrive before judging the live tail.
  static const Duration liveMarkSettle = Duration(milliseconds: 400);

  List<Wal> _wals = [];
  BtDevice? _device;
  bool independentDiscovery = false;
  void Function()? onDurableChunk;
  int _durableChunkCount = 0;
  int get durableChunkCount => _durableChunkCount;
  DateTime? _lastUploadWake;
  ({int epoch, BleAudioCodec codec})? _discoveryCodec;
  int _discoveryGeneration = 0;
  ({int seconds, int bytes})? _backlog;
  DateTime? _backlogObservedAt;
  RingObservation? _observation;
  RingObservation? get backlogObservation => _observation;

  void _observeRange(String device, int packets,
      {RingInfo? info, int? epoch, int? usedBytes, double secondsPerRecord = 0}) {
    final read = info?.readSeq ?? 0;
    final ringId = info?.ringId;
    final durable = epoch != null && ringId != null && _custody.acknowledgedReadSeqFor(device, epoch, ringId) != null
        ? _custody.durableFrontierFor(device, epoch)
        : null;
    final end = read + packets;
    _observation = (
      device: device,
      ringId: ringId,
      start: (durable ?? read).clamp(read, end),
      end: end,
      observedAt: _clock().millisecondsSinceEpoch ~/ 1000,
      usedBytes: usedBytes ?? (info?.unreadPackets ?? packets) * RingProtocol.recordSize,
      secondsPerRecord: secondsPerRecord
    );
  }

  ({int seconds, int bytes})? get freshBacklog {
    final observed = _backlogObservedAt;
    if (observed == null || _clock().difference(observed) >= const Duration(minutes: 2)) return null;
    return _backlog;
  }

  int _packetsOutsideLiveTail(DeviceConnection connection, String deviceId, RingInfo info) {
    final epoch = connection.ringCustodyEpoch;
    final liveFrom = _custody.liveProofStartSeq(deviceId, epoch);
    if (_custody.isIncarnationInvalid(deviceId, epoch) ||
        liveFrom == null ||
        !_custody.liveMarksReach(deviceId, epoch, info.writeSeq)) {
      return info.unreadPackets;
    }
    return (liveFrom - info.readSeq).clamp(0, info.unreadPackets);
  }

  final _framing = RingFraming();

  int estimatedRingFrames(String deviceId, RingInfo info, BleAudioCodec codec) =>
      _framing.estimateFrames(deviceId, info.ringId, codec, info.unreadPackets);

  void _publishBacklog(DeviceConnection connection, String deviceId, RingInfo info, BleAudioCodec codec,
      {required bool reading}) {
    final packets = _packetsOutsideLiveTail(connection, deviceId, info);
    final frames = _framing.estimateFrames(deviceId, info.ringId, codec, packets);
    final seconds = frames ~/ codec.getFramesPerSecond();
    _observeRange(deviceId, packets,
        info: info,
        epoch: connection.ringCustodyEpoch,
        secondsPerRecord: packets > 0 ? frames / (codec.getFramesPerSecond() * packets) : 0);
    _backlog = (seconds: seconds, bytes: packets * RingProtocol.recordSize);
    _backlogObservedAt = _clock();
    final droppedDelta = _droppedBaselines.peekDelta('$deviceId:${info.ringId}', info.droppedPackets,
        prefs: SharedPreferencesUtil.rawPreferences);
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'ring_backlog_observed',
      'device': deviceId,
      'connection_epoch': connection.ringCustodyEpoch,
      'ring_id': info.ringId,
      'firmware': _device?.firmwareRevision,
      'read_seq': info.readSeq,
      'write_seq': info.writeSeq,
      'unread_packets': info.unreadPackets,
      'capacity_packets': info.capacityPackets,
      'dropped_packets': info.droppedPackets,
      if (droppedDelta != null) 'dropped_delta': droppedDelta,
      'reader_active': reading,
    });
  }

  StreamSubscription? _notifyStream;
  String? _activeSyncDeviceId;
  bool _firmwareStopRequested = false;
  static final Map<String, Object> _readOwners = {};
  Completer<void>? _activeReadDone;
  void Function()? _cancelRead;
  DeviceConnection? _sourceConnection;
  int? _sourceEpoch;
  Future<void>? _sourceStop;
  Timer? _persistenceTimer;
  // A malformed record can make the independent reader retry the same bytes on every probe.
  ({
    ({DeviceConnection connection, int epoch, int generation, String device, int? ring, int start}) read,
    DateTime retryAfter
  })? _formatFailure;
  final _undecodable = UndecodableRingRecords();

  IWalSyncListener listener;
  LocalWalSync? _localSync;

  bool _isCancelled = false;
  bool _isSyncing = false;
  String _syncPhase = 'connection';
  @override
  bool get isSyncing => _isSyncing;

  final RingDroppedBaselineStore _droppedBaselines = RingDroppedBaselineStore();
  final _legacyWindows = LegacyRingWindows();
  final _legacyFramed = LegacyFramedRecords();

  int _totalBytesDownloaded = 0;
  DateTime? _downloadStartTime;
  double _currentSpeedKBps = 0.0;
  @override
  double get currentSpeedKBps => _currentSpeedKBps;

  final Timer Function(Duration, void Function()) _transferTimer;
  final Timer Function(Duration, void Function()) _persistenceDeadlineTimer;
  final Future<DeviceConnection?> Function(String)? _connectionResolver;
  final DateTime Function() _clock;
  final DevicePairingStateTracker _pairingState;

  RingStorageSyncImpl(
    this.listener, {
    Timer Function(Duration, void Function())? transferTimer,
    Timer Function(Duration, void Function())? persistenceTimer,
    Future<DeviceConnection?> Function(String)? connectionResolver,
    DateTime Function()? clock,
    DevicePairingStateTracker? pairingState,
  })  : _transferTimer = transferTimer ?? Timer.new,
        _persistenceDeadlineTimer = persistenceTimer ?? Timer.new,
        _connectionResolver = connectionResolver,
        _clock = clock ?? DateTime.now,
        _pairingState = pairingState ?? DevicePairingStateTracker.shared;

  static bool _isCustodyCapable(int effectiveCaps, int? ringId) =>
      ringId != null && (effectiveCaps & RingProtocol.capAppAckReclaim) != 0;

  bool? _rtcValidAtConnectOf(DeviceConnection connection) {
    try {
      return connection.rtcValidAtConnect;
    } on NoSuchMethodError {
      return null;
    }
  }

  bool? _wasLocallyPairedOf(DeviceConnection connection) {
    try {
      return connection.wasLocallyPairedBeforeConnect;
    } on NoSuchMethodError {
      return null;
    }
  }

  BtDevice? _connectionDeviceOf(DeviceConnection connection) {
    try {
      return connection.device;
    } on NoSuchMethodError {
      return null;
    }
  }

  int _ringEffectiveCapsOf(DeviceConnection connection) {
    try {
      return connection.ringEffectiveCaps;
    } on NoSuchMethodError {
      return 0;
    }
  }

  RingInfo? _lastRingInfoOf(DeviceConnection connection) {
    try {
      return connection.lastRingInfo;
    } on NoSuchMethodError {
      return null;
    }
  }

  Future<void> _ringCustodyReadyOf(DeviceConnection connection) async {
    try {
      await connection.ringCustodyReady;
    } on NoSuchMethodError {
      // Test fakes using noSuchMethod may omit ringCustodyReady.
    }
  }

  ResolvedDevicePairingKey? _pairingDeviceKeyInfo(DeviceConnection connection) {
    return resolveDevicePairingKeyInfo(
      _connectionDeviceOf(connection),
      secondary: _device,
      fallbackId: _device?.id,
    );
  }

  Future<bool> _wasLocallyPairedBeforeConnect(DeviceConnection connection, String deviceId) async {
    if (_wasLocallyPairedOf(connection) == true) return true;
    if (_pairingState.wasLocallyPairedBeforeConnect(deviceId)) return true;
    if (_custody.hasPersistedHistory(deviceId)) return true;
    try {
      final indexed = await WalFileManager.loadIndexedWals();
      if (indexed.any((w) =>
          w.device.toUpperCase() == deviceId.toUpperCase() &&
          (w.originalStorage == WalStorage.sdcard || w.downloadRingId != null))) {
        return true;
      }
    } catch (_) {}
    return false;
  }

  String? _pairingFirmwareVersion(DeviceConnection connection) {
    final deviceFw = _device?.firmwareRevision;
    if (RingProtocol.storageProtocolForFirmware(deviceFw) != null) return deviceFw;
    final connFw = _connectionDeviceOf(connection)?.firmwareRevision;
    if (connFw != null && connFw.isNotEmpty && connFw != 'Unknown') return connFw;
    if (deviceFw != null && deviceFw.isNotEmpty && deviceFw != 'Unknown') return deviceFw;
    return null;
  }

  Future<DevicePairingState?> _checkPairingState(DeviceConnection connection, {required bool markPaired}) {
    final keyInfo = _pairingDeviceKeyInfo(connection);
    if (keyInfo == null || !keyInfo.isStableHardwareSerial) return Future.value(null);
    return _pairingState.getOrMark(
      deviceKey: keyInfo.deviceKey,
      firmwareVersion: _pairingFirmwareVersion(connection),
      markPaired: markPaired,
    );
  }

  Future<void> _markPairedIfNewEmptyRing(
    DeviceConnection connection, {
    RingInfo? info,
    bool Function()? stillValid,
  }) async {
    final effectiveCaps = _ringEffectiveCapsOf(connection);
    final ringInfo = info ?? _lastRingInfoOf(connection);
    final ringId = (effectiveCaps & RingProtocol.capRingId) != 0 ? ringInfo?.ringId : null;
    if (!_isCustodyCapable(effectiveCaps, ringId)) return;
    final keyInfo = _pairingDeviceKeyInfo(connection);
    if (keyInfo == null || !keyInfo.isStableHardwareSerial) return;
    final state = await _checkPairingState(connection, markPaired: false);
    if (stillValid != null && !stillValid()) return;
    if (state != null && !state.previouslyPaired) {
      await _checkPairingState(connection, markPaired: true);
    }
  }

  @visibleForTesting
  set testWals(List<Wal> wals) => _wals = wals;

  DeviceConnection? _testConnection;

  @visibleForTesting
  set testConnection(DeviceConnection? connection) => _testConnection = connection;

  RingBulkPacing _pacing = RingBulkPacing();
  (String, int?)? _pacedRing;
  int _windowRecords = ringReadWindowRecords;

  @visibleForTesting
  set testWindowRecords(int records) => _windowRecords = records;

  Duration _liveMarkSettle = liveMarkSettle;

  @visibleForTesting
  set testLiveMarkSettle(Duration settle) => _liveMarkSettle = settle;

  PendantRingCustody _custody = PendantRingCustody.shared;

  bool get liveTailOnly =>
      _device != null && (_nativeOwnsLive || (_wals.isEmpty && _custody.liveTailOnly(_device!.id)));

  /// The native locked park is writing this pendant's live audio, or its files are still being taken in.
  bool get _nativeOwnsLive => _device != null && _custody.nativeOwnsLive(_device!.id);

  @visibleForTesting
  set testCustody(PendantRingCustody custody) => _custody = custody;

  @override
  void setLocalSync(LocalWalSync localSync) {
    _localSync = localSync;
  }

  @override
  void setDevice(BtDevice? device) {
    if (_device?.id != device?.id) {
      cancelSync();
      _wals = [];
      _backlogObservedAt = null;
      _observation = null;
      _discoveryCodec = null;
      _lastUploadWake = null;
      _formatFailure = null;
      _undecodable.forget();
    }
    _device = device;
  }

  @override
  void cancelSync() {
    _discoveryGeneration++;
    if (!_isSyncing) return;
    _isCancelled = true;
    Logger.debug('RingStorageSync: Cancel requested');

    if (ringDrainRecoveryEnabled) {
      _cancelRead?.call();
      final source = _sourceConnection;
      final epoch = _sourceEpoch;
      if (source != null && epoch != null) unawaited(_stopRingTransfer(source, epoch));
      return;
    }
    final sub = _notifyStream;
    if (sub != null) {
      unawaited(sub.cancel());
    }
    unawaited(_requestFirmwareStopSync());
  }

  Future<void> _requestFirmwareStopSync() async {
    if (_firmwareStopRequested) return;
    _firmwareStopRequested = true;

    final deviceId = _activeSyncDeviceId ?? _device?.id;
    if (deviceId == null || deviceId.isEmpty) return;

    try {
      final connection = await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection == null) return;
      // CMD_STOP_SYNC (0x03) — does not persist progress; data stays in the ring.
      await connection.stopStorageSync();
      Logger.debug('RingStorageSync: STOP command sent');
    } catch (e) {
      Logger.debug('RingStorageSync: Failed to send STOP: $e');
    }
  }

  void _resetSyncState() {
    _isCancelled = false;
    _isSyncing = false;
    _activeSyncDeviceId = null;
    _firmwareStopRequested = false;
    _sourceStop = null;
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

  /// Returns true if the device has unread packets in the ring.
  /// Returns false for devices on older firmware (status read returns null).
  @override
  Future<bool> hasFilesToSync() async {
    if (_device == null || _nativeOwnsLive) return false;
    try {
      final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(_device!.id);
      if (connection == null) return false;
      final status = await connection.getRingStatus();
      var result = status != null && status.unreadPackets > 0;
      if (result && await _unreadIsLiveTail(connection)) result = false;
      Logger.debug('RingStorageSync.hasFilesToSync: status=$status result=$result');
      return result;
    } catch (e) {
      Logger.debug('RingStorageSync.hasFilesToSync: error: $e');
      return false;
    }
  }

  /// Returns the cached virtual WAL representing the unread ring range.
  /// Safe to call during sync — never touches BLE.
  @override
  Future<List<Wal>> getMissingWals() async {
    return _wals.where((w) => w.status == WalStatus.miss && w.storage == WalStorage.sdcard).toList();
  }

  /// Discover unread ring data via BLE. Must be called BEFORE syncAll().
  /// Constructs ONE virtual Wal covering the entire unread range (the ring is
  /// a single logical stream, not a list of files).
  @override
  Future<void> refreshWalsFromDevice() async {
    if (_device == null || _nativeOwnsLive) return;
    if (_isSyncing) {
      Logger.debug('RingStorageSync.refreshWalsFromDevice: skipping — sync in progress');
      return;
    }

    final device = _device!;
    final discovery = _discoveryGeneration;
    final independent = independentDiscovery;
    try {
      final connection = _testConnection ??
          await (_connectionResolver?.call(device.id) ?? ServiceManager.instance().device.ensureConnection(device.id));
      if (connection == null || discovery != _discoveryGeneration) return;
      final epoch = connection.ringCustodyEpoch;
      bool current() => discovery == _discoveryGeneration && connection.ringCustodyEpoch == epoch && !_isSyncing;

      RingInfo? info;
      int unread;
      int? usedBytes;
      if (independent) {
        // The independent lane has already joined its previous reader through
        // STOP and write settlement. INFO is safe without a discovery STOP.
        info = await connection.getRingInfo();
        if (!current()) return;
        if (info == null) return; // Retain the previous observation until it expires.
        if (_custody.liveProofStartSeq(device.id, epoch) != null) {
          await Future<void>.delayed(_liveMarkSettle);
          if (!current()) return;
        }
        unread = _packetsOutsideLiveTail(connection, device.id, info);
        if (unread == 0) {
          _observeRange(device.id, 0, info: info, epoch: epoch);
          _backlog = (seconds: 0, bytes: 0);
          _backlogObservedAt = _clock();
          await _markPairedIfNewEmptyRing(connection, info: info, stillValid: current);
          if (!current()) return;
          _wals = [];
          listener.onWalUpdated();
          return;
        }
      } else {
        final status = await connection.getRingStatus();
        if (!current()) return;
        if (status == null) return;
        usedBytes = status.usedBytes;
        unread = status.unreadPackets;
        if (unread == 0 || await _unreadIsLiveTail(connection)) {
          if (!current()) return;
          await _ringCustodyReadyOf(connection);
          if (!current()) return;
          await _markPairedIfNewEmptyRing(connection, stillValid: current);
          if (current()) {
            _observeRange(device.id, 0, usedBytes: usedBytes);
            _wals = [];
            listener.onWalUpdated();
          }
          return;
        }
        if (!current()) return;
        await connection.stopStorageSync();
        await Future<void>.delayed(const Duration(milliseconds: 500));
        if (!current()) return;
      }

      final cachedCodec = _discoveryCodec;
      final codec = independent && cachedCodec?.epoch == epoch ? cachedCodec!.codec : await connection.getAudioCodec();
      final pd = independent ? device : await device.getDeviceInfo(connection);
      if (!current()) return;
      if (info != null) {
        _discoveryCodec = (epoch: epoch, codec: codec);
        _publishBacklog(connection, device.id, info, codec, reading: false);
      }
      final deviceModel = pd.modelNumber.isNotEmpty ? pd.modelNumber : 'Omi';

      final fps = codec.getFramesPerSecond();
      final ring = info ?? _lastRingInfoOf(connection);
      final estimatedFrames = _framing.estimateFrames(device.id, ring?.ringId, codec, unread);
      final estimatedSecs = fps > 0 ? estimatedFrames ~/ fps : 0;
      if (info == null && unread > 0 && fps > 0) {
        _observeRange(device.id, unread, usedBytes: usedBytes, secondsPerRecord: estimatedFrames / (fps * unread));
      }
      // Skip very small rings (<10s of audio) — same threshold as the file-based path. Not when they lie
      // before the live run: nothing after them can be released until they are read.
      final liveFrom = _custody.liveProofStartSeq(device.id, epoch);
      final blocksLiveProof = info != null && liveFrom != null && info.readSeq < liveFrom;
      if (estimatedSecs < minimumDownloadSeconds && !blocksLiveProof) {
        Logger.debug('RingStorageSync.refreshWalsFromDevice: ring too small ($estimatedSecs s), skipping');
        if (_rtcValidAtConnectOf(connection) != false) {
          await _markPairedIfNewEmptyRing(connection, info: info, stillValid: current);
          if (!current()) return;
        }
        final hadInventory = _wals.isNotEmpty;
        _wals = [];
        if (independent && hadInventory) listener.onWalUpdated();
        return;
      }

      final displayTimerStart = DateTime.now().millisecondsSinceEpoch ~/ 1000 - estimatedSecs;
      _wals = [
        Wal(
          codec: codec,
          timerStart: displayTimerStart,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          seconds: estimatedSecs,
          storageOffset: 0,
          storageTotalBytes: unread * RingProtocol.recordSize,
          fileNum: -1,
          device: _device!.id,
          deviceModel: deviceModel,
          totalFrames: estimatedFrames,
          syncedFrameOffset: 0,
        ),
      ];
      if (independent) listener.onWalUpdated();
      Logger.debug(
        'RingStorageSync.refreshWalsFromDevice: 1 virtual WAL ($unread pkts, ~${estimatedSecs}s)',
      );
    } catch (e) {
      Logger.debug('RingStorageSync.refreshWalsFromDevice: error: $e');
    }
  }

  /// With live persist on, the ring always holds the last seconds the phone is
  /// still proving. Downloading that tail would store a second copy of audio
  /// that arrived live a moment ago, on every sync wake, so it is left to the
  /// live proof to release. See [PendantRingCustody.liveRunCoversUnread].
  Future<bool> _unreadIsLiveTail(DeviceConnection connection) async {
    final deviceId = _device?.id;
    if (deviceId == null) return false;
    final epoch = connection.ringCustodyEpoch;
    if (_custody.liveProofStartSeq(deviceId, epoch) == null) return false;
    final info = await connection.getRingInfo();
    if (info == null) return false;
    await Future<void>.delayed(_liveMarkSettle);
    if (connection.ringCustodyEpoch != epoch) return false;
    return _custody.liveRunCoversUnread(deviceId, epoch, info);
  }

  /// Delete a wal. WalSyncs.deleteWal cascades to every sub-sync regardless
  /// of which one owns the wal, so we MUST verify membership before touching
  /// the device — clearing the ring on an unrelated phone/sdcard delete would
  /// wipe data the user didn't intend to delete.
  ///
  /// The ring is a single logical stream; deleting our virtual wal maps to
  /// clearing the entire ring on the device. The wal is removed only after
  /// the device confirms the clear — an unconfirmed clear keeps the wal so
  /// the audio cannot resurrect as a "new" recording on the next sync.
  @override
  Future deleteWal(Wal wal) async {
    if (!_wals.any((w) => w.id == wal.id)) return;
    if (_isSyncing) {
      Logger.debug('RingStorageSync.deleteWal: skipping — sync in progress');
      return;
    }
    final cleared = await _clearRingOnDevice();
    if (!cleared) {
      Logger.debug('RingStorageSync.deleteWal: ring clear not confirmed, keeping WAL');
      return;
    }
    _wals = _wals.where((w) => w.id != wal.id).toList();
    listener.onWalUpdated();
  }

  @override
  Future<void> deleteAllSyncedWals() async {
    _wals = _wals.where((w) => w.status != WalStatus.synced).toList();
    listener.onWalUpdated();
  }

  /// Cascades from WalSyncs.deleteAllPendingWals across every sub-sync.
  /// Only clear the ring when WE actually own pending wals — otherwise this
  /// runs as a no-op for users with phone/sdcard pending wals only.
  @override
  Future<void> deleteAllPendingWals() async {
    if (!_wals.any((w) => w.status == WalStatus.miss)) return;
    if (_isSyncing) {
      Logger.debug('RingStorageSync.deleteAllPendingWals: skipping — sync in progress');
      return;
    }
    final cleared = await _clearRingOnDevice();
    if (!cleared) {
      Logger.debug('RingStorageSync.deleteAllPendingWals: ring clear not confirmed, keeping WALs');
      return;
    }
    _wals = _wals.where((w) => w.status != WalStatus.miss).toList();
    listener.onWalUpdated();
  }

  /// Clear the ring on the device. Returns true only when the device
  /// confirmed the clear; absent device, missing connection, BLE errors, and
  /// a rejected command all return false (fail-closed).
  Future<bool> _clearRingOnDevice() async {
    if (_device == null) return false;
    try {
      final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(_device!.id);
      if (connection == null) return false;
      final ok = await connection.clearRing();
      Logger.debug('RingStorageSync._clearRingOnDevice: ok=$ok');
      return ok;
    } catch (e) {
      Logger.debug('RingStorageSync._clearRingOnDevice: error: $e');
      return false;
    }
  }

  @override
  void start() {}

  @override
  Future stop() async {
    cancelSync();
    if (ringDrainRecoveryEnabled) await _activeReadDone?.future;
    await _notifyStream?.cancel();
  }

  @override
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress, bool manual = false}) async {
    if (ringDrainRecoveryEnabled && _isSyncing) return null;
    if (_device == null) {
      Logger.debug('RingStorageSync.syncAll: _device is null');
      return null;
    }
    if (!manual && _nativeOwnsLive) return null;

    final wals = _wals.where((w) => w.status == WalStatus.miss && w.storage == WalStorage.sdcard).toList();
    if (wals.isEmpty || !await _legacyBackoffAdmits(manual)) return null;

    _resetSyncState();
    _isSyncing = true;
    if (independentDiscovery) listener.onWalUpdated();
    DebugLogManager.logInfo('RingStorageSync: Starting sync');

    final resp = SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);

    try {
      for (final wal in wals) {
        if (_isCancelled) break;
        final complete = await _syncRing(wal, progress: progress, manual: manual);
        _syncPhase = 'finalize';
        if (!complete) {
          // Leave wal.status as miss so the next sync session retries it. This preserves the "resume
          // from same read_seq" guarantee, pairing with the no-advance-on-failure invariant in _syncRing.
          Logger.debug(
            'RingStorageSync: Ring transfer incomplete; unadvanced records preserved, will resume next sync',
          );
          listener.onWalUpdated();
          break;
        }
        wal.status = WalStatus.synced;
        wal.deviceDownloadFraction = null;
        listener.onWalUpdated();
      }
    } catch (e, st) {
      Logger.debug('RingStorageSync.syncAll: error: $e');
      DebugLogManager.logError(e, st, 'RingStorageSync failed', {
        'device': _device?.id,
        'error': e.toString(),
        'phase': _syncPhase,
      });
    } finally {
      _isSyncing = false;
      if (independentDiscovery) listener.onWalUpdated();
      for (final w in _wals) {
        w.deviceDownloadFraction = null;
      }
    }

    progress?.onWalSyncedProgress(1.0, speedKBps: _currentSpeedKBps);
    return resp;
  }

  @override
  Future<SyncLocalFilesResponse?> syncWal({required Wal wal, IWalSyncProgressListener? progress}) async {
    if (ringDrainRecoveryEnabled && _isSyncing) throw StateError('Ring read already in progress');
    await _legacyBackoffAdmits(true);
    _resetSyncState();
    _isSyncing = true;
    // A recording page can hold a Wal from before setDevice() rebuilt the list,
    // so mark the listed instance the sync UI reads.
    final walToSync = _wals.where((w) => w.storage == wal.storage && w.id == wal.id).firstOrNull ?? wal;
    walToSync.isSyncing = true;
    walToSync.syncStartedAt = DateTime.now();
    walToSync.syncMethod = SyncMethod.ble;
    listener.onWalUpdated();
    try {
      progress?.onWalSyncedProgress(0.0);
      final complete = await _syncRing(walToSync, progress: progress, manual: true);
      if (!complete) {
        // Like an incomplete syncAll: unadvanced records stay on the device and
        // the wal stays miss, but the caller must not report a finished transfer.
        throw Exception('Device transfer incomplete; recording kept on device');
      }
      walToSync.status = WalStatus.synced;
      progress?.onWalSyncedProgress(1.0, speedKBps: _currentSpeedKBps);
    } catch (e) {
      Logger.debug('RingStorageSync.syncWal: error: $e');
      rethrow;
    } finally {
      _isSyncing = false;
      for (final w in _wals) {
        w.deviceDownloadFraction = null;
      }
      walToSync.isSyncing = false;
      walToSync.syncStartedAt = null;
      walToSync.syncEtaSeconds = null;
      walToSync.syncSpeedKBps = null;
      walToSync.deviceDownloadFraction = null;
      walToSync.syncMethod = SyncMethod.ble;
      listener.onWalUpdated();
    }
    return SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);
  }

  Future<bool> _legacyBackoffAdmits(bool manual) async {
    final device = _device;
    if (device == null) return false;
    return LegacyRingBrownoutBackoff.shared.admitRead(
        deviceId: device.id,
        firmware: device.firmwareRevision,
        manual: manual,
        now: _clock(),
        charging: () async {
          final c = _testConnection ??
              await (_connectionResolver?.call(device.id) ??
                  ServiceManager.instance().device.ensureConnection(device.id));
          return c is OmiDeviceConnection ? c.lastChargingStatus ?? await c.readChargingStatus() : null;
        });
  }

  /// Pull the unread ring contents from the device, parse opus frames, register
  /// chunks with LocalWalSync, and advance the ring past what was stored.
  /// Returns true if everything unread when the pass began was dealt with.
  Future<bool> _syncRing(Wal wal, {IWalSyncProgressListener? progress, required bool manual}) async {
    if (!ringDrainRecoveryEnabled) return _readRing(wal, progress: progress, manual: manual);
    final deviceId = _device?.id;
    if (deviceId == null || _readOwners.containsKey(deviceId)) return false;
    final owner = Object();
    _readOwners[deviceId] = owner;
    final done = Completer<void>();
    _activeReadDone = done;
    try {
      return await _readRing(wal, progress: progress, manual: manual);
    } finally {
      _persistenceTimer?.cancel();
      _persistenceTimer = null;
      _cancelRead = null;
      _sourceConnection = null;
      _sourceEpoch = null;
      _sourceStop = null;
      _activeReadDone = null;
      if (identical(_readOwners[deviceId], owner)) _readOwners.remove(deviceId);
      done.complete();
    }
  }

  Future<bool> _readRing(Wal wal, {IWalSyncProgressListener? progress, required bool manual}) async {
    if (_device == null) return false;
    _syncPhase = 'connection';
    final deviceId = _device!.id;
    final admittedGeneration = _localSync?.sessionGeneration ?? -1;
    final connection = _testConnection ??
        await (_connectionResolver?.call(deviceId) ?? ServiceManager.instance().device.ensureConnection(deviceId));
    if (connection == null) {
      if (!ringDrainRecoveryEnabled) throw Exception('Device not connected');
      DebugLogManager.logEvent('pendant_custody', {'action': 'read_deferred', 'reason': 'disconnected'});
      return false;
    }

    if (_isCancelled || _device?.id != deviceId || (_localSync?.sessionGeneration ?? -1) != admittedGeneration) {
      return false;
    }
    _activeSyncDeviceId = deviceId;
    _downloadStartTime = DateTime.now();
    _totalBytesDownloaded = 0;

    final epoch = connection.ringCustodyEpoch;
    _sourceConnection = connection;
    _sourceEpoch = epoch;
    bool stillEpoch() =>
        connection.ringCustodyEpoch == epoch &&
        !_isCancelled &&
        _device?.id == deviceId &&
        (_localSync?.sessionGeneration ?? -1) == admittedGeneration;

    _syncPhase = 'list-read';
    await connection.ringCustodyReady;
    if (!stillEpoch()) return false;

    // Snapshot ring state so we know what range we're consuming.
    final initialInfo = await connection.getRingInfo();
    if (!stillEpoch()) return false;
    if (initialInfo == null) {
      Logger.debug('RingStorageSync._syncRing: getRingInfo returned null');
      return false;
    }
    var ringInfo = initialInfo;
    final effectiveCaps = connection.ringEffectiveCaps;
    final ringId = (effectiveCaps & RingProtocol.capRingId) != 0 ? ringInfo.ringId : null;
    if (ringInfo.unreadPackets <= 0) {
      _droppedBaselines.observeAndLog('$deviceId:${ringInfo.ringId}', ringInfo.droppedPackets,
          ringInfoSummary: ringInfo.toString(), prefs: SharedPreferencesUtil.rawPreferences);
      await _markPairedIfNewEmptyRing(connection, info: ringInfo, stillValid: stillEpoch);
      if (!stillEpoch()) return false;
      Logger.debug('RingStorageSync._syncRing: nothing to read');
      return true;
    }
    final status = await connection.getRingStatus();
    if (!stillEpoch()) return false;
    final rtcValid = status?.isRtcValid ?? false;
    final phoneNow = _clock().millisecondsSinceEpoch ~/ 1000;
    final custodyDeviceId = deviceId;
    if (ringId != null && !_custody.hasConnection(custodyDeviceId, epoch)) {
      if (!stillEpoch()) return false;
      await _custody.beginConnection(
        custodyDeviceId,
        epoch,
        ringInfo,
        sessionToken: Object(),
        effectiveCaps: effectiveCaps,
        replayAdvance: (seq) async =>
            (await connection.advanceRingCustody(seq, expectedEpoch: epoch, expectedRingId: ringId))?.status,
      );
      if (!stillEpoch()) return false;
      if (ringDrainRecoveryEnabled) {
        // beginConnection can replay an ACK. Do not feed its older INFO back
        // into custody or start a READ at the pre-replay frontier.
        final afterReplay = await connection.getRingInfo();
        if (!stillEpoch() || afterReplay == null || afterReplay.ringId != ringId) return false;
        ringInfo = afterReplay;
      }
    }
    Future<void> advanceDurablePrefix(String reason) async {
      if (ringId == null || (effectiveCaps & RingProtocol.capAppAckReclaim) == 0) return;
      if (connection.ringCustodyEpoch != epoch || _localSync?.sessionGeneration != admittedGeneration) return;
      try {
        final target = await _custody.validatedAdvanceTarget(custodyDeviceId, epoch, ringId);
        if (target == null || _localSync?.sessionGeneration != admittedGeneration) {
          return;
        }
        await _custodyAdvance(connection, custodyDeviceId, epoch, target, ringId, reason: reason);
      } catch (error) {
        // The durable receipt survives a failed ACK/checkpoint write. Never
        // turn a recoverable transport failure into another audio download.
        Logger.debug('RingStorageSync: durable advance deferred: $error');
      }
    }

    if (ringDrainRecoveryEnabled && ringId != null) {
      _custody.noteInfo(custodyDeviceId, epoch, ringInfo);
      await _custody.restoreDownloadedRanges(custodyDeviceId, epoch, ringId, reportedReadSeq: ringInfo.readSeq);
      await advanceDurablePrefix('before_read');
      if (!stillEpoch()) return false;
      final fresh = await connection.getRingInfo();
      if (!stillEpoch() || fresh == null || fresh.ringId != ringId) return false;
      ringInfo = fresh;
      _custody.noteInfo(custodyDeviceId, epoch, fresh);
      if (fresh.unreadPackets <= 0) {
        await _markPairedIfNewEmptyRing(connection, info: fresh, stillValid: stillEpoch);
        if (!stillEpoch()) return false;
        return true;
      }
    }
    if (!stillEpoch()) return false;
    final droppedDelta = _droppedBaselines.observeAndLog('$custodyDeviceId:${ringInfo.ringId}', ringInfo.droppedPackets,
        ringInfoSummary: ringInfo.toString(), prefs: SharedPreferencesUtil.rawPreferences);

    final custodyCapable = _isCustodyCapable(effectiveCaps, ringId);
    final keyInfo = _pairingDeviceKeyInfo(connection);
    final isStableHardwareSerial = keyInfo != null && keyInfo.isStableHardwareSerial;
    final wasLocallyPaired = custodyCapable && await _wasLocallyPairedBeforeConnect(connection, custodyDeviceId);
    if (!stillEpoch()) return false;
    DevicePairingState? initialPairingState;
    var pairingCheckAttempted = false;
    if (custodyCapable && isStableHardwareSerial && _rtcValidAtConnectOf(connection) == false) {
      pairingCheckAttempted = true;
      initialPairingState = await _checkPairingState(connection, markPaired: false);
      if (!stillEpoch()) return false;
    }

    final firmware = _device?.firmwareRevision;
    final usesLegacyFraming = isLegacyRingFirmware(firmware) &&
        ringInfo.infoBytes == 31 &&
        ringInfo.contractVersion == 0 &&
        effectiveCaps == 0;
    final legacyNoCaptureMute =
        ringId == null && effectiveCaps == 0 && !(await LegacyPauseRingFilter.deviceSupportsCaptureMute(connection));
    if (!stillEpoch()) return false;

    final pass = _RingPass(
      wal: wal,
      progress: progress,
      connection: connection,
      epoch: epoch,
      ringInfo: ringInfo,
      rtcValid: rtcValid,
      phoneNow: phoneNow,
      deviceId: custodyDeviceId,
      effectiveCaps: effectiveCaps,
      ringId: ringId,
      droppedDelta: droppedDelta,
      admittedGeneration: admittedGeneration,
      usesLegacyFraming: usesLegacyFraming,
      legacyNoCaptureMute: legacyNoCaptureMute,
      legacyAppReclaim: usesLegacyFraming && RingProtocol.baseFirmwareVersion(firmware) == '3.0.20',
      manual: manual,
      custodyCapable: custodyCapable,
      isStableHardwareSerial: isStableHardwareSerial,
      wasLocallyPaired: wasLocallyPaired,
      nowUtc: _clock().toUtc(),
      pairingState: initialPairingState,
      pairingCheckAttempted: pairingCheckAttempted,
    );

    // Firmware that frees ring space by itself keeps the single read to the
    // write head it has always had.
    final observations = connection is OmiDeviceConnection ? connection.fleetRing : null;
    if (ringId == null || (effectiveCaps & RingProtocol.capAppAckReclaim) == 0) {
      final legacy = pass.legacy = await LegacyRingPassFix.start(
          usesLegacyFraming: usesLegacyFraming,
          deviceId: custodyDeviceId,
          info: ringInfo,
          windows: _legacyWindows,
          clock: _clock);
      observations?.pass('started');
      var complete = false;
      try {
        if (legacy == null) return complete = await _readRingRange(pass, pass.startSeq, null) != null;
        return complete =
            await legacy.drain(pass.startSeq, pass.endSeq, stillEpoch, (s, n) => _readRingRange(pass, s, n));
      } finally {
        observations?.pass(complete ? 'completed' : 'abandoned');
        await legacy?.finish(
            complete: complete,
            linkLost: pass.linkLost,
            charging: connection is OmiDeviceConnection ? connection.lastChargingStatus : null,
            startSeq: pass.startSeq,
            endSeq: pass.endSeq,
            downloaded: pass.recordsDownloaded,
            credited: pass.recordsCredited,
            deduped: pass.recordsDeduped);
      }
    }

    // Where the phone owns reclaim, the pass is a series of bounded reads. One
    // read to the write head could be an hour of transfer with the phone falling
    // behind on storing it, and whatever was still in memory when the link
    // dropped was fetched again on the next pass.
    if (_custody.liveProofStartSeq(custodyDeviceId, epoch) != null) {
      // Let the mark for the commit this INFO reported arrive before judging.
      await Future<void>.delayed(_liveMarkSettle);
      if (!stillEpoch()) return false;
    }
    if (_custody.liveRunCoversUnread(custodyDeviceId, epoch, ringInfo)) {
      Logger.debug('RingStorageSync._syncRing: unread records are the live tail, nothing to fetch');
      if (custodyCapable && isStableHardwareSerial) {
        await _checkPairingState(connection, markPaired: true);
        if (!stillEpoch()) return false;
      }
      return true;
    }
    final identity = (custodyDeviceId, ringId);
    if (_pacedRing != identity) {
      _pacedRing = identity;
      _pacing = RingBulkPacing();
    }
    final passStartedAt = DateTime.now();
    var next = pass.startSeq;
    var recordsReleasedUnread = 0;
    var recordsLeftToLiveProof = 0;
    var reads = 0;
    var complete = false;
    _legacyFramed.beginPass();
    observations?.pass('started');
    try {
      while (stillEpoch()) {
        final acknowledged = _custody.acknowledgedReadSeqFor(custodyDeviceId, epoch, ringId);
        if (ringDrainRecoveryEnabled && acknowledged != null && acknowledged > next) {
          recordsReleasedUnread += acknowledged - next;
          next = acknowledged;
          pass.breakContinuity();
        }
        if (next >= pass.endSeq) {
          complete = true;
          break;
        }
        // Audio the phone already holds durably (it arrived live, or an earlier
        // read stored it) is released without being transferred again.
        final proven = await _custody.validatedAdvanceTarget(custodyDeviceId, epoch, ringId);
        if (!stillEpoch() || (ringDrainRecoveryEnabled && _localSync?.sessionGeneration != admittedGeneration)) break;
        if (proven != null &&
            proven > next &&
            await _custodyAdvance(connection, custodyDeviceId, epoch, proven, ringId)) {
          recordsReleasedUnread += proven - next;
          next = proven;
          pass.breakContinuity();
          continue;
        }
        // From where this connection's live marks begin, the live proof releases
        // records as the phone stores them. Read only what lies before that.
        final liveFrom = _custody.liveProofStartSeq(custodyDeviceId, epoch);
        var readEnd = pass.endSeq;
        if (liveFrom != null && _custody.liveMarksReach(custodyDeviceId, epoch, pass.endSeq)) {
          if (next >= liveFrom) {
            recordsLeftToLiveProof = pass.endSeq - next;
            complete = true;
            break;
          }
          readEnd = math.min(readEnd, liveFrom);
        }
        // Read a hole up to the audio the phone already holds behind it, not through it.
        readEnd = math.min(readEnd, _custody.nextProvenStart(custodyDeviceId, epoch, next) ?? readEnd);
        if (!stillEpoch()) break;
        // Android releases the ring HIGH lease on DONE/STOP. Wait outside
        // the transfer, then recheck epoch, live marks and durable proofs.
        final wait = _pacing.beforeRead((connection, epoch), _clock());
        if (wait > Duration.zero) {
          await Future<void>.delayed(wait);
          continue;
        }
        // Held records are read again together with the one behind them.
        final held = pass.held;
        final window = _pacing.window(_windowRecords);
        final wanted = math.min(math.max(math.min(readEnd - next, window), held + 1), pass.endSeq - next);
        final before = pass.recordsDownloaded;
        final gaps = _custody.liveGaps(custodyDeviceId, epoch);
        final after = await _readRingRange(pass, next, wanted);
        if (after == next && pass.held > held) continue;
        _pacing.finish(
          now: _clock(),
          requested: wanted,
          received: pass.recordsDownloaded - before + pass.held,
          confirmed: after != null && after > next,
          liveGap: _custody.liveGaps(custodyDeviceId, epoch) != gaps,
          maximum: _windowRecords,
        );
        if (after == null || after <= next) break;
        reads++;
        next = after;
        if (independentDiscovery && stillEpoch()) {
          final snapshot = await connection.getRingInfo();
          if (stillEpoch() && snapshot?.ringId == ringId) {
            _publishBacklog(connection, deviceId, snapshot!, wal.codec, reading: true);
          }
        }
      }
    } finally {
      observations?.pass(complete ? 'completed' : 'abandoned');
      DebugLogManager.logEvent('pendant_custody', {
        'action': 'sync_pass',
        'ring_id': ringId,
        'start_seq': pass.startSeq,
        'end_seq': pass.endSeq,
        'reached_seq': next,
        'complete': complete,
        'reads': reads,
        'records_downloaded': pass.recordsDownloaded,
        'records_credited': pass.recordsCredited,
        'records_deduped': pass.recordsDeduped,
        'records_skipped_pre_pairing': pass.recordsSkippedPrePairing,
        'records_released_unread': recordsReleasedUnread,
        'records_left_to_live_proof': recordsLeftToLiveProof,
        'duration_ms': DateTime.now().difference(passStartedAt).inMilliseconds,
      });
      if (_legacyFramed.accepted + _legacyFramed.refused > 0) {
        DebugLogManager.logEvent(
            'legacy_framed_records', {'accepted': _legacyFramed.accepted, 'refused': _legacyFramed.refused});
        RingCustodyDiagnostics.shared
            .legacyFramedRecords(custodyDeviceId, accepted: _legacyFramed.accepted, refused: _legacyFramed.refused);
      }
    }
    if (complete && stillEpoch() && custodyCapable && isStableHardwareSerial) {
      final deferMarkPaired =
          pass.pairingState == null && pass.sawNonSkippedUptimeRecord && pass.recordsSkippedPrePairing == 0;
      if (!deferMarkPaired) {
        await _checkPairingState(connection, markPaired: true);
      }
    }
    return complete;
  }

  Future<bool> _advancePrePairingPrefix(_RingPass pass, int targetSeq) async {
    final ringId = pass.ringId;
    if (ringId == null || (pass.effectiveCaps & RingProtocol.capAppAckReclaim) == 0) return false;
    if (pass.connection.ringCustodyEpoch != pass.epoch ||
        (_localSync?.sessionGeneration ?? -1) != pass.admittedGeneration) {
      return false;
    }
    final acked = _custody.acknowledgedReadSeqFor(pass.deviceId, pass.epoch, ringId);
    if (acked != null && acked >= targetSeq) return true;
    return _custodyAdvance(
      pass.connection,
      pass.deviceId,
      pass.epoch,
      targetSeq,
      ringId,
      reason: 'pre_pairing_skip',
    );
  }

  /// Reads [readStart, readStart + packetCount), or to the write head when
  /// [packetCount] is null, stores it and advances the pendant past it.
  /// Returns the next unread sequence, or null when the range did not complete
  /// (the records already stored stay stored; the pendant keeps the rest).
  Future<int?> _readRingRange(_RingPass pass, int readStart, int? packetCount) async {
    final wal = pass.wal;
    final progress = pass.progress;
    final connection = pass.connection;
    final epoch = pass.epoch;
    bool stillEpoch() =>
        connection.ringCustodyEpoch == epoch &&
        !_isCancelled &&
        _device?.id == pass.deviceId &&
        (_localSync?.sessionGeneration ?? -1) == pass.admittedGeneration;
    if (!stillEpoch()) return null;
    final observations = connection is OmiDeviceConnection ? connection.fleetRing : null;
    final ringInfo = pass.ringInfo;
    final rtcValid = pass.rtcValid;
    final custodyDeviceId = pass.deviceId;
    final effectiveCaps = pass.effectiveCaps;
    final ringId = pass.ringId;
    final droppedDelta = pass.droppedDelta;
    final admittedGeneration = pass.admittedGeneration;
    final readIdentity = (
      connection: connection,
      epoch: epoch,
      generation: admittedGeneration,
      device: custodyDeviceId,
      ring: ringId,
      start: readStart,
    );
    final formatFailure = _formatFailure;
    if (independentDiscovery &&
        !pass.manual &&
        formatFailure != null &&
        formatFailure.read == readIdentity &&
        _clock().isBefore(formatFailure.retryAfter)) {
      return null;
    }
    // One read's worth of live-proof checks; see [CustodyProofMemo].
    final proofMemo = CustodyProofMemo();
    final phoneNow = pass.phoneNow;
    bool useRecordTime(int ts) => rtcValid && useDeviceCaptureTime(ts, phoneNow);
    _persistenceTimer?.cancel();
    _persistenceTimer = null;
    _sourceStop = null;
    CustodyReadValidation? readValidator;
    Future<void> advanceDurablePrefix(String reason) async {
      if (ringId == null || (effectiveCaps & RingProtocol.capAppAckReclaim) == 0) return;
      if (connection.ringCustodyEpoch != epoch || _localSync?.sessionGeneration != admittedGeneration) return;
      try {
        final target =
            await _custody.validatedAdvanceTarget(custodyDeviceId, epoch, ringId, readValidator: readValidator);
        if (target == null ||
            (readValidator != null && !readValidator!.isCurrent) ||
            _localSync?.sessionGeneration != admittedGeneration) {
          return;
        }
        await _custodyAdvance(connection, custodyDeviceId, epoch, target, ringId, reason: reason);
      } catch (error) {
        // The durable receipt survives a failed ACK/checkpoint write. Never
        // turn a recoverable transport failure into another audio download.
        Logger.debug('RingStorageSync: durable advance deferred: $error');
      }
    }

    if (ringDrainRecoveryEnabled && ringId != null) readValidator = await _custody.createReadValidator();

    final completer = Completer<bool>();
    _cancelRead = () {
      if (!completer.isCompleted) completer.complete(false);
    };
    final reassembler = RingRecordReassembler();
    final legacyFramed =
        ringDrainRecoveryEnabled && ringId != null && (effectiveCaps & RingProtocol.capAppAckReclaim) != 0
            ? _legacyFramed
            : null;
    legacyFramed?.beginRead();
    final waiting = <Uint8List>[]; // Received, not consumed: waits for the records behind it.
    final moreBehindRead = packetCount != null && readStart + packetCount < pass.endSeq;
    pass.held = 0;
    // Old records need the pause filter on updated firmware too: the pendant's
    // own mute covers only what the new firmware recorded.
    final filterPauses = pass.legacyNoCaptureMute || legacyFramed != null;
    if (filterPauses) {
      await SharedPreferencesUtil.enqueueLegacyPauseUpdate(
        (prefs, _) =>
            LegacyPauseWindowStore.sealClosedSeqEnds(prefs, custodyDeviceId, writeSeq: pass.ringInfo.writeSeq),
      );
    }
    final legacyPauseFilter = LegacyPauseRingFilter.forRead(
      legacyNoCaptureMute: filterPauses,
      deviceId: custodyDeviceId,
      rtcValid: rtcValid,
      currentlyMuted: SharedPreferencesUtil().capturePolicy.muted,
      prefs: SharedPreferencesUtil.rawPreferences,
    );
    // Under custody a dropped record is released by its empty marker, not by this shortcut.
    final pauseSkips = legacyFramed == null ? legacyPauseFilter : null;
    bool skippedPauseGap = false;
    final legacyGuard = LegacyRingReadGuard.forRead(
        legacyFraming: pass.usesLegacyFraming,
        codec: wal.codec,
        phoneNowSeconds: phoneNow,
        diagnosticsDevice: custodyDeviceId);
    final legacyRead = pass.legacy?.beginRead(); // Content receipts for this window.
    final List<List<int>> bytesData = []; // parsed opus frames awaiting flush
    final recordSeqs = <int>[];
    final recordFps = <Uint8List?>[];
    final recordFrameCounts = <int>[];
    final recordTimestamps = <int>[];
    // Per record: whether it starts a new contiguous recording (a chunk never
    // spans one), and the estimated-clock run it belongs to (null = device clock).
    final recordBreaks = <bool>[];
    final recordRuns = <String?>[];
    bool clockWarningReported = false;
    int? lastRecordTs = pass.lastRecordTs;
    int? lastRawRecordTs = pass.lastRawRecordTs;
    String? currentRun = pass.clockRun;
    int provenSeq = readStart;
    int? skippedPrePairingEndSeq;
    int skippedDuplicates = 0;
    bool skippedProofGap = false;
    int recordsConsumed = 0;
    int? malformedSeq;
    final rawRecords = <int, Uint8List>{}; // Undecodable twice; kept as they are until their marker is stored.
    final keepRaw = legacyFramed != null && UndecodableRingRecords.enabled;
    int? firstRecordTs = pass.firstRecordTs;
    int elapsedTotal = pass.elapsedFrames;
    int bufferBaseElapsed = pass.elapsedFrames;
    final fps = wal.codec.getFramesPerSecond();
    final chunkFrames = sdcardChunkSizeSecs * fps;
    int? doneNextSeq;
    bool doneOk = false;
    int? beginStartSeq;
    int? beginPacketCount;
    bool flushError = false;
    Future<void>? inFlightFlush;
    Timer? firstDataTimer;
    Timer? idleTimer;
    bool idleExpired = false;
    bool acceptingNotifications = true;
    bool firstDataReceived = false;
    int radioBytes = 0;
    int queuedNotifications = 0;
    DateTime lastRadioReport = DateTime.now();
    DateTime lastProgressUpdate = DateTime.now();
    const progressInterval = Duration(milliseconds: 200);

    // Independent from radio DATA/DONE. Once storage work is outstanding,
    // only a completed queue operation / indexed chunk renews this deadline.
    // Timeout stops admission and BLE; an uncancellable OS write keeps the
    // owner fenced until it actually settles, never a second overlapping read.
    void persistenceProgress({bool startOnly = false}) {
      if (!ringDrainRecoveryEnabled || _isCancelled) return;
      if (startOnly && _persistenceTimer != null) return;
      _persistenceTimer?.cancel();
      _persistenceTimer = _persistenceDeadlineTimer(const Duration(seconds: 45), () {
        DebugLogManager.logEvent('pendant_custody', {'action': 'persistence_timeout', 'ring_id': ringId});
        cancelSync();
      });
    }

    void receivedTransferData({required bool data}) {
      firstDataReceived = true;
      if (data) pass.legacy?.lastDataAt = _clock(); // READ_BEGIN arms timers but is not survival.
      firstDataTimer?.cancel();
      idleTimer?.cancel();
      idleTimer = _transferTimer(const Duration(seconds: 15), () {
        if (!completer.isCompleted) {
          Logger.debug('RingStorageSync: no transfer data within 15s; stopping incomplete read');
          idleExpired = true;
          completer.complete(false);
        }
      });
    }

    List<(int, int)> contiguousRanges(List<int> seqs) {
      final ranges = <(int, int)>[];
      var start = seqs.first, prev = seqs.first;
      for (var i = 1; i < seqs.length; i++) {
        if (seqs[i] != prev + 1) {
          ranges.add((start, prev + 1));
          start = seqs[i];
        }
        prev = seqs[i];
      }
      ranges.add((start, prev + 1));
      return ranges;
    }

    // Flush exactly [chunkFrames] frames at a time; on DONE, flush whatever is left.
    Future<void> flushChunks({required bool finalFlush}) async {
      while (recordFrameCounts.isNotEmpty) {
        var framesToTake = 0;
        var recordsToTake = 0;
        // Even the largest decimal counts must fit one file's 4 KiB evidence header.
        final boundGeometry = ringDrainRecoveryEnabled && ringId != null && WalSourcePositions.enabled;
        for (var i = 0; i < recordFrameCounts.length; i++) {
          if (framesToTake >= chunkFrames && recordsToTake > 0 || boundGeometry && recordsToTake >= 512) break;
          if (recordsToTake > 0 && recordBreaks[i]) break;
          framesToTake += recordFrameCounts[i];
          recordsToTake++;
        }
        final endsAtBreak = recordsToTake < recordBreaks.length && recordBreaks[recordsToTake];
        if (!finalFlush && framesToTake < chunkFrames && !endsAtBreak && !(boundGeometry && recordsToTake == 512)) {
          break;
        }
        if (finalFlush && recordsToTake == 0 && bytesData.isEmpty) break;

        final chunkSeqs = recordSeqs.sublist(0, recordsToTake);
        final chunk = bytesData.sublist(0, framesToTake);
        var chunkTimerStart = (recordTimestamps.isNotEmpty && useRecordTime(recordTimestamps.first))
            ? recordTimestamps.first
            : !deviceCaptureClockRepairOff && firstRecordTs == 0
                ? 0
                : (firstRecordTs ?? DateTime.now().millisecondsSinceEpoch ~/ 1000) +
                    bufferBaseElapsed ~/ (fps > 0 ? fps : 1);
        final chunkClockRun = recordRuns.isNotEmpty ? recordRuns.first : null;
        final flushStartedAt = DateTime.now().millisecondsSinceEpoch;
        try {
          // An empty record still needs durable, indexed accounting. Leave
          // ambiguous/legacy zero-frame ranges unproven when receipts are OFF.
          if (chunk.isEmpty && (!ringDrainRecoveryEnabled || ringId == null)) {
            throw StateError('Empty ring records require indexed markers');
          }
          // Capture time is metadata, never admission to phone custody. If
          // estimation fails, preserve every decoded byte with explicit unknown
          // time (zero + clock-run), without manufacturing a calendar date.
          if (!deviceCaptureClockRepairOff &&
              chunkClockRun != null &&
              (!phoneCaptureClockPlausible(phoneNow) || !deviceCaptureTimePlausible(chunkTimerStart, phoneNow))) {
            chunkTimerStart = 0;
          }
          final localSync = _localSync;
          if (localSync == null) throw StateError('LocalWalSync unavailable; refusing release');
          try {
            final indexedRing = ringDrainRecoveryEnabled ? ringId : null;
            if (indexedRing != null && chunkSeqs.last - chunkSeqs.first + 1 != chunkSeqs.length) {
              throw StateError('Ring chunk crosses an unproven sequence gap');
            }
            final counts =
                indexedRing != null && WalSourcePositions.enabled ? recordFrameCounts.sublist(0, recordsToTake) : null;
            final localWal = chunk.isEmpty
                ? await localSync.persistEmptyRingRecords(
                    source: wal,
                    ringId: ringId!,
                    start: chunkSeqs.first,
                    end: chunkSeqs.last + 1,
                    admittedGeneration: admittedGeneration,
                    raw: {
                        for (final s in chunkSeqs)
                          if (rawRecords[s] case final record?) s: record
                      })
                : await localSync.persistDeviceChunk(
                    source: wal,
                    frames: chunk,
                    timerStart: chunkTimerStart,
                    admittedGeneration: admittedGeneration,
                    clockRun: chunkClockRun,
                    downloadRingId: indexedRing,
                    downloadSeqStart: indexedRing != null ? chunkSeqs.first : null,
                    downloadSeqEnd: indexedRing != null ? chunkSeqs.last + 1 : null,
                    recordFrameCounts: counts,
                    recordingSessionId: counts == null
                        ? null
                        : _custody
                            .sourceMarks(custodyDeviceId, epoch, indexedRing)
                            ?.recordingForDrain(chunkSeqs.first, counts, SharedPreferencesUtil().uid),
                    phoneOnly: DrainedAudioCustody.phoneOnlyAtPersist(),
                    stampFileDigest: legacyRead != null,
                    nextCollisionSequence: () => _storageFileSeq++);
            if (ringDrainRecoveryEnabled && ringId != null) {
              readValidator = await _custody.createReadValidator();
            }
            final file = File((await Wal.getFilePath(localWal.filePath))!);
            final fileBytes = await file.length();
            if (ringDrainRecoveryEnabled && localSync.sessionGeneration != admittedGeneration) {
              throw StateError('Ring chunk belongs to a retired account session');
            }
            await legacyRead?.recordChunk(
                localWal, file.path.split('/').last, fileBytes, chunkSeqs, recordFps.sublist(0, recordsToTake));
            final keptRaw = chunkSeqs.where(rawRecords.containsKey).length;
            if (keptRaw > 0) _undecodable.noteKept(keptRaw, _device?.firmwareRevision);
            for (final s in chunkSeqs) {
              if (s == provenSeq) provenSeq = s + 1;
            }
            provenSeq = pauseSkips?.advanceProvenOverDropped(provenSeq) ?? provenSeq;
            provenSeq = legacyRead?.advanceProven(provenSeq) ?? provenSeq;
            if (ringId != null && (ringDrainRecoveryEnabled || connection.ringCustodyEpoch == epoch)) {
              for (final range in contiguousRanges(chunkSeqs)) {
                await _custody.recordDurableRingRange(custodyDeviceId, epoch, ringId, range.$1, range.$2, [
                  CustodyWalRef(
                    fileName: file.path.split('/').last,
                    bytes: fileBytes,
                    frames: chunk.length,
                    fileSha256: localWal.fileSha256,
                    ownerUid: ringDrainRecoveryEnabled ? localWal.ownerUid : null,
                    downloadRingId: indexedRing,
                    downloadSeqStart: indexedRing != null ? chunkSeqs.first : null,
                    downloadSeqEnd: indexedRing != null ? chunkSeqs.last + 1 : null,
                    downloadDeviceId: indexedRing != null ? custodyDeviceId : null,
                  ),
                ]);
              }
            }
            persistenceProgress();
            if (independentDiscovery && stillEpoch() && chunk.isNotEmpty && localWal.status == WalStatus.miss) {
              _durableChunkCount++;
              final wake = onDurableChunk;
              final now = _clock();
              final last = _lastUploadWake;
              if (wake != null && (last == null || now.difference(last) >= const Duration(seconds: 30))) {
                _lastUploadWake = now;
                wake();
              }
            } else if (!independentDiscovery) {
              RecordingTransferCoordinator.instance.noteDeviceProgress();
            }
            DebugLogManager.logEvent('pendant_custody', {
              'action': 'chunk_durable',
              'device': custodyDeviceId,
              'ring_id': ringId,
              'start_seq': chunkSeqs.first,
              'end_seq': chunkSeqs.last + 1,
              'durable_flush_latency_ms': DateTime.now().millisecondsSinceEpoch - flushStartedAt,
            });
            recordSeqs.removeRange(0, recordsToTake);
            recordFps.removeRange(0, recordsToTake);
            recordFrameCounts.removeRange(0, recordsToTake);
            recordTimestamps.removeRange(0, recordsToTake);
            recordBreaks.removeRange(0, recordsToTake);
            recordRuns.removeRange(0, recordsToTake);
            bytesData.removeRange(0, framesToTake);
            bufferBaseElapsed = elapsedTotal - bytesData.length;
            final managerFrontier = ringId != null ? _custody.durableFrontierFor(custodyDeviceId, epoch) : null;
            if (managerFrontier != null && managerFrontier > provenSeq) provenSeq = managerFrontier;
            if (ringId != null && (effectiveCaps & RingProtocol.capAppAckReclaim) != 0) {
              if (ringDrainRecoveryEnabled) {
                await advanceDurablePrefix('chunk');
              } else {
                final target = await _custody.validatedAdvanceTarget(custodyDeviceId, epoch, ringId);
                if (target != null) await _custodyAdvance(connection, custodyDeviceId, epoch, target, ringId);
              }
            }
          } catch (e) {
            rethrow;
          }
        } catch (e) {
          Logger.debug('RingStorageSync._syncRing: flush error: $e');
          flushError = true;
          rethrow;
        }
        if (finalFlush && recordFrameCounts.isEmpty) break;
      }
    }

    await _notifyStream?.cancel();

    Future<void> notifyQueue = Future.value();
    bool beginAborted = false;

    Future<void> handleNotification(List<int> value) async {
      // An idle timeout stops new admission, not the queue of bytes already
      // received from BLE. Those bytes may be waiting behind a durable flush.
      if (completer.isCompleted && !idleExpired) return;
      if (_isCancelled) {
        if (!completer.isCompleted) completer.complete(false);
        return;
      }
      if (value.isEmpty) return;

      final opcode = value[0];
      if (opcode == RingProtocol.notifyAck) {
        // ACK from a CMD we didn't initiate here (e.g. CLEAR/STOP). Ignore.
        return;
      }
      if (opcode == RingProtocol.notifyInfo) {
        // Late INFO response; we already have ringInfo. Ignore.
        return;
      }
      if (opcode == RingProtocol.notifyReadBegin) {
        final begin = RingProtocol.parseReadBeginNotification(value);
        if (begin != null) {
          Logger.debug('RingStorageSync: NOTIFY_READ_BEGIN start=${begin.transferStartSeq} count=${begin.packetCount}');
          beginStartSeq = begin.transferStartSeq;
          beginPacketCount = begin.packetCount;
          if (beginStartSeq != readStart) {
            Logger.debug('RingStorageSync: READ_BEGIN start $beginStartSeq != requested $readStart — aborting');
            beginAborted = true;
            if (!completer.isCompleted) completer.complete(false);
          }
        }
        return;
      }
      if (opcode == RingProtocol.notifyDone) {
        final done = RingProtocol.parseDoneNotification(value);
        if (done == null) {
          Logger.debug('RingStorageSync: NOTIFY_DONE truncated (${value.length} bytes)');
          if (!completer.isCompleted) completer.complete(false);
          return;
        }
        doneNextSeq = done.nextSeq;
        doneOk = done.isOk;
        Logger.debug('RingStorageSync: NOTIFY_DONE status=${done.status} next_seq=$doneNextSeq');
        // Nothing more comes: what still waits is settled now, unless the next read can bring more.
        if (waiting.isEmpty ||
            !doneOk ||
            moreBehindRead ||
            doneNextSeq != readStart + recordsConsumed + waiting.length) {
          if (!completer.isCompleted) completer.complete(true);
          return;
        }
      }
      if (opcode == RingProtocol.notifyLiveMark) {
        return;
      }
      final ended = opcode == RingProtocol.notifyDone;
      if (opcode != RingProtocol.notifyData && !ended) {
        Logger.debug('RingStorageSync: unknown notification opcode 0x${opcode.toRadixString(16)}');
        return;
      }

      // NOTIFY_DATA: append payload (skip the leading opcode byte) to the
      // reassembler. The firmware does NOT align chunks to record boundaries.
      final payload = ended ? const <int>[] : value.sublist(1);
      if (payload.isEmpty && !ended) return;
      _updateSpeed(payload.length);
      final legacyRecords = legacyGuard?.drain(payload);
      final received = legacyRecords?.map((r) => r.record).toList() ?? (reassembler..append(payload)).drainRecords();
      final records = [...waiting, ...received];
      waiting.clear();
      final intervalStart = readStart + recordsConsumed;
      final durableNow = ringDrainRecoveryEnabled && ringId != null && records.isNotEmpty
          ? await _custody.validatedRecordRanges(custodyDeviceId, epoch, ringId,
              startSeq: intervalStart, endSeq: intervalStart + records.length, readValidator: readValidator)
          : const <(int, int)>[];
      if (records.isNotEmpty) await legacyRead?.beginBatch(intervalStart, intervalStart + records.length);
      for (var i = 0; i < records.length; i++) {
        final record = records[i];
        final seq = readStart + recordsConsumed;
        if (pass.custodyCapable && !pass.prePairingPrefixEnded) {
          final isUptimeRecord = RingProtocol.hasUptimeFlag(record);
          if (isUptimeRecord) {
            if (!pass.pairingCheckAttempted && pass.isStableHardwareSerial && !pass.wasLocallyPaired) {
              pass.pairingCheckAttempted = true;
              pass.pairingState ??= await _checkPairingState(connection, markPaired: false);
              if (!stillEpoch()) {
                if (!completer.isCompleted) completer.complete(false);
                return;
              }
            }
            if (pass.shouldSkipLeadingPrePairing == true) {
              recordsConsumed += 1;
              pass.recordsSkippedPrePairing += 1;
              skippedPrePairingEndSeq = seq + 1;
              continue;
            }
            pass.sawNonSkippedUptimeRecord = true;
          }
          pass.prePairingPrefixEnded = true;
          if (skippedPrePairingEndSeq != null) {
            final skipTarget = skippedPrePairingEndSeq!;
            skippedPrePairingEndSeq = null;
            final advanced = await _advancePrePairingPrefix(pass, skipTarget);
            if (advanced) {
              if (skipTarget > provenSeq) provenSeq = skipTarget;
              pass.breakContinuity();
            } else {
              if (!completer.isCompleted) completer.complete(false);
              return;
            }
          }
        } else if (pass.custodyCapable && RingProtocol.hasUptimeFlag(record)) {
          pass.sawNonSkippedUptimeRecord = true;
        }
        final audio = record.sublist(RingProtocol.timestampBytes);
        List<List<int>> frames;
        var undecodable = false;
        var old = legacyFramed == null;
        try {
          if (legacyFramed != null) {
            final decoded = legacyFramed.decode(
                ringId: ringId!, seq: seq, record: record, after: records.sublist(i + 1), more: !ended);
            if (decoded == null) {
              waiting.addAll(records.skip(i));
              break;
            }
            frames = decoded.frames;
            old = decoded.old;
          } else {
            frames = !ringDrainRecoveryEnabled || pass.usesLegacyFraming
                ? RingProtocol.parseAudioPayload(audio)
                : decodeCustodyRingAudio(audio, reservedLastByte: true);
          }
        } on FormatException {
          undecodable = keepRaw &&
              beginStartSeq == readStart && // Only bytes this READ asked for.
              _undecodable.confirms(
                  read: completer,
                  connection: (connection, epoch),
                  device: custodyDeviceId,
                  ringId: ringId!,
                  seq: seq,
                  record: record,
                  firmware: _device?.firmwareRevision);
          if (!undecodable) {
            malformedSeq = seq;
            if (stillEpoch()) {
              _formatFailure = (read: readIdentity, retryAfter: _clock().add(const Duration(minutes: 1)));
            }
            rethrow;
          }
          frames = const [];
        }
        recordsConsumed += 1;
        if (undecodable) {
          if (durableNow.any((r) => r.$1 <= seq && seq < r.$2)) {
            if (seq == provenSeq) provenSeq = seq + 1;
            skippedProofGap = true;
            continue;
          }
          // Like a paused record below: a marker of its own releases it, and
          // audio never shares a chunk across it. This marker holds the bytes.
          rawRecords[seq] = Uint8List.fromList(record);
          recordSeqs.add(seq);
          recordFps.add(null);
          recordTimestamps.add(0);
          recordFrameCounts.add(0);
          recordBreaks.add(true);
          recordRuns.add(currentRun);
          skippedProofGap = false;
          skippedPauseGap = true;
          continue;
        }
        if (legacyGuard != null) {
          final admitted = legacyGuard.admit(legacyRecords![i], frames);
          if (admitted == null) continue; // Nothing here is an encoder frame; persist none of it.
          frames = admitted;
        }
        final rawTs = RingProtocol.readRecordTimestamp(record);
        if (legacyPauseFilter != null &&
            old &&
            legacyPauseFilter.shouldDropRecord(
              seq: seq,
              rawTs: rawTs,
              recordTimePlausible: useRecordTime(rawTs),
            )) {
          if (legacyFramed == null) {
            provenSeq = legacyPauseFilter.advanceProvenOverDropped(provenSeq);
          } else if (durableNow.any((r) => r.$1 <= seq && seq < r.$2)) {
            if (seq == provenSeq) provenSeq = seq + 1;
            skippedProofGap = true;
          } else {
            // No frames: the flush writes an indexed marker for the range, and
            // ADVANCE releases it like any other. It never shares a chunk with audio.
            recordSeqs.add(seq);
            recordFps.add(null);
            recordTimestamps.add(0);
            recordFrameCounts.add(0);
            recordBreaks.add(!skippedPauseGap || skippedProofGap);
            recordRuns.add(currentRun);
            skippedProofGap = false;
          }
          skippedPauseGap = true;
          continue;
        }
        _framing.observe(custodyDeviceId, ringId, wal.codec, frames);
        // Normalize only presentation time. seq/ringId and every durability
        // proof below continue to come from the untouched ring coordinates.
        final ts = deviceCaptureClockRepairOff || useRecordTime(rawTs) ? rawTs : 0;
        if (rawTs > 0 && ts == 0 && !clockWarningReported) {
          clockWarningReported = true;
          DebugLogManager.logWarning('Implausible ring timestamp; capture date estimated, byte integrity unverified', {
            'device_time_seconds': rawTs,
            'phone_time_seconds': phoneNow,
            'ring_id': ringId,
            'seq': seq,
          });
        }
        RingCustodyDiagnostics.shared.record(custodyDeviceId,
            epoch: epoch,
            ringId: ringId,
            ordinal: seq,
            record: record,
            timestamp: rawTs,
            frames: frames.length,
            phoneSeconds: phoneNow);
        elapsedTotal += frames.length;

        // Anchor timerStart on the first usable timestamp.
        if (firstRecordTs == null) {
          if (useRecordTime(ts)) {
            firstRecordTs = ts;
          } else {
            // Fallback: now - estimated duration of the unread region.
            final passRecords = math.max(1, pass.endSeq - pass.startSeq);
            final aheadRecords = (pass.endSeq - readStart).clamp(0, passRecords);
            final estSecs = (wal.totalFrames * aheadRecords ~/ passRecords) ~/ (fps == 0 ? 1 : fps);
            try {
              firstRecordTs = !deviceCaptureClockRepairOff && estSecs <= 0
                  ? 0
                  : estimatedDeviceStart(
                      deviceCaptureClockRepairOff ? _clock().millisecondsSinceEpoch ~/ 1000 : phoneNow, estSecs);
            } on StateError {
              firstRecordTs = 0; // Unknown capture time must never discard decoded audio.
            }
          }
        }

        final fp = legacyRead?.fingerprint(record, clean: legacyGuard?.clean ?? true);
        final receiptHit = await legacyRead?.isDuplicate(seq, fp) ?? false;
        if (receiptHit ||
            durableNow.any((r) => r.$1 <= seq && seq < r.$2) ||
            ((!ringDrainRecoveryEnabled || ringId == null) &&
                await _custody.isDurableLiveRecord(custodyDeviceId, ringId, seq, memo: proofMemo))) {
          skippedDuplicates++;
          skippedProofGap = true;
          if (seq == provenSeq) provenSeq = seq + 1;
          if (receiptHit && bytesData.isEmpty) bufferBaseElapsed = elapsedTotal;
          continue;
        }

        final lastUsableRecordTs = lastRecordTs;
        final boundary = ringRecordClockBoundary(
          previousTs: lastRecordTs,
          ts: ts,
          rtcValid: rtcValid,
          currentRun: currentRun,
        );
        // Invalid wall time cannot place audio on a calendar, but a reset or
        // jump still forbids claiming that two stretches share one clock run.
        final rawStep = lastRawRecordTs == null ? null : rawTs - lastRawRecordTs!;
        final untrustedBreak = !deviceCaptureClockRepairOff &&
            ts == 0 &&
            ((lastUsableRecordTs != null && lastUsableRecordTs > 0) ||
                (rtcValid &&
                    rawTs > 0 &&
                    lastRawRecordTs != null &&
                    lastRawRecordTs! > 0 &&
                    (rawStep! < 0 || rawStep > ringRecordGapBreakSeconds)));
        currentRun = untrustedBreak ? Wal.newClockRun() : boundary.run;
        lastRecordTs = ts;
        lastRawRecordTs = rawTs;

        recordSeqs.add(seq);
        recordFps.add(fp);
        recordTimestamps.add(ts);
        recordFrameCounts.add(frames.length);
        final legacyBreak = legacyGuard?.takeChunkBreak() ?? false; // Always advance the guard's state.
        recordBreaks.add(boundary.breaks ||
            untrustedBreak ||
            (ringDrainRecoveryEnabled && skippedProofGap) ||
            legacyBreak ||
            skippedPauseGap);
        skippedProofGap = false;
        skippedPauseGap = false;
        recordRuns.add(currentRun);
        bytesData.addAll(frames);
      }
      if (ended && !completer.isCompleted) completer.complete(true);

      // Throttled progress update.
      final now = DateTime.now();
      if (now.difference(lastProgressUpdate) >= progressInterval) {
        lastProgressUpdate = now;
        if (wal.storageTotalBytes > 0) {
          final consumedBytes = (pass.recordsCredited + recordsConsumed) * RingProtocol.recordSize;
          final pct = (consumedBytes / wal.storageTotalBytes).clamp(0.0, 1.0);
          wal.deviceDownloadFraction = pct;
          wal.syncSpeedKBps = _currentSpeedKBps;
          final remainingBytes = wal.storageTotalBytes - consumedBytes;
          wal.syncEtaSeconds = _currentSpeedKBps > 0 ? (remainingBytes / 1024 / _currentSpeedKBps).round() : null;
          progress?.onWalSyncedProgress(pct, speedKBps: _currentSpeedKBps, phase: SyncPhase.downloadingFromDevice);
          listener.onWalUpdated();
        }
      }

      // Flush full chunks as we go (data safety: even if BLE drops mid-stream,
      // already-flushed chunks land in LocalWalSync and reach the cloud).
      //
      // Single in-flight flush at a time. flushChunks loops while bytesData
      // has >= chunkFrames, so additional NOTIFY_DATA arriving during a flush
      // are absorbed by the in-flight task's next iteration. Without this
      // guard, two concurrent flush closures would both read chunkTimerStart
      // before either updated it, producing overlapping timestamps in
      // LocalWalSync. We hold the Future so the post-DONE final flush can
      // await any flush still in flight before draining the tail.
      if (inFlightFlush == null && bytesData.length >= chunkFrames) {
        inFlightFlush = () async {
          try {
            await flushChunks(finalFlush: false);
          } catch (_) {
            if (!completer.isCompleted) completer.complete(false);
          } finally {
            inFlightFlush = null;
          }
        }();
      }
    }

    if (!stillEpoch()) return null;
    _syncPhase = 'transfer';
    _notifyStream = await connection.getBleStorageBytesListener(
      onStorageBytesReceived: (List<int> value) {
        if (!acceptingNotifications || completer.isCompleted) return;
        if (ringDrainRecoveryEnabled &&
            (connection.ringCustodyEpoch != epoch || _localSync?.sessionGeneration != admittedGeneration)) {
          pass.linkLost |= connection.ringCustodyEpoch != epoch;
          if (!completer.isCompleted) completer.complete(false);
          return;
        }
        final snapshot = List<int>.of(value);
        final opcode = snapshot.isEmpty ? null : snapshot.first;
        final begin = opcode == RingProtocol.notifyReadBegin ? RingProtocol.parseReadBeginNotification(snapshot) : null;
        if (ringDrainRecoveryEnabled && opcode == RingProtocol.notifyData && snapshot.length > 1) {
          radioBytes += snapshot.length - 1;
          final now = DateTime.now();
          if (now.difference(lastRadioReport) >= const Duration(seconds: 30)) {
            lastRadioReport = now;
            DebugLogManager.logEvent('pendant_custody', {
              'action': 'read_progress',
              'ring_id': ringId,
              'radio_data_bytes': radioBytes,
              'processed_records': recordsConsumed,
              'queued_notifications': queuedNotifications,
              'buffered_frames': bytesData.length,
              'elapsed_ms': now.difference(_downloadStartTime!).inMilliseconds,
            });
          }
        }
        // Observe radio progress before queueing disk/custody work: a slow
        // flush must not masquerade as a silent peripheral. Control chatter
        // and empty DATA cannot extend the transfer's lifetime.
        final data = opcode == RingProtocol.notifyData && snapshot.length > 1;
        if (data || (!firstDataReceived && begin?.transferStartSeq == readStart)) {
          observations?.readerChanged(true);
          receivedTransferData(data: data);
        } else if (opcode == RingProtocol.notifyDone && RingProtocol.parseDoneNotification(snapshot) != null) {
          observations?.readerChanged(false);
          // Radio delivery has ended; validating DONE may still be queued
          // behind custody I/O. Ownership remains held while that work settles.
          idleTimer?.cancel();
        }
        persistenceProgress(startOnly: true);
        queuedNotifications++;
        notifyQueue = notifyQueue.then((_) => handleNotification(snapshot)).whenComplete(() {
          queuedNotifications--;
          if (inFlightFlush == null) {
            if (queuedNotifications == 0) {
              _persistenceTimer?.cancel();
              _persistenceTimer = null;
            } else {
              persistenceProgress();
            }
          }
        }).catchError((Object e, StackTrace stack) {
          Logger.debug('RingStorageSync: notification handler error: $e');
          unawaited(DebugLogManager.logError(e, stack, 'RingStorageSync notification failed', {
            'device': custodyDeviceId,
            'phase': 'notification',
            'error_type': e.runtimeType.toString(),
            'start_seq': readStart,
            'processed_records': recordsConsumed,
          }));
          if (!completer.isCompleted) completer.complete(false);
        });
      },
    );

    if (_notifyStream == null) {
      throw Exception('Failed to set up storage listener');
    }
    _notifyStream!.onDone(() {
      if (!completer.isCompleted) {
        Logger.debug('RingStorageSync: BLE stream closed mid-transfer');
        pass.linkLost = true;
        completer.complete(false);
      }
    });

    firstDataTimer = Timer(const Duration(seconds: 5), () {
      if (!firstDataReceived && !completer.isCompleted) {
        Logger.debug('RingStorageSync: no data within 5s');
        if (ringDrainRecoveryEnabled) {
          completer.complete(false);
        } else {
          completer.completeError(TimeoutException('No data from device'));
        }
      }
    });

    // Kick off the read. No packet_count = stream everything from read_seq.
    if (!stillEpoch()) {
      acceptingNotifications = false;
      firstDataTimer.cancel();
      idleTimer?.cancel();
      await _notifyStream?.cancel();
      _notifyStream = null;
      return null;
    }
    bool reachedDone = false;
    bool stopSent = false;
    try {
      if (independentDiscovery) {
        DebugLogManager.logEvent('pendant_custody', {
          'action': 'ring_reader_started',
          'device': custodyDeviceId,
          'ring_id': ringId,
          'connection_epoch': epoch,
          'start_seq': readStart,
        });
      }
      final readOk = await connection.readRingFromSeq(readStart, packetCount: packetCount, canStart: stillEpoch);
      if (!readOk) throw StateError('Failed to send CMD_RING_READ');
      Logger.debug(
        'RingStorageSync: reading from seq=$readStart count=${packetCount ?? "all"} (write=${ringInfo.writeSeq}, unread=${ringInfo.unreadPackets})',
      );
      reachedDone = ringDrainRecoveryEnabled
          ? await waitForRingRead(completer.future)
          : await completer.future.timeout(packetCount == null ? _fullReadTimeout : _windowReadTimeout);
    } catch (e, st) {
      Logger.debug('RingStorageSync: transfer error: $e');
      DebugLogManager.logError(e, st, 'RingStorageSync failed', {
        'device': custodyDeviceId,
        'error': e.toString(),
        'phase': _syncPhase,
      });
    } finally {
      observations?.readerChanged(false);
      acceptingNotifications = false;
      firstDataTimer.cancel();
      idleTimer?.cancel();
      if (_isCancelled || !(reachedDone && doneOk)) {
        await _stopRingTransfer(connection, epoch);
        stopSent = true;
      }
      await _notifyStream?.cancel();
      _notifyStream = null;
    }

    try {
      await notifyQueue;
    } catch (_) {}

    // Wait for any flush still in flight from the streaming phase before
    // draining the tail — otherwise the final flush could race the in-flight
    // one on bytesData and recordTimestamps.
    _syncPhase = 'finalize';
    final pendingFlush = inFlightFlush;
    if (pendingFlush != null) {
      try {
        await pendingFlush;
      } catch (e) {
        Logger.debug('RingStorageSync: in-flight flush error during settle: $e');
      }
    }

    final recordsReceived = recordsConsumed + waiting.length;
    final beginConsistent = !beginAborted &&
        (beginStartSeq == null ||
            (beginStartSeq == readStart && (beginPacketCount == null || beginPacketCount == recordsReceived)));
    // After realignment the record count can still match even if a spliced
    // record replaced an original. On 3.0.20 ADVANCE would free that original.
    final doneConsistent = doneNextSeq != null &&
        doneNextSeq == readStart + recordsReceived &&
        (legacyGuard?.pendingBytes ?? reassembler.pendingBytes) == 0 &&
        (!pass.legacyAppReclaim || legacyGuard?.clean != false) &&
        beginConsistent;
    if (skippedPrePairingEndSeq != null && reachedDone && doneOk && !_isCancelled && doneConsistent) {
      final skipTarget = skippedPrePairingEndSeq!;
      skippedPrePairingEndSeq = null;
      if (await _advancePrePairingPrefix(pass, skipTarget)) {
        if (skipTarget > provenSeq) provenSeq = skipTarget;
      }
    }

    // Flush whatever frames are buffered, even on partial failure — those frames
    // are safe to upload to cloud regardless. ADVANCE is gated separately.
    persistenceProgress(startOnly: true);
    try {
      await flushChunks(finalFlush: true);
    } catch (e) {
      Logger.debug('RingStorageSync: final flush error: $e');
    }
    if (ringDrainRecoveryEnabled) await advanceDurablePrefix('read_exit');
    provenSeq = pauseSkips?.advanceProvenOverDropped(provenSeq) ?? provenSeq;
    provenSeq = legacyRead?.advanceProven(provenSeq) ?? provenSeq;
    legacyPauseFilter?.logSummary();
    legacyGuard?.logSummary(recordsConsumed);
    if (malformedSeq case final failedSeq?) {
      RingCustodyDiagnostics.shared.event(
        custodyDeviceId,
        RingDiagnosticEvent.readAbort,
        epoch: epoch,
        ringId: ringId,
        start: failedSeq,
        records: recordsConsumed,
        reason: RingDiagnosticReason.malformed,
      );
    }
    if (ringDrainRecoveryEnabled) {
      DebugLogManager.logEvent('pendant_custody', {
        'action': 'read_exit',
        'device': custodyDeviceId,
        'connection_epoch': epoch,
        'start_seq': readStart,
        'ring_id': ringId,
        'radio_data_bytes': radioBytes,
        'processed_records': recordsConsumed,
        'deduped': skippedDuplicates,
        'reached_done': reachedDone,
        'cancelled': _isCancelled,
        'idle_expired': idleExpired,
        if (malformedSeq != null) 'reason': 'invalid_packed_audio',
        if (malformedSeq != null) 'failed_seq': malformedSeq,
        if (malformedSeq != null) 'firmware': _device?.firmwareRevision,
        if (malformedSeq != null)
          'build_number': const String.fromEnvironment('OMI_BUILD_NUMBER', defaultValue: 'unknown'),
      });
    }

    final endSeq = readStart + recordsConsumed;
    final readConsistent = reachedDone && doneOk && doneConsistent && !flushError && !_isCancelled;
    if (readConsistent && waiting.isNotEmpty) {
      pass.held = waiting.length;
      if (endSeq == readStart) return readStart; // Nothing else was read.
    }
    final fullyProven = doneNextSeq != null && provenSeq >= endSeq;
    final advancedOk = reachedDone &&
        doneOk &&
        !flushError &&
        !_isCancelled &&
        doneConsistent &&
        fullyProven &&
        (!ringDrainRecoveryEnabled || _localSync?.sessionGeneration == admittedGeneration) &&
        (legacyRead == null || await legacyRead.mayAdvance());
    pass.recordsDownloaded += recordsConsumed;
    pass.recordsDeduped += skippedDuplicates;
    if (advancedOk) {
      final bool ok;
      if (ringDrainRecoveryEnabled && ringId != null && (effectiveCaps & RingProtocol.capAppAckReclaim) != 0) {
        ok = await _confirmWindowReclaim(pass, ringId, endSeq);
      } else if (ringId != null && (_custody.acknowledgedReadSeqFor(custodyDeviceId, epoch, ringId) ?? -1) >= endSeq) {
        ok = true;
      } else {
        ok = await _custodyAdvance(connection, custodyDeviceId, epoch, endSeq, ringId);
      }
      Logger.debug('RingStorageSync: advance(seq=$endSeq) -> $ok (records=$recordsConsumed)');
      DebugLogManager.logEvent('pendant_custody', {
        'action': 'sync_advance',
        'caps': effectiveCaps,
        'contract_version': ringInfo.contractVersion,
        'ring_id': ringId,
        'advance_lag_records': ringInfo.writeSeq - endSeq,
        'dropped_delta': droppedDelta,
        'records': recordsConsumed,
        'deduped': skippedDuplicates,
        'advance_ok': ok,
        'residual_legacy_risk': ringId == null,
      });
      if (!ok) return null;
      await legacyRead?.released(endSeq);
      pass.recordsCredited += recordsConsumed;
      pass.lastRecordTs = lastRecordTs;
      pass.lastRawRecordTs = lastRawRecordTs;
      pass.clockRun = currentRun;
      pass.firstRecordTs = firstRecordTs;
      pass.elapsedFrames = elapsedTotal;
      return endSeq;
    } else {
      Logger.debug(
        'RingStorageSync: skipping advance (reachedDone=$reachedDone doneOk=$doneOk flushError=$flushError cancelled=$_isCancelled records=$recordsConsumed doneConsistent=$doneConsistent fullyProven=$fullyProven)',
      );
      if (pass.legacyAppReclaim && legacyGuard?.clean == false) pass.legacy?.logUnclean(readStart, recordsConsumed);
      if (!stopSent) await _stopRingTransfer(connection, epoch);
      return null;
    }
  }

  Future<bool> _confirmWindowReclaim(_RingPass pass, int ringId, int endSeq) async {
    final connection = pass.connection;
    final deviceId = pass.deviceId;
    final epoch = pass.epoch;
    bool current() =>
        !_isCancelled &&
        _device?.id == deviceId &&
        connection.ringCustodyEpoch == epoch &&
        _localSync?.sessionGeneration == pass.admittedGeneration &&
        !_custody.isIncarnationInvalid(deviceId, epoch);
    bool confirmed() => (_custody.acknowledgedReadSeqFor(deviceId, epoch, ringId) ?? -1) >= endSeq;

    if (!current()) return false;
    if (confirmed()) return true;

    // A concurrent live WAL write can invalidate the READ's index snapshot.
    // Retry once with fresh proof and release only this completed window.
    try {
      final validator = await _custody.createReadValidator();
      if (!current()) return false;
      final target = await _custody.validatedAdvanceTarget(deviceId, epoch, ringId, readValidator: validator);
      if (current() && !confirmed() && validator.isCurrent && target != null && target >= endSeq) {
        await _custodyAdvance(connection, deviceId, epoch, endSeq, ringId, reason: 'window_confirm');
      }
    } catch (error) {
      Logger.debug('RingStorageSync: retrying reclaim confirmation: $error');
    }

    // A concurrent live ADVANCE can settle the window while we wait. Observe
    // its acknowledged position without repeatedly sending BLE commands.
    for (var check = 0; check < 8 && current() && !confirmed(); check++) {
      final wait = Completer<void>();
      _transferTimer(const Duration(seconds: 1), wait.complete);
      await wait.future;
    }
    if (!current()) return false;
    if (confirmed()) return true;

    try {
      final info = await connection.getRingInfo();
      if (!current() || info == null || info.ringId != ringId) return false;
      if (confirmed()) return true;
      if (info.readSeq < endSeq) return false;
      _custody.noteInfo(deviceId, epoch, info);
      return true;
    } catch (error) {
      Logger.debug('RingStorageSync: could not read reclaim position: $error');
      return false;
    }
  }

  Future<void> _stopRingTransfer(DeviceConnection connection, int epoch) {
    if (!ringDrainRecoveryEnabled) return _sendRingStop(connection, epoch);
    return _sourceStop ??= _sendRingStop(connection, epoch);
  }

  Future<void> _sendRingStop(DeviceConnection connection, int epoch) async {
    try {
      if (connection.ringCustodyEpoch != epoch) return;
      await connection.stopStorageSync();
      Logger.debug('RingStorageSync: STOP sent on the source connection');
    } catch (e) {
      Logger.debug('RingStorageSync: STOP failed: $e');
    }
  }

  Future<bool> _custodyAdvance(DeviceConnection connection, String deviceId, int epoch, int seq, int? ringId,
      {String reason = 'done'}) async {
    if (connection.ringCustodyEpoch != epoch) return false;
    if (_custody.isIncarnationInvalid(deviceId, epoch)) return false;
    final ack = await connection.advanceRingCustody(seq, expectedEpoch: epoch, expectedRingId: ringId);
    if (ringDrainRecoveryEnabled) {
      DebugLogManager.logEvent('pendant_custody', {
        'action': 'ring_advance',
        'ring_id': ringId,
        'seq': seq,
        'reason': reason,
        'ack_status': ack?.status,
      });
    }
    if (ack == null) {
      // The pendant commits an advance before acknowledging it, and the
      // acknowledgement shares the link with audio. Losing it must not cost a
      // second download of the range, so ask where the read pointer is. Only on
      // firmware whose ring id makes that answer unambiguous.
      if (ringId == null) return false;
      final info = await connection.getRingInfo();
      if (connection.ringCustodyEpoch != epoch || info == null || info.ringId != ringId) return false;
      _custody.noteInfo(deviceId, epoch, info);
      if (seq > info.readSeq) return false;
      await _custody.markAdvanced(deviceId, epoch, seq);
      return true;
    }
    if (ack.isOk) {
      await _custody.markAdvanced(deviceId, epoch, seq);
      return true;
    }
    if (ack.isSeqOutOfRange) {
      final info = await connection.getRingInfo();
      if (connection.ringCustodyEpoch != epoch || info == null) return false;
      _custody.noteInfo(deviceId, epoch, info);
      if ((ringId == null || info.ringId == ringId) && seq <= info.readSeq) {
        await _custody.markAdvanced(deviceId, epoch, seq);
        return true;
      }
      return false;
    }
    if (ack.isRingIdMismatch) {
      _custody.noteMismatch(deviceId, epoch);
      DebugLogManager.logWarning('pendant_custody ring_id mismatch; refusing release', {
        'action': 'advance_mismatch',
        'device': deviceId,
        'ring_id': ringIdOf(connection),
      });
    }
    return false;
  }

  static int? ringIdOf(DeviceConnection connection) => connection.lastRingInfo?.ringId;

  int _storageFileSeq = 0;
}
