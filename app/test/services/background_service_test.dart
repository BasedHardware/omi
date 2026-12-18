import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_background_service/flutter_background_service.dart';
import 'package:flutter_background_service_platform_interface/flutter_background_service_platform_interface.dart'
    show FlutterBackgroundServicePlatform;
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/services.dart';

void main() {
  late _FakePlatform platform;

  setUp(() {
    platform = _FakePlatform();
    FlutterBackgroundServicePlatform.instance = platform;
  });

  test('restarting the service keeps one ping listener, and stop removes it', () async {
    final service = BackgroundService();
    for (var i = 0; i < 3; i++) {
      await service.ensureRunning();
    }

    platform.emit('ui.ping');
    await pumpEventQueue();
    expect(platform.count('pong'), 1, reason: 'one pong per ping, however many voice notes ran');

    service.stop();
    expect(platform.count('stop'), 1);
    platform.emit('ui.ping');
    await pumpEventQueue();
    expect(platform.count('pong'), 1, reason: 'a stopped service is no longer kept alive');
  });

  test('a finished voice note stops the microphone foreground service', () async {
    final mic = MicRecorderBackgroundService(runner: BackgroundService());
    var stopped = 0;
    await mic.start(onByteReceived: (_) {}, onStop: () => stopped++);
    expect(platform.count('recorder.start'), 1);

    mic.stop();
    expect(platform.count('recorder.stop'), 1);
    platform.emit('recorder.ui.stateUpdate', {'state': 'stopped'});
    await pumpEventQueue();

    expect(stopped, 1);
    expect(platform.count('stop'), 1);
    expect(platform.running, isFalse);
    expect(MicrophoneAccess.available, isTrue);

    // The next voice note brings the service back.
    await mic.start(onByteReceived: (_) {});
    expect(platform.running, isTrue);
    expect(platform.count('recorder.start'), 2);
    mic.stop();
    platform.emit('recorder.ui.stateUpdate', {'state': 'stopped'});
    await pumpEventQueue();
  });

  test('a voice note stopped while the service starts does not leave it running', () async {
    final configured = Completer<void>();
    platform.configureGate = configured.future;
    final mic = MicRecorderBackgroundService(runner: BackgroundService());

    final starting = mic.start(onByteReceived: (_) {});
    await pumpEventQueue();
    mic.stop();
    configured.complete();
    await starting;

    expect(platform.count('recorder.start'), 0);
    expect(platform.count('stop'), 1);
    expect(MicrophoneAccess.available, isTrue);
  });

  test('a new voice note does not start while the previous service has not stopped', () {
    fakeAsync((async) {
      platform.stopTakesEffect = false;
      final service = BackgroundService();
      service.ensureRunning();
      async.flushMicrotasks();
      service.stop();

      Object? error;
      service.ensureRunning().catchError((Object e) => error = e);
      async.elapse(const Duration(seconds: 4));
      expect(error, isA<StateError>(), reason: 'its pending stopSelf() would kill the new recording');
      expect(platform.count('stop'), 1);

      platform.running = false;
      var started = false;
      service.ensureRunning().then((_) => started = true);
      async.elapse(const Duration(seconds: 1));
      expect(started, isTrue);
    });
  });

  test('the service watchdog stops pinging once the service is told to stop', () {
    fakeAsync((async) {
      final instance = _FakeServiceInstance();
      onStart(instance);
      async.elapse(const Duration(seconds: 6));
      expect(instance.count('ui.ping'), 1);

      instance.emit('stop');
      async.flushMicrotasks();
      expect(instance.stopSelfCalls, 1);
      async.elapse(const Duration(seconds: 30));
      expect(instance.count('ui.ping'), 1, reason: 'the watchdog timer is cancelled with the service');
      expect(instance.stopSelfCalls, 1);
    });
  });
}

class _Bus {
  final _controllers = <String, StreamController<Map<String, dynamic>?>>{};
  final invoked = <String>[];

  Stream<Map<String, dynamic>?> on(String method) =>
      _controllers.putIfAbsent(method, () => StreamController<Map<String, dynamic>?>.broadcast()).stream;

  void emit(String method, [Map<String, dynamic>? args]) => _controllers[method]?.add(args);

  int count(String method) => invoked.where((m) => m == method).length;
}

class _FakePlatform extends FlutterBackgroundServicePlatform {
  final _bus = _Bus();
  bool running = false;
  bool stopTakesEffect = true;
  Future<void>? configureGate;

  void emit(String method, [Map<String, dynamic>? args]) => _bus.emit(method, args);
  int count(String method) => _bus.count(method);

  @override
  Future<bool> configure({
    required IosConfiguration iosConfiguration,
    required AndroidConfiguration androidConfiguration,
  }) async {
    final gate = configureGate;
    if (gate != null) await gate;
    return true;
  }

  @override
  Future<bool> start() async => running = true;

  @override
  Future<bool> isServiceRunning() async => running;

  @override
  void invoke(String method, [Map<String, dynamic>? args]) {
    _bus.invoked.add(method);
    // The service isolate answers a stop with stopSelf().
    if (method == 'stop' && stopTakesEffect) running = false;
  }

  @override
  Stream<Map<String, dynamic>?> on(String method) => _bus.on(method);
}

class _FakeServiceInstance implements ServiceInstance {
  final _bus = _Bus();
  int stopSelfCalls = 0;

  void emit(String method, [Map<String, dynamic>? args]) => _bus.emit(method, args);
  int count(String method) => _bus.count(method);

  @override
  void invoke(String method, [Map<String, dynamic>? args]) => _bus.invoked.add(method);

  @override
  Stream<Map<String, dynamic>?> on(String method) => _bus.on(method);

  @override
  Future<void> stopSelf() async => stopSelfCalls++;
}
