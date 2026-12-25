import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show PlatformException;

import 'package:clock/clock.dart';

import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/secure_link.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';
import 'device_transport.dart';

/// After subscribing, one CCCD re-subscribe is allowed if no audio bytes arrive.
const _captureAudioLivenessWindow = Duration(seconds: 4);
const _captureAudioSilenceResubscribeLimit = 1;

/// BLE transport backed by native platform APIs via Pigeon.
/// Uses the intent-based manageDevice/unmanageDevice API.
/// Native owns the connection lifecycle (retry, reconnect, bonding).
/// This transport is long-lived
class NativeBleTransport extends DeviceTransport implements CaptureSubscriptionErrors {
  /// Installed by capture. Counts audio notifications as they arrive so a
  /// silent GATT link is distinct from a socket that sent nothing.
  static void Function(String deviceId, int byteCount)? ingressByteObserver;

  bool savedReconnectEnabled = false;
  bool hasRetryableConnectFailure = false;
  Future<void>? _connectInFlight;

  final String _peripheralUuid;
  final bool requiresBond;
  final BleHostApi _hostApi;
  final StreamController<DeviceTransportState> _connectionStateController =
      StreamController<DeviceTransportState>.broadcast();

  /// Characteristic notification streams, keyed by "serviceUuid:charUuid" (lowercased).
  final Map<String, StreamController<List<int>>> _streamControllers = {};

  /// Discovered services from native.
  List<BleService> _services = [];

  Completer<List<BleService>>? _deviceReadyCompleter;

  /// Installed by the device connection. Runs on every native ready (first
  /// connect, native reconnect, replayed ready) before this transport reports
  /// the link connected, so nothing above it touches a characteristic on a
  /// link it has not admitted. Completes to admit the link; throws to refuse it.
  /// `isCurrent` turns false once the link is gone or replaced: a gate must not
  /// report a pairing outcome for a link that no longer exists.
  Future<void> Function(bool Function() isCurrent)? secureLinkGate;

  /// A native reconnect the gate refused for a transient reason is retried on
  /// the same link after these delays, then retired (native drops it and
  /// connects again) so a saved pendant never stays connected but unusable.
  @visibleForTesting
  static List<Duration> secureLinkRetryDelays = const [
    Duration(seconds: 2),
    Duration(seconds: 5),
    Duration(seconds: 15),
  ];

  /// Bumped by every ready and every loss, so a gate that finishes after its
  /// link is gone (or replaced) admits nothing.
  int _linkGeneration = 0;

  DeviceTransportState _state = DeviceTransportState.disconnected;
  late final VoidCallback _releaseBridge;

  /// Set when [disconnect] hands the peripheral back to native, cleared by
  /// [connect]. Native keeps connecting and reconnecting after a Dart-side
  /// timeout or drop, so release cannot be inferred from the mirrored [_state].
  bool _nativeReleased = false;
  // True only while disconnect() awaits unmanageDevice: a ready arriving in
  // this window is buffered in [_readyWhileReleasing] because a failed release
  // must replay it (native kept the link), while a successful one discards it.
  bool _releasePending = false;
  List<BleService>? _readyWhileReleasing;

  /// Bumped by every [connect] and [disconnect] from above. Work that awaited
  /// native across one of them (retiring a refused link) belongs to an attempt
  /// that is no longer this transport's.
  int _attemptEpoch = 0;
  Timer? _audioLivenessTimer;
  int _audioSilenceResubscribes = 0;
  int _subscriptionGeneration = 0;
  int _hapticSequence = 0;
  bool _nativeIngressOwned = false;
  final Map<String, Object> subscriptionFailures = {};
  final _audioSubscriptionErrors = StreamController<Object>.broadcast();
  @override
  Stream<Object> get audioSubscriptionErrors => Stream.multi((consumer) {
        final subscription = _audioSubscriptionErrors.stream.listen(consumer.add, onDone: consumer.close);
        // Some adapters subscribe during connection setup, before capture binds.
        // Replay only failures belonging to the current connection generation.
        for (final entry in subscriptionFailures.entries) {
          if (isBleAudioCharacteristicUuid(entry.key.split(':').last)) consumer.add(entry.value);
        }
        consumer.onCancel = subscription.cancel;
      }, isBroadcast: true);
  final Map<String, int> _pendingSubscriptions = {};

  bool _nativeOwnsAudioHealth(String characteristicUuid) =>
      defaultTargetPlatform == TargetPlatform.iOS &&
      BleBridge.instance.nativeOwnsIngress(_peripheralUuid) &&
      characteristicUuid.toLowerCase() == '19b10001-e8f2-537e-4f6c-d104768a1214';

  NativeBleTransport(this._peripheralUuid, {this.requiresBond = false, BleHostApi? hostApi})
      : _hostApi = hostApi ?? BleHostApi() {
    BleBridge.instance.addIngressListener(_ingressOwnershipChanged);
    _releaseBridge = BleBridge.instance.registerPeripheral(
      peripheralUuid: _peripheralUuid,
      onConnectionState: _handleConnectionState,
      onDeviceReady: _handleDeviceReady,
      onCharacteristicValue: _handleCharacteristicValue,
      prepareCharacteristicBatch: _prepareCharacteristicBatch,
    );
  }

  @override
  String get deviceId => _peripheralUuid;

  /// Native accepted the release request. The radio can still be disconnecting.
  bool get unmanageAcknowledged => _nativeReleased && !_releasePending;

  @override
  Stream<DeviceTransportState> get connectionStateStream => _connectionStateController.stream;

  // MARK: - Connection

  @override
  Future<void> connect() => _connectInFlight ??= _connect().whenComplete(() => _connectInFlight = null);

  Future<void> _connect() async {
    _attemptEpoch++;
    hasRetryableConnectFailure = true;
    if (_state == DeviceTransportState.connected && await isConnected()) return;

    if (!await BluetoothReadiness.instance.ensureReady(BluetoothUse.connection)) {
      throw BluetoothAdapterUnavailableException(BluetoothReadiness.instance.state);
    }

    _updateState(DeviceTransportState.connecting);

    _deviceReadyCompleter = Completer<List<BleService>>();
    final deviceReady = _deviceReadyCompleter!.future;
    // A disconnect can arrive while the platform's manageDevice reply is pending.
    // Observe that error immediately; the await below still delivers it to connect's caller.
    deviceReady.ignore();

    try {
      _nativeReleased = false;
      await _hostApi.manageDevice(_peripheralUuid, requiresBond);
    } catch (e) {
      Logger.debug('[NativeBleTransport] manageDevice failed: $e');
      _deviceReadyCompleter = null;
      _updateState(DeviceTransportState.disconnected);
      rethrow;
    }

    try {
      _services = await deviceReady.timeout(
        const Duration(seconds: 60),
        onTimeout: () => throw TimeoutException('Device ready timeout after 60s'),
      );
      _deviceReadyCompleter = null;
      _updateState(DeviceTransportState.connected);
    } catch (e) {
      Logger.debug('[NativeBleTransport] connect failed: $e');
      _deviceReadyCompleter = null;
      _updateState(DeviceTransportState.disconnected);
      rethrow;
    }
  }

  @override
  Future<void> disconnect() async {
    _attemptEpoch++;
    if (_deviceReadyCompleter case final completer? when !completer.isCompleted) {
      completer.completeError('unmanaged');
    }
    _newSubscriptionGeneration();
    _linkGeneration++;
    if (_nativeReleased && _state == DeviceTransportState.disconnected && _streamControllers.isEmpty) return;

    // A liveness watch pending from a prior connection must not fire into a
    // subsequent one and force a spurious CCCD re-subscribe.
    _audioLivenessTimer?.cancel();
    _audioSilenceResubscribes = 0;

    _updateState(DeviceTransportState.disconnecting);

    // Unsubscribe all active streams
    for (final key in _activeSubscriptionKeys.toList()) {
      final parts = key.split(':');
      if (parts.length == 2) {
        try {
          _hostApi.unsubscribeCharacteristic(_peripheralUuid, parts[0], parts[1]);
        } catch (_) {}
      }
    }

    _activeSubscriptionKeys.clear();
    _subscribedSubscriptionKeys.clear();
    _closeAllStreams();
    _services = [];

    List<BleService>? replayReady;
    try {
      _nativeReleased = true;
      _releasePending = true;
      await _hostApi.unmanageDevice(_peripheralUuid);
      _releasePending = false;
      _readyWhileReleasing = null;
    } catch (e) {
      // Native may still own the link; keep release retryable and its readies
      // adoptable rather than mirroring "released" over a live link. A ready
      // that arrived while the release was pending is still native's word that
      // the link is live, so replay it below — after disconnect's final state,
      // exactly like a ready arriving after a failed release.
      _releasePending = false;
      _nativeReleased = false;
      replayReady = _readyWhileReleasing;
      _readyWhileReleasing = null;
      Logger.debug('[NativeBleTransport] unmanageDevice failed: $e');
    }

    _updateState(DeviceTransportState.disconnected);
    if (replayReady != null) _handleDeviceReady(replayReady);
  }

  @override
  Future<bool> isConnected() async {
    try {
      return await _hostApi.isPeripheralConnected(_peripheralUuid);
    } catch (e) {
      return false;
    }
  }

  @override
  Future<bool> ping() async {
    try {
      return await _hostApi.isPeripheralConnected(_peripheralUuid);
    } catch (e) {
      return false;
    }
  }

  @override
  Future<bool> requestBond() async {
    try {
      return await _hostApi.requestBond(_peripheralUuid);
    } catch (e) {
      Logger.debug('[NativeBleTransport] requestBond failed: $e');
      return false;
    }
  }

  /// Reads an encrypted characteristic to prove this link is secured. On iOS
  /// the read itself starts system pairing when the phone holds no key, so a
  /// slow answer may be a pairing prompt still on screen.
  Future<ProtectedReadOutcome> probeProtectedRead(
      String serviceUuid, String characteristicUuid, Duration timeout) async {
    if (!_hasCharacteristic(serviceUuid, characteristicUuid)) return ProtectedReadOutcome.failed;
    try {
      await _hostApi.readCharacteristic(_peripheralUuid, serviceUuid, characteristicUuid).timeout(timeout);
      return ProtectedReadOutcome.ok;
    } on TimeoutException {
      return ProtectedReadOutcome.timeout;
    } catch (e) {
      Logger.debug('[NativeBleTransport] protected read failed: $e');
      return classifyProtectedReadError(e);
    }
  }

  // MARK: - Characteristic Streams

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) {
    final key = '${serviceUuid.toLowerCase()}:${characteristicUuid.toLowerCase()}';

    final newStream = !_streamControllers.containsKey(key);
    if (newStream) {
      _streamControllers[key] = StreamController<List<int>>.broadcast();
      _activeSubscriptionKeys.add(key);
    }
    final retryButton =
        characteristicUuid.toLowerCase() == buttonTriggerCharacteristicUuid && subscriptionFailures.containsKey(key);
    if (_state == DeviceTransportState.connected && (newStream || retryButton)) {
      unawaited(_subscribeCharacteristic(serviceUuid, characteristicUuid));
    }

    return _streamControllers[key]!.stream;
  }

  // Bound missing native callbacks without changing the platform's GATT lifetime.
  static const subscriptionTimeout = Duration(seconds: 20);

  Future<void> _subscribeCharacteristic(String serviceUuid, String characteristicUuid,
      {bool force = false, bool retryButton = true}) async {
    final key = '${serviceUuid.toLowerCase()}:${characteristicUuid.toLowerCase()}';
    if (!force && _subscribedSubscriptionKeys.contains(key)) return;
    final generation = _subscriptionGeneration;
    if (_pendingSubscriptions[key] == generation) return;
    _pendingSubscriptions[key] = generation;
    Object? failure;
    try {
      if (isBleAudioCharacteristicUuid(characteristicUuid)) {
        final gate = beforeAudioResubscribe;
        if (gate != null) await gate(characteristicUuid);
        if (generation != _subscriptionGeneration) return;
      }
      await _hostApi.subscribeCharacteristic(_peripheralUuid, serviceUuid, characteristicUuid).then((_) {
        if (generation == _subscriptionGeneration &&
            failure is TimeoutException &&
            identical(subscriptionFailures[key], failure)) {
          subscriptionFailures.remove(key);
        }
      }).timeout(subscriptionTimeout);
      if (generation != _subscriptionGeneration) return;
      _subscribedSubscriptionKeys.add(key);
      subscriptionFailures.remove(key);
      if (isBleAudioCharacteristicUuid(characteristicUuid) && !_nativeOwnsAudioHealth(characteristicUuid)) {
        _armAudioLivenessWatch();
      }
    } catch (e) {
      if (generation != _subscriptionGeneration) return;
      _subscribedSubscriptionKeys.remove(key);
      failure = e;
      subscriptionFailures[key] = e;
      // A failed button subscribe can otherwise leave audio working but all taps silent until reconnect.
      if (retryButton &&
          characteristicUuid.toLowerCase() == buttonTriggerCharacteristicUuid &&
          _hasCharacteristic(serviceUuid, characteristicUuid)) {
        unawaited(Future<void>.delayed(const Duration(milliseconds: 250), () async {
          if (generation != _subscriptionGeneration ||
              _state != DeviceTransportState.connected ||
              !identical(subscriptionFailures[key], e) ||
              _streamControllers[key]?.hasListener != true) {
            return;
          }
          await _subscribeCharacteristic(serviceUuid, characteristicUuid, retryButton: false);
        }));
      }
      if (isBleAudioCharacteristicUuid(characteristicUuid)) {
        _audioSubscriptionErrors.add(e);
        if (!_nativeOwnsAudioHealth(characteristicUuid)) _armAudioLivenessWatch();
      }
      Logger.debug('[NativeBleTransport] Failed to subscribe $serviceUuid:$characteristicUuid: $e');
    } finally {
      if (_pendingSubscriptions[key] == generation) {
        _pendingSubscriptions.remove(key);
        for (final waiter in _subscriptionWaiters.remove(key) ?? const <Completer<void>>[]) {
          if (!waiter.isCompleted) waiter.complete();
        }
      }
    }
  }

  /// Callers of [ensureNotifying] waiting on a subscription already in flight. Only those callers
  /// register here, so a transport nobody asks to wait behaves exactly as before.
  final Map<String, List<Completer<void>>> _subscriptionWaiters = {};

  /// Moves to a new link's subscriptions. Callers still waiting on a subscription from the old link
  /// are let go at once, so a link that drops mid-subscribe never leaves them waiting.
  void _newSubscriptionGeneration() {
    _subscriptionGeneration++;
    final stale = _subscriptionWaiters.values.expand((waiters) => waiters).toList();
    _subscriptionWaiters.clear();
    for (final waiter in stale) {
      if (!waiter.isCompleted) waiter.complete();
    }
  }

  /// Subscribes to [characteristicUuid] and completes once native has confirmed (or failed to
  /// confirm) the notification state on the current link, so a request written next cannot race the
  /// descriptor write and lose its reply. Returns whether notifications are on. Opt-in: only the Bee
  /// connection calls it, before each control request.
  Future<bool> ensureNotifying(String serviceUuid, String characteristicUuid) async {
    final key = '${serviceUuid.toLowerCase()}:${characteristicUuid.toLowerCase()}';
    getCharacteristicStream(serviceUuid, characteristicUuid);
    if (_state != DeviceTransportState.connected) return false;
    if (_subscribedSubscriptionKeys.contains(key)) return true;
    if (_pendingSubscriptions[key] == _subscriptionGeneration) {
      final waiter = Completer<void>();
      (_subscriptionWaiters[key] ??= []).add(waiter);
      // Bounded: a link torn down mid-subscription never strands the caller.
      await waiter.future.timeout(subscriptionTimeout + const Duration(seconds: 1), onTimeout: () {});
    } else {
      await _subscribeCharacteristic(serviceUuid, characteristicUuid);
    }
    return _subscribedSubscriptionKeys.contains(key);
  }

  bool _hasCharacteristic(String serviceUuid, String characteristicUuid) {
    final sUuid = serviceUuid.toLowerCase();
    final cUuid = characteristicUuid.toLowerCase();
    for (final service in _services) {
      if (service.uuid.toLowerCase() == sUuid) {
        return service.characteristicUuids.any((c) => c.toLowerCase() == cUuid);
      }
    }
    return false;
  }

  /// Returns whether the currently discovered GATT table exposes a characteristic.
  ///
  /// This is intentionally read-only so higher-level commands can fail closed
  /// instead of treating NativeBleTransport's compatibility no-op writes as success.
  bool hasCharacteristic(String serviceUuid, String characteristicUuid) =>
      _hasCharacteristic(serviceUuid, characteristicUuid);

  /// True once native has reported the GATT table for the current link.
  /// Until then [hasCharacteristic] cannot tell an absent characteristic.
  bool get servicesDiscovered => _services.isNotEmpty;

  /// A connected pendant can leave a GATT read or write unanswered (and older
  /// native code orphaned a second same-characteristic read). Every awaited
  /// operation is bounded so a capture or sync pass can never wait forever.
  @visibleForTesting
  static Duration operationTimeout = const Duration(seconds: 10);

  void _logOperationTimeout(String op, String characteristicUuid) {
    Logger.debug('[NativeBleTransport] $op $characteristicUuid timed out after ${operationTimeout.inSeconds}s');
    unawaited(DebugLogManager.logWarning('ble_op_timeout', {'op': op, 'characteristic': characteristicUuid}));
  }

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (!_hasCharacteristic(serviceUuid, characteristicUuid)) return [];
    try {
      final data = await _hostApi.readCharacteristic(_peripheralUuid, serviceUuid, characteristicUuid).timeout(
            operationTimeout,
          );
      return data.toList();
    } on TimeoutException {
      _logOperationTimeout('read', characteristicUuid);
      return [];
    } catch (e) {
      Logger.debug('[NativeBleTransport] Failed to read $serviceUuid:$characteristicUuid: $e');
      return [];
    }
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (!_hasCharacteristic(serviceUuid, characteristicUuid)) {
      Logger.debug('[NativeBleTransport] writeCharacteristic skipped: $characteristicUuid not available');
      return;
    }
    try {
      await _hostApi
          .writeCharacteristic(_peripheralUuid, serviceUuid, characteristicUuid, Uint8List.fromList(data))
          .timeout(operationTimeout);
    } on TimeoutException {
      _logOperationTimeout('write', characteristicUuid);
      rethrow;
    } catch (e) {
      Logger.debug('[NativeBleTransport] Failed to write characteristic: $e');
      rethrow;
    }
  }

  /// Ordinary writes skip absent characteristics. A button acknowledgement
  /// must instead report whether native accepted a write.
  Future<bool> writeHaptic(int level, {required bool Function() isCurrentLink}) async {
    final sequence = ++_hapticSequence;
    final generation = _subscriptionGeneration;
    bool ready() =>
        _state == DeviceTransportState.connected &&
        !_nativeReleased &&
        !_connectionStateController.isClosed &&
        _hasCharacteristic(speakerDataStreamServiceUuid, speakerDataStreamCharacteristicUuid);
    if (!ready()) return false;

    Future<void> send() =>
        writeCharacteristic(speakerDataStreamServiceUuid, speakerDataStreamCharacteristicUuid, [level & 0xFF]);
    final age = clock.stopwatch()..start();
    try {
      await send();
    } on PlatformException catch (error) {
      // Only these Pigeon replies precede dispatch. A lost reply or timeout
      // could follow a real vibration, so never replay it.
      final refused = (error.code == 'NOT_FOUND' && error.message == 'Characteristic not found') ||
          (error.code == 'Exception' &&
              (error.message == 'java.lang.Exception: Characteristic not found' ||
                  error.message == 'java.lang.Exception: Write request rejected'));
      if (!refused) rethrow;

      bool current() =>
          sequence == _hapticSequence &&
          generation == _subscriptionGeneration &&
          age.elapsed < const Duration(milliseconds: 300) &&
          isCurrentLink() &&
          ready();
      await Future<void>.delayed(const Duration(milliseconds: 60));
      if (!current()) return false;
      final connected = await isConnected().timeout(const Duration(milliseconds: 150), onTimeout: () => false);
      if (!connected || !current()) return false;
      await send();
    }
    return true;
  }

  // MARK: - Dispose

  @override
  Future<void> dispose() async {
    _newSubscriptionGeneration();
    _audioLivenessTimer?.cancel();
    BleBridge.instance.removeIngressListener(_ingressOwnershipChanged);
    _releaseBridge();
    await _audioSubscriptionErrors.close();
    _activeSubscriptionKeys.clear();
    _subscribedSubscriptionKeys.clear();
    _closeAllStreams();
    await _connectionStateController.close();
  }

  // MARK: - Private Helpers

  void _updateState(DeviceTransportState newState) {
    if (_state != newState && !_connectionStateController.isClosed) {
      _state = newState;
      _connectionStateController.add(_state);
    }
  }

  void _closeAllStreams() {
    for (final controller in _streamControllers.values) {
      controller.close();
    }
    _streamControllers.clear();
  }

  void _deliverCharacteristicValue(StreamController<List<int>>? controller, bool isOmiAudio, Uint8List data) {
    if (controller != null && !controller.isClosed && controller.hasListener) {
      controller.add(data);
    } else if (isOmiAudio) {
      // Native stays subscribed after capture cancels its listener, and the
      // pendant then streams instead of storing. Never drop those packets.
      OrphanAudioRoute.deliver(deviceId, data);
    }
  }

  // MARK: - Native Callbacks

  /// Track which characteristics were subscribed so we can re-subscribe on reconnect.
  final Set<String> _activeSubscriptionKeys = {};
  final Set<String> _subscribedSubscriptionKeys = {};

  void _handleConnectionState(bool connected, String? error) {
    if (!connected) {
      hasRetryableConnectFailure = pairingLossFromDisconnectReason(error) == null && error != 'unmanaged';
      _newSubscriptionGeneration();
      _linkGeneration++;
      // Guard against double-fire (didDisconnect + didFailToConnect both invoke this).
      // On the 2nd call _streamControllers is already empty; overwriting _activeSubscriptionKeys
      // with {} would prevent re-subscription on the next reconnect.
      if (_streamControllers.isNotEmpty) {
        _activeSubscriptionKeys.addAll(_streamControllers.keys);
      } else {
        _activeSubscriptionKeys.clear();
      }

      _subscribedSubscriptionKeys.clear();
      subscriptionFailures.clear();
      _audioLivenessTimer?.cancel();
      _audioSilenceResubscribes = 0;
      _services = [];
      _updateState(DeviceTransportState.disconnected);

      // Fail pending completer
      if (_deviceReadyCompleter != null && !_deviceReadyCompleter!.isCompleted) {
        _deviceReadyCompleter!.completeError(error ?? 'Disconnected before ready');
      }
    }
  }

  void _handleDeviceReady(List<BleService> services) {
    // A ready already in flight when this transport released native must not
    // re-adopt the link behind the explicit disconnect. If a release is still
    // pending, buffer the ready: a failed release replays it (native kept the
    // link), a successful one discards it.
    if (_nativeReleased) {
      if (_readyWhileReleasing == null && _releasePending) _readyWhileReleasing = services;
      return;
    }
    final gate = secureLinkGate;
    if (gate == null) {
      _admitReady(services);
      return;
    }
    // The gate reads over this link, so it needs the discovered table.
    _services = services;
    unawaited(_runSecureLinkGate(gate, services, ++_linkGeneration, 0));
  }

  Future<void> _runSecureLinkGate(Future<void> Function(bool Function() isCurrent) gate, List<BleService> services,
      int generation, int retry) async {
    bool isCurrent() => generation == _linkGeneration && !_nativeReleased;
    Object? refusal;
    try {
      await gate(isCurrent);
    } catch (e) {
      refusal = e;
    }
    if (!isCurrent()) return;
    if (refusal == null) {
      _admitReady(services);
      return;
    }
    Logger.debug('[NativeBleTransport] link not admitted: $refusal');
    _services = [];
    final completer = _deviceReadyCompleter;
    if (completer != null && !completer.isCompleted) {
      completer.completeError(refusal);
      return;
    }
    // A native reconnect: no caller waits on it, so a transient refusal must
    // not leave native holding a link nothing uses.
    if (refusal is SecureLinkRefusal && refusal.loss != null) return;
    unawaited(_retryRefusedLink(gate, services, generation, retry));
  }

  Future<void> _retryRefusedLink(Future<void> Function(bool Function() isCurrent) gate, List<BleService> services,
      int generation, int retry) async {
    if (retry >= secureLinkRetryDelays.length) {
      if (generation != _linkGeneration || _nativeReleased) return;
      Logger.debug('[NativeBleTransport] retiring a link the gate kept refusing');
      final epoch = _attemptEpoch;
      try {
        // The unmanage reports its own disconnect. A connect() or disconnect()
        // from above while it was pending owns the peripheral now: the fresh
        // connect is theirs, never adopted here.
        await _hostApi.unmanageDevice(_peripheralUuid);
        if (epoch == _attemptEpoch && !_nativeReleased) await _hostApi.manageDevice(_peripheralUuid, requiresBond);
      } catch (e) {
        Logger.debug('[NativeBleTransport] retiring the refused link failed: $e');
      }
      return;
    }
    await Future<void>.delayed(secureLinkRetryDelays[retry]);
    if (generation != _linkGeneration || _nativeReleased) return;
    final connected = await isConnected();
    if (!connected || generation != _linkGeneration || _nativeReleased) return;
    _services = services;
    unawaited(_runSecureLinkGate(gate, services, ++_linkGeneration, retry + 1));
  }

  void _admitReady(List<BleService> services) {
    hasRetryableConnectFailure = false;
    _newSubscriptionGeneration();
    _subscribedSubscriptionKeys.clear();
    subscriptionFailures.clear();
    if (_deviceReadyCompleter != null && !_deviceReadyCompleter!.isCompleted) {
      // Initial connection
      _services = services;
      _deviceReadyCompleter!.complete(services);
      _subscribeActiveCharacteristics();
    } else {
      // Auto-reconnect from native — re-subscribe to characteristics
      _resubscribeAfterReconnect(services);
    }
  }

  bool _isResubscribing = false;

  void _subscribeActiveCharacteristics() {
    for (final key in _activeSubscriptionKeys) {
      final parts = key.split(':');
      if (parts.length == 2) {
        unawaited(_subscribeCharacteristic(parts[0], parts[1]));
      }
    }
  }

  Future<void> Function(String characteristicUuid)? beforeAudioResubscribe;

  void _resubscribeAfterReconnect(List<BleService> services) {
    if (_isResubscribing) return;
    _isResubscribing = true;

    try {
      _services = services;

      // Native re-emits ready for a link that is already up, so keep live controllers.
      final generation = _subscriptionGeneration;
      final controlSubscriptions = <Future<void>>[];
      for (final key in _activeSubscriptionKeys) {
        final parts = key.split(':');
        if (parts.length == 2) {
          final controller = _streamControllers[key];
          if (controller == null || controller.isClosed) {
            _streamControllers[key] = StreamController<List<int>>.broadcast();
          }
          if (!isBleAudioCharacteristicUuid(parts[1])) {
            controlSubscriptions.add(_subscribeCharacteristic(parts[0], parts[1]));
          }
        }
      }
      unawaited(
        Future.wait(controlSubscriptions).then((_) {
          if (generation != _subscriptionGeneration) return;
          for (final key in _activeSubscriptionKeys) {
            final parts = key.split(':');
            if (parts.length != 2 || !isBleAudioCharacteristicUuid(parts[1])) continue;
            unawaited(_subscribeCharacteristic(parts[0], parts[1]));
          }
        }),
      );

      _updateState(DeviceTransportState.connected);
      _audioSilenceResubscribes = 0;
      _armAudioLivenessWatch();
    } catch (e) {
      Logger.debug('[NativeBleTransport] Failed to re-subscribe after reconnect: $e');
      _updateState(DeviceTransportState.disconnected);
    } finally {
      _isResubscribing = false;
    }
  }

  void _resetAudioLiveness() {
    _audioSilenceResubscribes = 0;
    _audioLivenessTimer?.cancel();
  }

  void _handleCharacteristicValue(String serviceUuid, String characteristicUuid, Uint8List value) {
    final characteristicKey = characteristicUuid.toLowerCase();
    if (isBleAudioCharacteristicUuid(characteristicKey) && value.isNotEmpty) {
      _resetAudioLiveness();
      ingressByteObserver?.call(deviceId, value.length);
    }
    final controller = _streamControllers['${serviceUuid.toLowerCase()}:$characteristicKey'];
    if (characteristicKey == buttonTriggerCharacteristicUuid &&
        controller?.hasListener != true &&
        _isSingleTap(value)) {
      // No capture listener: this tap can never start a voice question.
      const TypedEvents()
          .emit(const PendantVoiceQuestionDropped(reason: PendantVoiceQuestionDroppedReason.noButtonListener));
    }
    _deliverCharacteristicValue(controller, characteristicKey == audioDataStreamCharacteristicUuid, value);
  }

  static bool _isSingleTap(Uint8List value) =>
      value.length >= 4 && value[0] == 1 && value[1] == 0 && value[2] == 0 && value[3] == 0;

  ValueChanged<Uint8List> _prepareCharacteristicBatch(String serviceKey, String characteristicKey) {
    final key = '$serviceKey:$characteristicKey';
    var controller = _streamControllers[key];
    final isOmiAudio = characteristicKey == audioDataStreamCharacteristicUuid;
    final isAudio = isBleAudioCharacteristicUuid(characteristicKey);
    var resetLiveness = false;
    return (value) {
      if (isAudio && value.isNotEmpty) {
        if (!resetLiveness) {
          _resetAudioLiveness();
          resetLiveness = true;
        }
        ingressByteObserver?.call(deviceId, value.length);
      }
      // Observers may synchronously retire or create a stream during delivery.
      if (controller?.isClosed != false) controller = _streamControllers[key];
      _deliverCharacteristicValue(controller, isOmiAudio, value);
    };
  }

  bool get _hasAudioSubscription {
    return _activeSubscriptionKeys.any((key) {
      final parts = key.split(':');
      return parts.length == 2 &&
          _streamControllers[key]?.hasListener == true &&
          isBleAudioCharacteristicUuid(parts[1]) &&
          !_nativeOwnsAudioHealth(parts[1]);
    });
  }

  void _ingressOwnershipChanged() {
    final owned = _nativeOwnsAudioHealth(audioDataStreamCharacteristicUuid);
    if (owned == _nativeIngressOwned) return;
    _nativeIngressOwned = owned;
    if (!_hasAudioSubscription) {
      _audioLivenessTimer?.cancel();
    } else if (_audioLivenessTimer?.isActive != true) {
      _armAudioLivenessWatch();
    }
  }

  void _armAudioLivenessWatch() {
    _audioLivenessTimer?.cancel();
    if (_state != DeviceTransportState.connected || !_hasAudioSubscription) {
      return;
    }
    _audioLivenessTimer = Timer(_captureAudioLivenessWindow, _onAudioLivenessTimeout);
  }

  void _onAudioLivenessTimeout() {
    if (_state != DeviceTransportState.connected || !_hasAudioSubscription) return;
    // Waiting for the native confirmation is not a retry. In particular its
    // confirmation wait must not consume the one retry at the 4-second watch.
    if (_pendingSubscriptions.entries.any(
      (entry) => entry.value == _subscriptionGeneration && isBleAudioCharacteristicUuid(entry.key.split(':').last),
    )) {
      _armAudioLivenessWatch();
      return;
    }
    if (_audioSilenceResubscribes < _captureAudioSilenceResubscribeLimit) {
      _audioSilenceResubscribes++;
      Logger.debug('[NativeBleTransport] no audio after reconnect, retrying CCCD subscribe once');
      for (final key in _activeSubscriptionKeys) {
        final parts = key.split(':');
        if (parts.length == 2 && isBleAudioCharacteristicUuid(parts[1]) && !_nativeOwnsAudioHealth(parts[1])) {
          unawaited(_subscribeCharacteristic(parts[0], parts[1], force: true));
        }
      }
      _armAudioLivenessWatch();
      return;
    }
    Logger.debug('[NativeBleTransport] audio path silent after reconnect — GATT connected is not capturing');
  }
}
