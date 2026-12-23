import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/home/home_deep_links.dart';

void main() {
  test(
    'trial reminder deep link keeps the exact trial end for the authenticated preview',
    () {
      final link = HomeDeepLink.parse(
        '/settings/trial-ending?trial_end=1798160400',
      );

      expect(link?.alias, 'settings');
      expect(link?.id, 'trial-ending');
      expect(link?.query['trial_end'], '1798160400');
    },
  );

  test(
    'trial reminder deep links with unrelated query data remain read-only route data',
    () {
      final link = HomeDeepLink.parse('/settings/trial-ending?trial_end=stale');

      expect(link?.query['trial_end'], 'stale');
      expect(int.tryParse(link?.query['trial_end'] ?? ''), isNull);
    },
  );
}
