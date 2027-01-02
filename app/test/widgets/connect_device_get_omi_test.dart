import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../spine/c7_registry_test.dart' show RecordingAdapter;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  for (final (source, click, campaign) in [
    (GetOmiDeviceClickedSource.connectDevice, 'connect_device', 'omi_connect_device'),
    (GetOmiDeviceClickedSource.authScreen, 'auth_screen', 'auth_screen'),
  ]) {
    test('Get Omi from $click emits one click and opens the attributed store', () async {
      final analytics = RecordingAdapter();
      AnalyticsManager.configure(analytics);
      await AnalyticsManager.init();
      final launched = <Uri>[];

      await openOmiStore(
        source: source,
        launcher: (url) async {
          launched.add(url);
          return true;
        },
      );
      await AnalyticsManager.flushPending(force: true);

      expect(analytics.events.map((e) => (e.$1, e.$2['source'])), [('Get Omi Device Clicked', click)]);
      expect(launched.single.origin, 'https://www.omi.me');
      expect(launched.single.path, '/');
      expect(launched.single.queryParameters, {
        '_ref': campaign,
        'utm_source': 'omi_app',
        'utm_medium': 'in_app',
        'utm_campaign': campaign,
      });
    });
  }
}
