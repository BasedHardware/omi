import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/phone_calls.dart' as api;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/phone_call_provider.dart';

/// A failure while starting a call or a verification must release the provider: a throw or a
/// malformed 200 used to leave the call stuck in `connecting` (every later dial said a call was in
/// progress) or verification loading forever.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const permissionChannel = MethodChannel('flutter.baseflow.com/permissions/methods');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  late HttpServer server;
  HttpOverrides? previousOverrides;
  var responseBody = '{not json';

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
    responseBody = '{not json';
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      request.response.statusCode = 200;
      request.response.headers.contentType = ContentType.json;
      request.response.write(responseBody);
      await request.response.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });

  tearDown(() async {
    messenger.setMockMethodCallHandler(permissionChannel, null);
    Env.clearApiBaseUrlOverrideForTesting();
    HttpOverrides.global = previousOverrides;
    await server.close(force: true);
  });

  group('malformed 200 bodies are failures, not throws', () {
    for (final body in ['{not json', '[]', '{"unexpected": true}']) {
      test('body $body', () async {
        responseBody = body;
        expect(await api.verifyPhoneNumber('+15550100'), isNull);
        expect(await api.checkPhoneVerification('+15550100'), isNull);
        final token = await api.getPhoneCallToken();
        expect(token.token, isNull);
      });
    }
  });

  test('startVerification on a malformed response clears loading and reports the failure', () async {
    final provider = PhoneCallProvider.forTesting();
    addTearDown(provider.dispose);

    expect(await provider.startVerification('+15550100'), isFalse);
    expect(provider.isLoading, isFalse);
    expect(provider.error, 'Failed to start verification');
  });

  test('a throw during startCall returns to idle so the next dial is not refused', () async {
    messenger.setMockMethodCallHandler(permissionChannel, (call) async {
      throw PlatformException(code: 'boom');
    });
    final provider = PhoneCallProvider.forTesting();
    addTearDown(provider.dispose);

    expect(await provider.startCall('+15550100'), isFalse);
    expect(provider.callState, PhoneCallState.idle);
    expect(provider.error, 'Failed to start call');

    // The next attempt reaches the permission step again instead of "already in progress".
    expect(await provider.startCall('+15550100'), isFalse);
    expect(provider.error, isNot('A call is already in progress'));
    expect(provider.callState, PhoneCallState.idle);
  });
}
