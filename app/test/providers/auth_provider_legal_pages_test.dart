import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:url_launcher_platform_interface/link.dart';
import 'package:url_launcher_platform_interface/url_launcher_platform_interface.dart';

import 'package:omi/providers/auth_provider.dart';

class _Launcher extends UrlLauncherPlatform {
  final launched = <(String, PreferredLaunchMode)>[];

  @override
  LinkDelegate? get linkDelegate => null;

  @override
  Future<bool> launchUrl(String url, LaunchOptions options) async {
    launched.add((url, options.mode));
    return true;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  for (final (platform, mode) in [
    (TargetPlatform.iOS, PreferredLaunchMode.externalApplication),
    (TargetPlatform.android, PreferredLaunchMode.inAppBrowserView),
  ]) {
    test('Terms and Privacy open with ${mode.name} on ${platform.name}', () async {
      final launcher = _Launcher();
      final previous = UrlLauncherPlatform.instance;
      UrlLauncherPlatform.instance = launcher;
      debugDefaultTargetPlatformOverride = platform;
      addTearDown(() {
        UrlLauncherPlatform.instance = previous;
        debugDefaultTargetPlatformOverride = null;
      });

      final auth = AuthenticationProvider(initializeListeners: false);
      auth.openTermsOfService();
      auth.openPrivacyPolicy();
      await pumpEventQueue();

      expect(launcher.launched, [
        ('https://www.omi.me/pages/terms-of-service', mode),
        ('https://www.omi.me/pages/privacy', mode),
      ]);
    });
  }
}
