import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/core/primary_language_sync.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/developer_webhook_auth_fixture.dart';
import '../helpers/render_shells.dart';

class _TestEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.example.com/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _AuthProvider extends AuthenticationProvider {
  _AuthProvider({required this.signedIn}) : super(initializeListeners: false);

  bool signedIn;

  @override
  bool isSignedIn() => signedIn;

  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) async =>
      const ApiSuccess(AccountDeletionStatus());

  void signIn(String uid) {
    SharedPreferencesUtil().uid = uid;
    signedIn = true;
    notifyListeners();
  }
}

void main() {
  setUpAll(() {
    Env.init(_TestEnv());
    PlatformManager.initializeForLocalHarness();
  });

  testWidgets('a US phone defaults to base English before any regional preference', (tester) async {
    tester.platformDispatcher.localeTestValue = const Locale('en', 'US');
    addTearDown(tester.platformDispatcher.clearLocaleTestValue);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final home = HomeProvider();
    addTearDown(home.dispose);
    await pumpOnboardingShell(
      tester,
      PrimaryLanguageWidget(goNext: () {}),
      providers: [ChangeNotifierProvider<HomeProvider>.value(value: home)],
    );
    await tester.pumpAndSettle();
    expect(find.text('English'), findsOneWidget);
    expect(find.text('English (US)'), findsNothing);
  });

  testWidgets('a Japanese iPhone selects Japanese and the native name finds it in the full list', (tester) async {
    tester.platformDispatcher.localeTestValue = const Locale('ja', 'JP');
    addTearDown(tester.platformDispatcher.clearLocaleTestValue);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final home = HomeProvider();
    addTearDown(home.dispose);
    await pumpOnboardingShell(
      tester,
      PrimaryLanguageWidget(goNext: () {}),
      providers: [ChangeNotifierProvider<HomeProvider>.value(value: home)],
    );
    await tester.pumpAndSettle();
    expect(find.text('Japanese'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.keyboard_arrow_down));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(EditableText), '日本語');
    await tester.pumpAndSettle();
    expect(find.widgetWithText(ListTile, 'Japanese'), findsOneWidget);
  });

  for (final timesOut in [false, true]) {
    testWidgets('onboarding continues before the language PATCH ${timesOut ? 'times out' : 'returns 503'}',
        (tester) async {
      final auth = DeveloperWebhookAuthFixture();
      SharedPreferences.setMockInitialValues({'uid': auth.uid!});
      await SharedPreferencesUtil.init();
      final prefs = SharedPreferencesUtil();
      final response = Completer<http.Response>();
      final requests = <ApiRequest>[];
      final home = HomeProvider(
        languageExecution: ApiExecutionSeams(
          auth: auth.service,
          headers: (_) async => {},
          transport: (request) {
            expect(prefs.hasSetPrimaryLanguage, isTrue);
            expect(jsonDecode(request.body)['language'], prefs.userPrimaryLanguage);
            expect(prefs.pendingPrimaryLanguage, prefs.userPrimaryLanguage);
            requests.add(request);
            return response.future;
          },
        ),
      );
      final user = UserProvider();
      addTearDown(home.dispose);
      addTearDown(user.dispose);
      var advances = 0;

      await pumpOnboardingShell(
        tester,
        PrimaryLanguageWidget(goNext: () => advances++),
        providers: [
          ChangeNotifierProvider<HomeProvider>.value(value: home),
          ChangeNotifierProvider<UserProvider>.value(value: user),
        ],
      );
      await tester.tap(find.byIcon(Icons.keyboard_arrow_down));
      await tester.pumpAndSettle();
      await tester.tap(find.text('English').last);
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('onboarding_language_continue')));
      await tester.pump();

      expect(requests.single.method, 'PATCH');
      expect(advances, 1);
      expect(prefs.userPrimaryLanguage, 'en');
      if (timesOut) {
        response.completeError(TimeoutException('synthetic language timeout'));
      } else {
        response.complete(http.Response('{}', 503));
      }
      await tester.pumpAndSettle();

      expect(prefs.pendingPrimaryLanguage, 'en');
      expect(find.text('Failed to set language'), findsNothing);
      expect(advances, 1);
    });
  }

  for (final retryOnResume in [true, false]) {
    testWidgets('pending language retries during onboarding on ${retryOnResume ? 'resume' : 'same-process sign-in'}',
        (tester) async {
      final session = DeveloperWebhookAuthFixture();
      final uid = session.uid!;
      SharedPreferences.setMockInitialValues({'uid': uid});
      await SharedPreferencesUtil.init();
      final prefs = SharedPreferencesUtil();
      await prefs.queuePrimaryLanguage('ja');
      if (retryOnResume) {
        await prefs.savePrimaryLanguage('ja');
      } else {
        prefs.clearUserDisplayCache();
      }

      final auth = _AuthProvider(signedIn: retryOnResume);
      var online = false;
      final requests = <String>[];
      final home = HomeProvider(
        languageExecution: ApiExecutionSeams(
          auth: session.service,
          headers: (_) async => {},
          transport: (request) async {
            requests.add(jsonDecode(request.body)['language'] as String);
            return online
                ? http.Response('{"status":"ok","single_language_mode":true}', 200)
                : http.Response('{}', 503);
          },
        ),
      );
      final user = UserProvider();
      addTearDown(auth.dispose);
      addTearDown(home.dispose);
      addTearDown(user.dispose);

      await tester.pumpWidget(
        MultiProvider(
          providers: [
            ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
            ChangeNotifierProvider<HomeProvider>.value(value: home),
            ChangeNotifierProvider<UserProvider>.value(value: user),
          ],
          child: const PrimaryLanguageSync(child: MaterialApp(home: Text('Pairing'))),
        ),
      );
      await tester.pumpAndSettle();
      expect(requests, retryOnResume ? ['ja'] : isEmpty);

      online = true;
      if (retryOnResume) {
        for (final state in [
          AppLifecycleState.inactive,
          AppLifecycleState.hidden,
          AppLifecycleState.paused,
          AppLifecycleState.hidden,
          AppLifecycleState.inactive,
          AppLifecycleState.resumed,
        ]) {
          tester.binding.handleAppLifecycleStateChanged(state);
        }
      } else {
        auth.signIn(uid);
      }
      await tester.pumpAndSettle();

      expect(find.text('Pairing'), findsOneWidget);
      expect(requests, retryOnResume ? ['ja', 'ja'] : ['ja']);
      expect(prefs.pendingPrimaryLanguage, isEmpty);
      expect(prefs.userPrimaryLanguage, 'ja');
      expect(home.hasSetPrimaryLanguage, isTrue);
      expect(user.singleLanguageMode, isTrue);
    });
  }
}
