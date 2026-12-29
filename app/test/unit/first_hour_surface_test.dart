import 'package:awesome_notifications/awesome_notifications.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/bridges/live_activity_bridge.dart';
import 'package:omi/services/experiments/first_hour_surface.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const channel = MethodChannel(LiveActivityBridge.channelName);
  final deadline = DateTime.utc(2027);
  final calls = <MethodCall>[];
  final notices = <NotificationContent>[];
  var visible = false;
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'qa'});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().saveString('uid', 'qa');
    calls.clear();
    notices.clear();
    visible = false;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return visible;
    });
  });
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  Future<void> publish({bool permitted = true, bool switchAccount = false, int minutes = 60}) =>
      FirstHourSurface.publish(minutes, minutes == 60, deadline, allowed: () async {
        if (switchAccount) await SharedPreferencesUtil().saveString('uid', 'other');
        return permitted;
      }, send: (content) async {
        notices.add(content);
        return true;
      });

  test('lock screen receives only minute count, readiness and expiration', () async {
    visible = true;
    await publish();
    expect(calls.single.method, 'firstHour');
    expect(calls.single.arguments, {'minutes': 60, 'ready': true, 'end': deadline.millisecondsSinceEpoch});
    expect(notices, isEmpty);
    await FirstHourSurface.publish(null, false, null);
    expect(calls.last.arguments, {'ready': false, 'end': null});
  });

  test('no reminder before completion, without permission or across accounts', () async {
    await publish(minutes: 12);
    await publish(permitted: false);
    await publish(switchAccount: true);
    expect(notices, isEmpty);
  });

  test('one generic notification returns to the Home tab when ActivityKit is unavailable', () async {
    await publish();
    await publish();
    expect(notices.single.payload, {'navigate_to': '/conversations'});
    expect(notices.single.body, 'Open Omi to see your recap.');
  });
}
