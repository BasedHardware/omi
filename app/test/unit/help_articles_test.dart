import 'package:flutter_test/flutter_test.dart';

import 'package:omi/utils/help_articles.dart';

/// Device settings' "how to charge" opens one help-center article per device family, in Intercom or,
/// without it, in the browser. Both read the same article, so the two can never disagree.
void main() {
  test('each device family gets its charging article', () {
    expect(HelpArticle.charging('Omi DevKit 2'), HelpArticle.chargeDevKit2);
    expect(HelpArticle.charging('Omi'), HelpArticle.chargeOmi);
    expect(HelpArticle.charging('Omi 1A2B'), HelpArticle.chargeOmi);
    expect(HelpArticle.charging('Friend'), HelpArticle.chargeDevice);
    expect(HelpArticle.charging('DevKit1'), HelpArticle.chargeDevice);
  });

  test('the browser fallback opens the same help-center article Intercom shows', () {
    for (final article in [HelpArticle.chargeDevKit2, HelpArticle.chargeOmi, HelpArticle.chargeDevice]) {
      expect(article.url.toString(), 'https://help.omi.me/en/articles/${article.intercomId}');
    }
  });
}
