import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/debugging/non_fatal_reporter.dart';

void main() {
  test('private paths, share tokens and query strings never become persistent crash keys', () async {
    for (final url in [
      'https://api.omi.me/v1/action-items/shared/sekret',
      'https://h.omi.me/tasks/sekret',
      'https://api.omi.me/v1/action-items/shared/sekret?x=1#frag',
      'https://api.omi.me/v1/conversations?limit=5&key=secret',
      'https://api.omi.me/v1/conversations/private-id',
    ]) {
      final keys = <String, String>{};
      await recordNonFatalFailure(
        Exception('HTTP failure'),
        StackTrace.current,
        attributes: {'url': url, 'method': 'GET'},
        setAttribute: (key, value) async => keys[key] = value,
        record: (_, __, {required fatal}) async {},
      );
      expect(keys, {'method': 'GET'});
    }
  });

  test('invalid JSON reports the failure with its stack without quoting the response', () async {
    const body = 'private response';
    final writes = <Object>[];
    final keys = <String, String>{};
    try {
      jsonDecode(body);
      fail('Expected malformed JSON');
    } on FormatException catch (error, stack) {
      await recordNonFatalFailure(
        error,
        stack,
        attributes: {'response': body, 'response_body': body, 'response_status_code': '400'},
        setAttribute: (key, value) async => keys[key] = value,
        record: (error, trace, {required fatal}) async => writes.addAll([error, trace, fatal]),
      );
      expect(writes, hasLength(3));
      expect((writes.first as FormatException).source, isNull);
      expect(writes.first.toString(), isNot(contains(body)));
      expect(writes[1], same(stack));
      expect(writes[2], isFalse);
      expect(keys, {'response_status_code': '400'});
    }
  });
}
