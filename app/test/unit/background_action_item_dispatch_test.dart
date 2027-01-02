import 'dart:io';

import 'package:flutter/services.dart';
import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/notifications/action_item_notification_handler.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel('awesome_notifications');
  final cancelled = <Object?>[];

  // A desktop test host otherwise gets the plugin's no-op implementation.
  setUpAll(() => AwesomeNotificationsPlatform.operatingSystem = 'android');

  setUp(() {
    cancelled.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'cancelNotification') cancelled.add(call.arguments);
      return true;
    });
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
  });

  int id(String actionItemId) => ActionItemNotificationHandler.notificationIdFor(actionItemId);

  test('a background batch delete cancels every listed reminder once', () async {
    final handled = await ActionItemNotificationHandler.dispatchBackgroundFcmData(
      {'type': 'action_item_batch_delete', 'ids': 'a,b'},
      'channel',
    );

    expect(handled, isTrue);
    expect(cancelled, [id('a'), id('b')]);
  });

  test('a background single delete cancels only its reminder', () async {
    final handled = await ActionItemNotificationHandler.dispatchBackgroundFcmData(
      {'type': 'action_item_delete', 'action_item_id': 'a', 'ids': 'b,c'},
      'channel',
    );

    expect(handled, isTrue);
    expect(cancelled, [id('a')]);
  });

  test('other messages are left to the caller', () async {
    expect(
        await ActionItemNotificationHandler.dispatchBackgroundFcmData({'type': 'merge_completed'}, 'channel'), isFalse);
    expect(cancelled, isEmpty);
  });

  test('Android files channel-less pushes under the app notification channel', () {
    final manifest = File('android/app/src/main/AndroidManifest.xml').readAsStringSync();

    expect(
      manifest,
      matches(RegExp(
        r'android:name="com\.google\.firebase\.messaging\.default_notification_channel_id"\s+android:value="channel"',
      )),
    );
  });
}
