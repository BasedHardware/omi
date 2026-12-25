import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

const _launcher = MethodChannel('plugins.flutter.io/url_launcher');
const _links = EventChannel('com.llfbandit.app_links/events');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('native Google sign-in shows the account picker', () {
    for (final clearFails in [false, true]) {
      test('clears the cached Google account before signIn${clearFails ? ' even when the clear throws' : ''}',
          () async {
        final order = <String>[];
        final service = AuthService.forTesting(
          tokenGateway: _Gateway(order),
          signOutOfGoogle: () async {
            order.add('google-sign-out');
            if (clearFails) throw PlatformException(code: 'sign_out_failed');
          },
          signInWithGoogle: () async {
            order.add('google-sign-in');
            return null;
          },
        );

        expect(await service.signInWithGoogleMobile(), isNull);
        expect(order, ['google-sign-out', 'google-sign-in']);
      });
    }
  });

  group('sign-out clears the Google Sign-In session', () {
    for (final clearFails in [false, true]) {
      for (final path in ['manual', 'switch', 'expiry']) {
        test('$path${clearFails ? ' still signs out of Firebase when the Google clear throws' : ''}', () async {
          final order = <String>[];
          final gateway = _Gateway(order);
          final service = AuthService.forTesting(
            tokenGateway: gateway,
            signOutOfGoogle: () async {
              order.add('google-sign-out');
              if (clearFails) throw PlatformException(code: 'sign_out_failed');
            },
          );

          final Future<void> operation = switch (path) {
            'manual' => service.signOut(),
            'switch' => service.signOutForAccountSwitch(),
            _ => service.expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken)),
          };
          await operation.timeout(const Duration(seconds: 1));

          expect(gateway.signOutCalls, 1);
          expect(order, ['firebase', 'google-sign-out']);
        });
      }
    }
  });

  group('browser OAuth sign-in', () {
    setUpAll(() => Env.init(_BrowserEnvironment()));

    for (final provider in ['google', 'apple']) {
      test('$provider ${provider == 'google' ? 'requests' : 'does not request'} select_account', () async {
        Env.overrideApiBaseUrl('http://127.0.0.1:9471/');
        addTearDown(Env.clearApiBaseUrlOverrideForTesting);
        final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
        final launched = Completer<Uri>();
        messenger.setMockMethodCallHandler(_launcher, (call) async {
          launched.complete(Uri.parse(call.arguments['url'] as String));
          return true;
        });
        messenger.setMockStreamHandler(_links, MockStreamHandler.inline(onListen: (_, __) {}));
        addTearDown(() {
          messenger.setMockMethodCallHandler(_launcher, null);
          messenger.setMockStreamHandler(_links, null);
        });

        final service = AuthService.forTesting(tokenGateway: _Gateway(<String>[]));
        // The browser never returns; only the authorize URL the flow launches matters here.
        unawaited(service.authenticateWithProvider(provider));

        final query = (await launched.future.timeout(const Duration(seconds: 5))).queryParameters;
        expect(query['provider'], provider);
        expect(query['select_account'], provider == 'google' ? 'true' : null);
      });
    }
  });
}

final class _Gateway implements AuthTokenGateway {
  _Gateway(this.order);

  final List<String> order;
  int signOutCalls = 0;

  @override
  AuthUserSnapshot? get currentUser => null;

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {
    signOutCalls++;
    order.add('firebase');
  }
}

class _BrowserEnvironment implements EnvFields {
  @override
  bool get useWebAuth => true;

  @override
  bool get useAuthCustomToken => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
