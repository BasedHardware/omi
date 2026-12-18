import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/env/env.dart';
import 'package:omi/flavors.dart';
import 'package:omi/services/notifications/klaviyo_push_service.dart';

class _FakeKlaviyoSdkAdapter implements KlaviyoSdkAdapter {
  final List<String> calls = <String>[];
  bool failInitialize = false;
  bool failSetPushToken = false;
  Completer<void>? initializeGate;

  @override
  Future<void> setLoggingEnabled(bool enabled) async {
    calls.add('setLoggingEnabled($enabled)');
  }

  @override
  Future<void> initialize(String apiKey) async {
    calls.add('initialize($apiKey)');
    if (initializeGate != null) await initializeGate!.future;
    if (failInitialize) throw StateError('init boom');
  }

  @override
  Future<void> setProfile({
    required String externalId,
    String? email,
    String? firstName,
    String? lastName,
  }) async {
    calls.add('setProfile($externalId,$email,$firstName,$lastName)');
  }

  @override
  Future<void> setPushToken(String token) async {
    calls.add('setPushToken($token)');
    if (failSetPushToken) throw StateError('token boom');
  }

  @override
  Future<void> resetProfile() async {
    calls.add('resetProfile()');
  }
}

void main() {
  group('Env.klaviyoPublicApiKey', () {
    tearDown(() {
      F.env = Environment.dev;
    });

    test('is populated for prod flavor and null for dev flavor', () {
      F.env = Environment.dev;
      expect(Env.klaviyoPublicApiKey, isNull);

      F.env = Environment.prod;
      expect(Env.klaviyoPublicApiKey, 'UF3yF8');
    });
  });

  group('KlaviyoPushService', () {
    test('stays disabled when API key is missing, non-mobile, or physical qualification is active', () async {
      final adapter = _FakeKlaviyoSdkAdapter();

      final noKey = KlaviyoPushService.forTesting(adapter: adapter, apiKeyProvider: () => '');
      expect(noKey.isEnabled, isFalse);
      await noKey.initialize();
      await noKey.syncIdentityAndPushToken(uid: 'u1', email: 'a@b.com', pushToken: 'tok1');

      final desktop = KlaviyoPushService.forTesting(adapter: adapter, isMobilePlatform: () => false);
      expect(desktop.isEnabled, isFalse);
      await desktop.initialize();

      final physQual = KlaviyoPushService.forTesting(
        adapter: adapter,
        isPhysicalQualificationEnabled: () => true,
      );
      expect(physQual.isEnabled, isFalse);
      await physQual.initialize();

      expect(adapter.calls, isEmpty);
    });

    test('initializes once, identifies profile with split name, and deduplicates token writes', () async {
      final adapter = _FakeKlaviyoSdkAdapter();
      final service = KlaviyoPushService.forTesting(adapter: adapter);

      await service.initialize();
      await service.initialize();
      expect(service.isInitialized, isTrue);

      await service.syncIdentityAndPushToken(
        uid: 'uid-1',
        email: 'david@omi.me',
        name: 'David Zhang',
        pushToken: 'deadbeef01',
      );
      // Repeated sync with same identity + token should be a no-op.
      await service.syncIdentityAndPushToken(
        uid: 'uid-1',
        email: 'david@omi.me',
        name: 'David Zhang',
        pushToken: 'deadbeef01',
      );
      // Token rotation updates only the push token.
      await service.syncIdentityAndPushToken(
        uid: 'uid-1',
        email: 'david@omi.me',
        name: 'David Zhang',
        pushToken: 'deadbeef02',
      );

      expect(adapter.calls, [
        'setLoggingEnabled(true)',
        'initialize(UF3yF8)',
        'setProfile(uid-1,david@omi.me,David,Zhang)',
        'setPushToken(deadbeef01)',
        'setPushToken(deadbeef02)',
      ]);
    });

    test('resets Klaviyo profile on account switch and explicit sign-out', () async {
      final adapter = _FakeKlaviyoSdkAdapter();
      final service = KlaviyoPushService.forTesting(adapter: adapter);

      await service.syncIdentityAndPushToken(
        uid: 'uid-1',
        email: 'one@omi.me',
        name: 'Alice',
        pushToken: 'tok-a',
      );
      await service.syncIdentityAndPushToken(
        uid: 'uid-2',
        email: 'two@omi.me',
        name: 'Bob',
        pushToken: 'tok-a',
      );
      await service.resetProfile();
      // Signing back into uid-2 after reset re-identifies and re-registers token.
      await service.syncIdentityAndPushToken(
        uid: 'uid-2',
        email: 'two@omi.me',
        name: 'Bob',
        pushToken: 'tok-a',
      );

      expect(adapter.calls, [
        'setLoggingEnabled(true)',
        'initialize(UF3yF8)',
        'setProfile(uid-1,one@omi.me,Alice,null)',
        'setPushToken(tok-a)',
        'resetProfile()',
        'setProfile(uid-2,two@omi.me,Bob,null)',
        'setPushToken(tok-a)',
        'resetProfile()',
        'setProfile(uid-2,two@omi.me,Bob,null)',
        'setPushToken(tok-a)',
      ]);
    });

    test('swallows SDK failures without throwing and retries initialization next time', () async {
      final adapter = _FakeKlaviyoSdkAdapter()..failInitialize = true;
      final service = KlaviyoPushService.forTesting(adapter: adapter);

      await service.syncIdentityAndPushToken(uid: 'uid-1', pushToken: 'tok-1');
      expect(service.isInitialized, isFalse);

      adapter.failInitialize = false;
      adapter.failSetPushToken = true;
      await service.syncIdentityAndPushToken(uid: 'uid-1', pushToken: 'tok-1');
      expect(service.isInitialized, isTrue);

      adapter.failSetPushToken = false;
      await service.syncIdentityAndPushToken(uid: 'uid-1', pushToken: 'tok-1');
      expect(adapter.calls.last, 'setPushToken(tok-1)');
    });

    test('a session reset during initialization revokes the in-flight sync for the old account', () async {
      final adapter = _FakeKlaviyoSdkAdapter()..initializeGate = Completer<void>();
      final service = KlaviyoPushService.forTesting(adapter: adapter);

      final sync = service.syncIdentityAndPushToken(
        uid: 'uid-1',
        email: 'one@omi.me',
        name: 'Alice',
        pushToken: 'tok-a',
      );
      await Future<void>.delayed(Duration.zero);
      final reset = service.resetProfile();
      adapter.initializeGate!.complete();
      await Future.wait<void>([sync, reset]);

      // The old account's profile and token must never be written after reset.
      expect(adapter.calls, [
        'setLoggingEnabled(true)',
        'initialize(UF3yF8)',
        'resetProfile()',
      ]);
    });

    test('a failed SDK write is retried without waiting for a token rotation', () async {
      final adapter = _FakeKlaviyoSdkAdapter()..failSetPushToken = true;
      final service = KlaviyoPushService.forTesting(
        adapter: adapter,
        retryDelays: const [Duration(milliseconds: 1)],
      );

      await service.syncIdentityAndPushToken(uid: 'uid-1', pushToken: 'tok-1');
      adapter.failSetPushToken = false;
      await Future<void>.delayed(const Duration(milliseconds: 50));

      expect(adapter.calls.where((c) => c == 'setPushToken(tok-1)').length, 2);
      expect(adapter.calls.last, 'setPushToken(tok-1)');
    });
  });
}
