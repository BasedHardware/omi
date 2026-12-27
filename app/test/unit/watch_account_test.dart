import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/devices/watch_account.dart';

class _Host extends Fake implements WatchRecorderHostAPI {
  _Host({this.fails = false});
  final bool fails;
  int asked = 0;

  @override
  Future<Map<String, String>> getWatchInfo() async {
    asked++;
    if (fails) throw StateError('no watch');
    return {};
  }
}

void main() {
  tearDown(() => debugDefaultTargetPlatformOverride = null);

  test('a sign-in on iPhone reaches the watch once', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final host = _Host();
    await shareAccountWithWatch(host: host);
    expect(host.asked, 1);
  });

  test('a missing watch never breaks sign-in', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    await expectLater(shareAccountWithWatch(host: _Host(fails: true)), completes);
  });

  test('Android has no watch to tell', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final host = _Host();
    await shareAccountWithWatch(host: host);
    expect(host.asked, 0);
  });
}
