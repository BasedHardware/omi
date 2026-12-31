import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';

import '../helpers/developer_webhook_auth_fixture.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('failed onboarding restore resolves without throwing', () async {
    // With no Env.init, the server lookup throws before any network call.
    // AuthService swallows that failure, so restore_onboarding rarely trips
    // the boot circuit breaker even when the restore itself fails.
    expect(() => Env.apiBaseUrl, throwsA(isA<Error>()));
    await expectLater(AuthService.instance.restoreOnboardingState(), completion(isFalse));
  });

  test('sign-in restores a pending language after session expiry even with the server unavailable', () async {
    final auth = DeveloperWebhookAuthFixture();
    SharedPreferences.setMockInitialValues({'uid': auth.uid!});
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil();
    await prefs.queuePrimaryLanguage('ja');
    await prefs.savePrimaryLanguage('ja');

    prefs.clearUserDisplayCache();
    expect(prefs.hasSetPrimaryLanguage, isFalse);
    prefs.uid = auth.uid!;

    AuthService.installLocalHarnessTokenGateway(auth);
    await AuthService.instance.restoreOnboardingState();

    expect(prefs.userPrimaryLanguage, 'ja');
    expect(prefs.hasSetPrimaryLanguage, isTrue);
    expect(prefs.pendingPrimaryLanguage, 'ja');
  });
}
