import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test('microphone foreground start does not request location or re-arm startForegroundService', () {
    final source = File('lib/utils/audio/foreground.dart').readAsStringSync();
    expect(source, contains('ForegroundServiceTypes.microphone'));
    expect(source, isNot(contains('ForegroundServiceTypes.location')));
    expect(source, isNot(contains('FlutterForegroundTask.restartService')));
  });
}
