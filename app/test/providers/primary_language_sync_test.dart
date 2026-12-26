import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/developer_webhook_auth_fixture.dart';

class _TestEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.example.com/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

http.Response _accepted() => http.Response('{"status":"ok","single_language_mode":true}', 200);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final prefs = SharedPreferencesUtil();
  late DeveloperWebhookAuthFixture auth;
  late UserProvider user;

  setUpAll(() {
    Env.init(_TestEnv());
    PlatformManager.initializeForLocalHarness();
  });

  setUp(() async {
    auth = DeveloperWebhookAuthFixture();
    SharedPreferences.setMockInitialValues({'uid': auth.uid!});
    await SharedPreferencesUtil.init();
    user = UserProvider();
    addTearDown(user.dispose);
  });

  HomeProvider makeHome(Future<http.Response> Function(String) respond) {
    final home = HomeProvider(
      languageExecution: ApiExecutionSeams(
        auth: auth.service,
        headers: (_) async => {},
        transport: (request) async {
          expect(request.method, 'PATCH');
          expect(Uri.parse(request.url).path, '/v1/users/language');
          return respond(jsonDecode(request.body)['language'] as String);
        },
      ),
    );
    addTearDown(home.dispose);
    return home;
  }

  test('a fresh provider retries a saved choice and removes it only after acknowledgement', () async {
    final calls = <String>[];
    final offline = makeHome((language) async {
      calls.add(language);
      return http.Response('{}', 503);
    });
    expect(await offline.saveOnboardingPrimaryLanguage('ja', userProvider: user), isTrue);
    // Let the automatic attempt finish before simulating a new process.
    await Future<void>.delayed(Duration.zero);
    expect(calls, ['ja']);
    expect(prefs.pendingPrimaryLanguage, 'ja');
    expect(prefs.userPrimaryLanguage, 'ja');
    expect(prefs.hasSetPrimaryLanguage, isTrue);

    final restarted = makeHome((language) async {
      calls.add(language);
      return _accepted();
    });
    await Future.wait([restarted.syncPendingPrimaryLanguage(user), restarted.syncPendingPrimaryLanguage(user)]);

    expect(calls, ['ja', 'ja']);
    expect(prefs.pendingPrimaryLanguage, isEmpty);
    expect(user.singleLanguageMode, isTrue);
    expect(prefs.cachedSingleLanguageMode, isTrue);
  });

  test('an older acknowledgement leaves the newer choice pending', () async {
    final firstRequest = Completer<void>();
    final firstResponse = Completer<http.Response>();
    final calls = <String>[];
    final home = makeHome((language) async {
      calls.add(language);
      if (language == 'ja') {
        firstRequest.complete();
        return firstResponse.future;
      }
      return http.Response('{}', 503);
    });

    expect(await home.saveOnboardingPrimaryLanguage('ja', userProvider: user), isTrue);
    await firstRequest.future;
    expect(await home.saveOnboardingPrimaryLanguage('es', userProvider: user), isTrue);
    expect(prefs.userPrimaryLanguage, 'es');
    firstResponse.complete(_accepted());
    await Future<void>.delayed(Duration.zero);

    expect(calls, ['ja', 'es']);
    expect(prefs.pendingPrimaryLanguage, 'es');
    expect(user.singleLanguageMode, isFalse);
  });

  test('a late Home language read leaves the pending local choice intact', () async {
    final serverLanguage = Completer<String>();
    final home = makeHome((_) async => http.Response('{}', 503));
    final restore = home.setupUserPrimaryLanguage(fetchPrimaryLanguage: () => serverLanguage.future);
    expect(await home.saveOnboardingPrimaryLanguage('ja', userProvider: user), isTrue);

    serverLanguage.complete('es');
    await restore;
    await Future<void>.delayed(Duration.zero);

    expect(home.userPrimaryLanguage, 'ja');
    expect(prefs.userPrimaryLanguage, 'ja');
    expect(prefs.pendingPrimaryLanguage, 'ja');
  });

  test('Settings keeps the saved choice on failure and supersedes pending work on success', () async {
    prefs.userPrimaryLanguage = 'ja';
    prefs.hasSetPrimaryLanguage = true;
    await prefs.queuePrimaryLanguage('ja');
    var serverOnline = false;
    final home = makeHome((_) async => serverOnline ? _accepted() : http.Response('{}', 503));

    expect(await home.updateUserPrimaryLanguage('es', userProvider: user), isFalse);
    expect(prefs.userPrimaryLanguage, 'ja');
    expect(prefs.pendingPrimaryLanguage, 'ja');
    expect(home.userPrimaryLanguage, 'ja');

    serverOnline = true;
    expect(await home.updateUserPrimaryLanguage('es', userProvider: user), isTrue);
    expect(prefs.userPrimaryLanguage, 'es');
    expect(prefs.pendingPrimaryLanguage, isEmpty);
    expect(user.singleLanguageMode, isTrue);
  });
}
