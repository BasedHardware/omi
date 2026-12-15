import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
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

void main() {
  setUpAll(() {
    Env.init(_TestEnv());
    PlatformManager.initializeForLocalHarness();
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
}
