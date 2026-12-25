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
import 'package:omi/utils/platform/platform_manager.dart';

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
  var responseStatus = 200;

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
    PlatformManager.initializeForLocalHarness();
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
    responseBody = '{not json';
    responseStatus = 200;
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      request.response.statusCode = responseStatus;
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

  test('a failed read keeps the verified numbers; only a real answer replaces them', () async {
    responseBody =
        '{"numbers":[{"id":"n1","phone_number":"+15550100","verified_at":"2026-01-01T00:00:00Z","is_primary":true}]}';
    final provider = PhoneCallProvider.forTesting();
    addTearDown(provider.dispose);
    await provider.loadVerifiedNumbers();
    expect(provider.verifiedNumbers, hasLength(1));

    responseStatus = 503;
    await provider.loadVerifiedNumbers();
    expect(provider.verifiedNumbers, hasLength(1));
    expect(provider.numbersLoadFailed, isTrue);

    responseStatus = 200;
    responseBody = '{"numbers":[]}';
    await provider.loadVerifiedNumbers();
    expect(provider.verifiedNumbers, isEmpty);
    expect(provider.numbersLoadFailed, isFalse);
  });

  test('a first read that fails is not an account without numbers', () async {
    responseStatus = 503;
    final provider = PhoneCallProvider.forTesting();
    addTearDown(provider.dispose);
    await provider.loadVerifiedNumbers();
    expect(provider.numbersLoaded, isFalse);
    expect(provider.numbersLoadFailed, isTrue);

    // Phone calls are off for this account: the introduction still explains them.
    responseStatus = 403;
    await provider.loadVerifiedNumbers();
    expect(provider.numbersLoaded, isTrue);
    expect(provider.verifiedNumbers, isEmpty);
  });
}
