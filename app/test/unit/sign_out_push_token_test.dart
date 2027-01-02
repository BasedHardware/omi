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
      readToken: () async => 'token-a',
      deleteOnServer: (_) => Completer<bool>().future,
      deleteOnDevice: () async => deviceDeleted = true,
      timeout: const Duration(milliseconds: 10),
    );
    await unregisterPushTokenForSignOut(
      readToken: () async => throw StateError('no Firebase'),
      deleteOnDevice: () async => throw StateError('offline'),
    );

    expect(deviceDeleted, isTrue);
  });
}
