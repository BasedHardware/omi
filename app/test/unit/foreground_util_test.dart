import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/audio/foreground.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('flutter_foreground_task/methods');
  late List<String> effects;
  late List<Map<Object?, Object?>> starts;
  late bool running;
  late Future<void> Function()? promote;
  late Future<void> Function()? stop;

  setUp(() {
    effects = [];
    starts = [];
    running = false;
    promote = null;
    stop = null;
    SharedPreferences.setMockInitialValues({});
    FlutterForegroundTask.resetStatic();
    binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      switch (call.method) {
        case 'isRunningService':
          return running;
        case 'startService':
          effects.add('start');
          starts.add(call.arguments as Map<Object?, Object?>);
          await promote?.call();
          running = true;
          return null;
        case 'stopService':
          effects.add('stop');
          await stop?.call();
          running = false;
          return null;
        default:
          throw StateError('Unexpected foreground plugin method: ${call.method}');
      }
    });
  });

  tearDown(() async {
    stop = null;
    await ForegroundUtil.stopForegroundTask();
    binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
  });

  test('the location switch skips the idle service or restores the original five-minute repeat', () async {
    expect(await ForegroundUtil.startForegroundTask(), isA<ServiceRequestSuccess>());
    if (ForegroundUtil.lazyAndroidLocationEnabled) {
      expect(effects, isEmpty);
      expect(running, isFalse);
    } else {
      expect(effects, ['start']);
      expect(starts.single['serviceTypes'], [ForegroundServiceTypes.location.rawValue]);
      expect(starts.single['taskEventAction'], ForegroundTaskEventAction.repeat(300000).toJson());
      expect(running, isTrue);
    }
  });

  test('queued stop waits for microphone start and promotion', () async {
    final starting = Completer<void>();
    final promoted = Completer<void>();
    promote = () {
      starting.complete();
      return promoted.future;
    };

    final start = ForegroundUtil.startForegroundTask(microphone: true);
    await starting.future;
    var stopped = false;
    final stopping = ForegroundUtil.stopForegroundTask().then((_) => stopped = true);
    await Future<void>.delayed(Duration.zero);
    expect(stopped, isFalse);
    expect(effects, ['start']);

    promoted.complete();
    expect(await start, isA<ServiceRequestSuccess>());
    await stopping;
    expect(effects, ['start', 'stop']);
    expect(running, isFalse);
    expect(starts.single['serviceTypes'], [ForegroundServiceTypes.microphone.rawValue]);
    expect(starts.single['taskEventAction'], ForegroundTaskEventAction.repeat(300000).toJson());
  });

  test('microphone replaces an unowned service and repeated starts preserve the owned task', () async {
    running = true;
    final first = ForegroundUtil.startForegroundTask(microphone: true);
    final second = ForegroundUtil.startForegroundTask(microphone: true);
    expect(await first, isA<ServiceRequestSuccess>());
    expect(await second, isA<ServiceRequestSuccess>());
    expect(effects, ['stop', 'start']);
    expect(starts.single['serviceTypes'], [ForegroundServiceTypes.microphone.rawValue]);
  });

  test('lazy startup retires a surviving legacy service and leaves the new microphone task running', () async {
    running = true;
    final cleanup = ForegroundUtil.startForegroundTask();
    final microphone = ForegroundUtil.startForegroundTask(microphone: true);
    expect(await cleanup, isA<ServiceRequestSuccess>());
    expect(await microphone, isA<ServiceRequestSuccess>());
    expect(await ForegroundUtil.startForegroundTask(), isA<ServiceRequestSuccess>());
    expect(effects, ['stop', 'start']);
    expect(running, isTrue);
  }, skip: !ForegroundUtil.lazyAndroidLocationEnabled);

  test('a failed start does not block a queued stop or a later start', () async {
    promote = () => Future<void>.error(PlatformException(code: 'fixture-start'));
    final start = ForegroundUtil.startForegroundTask(microphone: true);
    final stopping = ForegroundUtil.stopForegroundTask();
    expect(await start, isA<ServiceRequestFailure>());
    await stopping;
    expect(running, isFalse);

    promote = null;
    expect(await ForegroundUtil.startForegroundTask(microphone: true), isA<ServiceRequestSuccess>());
    expect(effects, ['start', 'start']);
    expect(running, isTrue);
  });

  test('replacing an unowned service fails closed if the old task cannot stop', () async {
    running = true;
    stop = () => Future<void>.error(PlatformException(code: 'fixture-stop'));
    expect(await ForegroundUtil.startForegroundTask(microphone: true), isA<ServiceRequestFailure>());
    expect(effects, ['stop']);
    expect(starts, isEmpty);
    expect(running, isTrue);
  });
}
