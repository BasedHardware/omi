import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/settings/sign_out.dart';

void main() {
  test('sign-out unregisters the token on the server, then deletes it on the device', () async {
    final calls = <String>[];

    await unregisterPushTokenForSignOut(
      stopRegistration: () => calls.add('stop'),
      readToken: () async => 'token-a',
      deleteOnServer: (token) async {
        calls.add('server $token');
        return true;
      },
      deleteOnDevice: () async => calls.add('device'),
    );

    expect(calls, ['stop', 'server token-a', 'device']);
  });

  test('a server that never answers or a failing SDK does not block sign-out', () async {
    var deviceDeleted = false;

    await unregisterPushTokenForSignOut(
      stopRegistration: () => throw StateError('stop failed'),
      readToken: () async => 'token-a',
      deleteOnServer: (_) => Completer<bool>().future,
      deleteOnDevice: () async => deviceDeleted = true,
      timeout: const Duration(milliseconds: 10),
    );
    await unregisterPushTokenForSignOut(
      stopRegistration: () {},
      readToken: () async => throw StateError('no Firebase'),
      deleteOnDevice: () async => throw StateError('offline'),
    );

    expect(deviceDeleted, isTrue);
  });

  test('stopRegistration runs synchronously and hanging device delete does not stall sign-out', () async {
    var stoppedSynchronously = false;
    var deviceDeleteStarted = false;
    final serverCompleter = Completer<bool>();

    final future = unregisterPushTokenForSignOut(
      stopRegistration: () => stoppedSynchronously = true,
      readToken: () async => 'token-a',
      deleteOnServer: (_) => serverCompleter.future,
      deleteOnDevice: () {
        deviceDeleteStarted = true;
        return Completer<void>().future;
      },
      timeout: const Duration(milliseconds: 50),
    );

    expect(stoppedSynchronously, isTrue);
    serverCompleter.complete(true);
    await future.timeout(const Duration(milliseconds: 40));
    expect(deviceDeleteStarted, isTrue);
  });

  test('readToken and deleteOnServer share one combined deadline while device delete hangs', () async {
    var deviceDeleteStarted = false;
    final stopwatch = Stopwatch()..start();

    await unregisterPushTokenForSignOut(
      stopRegistration: () {},
      readToken: () async {
        await Future<void>.delayed(const Duration(milliseconds: 30));
        return 'token-a';
      },
      deleteOnServer: (_) => Completer<bool>().future,
      deleteOnDevice: () {
        deviceDeleteStarted = true;
        return Completer<void>().future;
      },
      timeout: const Duration(milliseconds: 60),
    );

    stopwatch.stop();
    expect(deviceDeleteStarted, isTrue);
    expect(stopwatch.elapsedMilliseconds, lessThan(150));
  });

  test('a late readToken completion after timeout does not call deleteOnServer', () async {
    final tokenCompleter = Completer<String?>();
    var serverCalled = false;
    var deviceDeleteCalls = 0;

    await unregisterPushTokenForSignOut(
      stopRegistration: () {},
      readToken: () => tokenCompleter.future,
      deleteOnServer: (_) async {
        serverCalled = true;
        return true;
      },
      deleteOnDevice: () async => deviceDeleteCalls++,
      timeout: const Duration(milliseconds: 10),
    );

    tokenCompleter.complete('late-token');
    await Future<void>.delayed(Duration.zero);
    expect(serverCalled, isFalse);
    expect(deviceDeleteCalls, 1);
  });
}
