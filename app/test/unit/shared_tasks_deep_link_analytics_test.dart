import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test('shared tasks deep link analytics sends only the event name', () {
    final source = File('lib/core/app_shell.dart').readAsStringSync();
    const event = 'Shared Tasks Opened From DeepLink';
    expect(event.allMatches(source), hasLength(1));
    expect(source, contains("analytics.track('$event')"));
  });
}
