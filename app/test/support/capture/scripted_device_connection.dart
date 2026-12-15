import 'package:omi/services/capture/scenarios/native_event_vector.dart';

import 'dart:async';

import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

/// A pendant BLE link for capture scenarios: the controller subscribes to its audio exactly as it
/// subscribes to a real connection, and the test pushes frames with [emitAudio]. It records how many
/// audio subscriptions are open, so a scenario can tell whether the pendant is streaming.
class ScriptedDeviceConnection implements DeviceConnection {
  /// When set, packets emitted while capture holds no audio subscription reach
  /// [OrphanAudioRoute] as NativeBleTransport delivers them (the GATT
  /// subscription outlives Dart listeners); otherwise they are dropped.
  ScriptedDeviceConnection({this.orphanDeviceId});

  final String? orphanDeviceId;

  @override
  final _ScriptedTransport transport = _ScriptedTransport();

  void emitSubscriptionFailure() => transport.errors.add(StateError('CCCD failed'));
  final _audio = StreamController<List<int>>.broadcast(sync: true);
  int audioSubscriptionsOpened = 0;
  int _open = 0;

  /// Audio subscriptions the controller currently holds.
  int get openAudioSubscriptions => _open;

  /// Pendant haptic levels requested on this connection, in call order.
  final hapticLevels = <int>[];

  /// Optional test hook: return false for the first N haptic writes to simulate transient BLE drops.
  int failNextHapticWrites = 0;

  @override
  Future<bool> performPlayToSpeakerHaptic(int mode) async {
    hapticLevels.add(mode);
    if (failNextHapticWrites > 0) {
      failNextHapticWrites--;
      return false;
    }
    return true;
  }

  /// Deterministic byte fixtures with distinct BLE packet ids for WAL matching.
  List<List<int>> emitFixtureFrames(int count, {required int firstFrameIndex}) {
    final frames = <List<int>>[];
    for (var i = firstFrameIndex; i < firstFrameIndex + count; i++) {
      final payload = NativeEventVector.synthesizePcmFrame(i);
      frames.add(payload);
      emitRawAudio([i & 255, (i >> 8) & 255, 0, ...payload]);
    }
    return frames;
  }

  /// A BLE audio packet with a three-byte header and a fixed-fill payload.
  void emitAudio({int value = 7, int payloadLength = 80}) {
    emitRawAudio([0, 0, 0, ...List<int>.filled(payloadLength, value)]);
  }

  /// Emit a caller-owned packet so capture tests can exercise buffer reuse.
  void emitRawAudio(List<int> packet) {
    final orphanId = orphanDeviceId;
    if (_open == 0 && orphanId != null) {
      OrphanAudioRoute.deliver(orphanId, packet);
      return;
    }
    _audio.add(packet);
  }

  @override
  Future<StreamSubscription?> getBleAudioBytesListener({required void Function(List<int>) onAudioBytesReceived}) async {
    audioSubscriptionsOpened++;
    _open++;
    var cancelled = false;
    final subscription = _audio.stream.listen(onAudioBytesReceived);
    return _CountingSubscription(subscription, () {
      if (cancelled) return;
      cancelled = true;
      _open--;
    });
  }

  @override
  Future<StreamSubscription?> getBleButtonListener({required void Function(List<int>) onButtonReceived}) async => null;

  @override
  Future<bool> hasPhotoStreamingCharacteristic() async => false;

  @override
  Future<void> onNetworkSocketReconnected() async {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _CountingSubscription<T> implements StreamSubscription<T> {
  _CountingSubscription(this._inner, this._onCancel);
  final StreamSubscription<T> _inner;
  final void Function() _onCancel;

  @override
  Future<void> cancel() {
    _onCancel();
    return _inner.cancel();
  }

  @override
  void onData(void Function(T data)? handleData) => _inner.onData(handleData);
  @override
  void onError(Function? handleError) => _inner.onError(handleError);
  @override
  void onDone(void Function()? handleDone) => _inner.onDone(handleDone);
  @override
  void pause([Future<void>? resumeSignal]) => _inner.pause(resumeSignal);
  @override
  void resume() => _inner.resume();
  @override
  bool get isPaused => _inner.isPaused;
  @override
  Future<E> asFuture<E>([E? futureValue]) => _inner.asFuture<E>(futureValue);
}

class _ScriptedTransport implements DeviceTransport, CaptureSubscriptionErrors {
  final errors = StreamController<Object>.broadcast(sync: true);
  @override
  Stream<Object> get audioSubscriptionErrors => errors.stream;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
