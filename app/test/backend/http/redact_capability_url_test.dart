import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/shared.dart';

void main() {
  test('crash reports never carry a share token', () {
    for (final url in [
      'https://api.omi.me/v1/action-items/shared/sekret',
      'https://h.omi.me/tasks/sekret',
      'https://api.omi.me/v1/action-items/shared/sekret?x=1#frag',
    ]) {
      final redacted = redactCapabilityUrl(url);
      expect(redacted, isNot(contains('sekret')), reason: url);
      expect(redacted, contains(':token'), reason: url);
    }
  });

  test('keeps the route and drops the query', () {
    expect(redactCapabilityUrl('https://api.omi.me/v1/conversations?limit=5&key=secret'),
        'https://api.omi.me/v1/conversations');
    expect(redactCapabilityUrl('http://localhost:8080/v1/action-items/shared/abc'),
        'http://localhost:8080/v1/action-items/shared/:token');
  });
}
