import 'dart:async';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';

import 'package:version/version.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/telemetry/ring_fleet_observations.dart';
import 'package:omi/services/voice_playback/device_speaker_pcm.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_custody_diagnostics.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

class OmiDeviceConnection extends DeviceConnection {
  static const String settingsServiceUuid = '19b10010-e8f2-537e-4f6c-d104768a1214';
  static const String settingsDimRatioCharacteristicUuid = '19b10011-e8f2-537e-4f6c-d104768a1214';
  static const String settingsMicGainCharacteristicUuid = '19b10012-e8f2-537e-4f6c-d104768a1214';
  static const String settingsChargingStatusCharacteristicUuid = '19b10013-e8f2-537e-4f6c-d104768a1214';
  static const String settingsMuteCharacteristicUuid = '19b10015-e8f2-537e-4f6c-d104768a1214';
  static const String featuresServiceUuid = '19b10020-e8f2-537e-4f6c-d104768a1214';
  static const String featuresCharacteristicUuid = '19b10021-e8f2-537e-4f6c-d104768a1214';

  final PendantRingCustody _custody;

  RingInfo? _lastRingInfo;
  bool? _rtcValidAtConnect;
  bool? _wasLocallyPairedBeforeConnect;
  bool _timeSyncedThisConnection = false;
  RingFleetObservations? fleetRing;
  BleAudioCodec? fleetRingCodec;
  bool _livePersistEnabled = false;
  int _ringEffectiveCaps = 0;
  Object? _custodyToken;
  int _custodyEpoch = 0;
  static int _custodyEpochAlloc = 0;
  Future<void>? _probeFuture;
  bool _custodyProbeResolved = false;
  bool _optInAttempted = false;
  bool? _supportsCaptureMuteCache;
  int? _captureMuteEvidenceEpoch; // Connection whose read set the cache.

  /// Last charging state seen on this physical connection; null when unknown.
  bool? lastChargingStatus;

  Future<void> _storageCmdQueue = Future.value();

  StreamSubscription? _custodyNotifySub;
  int? _diagnosticReadStart;
  int _diagnosticReadBytes = 0;

  @override
  RingInfo? get lastRingInfo => _lastRingInfo;

  @override
  bool? get rtcValidAtConnect => _rtcValidAtConnect;

  @override
  bool? get wasLocallyPairedBeforeConnect => _wasLocallyPairedBeforeConnect;

  @override
  int get ringEffectiveCaps => _ringEffectiveCaps;

  @override
  int get ringCustodyEpoch => _custodyEpoch;

  @override
  Future<void> get ringCustodyReady => _probeFuture ?? Future.value();

  @override
  bool get ringLivePersistEnabled => _livePersistEnabled;

  Future<T> _enqueueStorageCommand<T>(Future<T> Function() op) {
    final prev = _storageCmdQueue;
    final completer = Completer<T>();
    _storageCmdQueue = prev.then((_) async {
      try {
        completer.complete(await op());
      } catch (e, st) {
        completer.completeError(e, st);
      }
    });
    return completer.future;
  }

  OmiDeviceConnection(
    super.device,
    super.transport, {
    PendantRingCustody? custody,
    Duration enableAckTimeout = _defaultEnableAckTimeout,
  })  : _custody = custody ?? PendantRingCustody.shared,
        _enableAckTimeout = enableAckTimeout {
    final t = transport;
    if (t is NativeBleTransport) {
      t.beforeAudioResubscribe = (_) => _audioResubscribeGate();
    }
  }

  /// How long the custody opt-in waits for the device ack before giving up
  /// (live custody off, ring-id custody retained). Injected shorter by tests
  /// over an in-memory transport; the default matches real hardware.
  static const Duration _defaultEnableAckTimeout = Duration(seconds: 5);
  final Duration _enableAckTimeout;

  /// Tries of one opt-in. Without the grant the pendant keeps no copy of live
  /// audio; until somebody subscribes it stores all of it. So asking again
  /// delays the live transcript and loses nothing.
  static const int _enableAttempts = 3;
  static const Duration _enableRetryDelay = Duration(milliseconds: 250);

  /// The opt-in ran out of tries without a yes or a no.
  bool _optInUnsettled = false;

  int _audioSubscribers = 0;
  Completer<void>? _physicalReady = Completer<void>();
  Future<void>? _enableFuture;

  Future<void> _audioResubscribeGate() async {
    await _physicalReady?.future;
    await _enableAfterProbe();
  }

  get deviceId => device.id;

  @override
  void onPhysicalConnectionEstablished() {
    _lastRingInfo = null;
    _rtcValidAtConnect = null;
    _wasLocallyPairedBeforeConnect = _readWasLocallyPairedBeforeConnect(device.id);
    _timeSyncedThisConnection = false;
    lastChargingStatus = null;
    _livePersistEnabled = false;
    _ringEffectiveCaps = 0;
    _custodyToken = Object();
    _custodyEpoch = ++_custodyEpochAlloc;
    RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.connection, epoch: _custodyEpoch);
    _custodyProbeResolved = false;
    _optInAttempted = false;
    _optInUnsettled = false;
    _probeFuture = null;
    _enableFuture = null;
    final ready = _physicalReady;
    final epoch = _custodyEpoch;
    final token = _custodyToken;
    unawaited(() async {
      try {
        await _probeRingCustody();
        if (_audioSubscribers > 0 && epoch == _custodyEpoch && identical(token, _custodyToken)) {
          await _enableAfterProbe();
        }
      } catch (e) {
        Logger.debug('OmiDeviceConnection: custody readiness failed: $e');
      } finally {
        if (ready != null && !ready.isCompleted) ready.complete();
      }
    }());
  }

  @override
  void onPhysicalConnectionLost() {
    _endCustodySession();
    _physicalReady = Completer<void>();
  }

  void _endCustodySession() {
    final token = _custodyToken;
    _livePersistEnabled = false;
    _ringEffectiveCaps = 0;
    _lastRingInfo = null;
    _rtcValidAtConnect = null;
    _wasLocallyPairedBeforeConnect = null;
    _timeSyncedThisConnection = false;
    _captureMuteEvidenceEpoch = null;
    lastChargingStatus = null;
    fleetRing = null;
    fleetRingCodec = null;
    _custodyToken = null;
    unawaited(_custodyNotifySub?.cancel());
    _custodyNotifySub = null;
    _custody.endConnection(device.id, _custodyEpoch, sessionToken: token);
  }

  static bool? _readWasLocallyPairedBeforeConnect(String deviceId) {
    if (deviceId.isEmpty) return null;
    try {
      final prefs = SharedPreferencesUtil();
      final uid = prefs.uid;
      if (uid.isNotEmpty) {
        final pairedIds = prefs.getStringList('pairedDeviceIds:$uid');
        if (pairedIds.any((id) => id.toUpperCase() == deviceId.toUpperCase())) {
          return true;
        }
      }
      if (prefs.btDevices.any((d) => d.id.toUpperCase() == deviceId.toUpperCase())) {
        return true;
      }
      return false;
    } catch (_) {
      return null;
    }
  }

  Future<void> _probeRingCustody() {
    final existing = _probeFuture;
    if (existing != null) return existing;
    final future = _runRingCustodyProbe();
    _probeFuture = future;
    future.whenComplete(() {
      if (identical(_probeFuture, future)) _probeFuture = null;
    });
    return future;
  }

  Future<void> _runRingCustodyProbe() async {
    await _runRingCustodyProbeInner();
  }

  Future<void> _runRingCustodyProbeInner() async {
    final epoch = _custodyEpoch;
    final token = _custodyToken;
    if (token == null || _custodyProbeResolved) return;
    if (!RingProtocol.isRingBufferFirmware(device.firmwareRevision)) return;

    StreamSubscription? subscription;
    try {
      subscription = await getBleStorageBytesListener(
        onStorageBytesReceived: (value) {
          if (epoch != _custodyEpoch || token != _custodyToken || value.isEmpty) return;
          if (value[0] == RingProtocol.notifyReadBegin) {
            final begin = RingProtocol.parseReadBeginNotification(value);
            if (begin != null) {
              RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.readBegin,
                  epoch: epoch,
                  ringId: _lastRingInfo?.ringId,
                  start: begin.transferStartSeq,
                  records: begin.packetCount);
            }
          } else if (value[0] == RingProtocol.notifyData && _diagnosticReadStart != null) {
            _diagnosticReadBytes += value.length - 1;
          } else if (value[0] == RingProtocol.notifyDone) {
            final done = RingProtocol.parseDoneNotification(value);
            if (done != null) {
              final start = _diagnosticReadStart;
              RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.readDone,
                  epoch: epoch,
                  ringId: _lastRingInfo?.ringId,
                  start: start,
                  end: done.nextSeq,
                  records: _diagnosticReadBytes ~/ RingProtocol.recordSize,
                  status: done.status);
              _diagnosticReadStart = null;
            }
          }
          if (value[0] == RingProtocol.notifyLiveMark) {
            final mark = RingProtocol.parseLiveMarkNotification(value);
            if (mark != null) {
              final before = _custody.diagnosticMarkStateByDevice[device.id];
              _custody.observeLiveMark(device.id, epoch, mark);
              RecordingTransferCoordinator.instance.wakeRingFromBle(device.id);
              final after = _custody.diagnosticMarkStateByDevice[device.id];
              final reason = !_livePersistEnabled
                  ? RingDiagnosticReason.notEnabled
                  : after?['ring_id'] != mark.ringId
                      ? RingDiagnosticReason.ringMismatch
                      : before?['evidence_broken'] == true || before?['incarnation_invalid'] == true
                          ? RingDiagnosticReason.evidenceBroken
                          : before?['last_observed_mark_seq'] == mark.ringSeq &&
                                  before?['last_observed_mark_index'] == mark.liveIndex
                              ? RingDiagnosticReason.duplicate
                              : after?['evidence_broken'] == true || after?['last_observed_mark_seq'] != mark.ringSeq
                                  ? RingDiagnosticReason.boundaryUnresolved
                                  : RingDiagnosticReason.none;
              RingCustodyDiagnostics.shared.event(
                  device.id,
                  reason == RingDiagnosticReason.none
                      ? RingDiagnosticEvent.markAccepted
                      : RingDiagnosticEvent.markRejected,
                  epoch: epoch,
                  ringId: mark.ringId,
                  start: mark.ringSeq,
                  reason: reason);
            } else {
              RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.markRejected,
                  epoch: epoch, reason: RingDiagnosticReason.malformed);
            }
          } else if (value[0] == RingProtocol.notifyInfo) {
            final info = RingProtocol.parseInfoNotification(value);
            if (info != null) {
              // The shared stream can still deliver the old link's INFO. Only a
              // completed request on this link can establish the initial snapshot.
              if (_lastRingInfo != null) _lastRingInfo = info;
              _noteInfoDropped(info);
              _custody.noteInfo(device.id, epoch, info);
              if (info.unreadPackets > 0) RecordingTransferCoordinator.instance.wakeRingFromBle(device.id);
            }
          }
        },
      );
    } catch (e) {
      Logger.debug('OmiDeviceConnection: custody notify subscribe failed: $e');
    }

    if (!_isCurrentConnection(token)) {
      await subscription?.cancel();
      return;
    }
    _custodyNotifySub = subscription;
    final info = await getRingInfo();
    if (!_isCurrentConnection(token) || info == null) return;
    _lastRingInfo = info;
    _noteInfoDropped(info);

    if (!_timeSyncedThisConnection && _rtcValidAtConnect == null) {
      final status = await getRingStatus();
      if (!_isCurrentConnection(token)) return;
      if (!_timeSyncedThisConnection && status != null) {
        _rtcValidAtConnect = status.isRtcValid;
      }
    }

    final effective = info.effectiveCaps;
    _ringEffectiveCaps = effective;
    _custodyProbeResolved = true;

    final scopedRingId = (effective & RingProtocol.capRingId) != 0 ? info.ringId : null;

    await _custody.beginConnection(
      device.id,
      epoch,
      info,
      sessionToken: token,
      effectiveCaps: effective,
      replayAdvance: (seq) async {
        if (scopedRingId == null) return null;
        final ack = await advanceRingCustody(seq, expectedEpoch: epoch, expectedRingId: scopedRingId);
        return ack?.status;
      },
      onAdvanceReady: (seq) async {
        final ack = await advanceRingCustody(seq, expectedEpoch: epoch, expectedRingId: scopedRingId);
        return ack?.status;
      },
    );
  }

  Future<void> _enableLiveCustody() async {
    await _probeRingCustody();
    // Only a new start asks again: the transport gate of this one must not wait twice.
    if (_optInUnsettled) _optInAttempted = _optInUnsettled = false;
    await _enableAfterProbe();
  }

  Future<void> _enableAfterProbe() {
    final existing = _enableFuture;
    if (existing != null) return existing;
    final epoch = _custodyEpoch;
    final token = _custodyToken;
    if (token == null || _optInAttempted) return Future.value();
    final future = _runEnableAfterProbe(epoch, token);
    _enableFuture = future;
    unawaited(() async {
      try {
        await future;
      } catch (_) {
      } finally {
        if (identical(_enableFuture, future)) _enableFuture = null;
      }
    }());
    return future;
  }

  Future<void> _runEnableAfterProbe(int epoch, Object token) async {
    if (epoch != _custodyEpoch || token != _custodyToken || _optInAttempted) return;
    final info = _lastRingInfo;
    if (info == null || !info.capLivePersist) return;
    _optInAttempted = true;

    RingCommandAck? ack;
    var legacy = false;
    for (var attempt = 1; attempt <= _enableAttempts; attempt++) {
      if (attempt > 1) {
        await Future<void>.delayed(_enableRetryDelay);
        if (epoch != _custodyEpoch || token != _custodyToken) return;
      }
      ack = await enableRingCustody(info.effectiveCaps);
      if (epoch != _custodyEpoch || token != _custodyToken) return;
      legacy = ack?.status == RingProtocol.ackInvalidCommand;
      if (legacy || (ack?.isOk ?? false)) break;
    }
    if (ack == null || !ack.isOk) {
      _optInUnsettled = !legacy;
      Logger.debug(
        'OmiDeviceConnection: custody opt-in ${ack == null ? "unacknowledged" : "rejected (status=${ack.status})"} — ${legacy ? "staying legacy" : "live custody off, ring-id custody retained"}',
      );
      _ringEffectiveCaps = legacy ? 0 : (info.effectiveCaps & ~RingProtocol.capLivePersist);
      _livePersistEnabled = false;
      _custody.setLivePersistEnabled(device.id, epoch, false);
      _emitCustodyTelemetry('custody_enable_rejected', info);
      return;
    }
    var granted = ack.grantedCaps;
    if (granted == null) {
      final confirm = await getRingInfo();
      if (epoch != _custodyEpoch || token != _custodyToken) return;
      if (confirm != null) {
        _lastRingInfo = confirm;
        _noteInfoDropped(confirm);
        _custody.noteInfo(device.id, epoch, confirm);
      }
      granted = confirm?.effectiveCaps ?? 0;
    }
    _ringEffectiveCaps = granted;
    _livePersistEnabled = granted & RingProtocol.capLivePersist != 0;
    _custody.setLivePersistEnabled(device.id, epoch, _livePersistEnabled);
    _emitCustodyTelemetry('custody_enable', info);
  }

  Future<void> retryRingCustodyProbe() async {
    if (_custodyToken == null || _custodyProbeResolved) return;
    await _probeRingCustody();
  }

  final Map<String, int> _droppedSeen = {};

  void _noteInfoDropped(RingInfo info) {
    final key = '${device.id}:${info.ringId}';
    final last = _droppedSeen[key];
    _droppedSeen[key] = info.droppedPackets;
    if (last == null) return;
    final delta = info.droppedPackets - last;
    if (delta <= 0) return;
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'dropped_delta',
      'device': device.id,
      'ring_id': info.ringId,
      'dropped_delta': delta,
      'used': info.unreadPackets,
      'capacity': info.capacityPackets,
    });
  }

  void _emitCustodyTelemetry(String action, RingInfo info) {
    RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.liveGrant,
        epoch: _custodyEpoch, ringId: info.ringId, granted: _livePersistEnabled);
    DebugLogManager.logEvent('pendant_custody', {
      'action': action,
      'caps': _ringEffectiveCaps,
      'advertised_caps': info.advertisedCaps,
      'contract_version': info.contractVersion,
      'ring_id': info.ringId,
      'enabled': _livePersistEnabled,
      'residual_legacy_risk': _ringEffectiveCaps == 0,
    });
  }

  @override
  Future<void> connect({Function(String deviceId, DeviceConnectionState state)? onConnectionStateChanged}) async {
    await super.connect(onConnectionStateChanged: onConnectionStateChanged);
    await retryRingCustodyProbe();

    await performSyncTime();
  }

  Future<bool> performSyncTime() async {
    _timeSyncedThisConnection = true;
    try {
      final epochSeconds = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
      final byteData = ByteData(4)..setUint32(0, epochSeconds, Endian.little);

      await transport.writeCharacteristic(
        timeSyncServiceUuid,
        timeSyncWriteCharacteristicUuid,
        byteData.buffer.asUint8List(),
      );
      Logger.debug('OmiDeviceConnection: Time synced to device: $epochSeconds');
      return true;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error syncing time: $e');
      return false;
    }
  }

  @override
  Future<int> performRetrieveBatteryLevel() async {
    try {
      final data = await transport.readCharacteristic(batteryServiceUuid, batteryLevelCharacteristicUuid);
      if (data.isNotEmpty) return data[0];
      return -1;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error reading battery level: $e');
      return -1;
    }
  }

  @override
  Future<StreamSubscription<List<int>>?> performGetBleBatteryLevelListener({
    void Function(int)? onBatteryLevelChange,
  }) async {
    try {
      final stream = transport.getCharacteristicStream(batteryServiceUuid, batteryLevelCharacteristicUuid);

      final subscription = stream.listen((value) {
        if (value.isNotEmpty && onBatteryLevelChange != null) {
          Logger.debug('Battery level changed: ${value[0]}');
          onBatteryLevelChange(value[0]);
        }
      });

      return subscription;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up battery listener: $e');
      return null;
    }
  }

  @override
  Future<List<int>> performGetButtonState() async {
    Logger.debug('perform button state called');
    try {
      return await transport.readCharacteristic(buttonServiceUuid, buttonTriggerCharacteristicUuid);
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error reading button state: $e');
      return <int>[];
    }
  }

  @override
  Future<StreamSubscription?> performGetBleButtonListener({required void Function(List<int>) onButtonReceived}) async {
    try {
      final stream = transport.getCharacteristicStream(buttonServiceUuid, buttonTriggerCharacteristicUuid);

      Logger.debug('Subscribed to button stream from Omi Device');
      final subscription = stream.listen((value) {
        Logger.debug("new button value $value");
        if (value.isNotEmpty) onButtonReceived(value);
      });

      return subscription;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up button listener: $e');
      return null;
    }
  }

  @override
  bool get supportsButtonTaps => transport.hasCharacteristic(buttonServiceUuid, buttonTapsCharacteristicUuid);

  @override
  Future<StreamSubscription?> performGetBleButtonTapsListener({
    required void Function(List<int>) onTapsReceived,
  }) async {
    // Native BLE creates a stream even when a characteristic is absent. Probe
    // discovery first so legacy firmware never loses its button actions.
    if (!supportsButtonTaps) return null;
    try {
      final stream = transport.getCharacteristicStream(buttonServiceUuid, buttonTapsCharacteristicUuid);
      Logger.debug('Subscribed to button taps stream from Omi Device');
      return stream.listen((value) {
        if (value.isNotEmpty) onTapsReceived(value);
      });
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up button taps listener: $e');
      return null;
    }
  }

  @override
  Future<StreamSubscription?> performGetBleAudioBytesListener({
    required void Function(List<int>) onAudioBytesReceived,
  }) async {
    try {
      await _enableLiveCustody();
      final stream = transport.getCharacteristicStream(omiServiceUuid, audioDataStreamCharacteristicUuid);

      Logger.debug('Subscribed to audioBytes stream from Omi Device');
      final subscription = stream.listen((value) {
        if (value.isNotEmpty) onAudioBytesReceived(value);
      });
      _audioSubscribers++;
      return _CountedSubscription<List<int>>(subscription, () {
        if (_audioSubscribers > 0) _audioSubscribers--;
      });
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up audio listener: $e');
      return null;
    }
  }

  @override
  Future<BleAudioCodec> performGetAudioCodec() async {
    for (var attempt = 1; attempt <= 3; attempt++) {
      try {
        final codecValue = await transport.readCharacteristic(omiServiceUuid, audioCodecCharacteristicUuid);

        if (codecValue.isNotEmpty) {
          final codecId = codecValue[0];
          switch (codecId) {
            case 1:
              return fleetRingCodec = BleAudioCodec.pcm8;
            case 20:
              return fleetRingCodec = BleAudioCodec.opus;
            case 21:
              return fleetRingCodec = BleAudioCodec.opusFS320;
            default:
              Logger.debug('OmiDeviceConnection: Unknown codec id: $codecId, defaulting to pcm8');
              return BleAudioCodec.pcm8;
          }
        } else {
          Logger.debug('OmiDeviceConnection: Attempt $attempt returned empty codec data');
        }
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Attempt $attempt reading audio codec failed: $e');
      }

      if (attempt < 3) {
        await Future<void>.delayed(Duration(milliseconds: 100 * attempt));
      }
    }

    throw StateError('OmiDeviceConnection: Failed to read valid audio codec from peripheral after retries');
  }

  @override
  Future<List<int>> getStorageList() async {
    if (await isConnected()) {
      Logger.debug('storage list called');
      return await performGetStorageList();
    }
    Logger.debug('storage list error');
    return Future.value(<int>[]);
  }

  @override
  Future<List<int>> performGetStorageList() async {
    Logger.debug('perform storage list called');
    try {
      final storageValue = await transport.readCharacteristic(
        storageDataStreamServiceUuid,
        storageReadControlCharacteristicUuid,
      );

      List<int> storageLengths = [];
      if (storageValue.isNotEmpty) {
        int totalEntries = (storageValue.length / 4).toInt();
        Logger.debug('Storage list: $totalEntries items');

        for (int i = 0; i < totalEntries; i++) {
          int baseIndex = i * 4;
          var result = ((storageValue[baseIndex] |
                      (storageValue[baseIndex + 1] << 8) |
                      (storageValue[baseIndex + 2] << 16) |
                      (storageValue[baseIndex + 3] << 24)) &
                  0xFFFFFFFF)
              .toSigned(32);
          storageLengths.add(result);
        }
      }
      Logger.debug('Storage lengths: ${storageLengths.length} items: ${storageLengths.join(', ')}');
      return storageLengths;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error reading storage list: $e');
      return <int>[];
    }
  }

  // --- New multi-file storage protocol (CMD_LIST_FILES 0x10, CMD_READ_FILE 0x11, CMD_DELETE_FILE 0x12) ---

  @override
  Future<StorageStatus?> performGetStorageFileStats() async {
    try {
      // Reuse existing performGetStorageList() which reads storageReadControlCharacteristicUuid
      // and parses as array of LE uint32s.
      // New firmware format: [0]=totalBytes, [1]=fileCount (was offset in old firmware)
      final storageFiles = await performGetStorageList();
      if (storageFiles.isEmpty) return null;

      final totalBytes = storageFiles[0];
      final fileCount = storageFiles.length >= 2 ? storageFiles[1] : 0;

      // Distinguish new firmware from old: old firmware returns [totalBytes, offset]
      // where offset is a byte position (large number). New firmware returns
      // [totalBytes, fileCount] where fileCount is small (typically 0-100).
      // A value > 1000 in field[1] is almost certainly an old-firmware byte offset.
      if (fileCount > 1000) {
        Logger.debug('OmiDeviceConnection: Looks like old firmware (field[1]=$fileCount too large for file count)');
        return null;
      }

      final status = StorageStatus(totalUsedBytes: totalBytes, fileCount: fileCount, freeBytes: 0, statusFlags: 0);
      Logger.debug('OmiDeviceConnection: $status');
      return status;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error reading storage status: $e');
      return null;
    }
  }

  /// Send CMD_LIST_FILES (0x10) and wait for the file list notification response.
  /// Response format: [count:1][ts1:4 BE][sz1:4 BE][ts2:4 BE][sz2:4 BE]...
  /// Caller is responsible for sending STOP command beforehand and retries.
  @override
  Future<List<StorageFileInfo>> performListStorageFiles() async {
    try {
      final completer = Completer<List<StorageFileInfo>>();
      StreamSubscription? sub;

      final stream = transport.getCharacteristicStream(
        storageDataStreamServiceUuid,
        storageDataStreamCharacteristicUuid,
      );

      sub = stream.listen((value) {
        if (completer.isCompleted) return;
        if (value.isEmpty) return;

        int count = value[0];
        int expectedLen = 1 + count * 8;

        // Empty file list
        if (count == 0 && value.length == 1) {
          completer.complete([]);
          return;
        }

        // A file list matches its declared length exactly (not a data packet, status byte or ring INFO)
        if (value.length == expectedLen && count > 0 && count <= 128) {
          List<StorageFileInfo> files = [];
          for (int i = 0; i < count; i++) {
            int base = 1 + i * 8;
            if (base + 8 > value.length) break;
            int timestamp = (value[base] << 24) | (value[base + 1] << 16) | (value[base + 2] << 8) | value[base + 3];
            int size = (value[base + 4] << 24) | (value[base + 5] << 16) | (value[base + 6] << 8) | value[base + 7];
            files.add(StorageFileInfo(index: i, timestamp: timestamp, sizeBytes: size));
          }
          Logger.debug('OmiDeviceConnection: Listed ${files.length} storage files');
          completer.complete(files);
        }
      });

      // Send CMD_LIST_FILES
      try {
        await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, [0x10]);

        final result = await completer.future.timeout(
          const Duration(seconds: 10),
          onTimeout: () {
            Logger.debug('OmiDeviceConnection: listFiles timeout');
            return <StorageFileInfo>[];
          },
        );
        return result;
      } finally {
        await sub.cancel();
      }
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error listing storage files: $e');
      return [];
    }
  }

  @override
  Future<bool> performDeleteStorageFile(int fileIndex) async {
    try {
      final completer = Completer<bool>();

      final stream = transport.getCharacteristicStream(
        storageDataStreamServiceUuid,
        storageDataStreamCharacteristicUuid,
      );

      StreamSubscription? subscription;
      Timer? timeout;

      subscription = stream.listen((value) {
        // The ack is one status byte (0 = success); multi-byte data notifies are not the result.
        if (completer.isCompleted || value.length != 1) return;
        timeout?.cancel();
        final result = value[0];
        Logger.debug('OmiDeviceConnection: deleteStorageFile result=$result');
        completer.complete(result == 0);
      });

      timeout = Timer(const Duration(seconds: 5), () {
        if (!completer.isCompleted) {
          Logger.debug('OmiDeviceConnection: deleteStorageFile timeout');
          completer.complete(false);
        }
      });

      // Send CMD_DELETE_FILE command
      try {
        await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, [
          0x12,
          fileIndex & 0xFF,
        ]);

        final result = await completer.future;
        return result;
      } finally {
        await subscription.cancel();
        timeout.cancel();
      }
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error deleting storage file: $e');
      return false;
    }
  }

  @override
  Future<bool> performStopStorageSync() async {
    if (_diagnosticReadStart != null) {
      RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.readStopped,
          epoch: _custodyEpoch,
          ringId: _lastRingInfo?.ringId,
          start: _diagnosticReadStart,
          records: _diagnosticReadBytes ~/ RingProtocol.recordSize,
          reason: RingDiagnosticReason.incomplete);
      _diagnosticReadStart = null;
    }
    try {
      await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, [0x03]);
      Logger.debug('OmiDeviceConnection: Sent STOP_SYNC command');
      return true;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error sending stop command: $e');
      return false;
    }
  }

  // --- Ring-buffer storage protocol (firmware 3.0.20+) ---

  @override
  Future<RingStatus?> performGetRingStatus() async {
    try {
      final value = await transport.readCharacteristic(
        storageDataStreamServiceUuid,
        storageReadControlCharacteristicUuid,
      );
      final status = RingProtocol.parseStatus(value);
      if (status == null) {
        Logger.debug('OmiDeviceConnection: Ring status too short (${value.length} bytes)');
      } else {
        Logger.debug('OmiDeviceConnection: $status');
      }
      return status;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error reading ring status: $e');
      return null;
    }
  }

  // A reconnect replaces the token. After the first connection, null means the link dropped.
  bool _isCurrentConnection(Object? token) => identical(token, _custodyToken) && (token != null || _custodyEpoch == 0);

  @override
  Future<RingInfo?> getRingInfo() async {
    final token = _custodyToken;
    if (!await isConnected() || !_isCurrentConnection(token)) return null;
    return performGetRingInfo();
  }

  @override
  Future<RingInfo?> performGetRingInfo() async {
    final token = _custodyToken;
    final observations = fleetRing;
    final info = await _enqueueStorageCommand<RingInfo?>(() async {
      if (!_isCurrentConnection(token)) return null;
      return _getRingInfoLocked();
    });
    if (info == null || !_isCurrentConnection(token)) return null;
    _lastRingInfo = info;
    if (identical(observations, fleetRing)) observations?.observe(info);
    return info;
  }

  Future<RingInfo?> _getRingInfoLocked() async {
    StreamSubscription? sub;
    try {
      final completer = Completer<RingInfo?>();
      final stream = transport.getCharacteristicStream(
        storageDataStreamServiceUuid,
        storageDataStreamCharacteristicUuid,
      );

      sub = stream.listen((value) {
        if (completer.isCompleted) return;
        final info = RingProtocol.parseInfoNotification(value);
        if (info == null) return;
        Logger.debug('OmiDeviceConnection: $info');
        completer.complete(info);
      });

      await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, [
        RingProtocol.cmdInfo,
      ]);

      return await completer.future.timeout(
        const Duration(seconds: 5),
        onTimeout: () {
          Logger.debug('OmiDeviceConnection: getRingInfo timeout');
          return null;
        },
      );
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error getting ring info: $e');
      return null;
    } finally {
      await sub?.cancel();
    }
  }

  @override
  Future<bool> performReadRingFromSeq(int startSeq, {int? packetCount}) async {
    _diagnosticReadStart = startSeq;
    _diagnosticReadBytes = 0;
    RingCustodyDiagnostics.shared.beginRead(device.id,
        epoch: _custodyEpoch,
        ringId: _lastRingInfo?.ringId,
        start: startSeq,
        records: packetCount ?? _lastRingInfo?.unreadPackets ?? 0);
    try {
      await transport.writeCharacteristic(
        storageDataStreamServiceUuid,
        storageDataStreamCharacteristicUuid,
        RingProtocol.encodeReadCommand(startSeq, packetCount: packetCount),
      );
      Logger.debug('OmiDeviceConnection: CMD_RING_READ start_seq=$startSeq count=${packetCount ?? "all"}');
      return true;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error sending CMD_RING_READ: $e');
      return false;
    }
  }

  @override
  Future<bool> performAdvanceRing(int newReadSeq) async {
    final ack = await performAdvanceRingCustody(newReadSeq, expectedEpoch: _custodyEpoch, expectedRingId: null);
    return ack?.isOk ?? false;
  }

  @override
  Future<RingCommandAck?> performAdvanceRingCustody(
    int newReadSeq, {
    required int expectedEpoch,
    required int? expectedRingId,
  }) async {
    RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.advanceAttempt,
        epoch: expectedEpoch, ringId: expectedRingId, end: newReadSeq);
    final result = await _enqueueStorageCommand<RingCommandAck?>(() async {
      int? currentRingId() => (_ringEffectiveCaps & RingProtocol.capRingId) != 0 ? _lastRingInfo?.ringId : null;
      if (expectedEpoch != _custodyEpoch || expectedRingId != currentRingId()) {
        Logger.debug(
          'OmiDeviceConnection: stale advance fenced seq=$newReadSeq epoch=$expectedEpoch/$_custodyEpoch ring=$expectedRingId/${currentRingId()}',
        );
        return const RingCommandAck(status: RingProtocol.ackRingIdMismatch);
      }
      StreamSubscription? sub;
      try {
        final completer = Completer<RingCommandAck?>();
        final stream = transport.getCharacteristicStream(
          storageDataStreamServiceUuid,
          storageDataStreamCharacteristicUuid,
        );

        sub = stream.listen((value) {
          if (completer.isCompleted) return;
          if (value.length < 2 || value[0] != RingProtocol.notifyAck) return;
          final ack = RingCommandAck(status: value[1], grantedCaps: value.length >= 3 ? value[2] : null);
          Logger.debug('OmiDeviceConnection: ADVANCE ack status=${ack.status}');
          completer.complete(ack);
        });

        final ringId = expectedRingId;
        final payload = ringId != null
            ? RingProtocol.encodeAdvanceIdCommand(ringId, newReadSeq)
            : RingProtocol.encodeAdvanceCommand(newReadSeq);
        await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, payload);
        Logger.debug(
          'OmiDeviceConnection: ${ringId != null ? "CMD_RING_ADVANCE_ID" : "CMD_RING_ADVANCE"} seq=$newReadSeq ring=${ringId ?? "none"}',
        );

        final result = await completer.future.timeout(
          const Duration(seconds: 5),
          onTimeout: () {
            Logger.debug('OmiDeviceConnection: advanceRing timeout');
            return null;
          },
        );
        if (expectedEpoch != _custodyEpoch || expectedRingId != currentRingId()) {
          return const RingCommandAck(status: RingProtocol.ackRingIdMismatch);
        }
        var ack = result;
        if (ack != null && ack.status == RingProtocol.ackSeqOutOfRange) {
          final fresh = await _getRingInfoLocked();
          if (expectedEpoch != _custodyEpoch || expectedRingId != currentRingId()) {
            return const RingCommandAck(status: RingProtocol.ackRingIdMismatch);
          }
          if (fresh != null &&
              (expectedRingId == null || fresh.ringId == expectedRingId) &&
              newReadSeq <= fresh.readSeq) {
            return const RingCommandAck(status: RingProtocol.ackOk);
          }
        }
        return ack;
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Error advancing ring: $e');
        return null;
      } finally {
        await sub?.cancel();
      }
    });
    RingCustodyDiagnostics.shared.event(device.id, RingDiagnosticEvent.advanceResult,
        epoch: expectedEpoch,
        ringId: expectedRingId,
        end: newReadSeq,
        status: result?.status,
        reason: result == null ? RingDiagnosticReason.commandFailed : RingDiagnosticReason.none);
    return result;
  }

  @override
  Future<RingCommandAck?> performEnableRingCustody(int requestedCaps) async {
    return _enqueueStorageCommand(() async {
      StreamSubscription? sub;
      try {
        final completer = Completer<RingCommandAck?>();
        final stream = transport.getCharacteristicStream(
          storageDataStreamServiceUuid,
          storageDataStreamCharacteristicUuid,
        );

        sub = stream.listen((value) {
          if (completer.isCompleted) return;
          if (value.length < 2 || value[0] != RingProtocol.notifyAck) return;
          completer.complete(RingCommandAck(status: value[1], grantedCaps: value.length >= 3 ? value[2] : null));
        });

        await transport.writeCharacteristic(
          storageDataStreamServiceUuid,
          storageDataStreamCharacteristicUuid,
          RingProtocol.encodeCustodyEnableCommand(requestedCaps),
        );
        Logger.debug('OmiDeviceConnection: CMD_CUSTODY_ENABLE caps=0x${requestedCaps.toRadixString(16)}');

        return await completer.future.timeout(
          _enableAckTimeout,
          onTimeout: () {
            Logger.debug('OmiDeviceConnection: custody enable timeout');
            return null;
          },
        );
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Error enabling ring custody: $e');
        return null;
      } finally {
        await sub?.cancel();
      }
    });
  }

  @override
  Future<bool> performClearRing() => _enqueueStorageCommand(_clearRingLocked);

  Future<bool> _clearRingLocked() async {
    StreamSubscription? sub;
    try {
      final completer = Completer<bool>();
      final stream = transport.getCharacteristicStream(
        storageDataStreamServiceUuid,
        storageDataStreamCharacteristicUuid,
      );

      sub = stream.listen((value) {
        if (completer.isCompleted) return;
        if (value.length < 2 || value[0] != RingProtocol.notifyAck) return;
        final status = value[1];
        Logger.debug('OmiDeviceConnection: CLEAR ack status=$status');
        completer.complete(status == 0);
      });

      await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, [
        RingProtocol.cmdClear,
      ]);
      Logger.debug('OmiDeviceConnection: CMD_RING_CLEAR');

      return await completer.future.timeout(
        const Duration(seconds: 5),
        onTimeout: () {
          Logger.debug('OmiDeviceConnection: clearRing timeout');
          return false;
        },
      );
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error clearing ring: $e');
      return false;
    } finally {
      await sub?.cancel();
    }
  }

  // --- Legacy storage protocol ---

  @override
  Future<StreamSubscription?> performGetBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    try {
      final stream = transport.getCharacteristicStream(
        storageDataStreamServiceUuid,
        storageDataStreamCharacteristicUuid,
      );

      final subscription = stream.listen((value) {
        if (value.isNotEmpty) onStorageBytesReceived(value);
      });

      return subscription;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up storage listener: $e');
      return null;
    }
  }

  // CV1 haptic mapping (omi/firmware/omi/src/haptic.c)
  // Levels 1, 2 and 3 play for 100, 300 and 500 ms respectively.
  @override
  Future<bool> performPlayToSpeakerHaptic(int level) async {
    try {
      Logger.debug('About to play to speaker haptic');
      final link = transport;
      if (link is NativeBleTransport) {
        return await link.writeHaptic(level, isCurrentLink: () => identical(transport, link));
      }
      await link.writeCharacteristic(speakerDataStreamServiceUuid, speakerDataStreamCharacteristicUuid, [level & 0xFF]);
      return true;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error playing haptic: $e');
      return false;
    }
  }

  int _pcmSpeakerGeneration = 0;

  @override
  bool get supportsPcmSpeakerPlayback => transport.hasCharacteristic(omiServiceUuid, audioSpeakerPcmCharacteristicUuid);

  /// Stream mono PCM16LE @ 8 kHz to the DevKit 2 speaker over BLE.
  ///
  /// Protocol (see `omi/firmware/devkit/src/speaker.c`):
  /// 1. Subscribe for notifications on the speaker PCM characteristic
  /// 2. Write a 4-byte little-endian length header
  /// 3. On each notify, write the next ≤400-byte PCM chunk
  /// 4. Version 2 notifies drain completion; legacy firmware needs a fixed wait
  ///
  /// Long audio is split into [DeviceSpeakerPcm.maxMonoBytesPerCycle] frames
  /// because the firmware I2S block is only 10 KB of stereo samples.
  @override
  Future<bool> performPlayPcmToSpeaker(Uint8List pcm16leMono8k) async {
    if (pcm16leMono8k.isEmpty) return false;
    if (!supportsPcmSpeakerPlayback) {
      Logger.debug('OmiDeviceConnection: speaker PCM characteristic not present');
      return false;
    }

    final generation = ++_pcmSpeakerGeneration;
    var reportsDrain = false;
    try {
      final protocol = await transport.readCharacteristic(omiServiceUuid, audioSpeakerPcmCharacteristicUuid);
      reportsDrain = protocol.length == 1 && protocol[0] == 2;
    } catch (_) {
      // Legacy speaker firmware has a write-only characteristic.
    }
    final frames = DeviceSpeakerPcm.frameForDevice(pcm16leMono8k);
    if (frames.isEmpty) return false;

    StreamSubscription<List<int>>? notifySub;
    try {
      final notifyStream = transport.getCharacteristicStream(omiServiceUuid, audioSpeakerPcmCharacteristicUuid);
      // Give CCCD subscribe a beat before the length write (matches host script).
      await Future<void>.delayed(const Duration(milliseconds: 50));

      for (final frame in frames) {
        if (generation != _pcmSpeakerGeneration) return false;
        final ok =
            await _streamOnePcmFrame(frame, reportsDrain: reportsDrain, notifyStream: notifyStream, onSubscribe: (sub) {
          notifySub?.cancel();
          notifySub = sub;
        });
        if (!ok) return false;
        if (generation != _pcmSpeakerGeneration) return false;
        // Version 2 completes only after DMA releases the block. Old firmware
        // has no completion event and still needs its original safe delay.
        if (!reportsDrain) await Future<void>.delayed(const Duration(milliseconds: 4200));
      }
      return true;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error playing PCM to speaker: $e');
      return false;
    } finally {
      await notifySub?.cancel();
    }
  }

  /// Cancel an in-flight [performPlayPcmToSpeaker] stream (best-effort).
  void cancelPcmSpeakerPlayback() {
    _pcmSpeakerGeneration++;
  }

  Future<bool> _streamOnePcmFrame(
    Uint8List frame, {
    required bool reportsDrain,
    required Stream<List<int>> notifyStream,
    required void Function(StreamSubscription<List<int>> sub) onSubscribe,
  }) async {
    var offset = 0;
    final total = frame.length;
    final ready = Completer<void>();
    var finished = false;
    // Serialize notify-driven writes so overlapping CCCD events cannot interleave chunks.
    var writeChain = Future<void>.value();

    late final StreamSubscription<List<int>> sub;
    sub = notifyStream.listen((data) {
      if (finished) return;
      if (reportsDrain && data.length == 1) {
        if (data[0] == 3) {
          finished = true;
          if (!ready.isCompleted) ready.completeError(StateError('PCM speaker DMA failed'));
        } else if (data[0] == 2 && offset >= total) {
          finished = true;
          if (!ready.isCompleted) ready.complete();
        }
        return;
      }
      // Flow-control notifications are a little-endian uint16 credit of 400.
      if (data.length != 2 || data[0] != 0x90 || data[1] != 0x01) return;
      writeChain = writeChain.then((_) async {
        if (finished) return;
        try {
          if (offset >= total) {
            if (reportsDrain) return;
            finished = true;
            if (!ready.isCompleted) ready.complete();
            return;
          }
          final end = (offset + DeviceSpeakerPcm.packetSize).clamp(0, total);
          final chunk = frame.sublist(offset, end);
          offset = end;
          await transport.writeCharacteristic(
            omiServiceUuid,
            audioSpeakerPcmCharacteristicUuid,
            chunk,
          );
          if (!reportsDrain && offset >= total && !ready.isCompleted) {
            finished = true;
            ready.complete();
          }
        } catch (e, st) {
          finished = true;
          if (!ready.isCompleted) ready.completeError(e, st);
        }
      });
    });
    onSubscribe(sub);

    await transport.writeCharacteristic(
      omiServiceUuid,
      audioSpeakerPcmCharacteristicUuid,
      DeviceSpeakerPcm.lengthHeader(total),
    );

    await ready.future.timeout(
      Duration(milliseconds: 2000 + (total * 2)),
      onTimeout: () {
        throw TimeoutException('PCM speaker stream stalled at offset=$offset/$total');
      },
    );
    return true;
  }

  @override
  Future<bool> performWriteToStorage(int numFile, int command, int offset) async {
    try {
      Logger.debug('About to write to storage bytes');
      Logger.debug('about to send $numFile');
      Logger.debug('about to send $command');
      Logger.debug('about to send offset$offset');

      var offsetBytes = [(offset >> 24) & 0xFF, (offset >> 16) & 0xFF, (offset >> 8) & 0xFF, offset & 0xFF];

      await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, [
        command & 0xFF,
        numFile & 0xFF,
        offsetBytes[0],
        offsetBytes[1],
        offsetBytes[2],
        offsetBytes[3],
      ]);
      return true;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error writing to storage: $e');
      return false;
    }
  }

  @override
  Future performCameraStartPhotoController() async {
    try {
      // Capture photo once every 5s
      await transport.writeCharacteristic(omiServiceUuid, imageCaptureControlCharacteristicUuid, [0x05]);
      print('cameraStartPhotoController');
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error starting photo capture: $e');
    }
  }

  @override
  Future performCameraStopPhotoController() async {
    try {
      await transport.writeCharacteristic(omiServiceUuid, imageCaptureControlCharacteristicUuid, [0x00]);
      print('cameraStopPhotoController');
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error stopping photo capture: $e');
    }
  }

  Future performCameraTakePhoto() async {
    try {
      // -1 tells the firmware to take a single photo
      await transport.writeCharacteristic(omiServiceUuid, imageCaptureControlCharacteristicUuid, [-1]);
      print('cameraTakePhoto');
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error taking photo: $e');
    }
  }

  @override
  Future<bool> performHasPhotoStreamingCharacteristic() async {
    // Ask the native transport whether the device advertises the image
    // characteristic. A read cannot tell: the native transport answers a
    // characteristic the firmware lacks with an empty read rather than an
    // error, so every pendant counted as having a camera and the capture loop
    // re-armed photo streaming on each reset. Glass may also read empty until
    // it has captured, so data in the read is no test either.
    final t = transport;
    if (t is NativeBleTransport) {
      return t.hasCharacteristic(omiServiceUuid, imageDataStreamCharacteristicUuid);
    }
    try {
      // Other transports throw for an absent characteristic.
      await transport.readCharacteristic(omiServiceUuid, imageDataStreamCharacteristicUuid);
      return true;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Photo streaming characteristic not available: $e');
      return false;
    }
  }

  Future<StreamSubscription?> _getBleImageBytesListener({
    required void Function(List<int>) onImageBytesReceived,
  }) async {
    try {
      final stream = transport.getCharacteristicStream(omiServiceUuid, imageDataStreamCharacteristicUuid);

      Logger.debug('Subscribed to imageBytes stream from Omi Device');
      final subscription = stream.listen((value) {
        if (value.isNotEmpty) onImageBytesReceived(value);
      });

      return subscription;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up image listener: $e');
      return null;
    }
  }

  @override
  Future<StreamSubscription?> performGetImageListener({
    required void Function(OrientedImage orientedImage) onImageReceived,
  }) async {
    if (!await hasPhotoStreamingCharacteristic()) {
      return null;
    }
    print("OpenGlassDevice getImageListener called");

    var buffer = BytesBuilder();
    var nextExpectedFrame = 0;
    var isTransferring = false;
    ImageOrientation? currentOrientation;

    Version newFirmwareVersion = Version.parse("2.1.1");
    Version deviceFirmwareVersion;
    try {
      deviceFirmwareVersion = Version.parse(device.firmwareRevision);
    } catch (e) {
      deviceFirmwareVersion = Version(0, 0, 0);
    }

    var bleBytesStream = await _getBleImageBytesListener(
      onImageBytesReceived: (List<int> value) async {
        if (value.length < 2) return;

        Uint8List chunk = Uint8List.fromList(value);
        int frameIndex = chunk[0] | (chunk[1] << 8);

        // End of image marker 0xFFFF
        if (frameIndex == 0xFFFF) {
          if (isTransferring) {
            final imageBytes = buffer.toBytes();
            if (imageBytes.isNotEmpty) {
              Logger.debug('Completed image bytes length: ${imageBytes.length}');
              try {
                onImageReceived(
                  OrientedImage(
                    imageBytes: imageBytes,
                    orientation: currentOrientation ?? ImageOrientation.orientation0,
                  ),
                );
              } catch (e) {
                Logger.debug('Error processing image: $e');
              }
            }
          }
          // Reset for next image
          buffer.clear();
          isTransferring = false;
          nextExpectedFrame = 0;
          currentOrientation = null;
          return;
        }

        // If we get frame 0, it's the start of a new image. Reset everything.
        if (frameIndex == 0) {
          buffer.clear();
          isTransferring = true;
          nextExpectedFrame = 0;
          currentOrientation = null;
        }

        // If we are not in a transfer state, ignore the packet unless it's frame 0.
        if (!isTransferring) {
          Logger.debug("Ignoring packet with frame $frameIndex, waiting for frame 0 to start transfer.");
          return;
        }

        // Check if the frame is the one we expect.
        if (frameIndex == nextExpectedFrame) {
          if (frameIndex == 0) {
            if (deviceFirmwareVersion >= newFirmwareVersion) {
              // New firmware: parse orientation from packet
              if (chunk.length > 2) {
                currentOrientation = ImageOrientation.fromValue(chunk[2]);
                if (chunk.length > 3) {
                  buffer.add(chunk.sublist(3));
                }
              } else {
                // Malformed packet, default orientation
                currentOrientation = ImageOrientation.orientation0;
              }
            } else {
              // Old firmware: default to 180 degrees and treat whole chunk as data
              currentOrientation = ImageOrientation.orientation180;
              if (chunk.length > 2) {
                buffer.add(chunk.sublist(2));
              }
            }
          } else {
            if (chunk.length > 2) {
              buffer.add(chunk.sublist(2));
            }
          }
          nextExpectedFrame++;
        } else {
          // Out of order frame. The image is now corrupt.
          // We should discard everything and wait for the next frame 0.
          Logger.debug('Frame out of order. Expected $nextExpectedFrame, got $frameIndex. Discarding image.');
          buffer.clear();
          isTransferring = false;
          nextExpectedFrame = 0;
          currentOrientation = null;
        }

        // Safety break for oversized buffer
        if (buffer.length > 200 * 1024) {
          Logger.debug("Buffer size exceeded 200KB without a complete image. Resetting.");
          buffer.clear();
          isTransferring = false;
          nextExpectedFrame = 0;
          currentOrientation = null;
        }
      },
    );
    bleBytesStream?.onDone(() {
      Logger.debug('Image listener done');
      cameraStopPhotoController();
    });
    return bleBytesStream;
  }

  @override
  Future<StreamSubscription<List<int>>?> performGetAccelListener({void Function(int)? onAccelChange}) async {
    try {
      final stream = transport.getCharacteristicStream(accelDataStreamServiceUuid, accelDataStreamCharacteristicUuid);

      final subscription = stream.listen((value) async {
        if (value.length > 4) {
          //for some reason, the very first reading is four bytes

          if (value.isNotEmpty) {
            List<double> accelerometerData = [];
            onAccelChange?.call(value[0]);

            for (int i = 0; i < 6; i++) {
              int baseIndex = i * 8;
              var result = ((value[baseIndex] |
                          (value[baseIndex + 1] << 8) |
                          (value[baseIndex + 2] << 16) |
                          (value[baseIndex + 3] << 24)) &
                      0xFFFFFFFF)
                  .toSigned(32);
              var temp = ((value[baseIndex + 4] |
                          (value[baseIndex + 5] << 8) |
                          (value[baseIndex + 6] << 16) |
                          (value[baseIndex + 7] << 24)) &
                      0xFFFFFFFF)
                  .toSigned(32);
              double axisValue = result + (temp / 1000000);
              accelerometerData.add(axisValue);
            }
            Logger.debug('Accelerometer x direction: ${accelerometerData[0]}');
            Logger.debug('Gyroscope x direction: ${accelerometerData[3]}\n');

            Logger.debug('Accelerometer y direction: ${accelerometerData[1]}');
            Logger.debug('Gyroscope y direction: ${accelerometerData[4]}\n');

            Logger.debug('Accelerometer z direction: ${accelerometerData[2]}');
            Logger.debug('Gyroscope z direction: ${accelerometerData[5]}\n');
            //simple threshold fall calcaultor
            var fall_number = sqrt(
              pow(accelerometerData[0], 2) + pow(accelerometerData[1], 2) + pow(accelerometerData[2], 2),
            );
            if (fall_number > 30.0) {
              await NotificationUtil.triggerFallNotification();
            }
          }
        }
      });

      return subscription;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up accelerometer listener: $e');
      return null;
    }
  }

  @override
  Future<void> performSetLedDimRatio(int ratio) async {
    try {
      await transport.writeCharacteristic(settingsServiceUuid, settingsDimRatioCharacteristicUuid, [
        ratio.clamp(0, 100),
      ]);
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting LED dim ratio: $e');
    }
  }

  @override
  Future<int?> performGetLedDimRatio() async {
    try {
      final value = await transport.readCharacteristic(settingsServiceUuid, settingsDimRatioCharacteristicUuid);
      if (value.isNotEmpty) {
        return value[0];
      }
      return null;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error getting LED dim ratio: $e');
      return null;
    }
  }

  @override
  Future<int> performGetFeatures() async {
    try {
      final value = await transport.readCharacteristic(featuresServiceUuid, featuresCharacteristicUuid);
      if (value.length >= 4) {
        return ByteData.view(Uint8List.fromList(value).buffer).getUint32(0, Endian.little);
      }
      return 0;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error getting features: $e');
      return 0;
    }
  }

  @override
  Future<void> performSetMicGain(int gain) async {
    try {
      await transport.writeCharacteristic(settingsServiceUuid, settingsMicGainCharacteristicUuid, [gain.clamp(0, 100)]);
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting mic gain: $e');
    }
  }

  @override
  Future<int?> performGetMicGain() async {
    try {
      final value = await transport.readCharacteristic(settingsServiceUuid, settingsMicGainCharacteristicUuid);
      if (value.isNotEmpty) {
        return value[0];
      }
      return null;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error getting mic gain: $e');
      return null;
    }
  }

  void _requireMuteConnection(Object? token) {
    if (!_isCurrentConnection(token)) {
      throw StateError('Capture connection changed during mute operation');
    }
  }

  /// The physical link a mute reading belongs to. A reading says nothing about any other link.
  Object get physicalLink => (_custodyEpoch, _custodyToken);

  /// Write the persistent capture mute flag and return what the pendant then
  /// reported. Old firmware without the characteristic / feature bit is a no-op
  /// (caller keeps the local pref). [stillWanted] is asked right before the
  /// write: finding the connection and its features can outlive the request.
  /// [onTaken] is called once the pendant took the write, whatever happens to the read after it.
  Future<CaptureMuteReading> setCaptureMuted(bool muted,
      {bool Function()? stillWanted, void Function()? onTaken}) async {
    final token = _custodyToken;
    _requireMuteConnection(token);
    Future<CaptureMuteReading> phoneOnly() async {
      if (stillWanted?.call() == false) throw StateError('Capture mute request superseded');
      await _onLegacyNoCaptureMute(muted);
      return CaptureMuteReading.unsupported;
    }

    // getFeatures() intentionally maps failed reads to legacy capabilities.
    // A privacy mutation must distinguish unsupported firmware from a lost
    // connection, otherwise a failed write can be reported as a successful pause.
    if (_featuresCharacteristicAbsent() || _confirmedNoCaptureMute()) return phoneOnly();
    var bytes = <int>[];
    try {
      bytes = await transport.readCharacteristic(featuresServiceUuid, featuresCharacteristicUuid);
    } catch (e) {
      Logger.debug('OmiDeviceConnection: features read for capture mute failed, retrying: $e');
    }
    _requireMuteConnection(token);
    if (bytes.length < 4) {
      // One retry covers a read issued while a reconnect is still settling.
      await Future<void>.delayed(captureMuteRetryDelay);
      _requireMuteConnection(token);
      if (_featuresCharacteristicAbsent()) return phoneOnly();
      bytes = await transport.readCharacteristic(featuresServiceUuid, featuresCharacteristicUuid);
    }
    _requireMuteConnection(token);
    if (bytes.length < 4 && _confirmedNoCaptureMute()) return phoneOnly();
    if (bytes.length < 4) throw StateError('Unable to confirm device mute capabilities');
    final features = ByteData.sublistView(Uint8List.fromList(bytes)).getUint32(0, Endian.little);
    if ((features & OmiFeatures.captureMute) == 0) return phoneOnly();
    _noteCaptureMute(true);
    unawaited(LegacyPauseWindowStore.recordKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, device.id,
        isLegacy: false));
    if (stillWanted?.call() == false) throw StateError('Capture mute request superseded');
    await transport.writeCharacteristic(settingsServiceUuid, settingsMuteCharacteristicUuid, [muted ? 1 : 0]);
    onTaken?.call();
    _requireMuteConnection(token);
    final confirmed = await transport.readCharacteristic(settingsServiceUuid, settingsMuteCharacteristicUuid);
    _requireMuteConnection(token);
    final observedMuted = confirmed.length != 1
        ? null
        : switch (confirmed.single) {
            0 => false,
            1 => true,
            _ => null,
          };
    RingCustodyDiagnostics.shared.event(
      device.id,
      RingDiagnosticEvent.captureMuteReadback,
      epoch: _custodyEpoch,
      requestedMuted: muted,
      observedMuted: observedMuted,
      reason: observedMuted == muted ? RingDiagnosticReason.none : RingDiagnosticReason.commandFailed,
    );
    if (observedMuted != muted) {
      throw StateError('Device did not confirm capture mute');
    }
    return muted ? CaptureMuteReading.muted : CaptureMuteReading.recording;
  }

  @visibleForTesting
  static Duration captureMuteRetryDelay = const Duration(milliseconds: 500);

  /// Only a discovered GATT table proves legacy firmware; before discovery
  /// the native transport reports every characteristic as missing.
  bool _featuresCharacteristicAbsent() {
    final t = transport;
    return t is NativeBleTransport &&
        t.servicesDiscovered &&
        !t.hasCharacteristic(featuresServiceUuid, featuresCharacteristicUuid);
  }

  /// A 31-byte INFO on this connection proves firmware older than capture mute (3.0.23).
  bool get _legacyInfoThisConnection {
    final info = _lastRingInfo;
    return info != null && info.infoBytes == 31 && info.contractVersion == 0 && _ringEffectiveCaps == 0;
  }

  /// No capture mute, proven on this connection without a GATT read. Never
  /// true for 3.0.23+ firmware, so a mute there still fails closed.
  bool _confirmedNoCaptureMute() {
    if (_supportsCaptureMuteCache == true) return false;
    if (_supportsCaptureMuteCache == false) {
      return _captureMuteEvidenceEpoch == _custodyEpoch || _legacyInfoThisConnection;
    }
    return _legacyInfoThisConnection &&
        LegacyPauseWindowStore.isKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, device.id);
  }

  bool _noteCaptureMute(bool supported) {
    _captureMuteEvidenceEpoch = _custodyEpoch;
    return _supportsCaptureMuteCache = supported;
  }

  Future<void> _onLegacyNoCaptureMute(bool muted) async {
    final token = _custodyToken;
    _noteCaptureMute(false);
    final writeSeq = lastRingInfo?.writeSeq;
    await SharedPreferencesUtil.enqueueLegacyPauseUpdate((prefs, currentlyMuted) async {
      _requireMuteConnection(token);
      await LegacyPauseWindowStore.recordKnownLegacyDevice(prefs, device.id, isLegacy: true);
      _requireMuteConnection(token);
      if (muted) {
        await LegacyPauseWindowStore.recordPausedStartSeq(prefs, device.id, writeSeq, currentlyMuted: currentlyMuted);
      } else {
        await LegacyPauseWindowStore.recordPausedEndSeq(prefs, device.id, writeSeq, currentlyMuted: currentlyMuted);
      }
    });
    _requireMuteConnection(token);
  }

  @override
  Future<bool> supportsCaptureMute() async {
    final token = _custodyToken;
    _requireMuteConnection(token);
    if (_supportsCaptureMuteCache case final cached? when _captureMuteEvidenceEpoch == _custodyEpoch) {
      return cached;
    }

    Future<bool> remember(bool supported) async {
      await LegacyPauseWindowStore.recordKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, device.id,
          isLegacy: !supported);
      _requireMuteConnection(token);
      return _noteCaptureMute(supported);
    }

    for (var attempt = 0; attempt < 2; attempt++) {
      if (attempt > 0) {
        await Future<void>.delayed(captureMuteRetryDelay);
        _requireMuteConnection(token);
      }
      if (_featuresCharacteristicAbsent()) return remember(false);
      var bytes = <int>[];
      try {
        bytes = await transport.readCharacteristic(featuresServiceUuid, featuresCharacteristicUuid);
      } catch (_) {}
      _requireMuteConnection(token);
      if (bytes.length >= 4) {
        final features = ByteData.sublistView(Uint8List.fromList(bytes)).getUint32(0, Endian.little);
        return remember((features & OmiFeatures.captureMute) != 0);
      }
    }
    return !LegacyPauseWindowStore.isKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, device.id);
  }

  /// What the pendant on this link says about its mute. [CaptureMuteReading.unsupported]
  /// needs proof from this link: a failed read is unknown, never old firmware.
  Future<CaptureMuteReading> readCaptureMute() async {
    try {
      final token = _custodyToken;
      _requireMuteConnection(token);
      if (!await supportsCaptureMute()) {
        return _confirmedNoCaptureMute() ? CaptureMuteReading.unsupported : CaptureMuteReading.unknown;
      }
      _requireMuteConnection(token);
      final value = await transport.readCharacteristic(settingsServiceUuid, settingsMuteCharacteristicUuid);
      _requireMuteConnection(token);
      if (value.length != 1 || value.single > 1) return CaptureMuteReading.unknown;
      return value.single == 1 ? CaptureMuteReading.muted : CaptureMuteReading.recording;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error reading capture mute: $e');
      return CaptureMuteReading.unknown;
    }
  }

  /// Read the pendant mute flag. Returns null when the characteristic is
  /// missing (legacy firmware) so the app can fall back to local prefs.
  Future<bool?> getCaptureMuted() async {
    try {
      final token = _custodyToken;
      _requireMuteConnection(token);
      final features = await getFeatures();
      _requireMuteConnection(token);
      if ((features & OmiFeatures.captureMute) == 0) return null;
      final value = await transport.readCharacteristic(settingsServiceUuid, settingsMuteCharacteristicUuid);
      _requireMuteConnection(token);
      if (value.isEmpty) return null;
      return value[0] != 0;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error getting capture mute: $e');
      return null;
    }
  }

  /// Null means the charging state is unknown; it must not create a charge edge.
  Future<bool?> readChargingStatus() async {
    try {
      final value = await transport.readCharacteristic(settingsServiceUuid, settingsChargingStatusCharacteristicUuid);
      return value.isEmpty ? null : lastChargingStatus = value[0] == 1;
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error reading charging status: $e');
      return null;
    }
  }

  Future<StreamSubscription?> getChargingStatusListener({
    required void Function(bool isCharging) onChargingStatusChange,
  }) async {
    try {
      final stream = transport.getCharacteristicStream(settingsServiceUuid, settingsChargingStatusCharacteristicUuid);
      return stream.listen((value) {
        if (value.isNotEmpty) {
          onChargingStatusChange(lastChargingStatus = value[0] == 1);
        }
      });
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error setting up charging status listener: $e');
      return null;
    }
  }

  /// CV1 publishes its nRF FICR device ID as exactly 16 hex characters.
  /// Only that shape is accepted: this connection also serves other
  /// Omi-protocol devices, and any constant or fallback serial they report
  /// (e.g. the firmware's "unknown") would merge every unit into one
  /// analytics hardware_id.
  static final RegExp _unitIdPattern = RegExp(r'^[0-9A-F]{16}$');

  /// Bounds the serial read so a missing native callback cannot stall setup.
  static const Duration _serialReadTimeout = Duration(seconds: 3);

  /// Parses a DIS Serial Number String read into a CV1 unit ID, or null when
  /// it is not a 16-hex-character ID or is a single repeated digit (unset FICR).
  @visibleForTesting
  static String? parseSerialNumber(List<int> value) {
    if (value.isEmpty) return null;
    final serial = String.fromCharCodes(value).replaceAll('\u0000', '').trim().toUpperCase();
    if (!_unitIdPattern.hasMatch(serial)) return null;
    if (serial.split('').toSet().length == 1) return null;
    return serial;
  }

  /// Get device information from Omi device
  Future<Map<String, String>> getDeviceInfo() async {
    Map<String, String> deviceInfo = {};

    try {
      // Read model number
      try {
        final modelValue = await transport.readCharacteristic(
          deviceInformationServiceUuid,
          modelNumberCharacteristicUuid,
        );
        if (modelValue.isNotEmpty) {
          deviceInfo['modelNumber'] = String.fromCharCodes(modelValue);
        }
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Error reading model number: $e');
      }

      // Read firmware revision
      try {
        final firmwareValue = await transport.readCharacteristic(
          deviceInformationServiceUuid,
          firmwareRevisionCharacteristicUuid,
        );
        if (firmwareValue.isNotEmpty) {
          deviceInfo['firmwareRevision'] = String.fromCharCodes(firmwareValue);
        }
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Error reading firmware revision: $e');
      }

      // Read hardware revision
      try {
        final hardwareValue = await transport.readCharacteristic(
          deviceInformationServiceUuid,
          hardwareRevisionCharacteristicUuid,
        );
        if (hardwareValue.isNotEmpty) {
          deviceInfo['hardwareRevision'] = String.fromCharCodes(hardwareValue);
        }
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Error reading hardware revision: $e');
      }

      // Read manufacturer name
      try {
        final manufacturerValue = await transport.readCharacteristic(
          deviceInformationServiceUuid,
          manufacturerNameCharacteristicUuid,
        );
        if (manufacturerValue.isNotEmpty) {
          deviceInfo['manufacturerName'] = String.fromCharCodes(manufacturerValue);
        }
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Error reading manufacturer name: $e');
      }

      // Read serial number (0x2A25). CV1 firmware that exposes the per-unit
      // hardware ID serves it here; older firmware has no such characteristic
      // and the transport returns an empty read, leaving serialNumber unset.
      try {
        final serialValue = await transport
            .readCharacteristic(deviceInformationServiceUuid, serialNumberCharacteristicUuid)
            .timeout(_serialReadTimeout);
        final serial = parseSerialNumber(serialValue);
        if (serial != null) {
          deviceInfo['serialNumber'] = serial;
        }
      } catch (e) {
        Logger.debug('OmiDeviceConnection: Error reading serial number: $e');
      }

      // Check if device has image streaming capability (for OpenGlass/OmiGlass detection)
      try {
        final chars = await transport.readCharacteristic(omiServiceUuid, imageDataStreamCharacteristicUuid);
        if (chars.isNotEmpty) {
          deviceInfo['hasImageStream'] = 'true';
        }
      } catch (e) {
        deviceInfo['hasImageStream'] = 'false';
      }
    } catch (e) {
      Logger.debug('OmiDeviceConnection: Error getting device info: $e');
    }

    // Set defaults if values are empty.
    // firmwareRevision intentionally has no fallback: when the BLE read fails
    // we leave it empty rather than lying with an arbitrary version. A stale
    // default like '1.0.2' tricked the backend into recommending Omi_CV1_v3.0.5
    // (the only release whose minimum_firmware_required is 1.0.0) to users
    // whose actual firmware was 3.0.19 — see callers for the empty-check guard.
    deviceInfo['modelNumber'] ??= 'Omi Device';
    deviceInfo['firmwareRevision'] ??= '';
    deviceInfo['hardwareRevision'] ??= 'Seeed Xiao BLE Sense';
    deviceInfo['manufacturerName'] ??= 'Based Hardware';
    deviceInfo['hasImageStream'] ??= 'false';

    return deviceInfo;
  }
}

class _CountedSubscription<T> implements StreamSubscription<T> {
  _CountedSubscription(this._inner, this._onRelease);

  final StreamSubscription<T> _inner;
  final void Function() _onRelease;
  bool _released = false;

  void _release() {
    if (_released) return;
    _released = true;
    _onRelease();
  }

  @override
  Future<void> cancel() {
    _release();
    return _inner.cancel();
  }

  @override
  void onData(void Function(T)? handleData) => _inner.onData(handleData);

  @override
  void onDone(void Function()? handleDone) => _inner.onDone(() {
        _release();
        handleDone?.call();
      });

  @override
  void onError(Function? handleError) => _inner.onError(handleError);

  @override
  Future<E> asFuture<E>([E? futureValue]) => _inner.asFuture(futureValue);

  @override
  bool get isPaused => _inner.isPaused;

  @override
  void pause([Future<void>? resumeSignal]) => _inner.pause(resumeSignal);

  @override
  void resume() => _inner.resume();
}
