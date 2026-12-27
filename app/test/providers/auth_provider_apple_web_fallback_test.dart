import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:sign_in_with_apple/sign_in_with_apple.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/auth_service.dart';

import '../support/crashlytics_recorder.dart';

/// iOS refusing the native Apple sheet (error 1000) is followed by one web Apple attempt.
class _Credential implements UserCredential {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Apple extends AuthenticationProvider {
  _Apple(this.code, this.web) : super(initializeListeners: false);

  final AuthorizationErrorCode code;
  final Future<UserCredential?> Function(ProviderLinkAuthorization) web;
  int webAttempts = 0;
  int signIns = 0;

  @override
  bool get appleUsesNativeSheet => true;

  @override
  bool get hasFirebaseUser => true;

  @override
  Future<UserCredential?> requestAppleCredential() async =>
      throw SignInWithAppleAuthorizationException(code: code, message: '');

  @override
  Future<UserCredential?> requestAppleWebCredential(ProviderLinkAuthorization authorization) {
    webAttempts++;
    return web(authorization);
  }

  @override
  Future<UserCredential?> requestGoogleCredential() async => null;

  @override
  Future<void> completeSignIn(
    Function() onSignIn, {
    required UserCredential credential,
    required String authProvider,
  }) async {
    signIns++;
    onSignIn();
  }
}

Widget _app() => MaterialApp(
      navigatorKey: globalNavigatorKey,
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      supportedLocales: AppLocalizations.supportedLocales,
      home: const Scaffold(body: SizedBox()),
    );

const _todaysError = "Sign in with Apple didn't work. Try again or continue with Google.";

void main() {
  setUpAll(() async => installCrashlyticsRecorder());

  Future<_Apple> tap(
    WidgetTester tester,
    AuthorizationErrorCode code,
    Future<UserCredential?> Function(ProviderLinkAuthorization) web,
  ) async {
    await tester.pumpWidget(_app());
    final provider = _Apple(code, web);
    addTearDown(provider.dispose);
    unawaited(provider.onAppleSignIn(() {}));
    await tester.pumpAndSettle();
    return provider;
  }

  Future<void> letToastClose(WidgetTester tester) async {
    await tester.pump(const Duration(seconds: 9));
    await tester.pumpAndSettle();
  }

  testWidgets('error 1000 tries the web page once and signs in once', (tester) async {
    final provider = await tap(tester, AuthorizationErrorCode.unknown, (_) async => _Credential());
    expect(provider.webAttempts, 1);
    expect(provider.signIns, 1);
    expect(provider.loading, isFalse);
    expect(find.byType(SnackBar), findsNothing);
  });

  testWidgets('a cancel never opens the web page', (tester) async {
    final provider = await tap(tester, AuthorizationErrorCode.canceled, (_) async => _Credential());
    expect(provider.webAttempts, 0);
    expect(provider.signIns, 0);
    expect(find.byType(SnackBar), findsNothing);
  });

  testWidgets('a failed web attempt shows the same error as before, with no retry', (tester) async {
    final provider = await tap(tester, AuthorizationErrorCode.unknown, (_) async => null);
    expect(provider.webAttempts, 1);
    expect(provider.signIns, 0);
    expect(provider.loading, isFalse);
    expect(find.text(_todaysError), findsOneWidget);
    await letToastClose(tester);
  });

  testWidgets('while the web page is open the buttons work, and a new tap abandons it', (tester) async {
    final page = Completer<UserCredential?>();
    late ProviderLinkAuthorization first;
    final provider = await tap(tester, AuthorizationErrorCode.unknown, (authorization) {
      first = authorization;
      return page.future;
    });
    expect(provider.loading, isFalse);

    await provider.onGoogleSignIn(() {});
    expect(first.canCancel, isFalse);
    page.complete(_Credential());
    await tester.pumpAndSettle();
    expect(provider.signIns, 0);
    expect(find.text(_todaysError), findsNothing);
  });
}
