import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/sync_transfer_keep_alive.dart';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();

  group('SyncTransferKeepAlive', () {
    test('nested acquire starts once and stop waits for the last release', () async {
      var starts = 0;
      var stops = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () async {
          starts++;
        },
        stop: () async {
          stops++;
        },
      );

      final releaseFirst = await keepAlive.acquireScoped();
      final releaseSecond = await keepAlive.acquireScoped();
      expect(keepAlive.refCount, 2);
      expect(starts, 1);
      expect(stops, 0);

      await releaseFirst();
      await releaseFirst();
      expect(keepAlive.isHeld, isTrue);
      expect(stops, 0);

      await releaseSecond();
      expect(keepAlive.isHeld, isFalse);
      expect(stops, 1);
    });

    test('releaseAll stops immediately and extra releases are no-ops', () async {
      var stops = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () async {},
        stop: () async {
          stops++;
        },
      );

      final releaseFirst = await keepAlive.acquireScoped();
      final releaseSecond = await keepAlive.acquireScoped();
      await keepAlive.releaseAll();

      expect(keepAlive.refCount, 0);
      expect(stops, 1);

      await releaseFirst();
      await releaseSecond();
      await keepAlive.releaseAll();
      expect(stops, 1);
    });

    test('non-mobile hosts never start the native service', () async {
      var starts = 0;
      var stops = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => false,
        isIOS: () => false,
        start: () async {
          starts++;
        },
        stop: () async {
          stops++;
        },
      );

      final release = await keepAlive.acquireScoped();
      await release();

      expect(starts, 0);
      expect(stops, 0);
    });

    test('iOS starts and stops one bounded background-task lease', () async {
      var starts = 0;
      var stops = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => false,
        isIOS: () => true,
        start: () async {
          starts++;
        },
        stop: () async {
          stops++;
        },
      );

      final releaseFirst = await keepAlive.acquireScoped();
      final releaseSecond = await keepAlive.acquireScoped();
      await releaseFirst();
      expect(starts, 1);
      expect(stops, 0);

      await releaseSecond();
      expect(stops, 1);
    });

    test('an Android start error leaves no lease to stop', () async {
      var stops = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () async {
          throw StateError('startForeground rejected');
        },
        stop: () async {
          stops++;
        },
      );

      await expectLater(keepAlive.acquireScoped(), throwsA(isA<SyncTransferLeaseUnavailable>()));
      await keepAlive.releaseAll();
      expect(keepAlive.isHeld, isFalse);
      expect(stops, 0);
    });

    test('Android false start rejects all concurrent acquires and keeps isHeld false', () async {
      final response = Completer<bool>();
      final messenger = binding.defaultBinaryMessenger;
      var calls = 0;
      messenger.setMockMethodCallHandler(SyncTransferKeepAlive.channel, (call) async {
        expect(call.method, 'start');
        calls++;
        return response.future;
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(SyncTransferKeepAlive.channel, null);
        SyncTransferKeepAlive.channel.setMethodCallHandler(null);
      });
      final keepAlive = SyncTransferKeepAlive(isAndroid: () => true);
      final failure = throwsA(isA<SyncTransferLeaseUnavailable>());
      final first = expectLater(keepAlive.acquireScoped(), failure);
      final second = expectLater(keepAlive.acquireScoped(), failure);
      expect(keepAlive.isHeld, isFalse);
      response.complete(false);
      await Future.wait([first, second]);
      expect(calls, 1);
      expect(keepAlive.isHeld, isFalse);
      expect(keepAlive.refCount, 0);
    });

    test('Android expiry retires the lease and a stale event leaves its replacement held', () async {
      Future<dynamic> Function(MethodCall)? nativeHandler;
      var stops = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () async {},
        stop: () async => stops++,
        installNativeHandler: (handler) => nativeHandler = handler,
      );
      final releaseOld = await keepAlive.acquireScoped();
      const timeout = MethodCall('expired', {'generation': 0, 'reason': 'timeout'});
      await nativeHandler!(timeout);
      expect(keepAlive.isHeld, isFalse);
      expect(keepAlive.refCount, 0);

      final releaseNew = await keepAlive.acquireScoped();
      await nativeHandler!(timeout);
      await releaseOld();
      expect(keepAlive.isHeld, isTrue);
      await releaseNew();
      expect(stops, 1);
    });

    test('a refused Android lease allows foreground work only until backgrounding', () async {
      final foreground = ValueNotifier(true);
      addTearDown(foreground.dispose);
      var cancelled = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () async => throw StateError('quota exhausted'),
      );
      Future<Future<void> Function()> acquire() =>
          keepAlive.acquireForTransfer(foreground: foreground, onBackgroundLeaseLost: () => cancelled++);

      final release = await acquire();
      expect(keepAlive.isHeld, isFalse);
      expect(cancelled, 0);
      foreground.value = false;
      expect(cancelled, 1);
      await expectLater(acquire(), throwsA(isA<SyncTransferLeaseUnavailable>()));
      await release();
      expect(cancelled, 1);
    });

    test('background work waits for promotion and is cancelled once on expiry', () async {
      final foreground = ValueNotifier(false);
      addTearDown(foreground.dispose);
      final promoted = Completer<void>();
      Future<dynamic> Function(MethodCall)? nativeHandler;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () => promoted.future,
        installNativeHandler: (handler) => nativeHandler = handler,
      );
      var admitted = false;
      var cancelled = 0;
      final acquire = keepAlive
          .acquireForTransfer(
        foreground: foreground,
        onBackgroundLeaseLost: () => cancelled++,
      )
          .then((release) {
        admitted = true;
        return release;
      });
      await Future<void>.delayed(Duration.zero);
      expect(admitted, isFalse);
      promoted.complete();
      final release = await acquire;
      expect(admitted, isTrue);
      expect(keepAlive.isHeld, isTrue);

      const expiry = MethodCall('expired', {'generation': 0, 'reason': 'timeout'});
      await nativeHandler!(expiry);
      await nativeHandler!(expiry);
      expect(keepAlive.isHeld, isFalse);
      expect(cancelled, 1);
      await release();
    });

    for (final reason in ['expired', 'invalid']) {
      test('iOS $reason notification resets refs and reacquire starts a fresh task', () async {
        var starts = 0;
        var stops = 0;
        Future<dynamic> Function(MethodCall)? nativeHandler;
        final keepAlive = SyncTransferKeepAlive(
          isAndroid: () => false,
          isIOS: () => true,
          start: () async => starts++,
          stop: () async => stops++,
          installNativeHandler: (handler) => nativeHandler = handler,
        );

        final releaseExpiredFirst = await keepAlive.acquireScoped();
        final releaseExpiredSecond = await keepAlive.acquireScoped();
        expect(starts, 1);
        expect(keepAlive.refCount, 2);

        await nativeHandler!(MethodCall('expired', {'reason': reason}));
        expect(keepAlive.refCount, 0);

        final releaseCurrent = await keepAlive.acquireScoped();
        expect(starts, 2, reason: 'the old native task no longer backs a Dart ref');
        await releaseExpiredFirst();
        await releaseExpiredSecond();
        expect(keepAlive.refCount, 1);
        await releaseCurrent();
        expect(stops, 1);
      });
    }
  });
}
