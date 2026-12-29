// Only time and readiness leave Home. A permitted local reminder is used
// once if the phone cannot show the first-hour Live Activity.
import 'package:awesome_notifications/awesome_notifications.dart';
import 'package:flutter/services.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/bridges/live_activity_bridge.dart';
import 'package:omi/services/notifications.dart';

abstract final class FirstHourSurface {
  static Future<void> publish(
    int? minutes,
    bool ready,
    DateTime? deadline, {
    Future<bool> Function()? allowed,
    Future<bool> Function(NotificationContent)? send,
  }) async {
    final prefs = SharedPreferencesUtil();
    final uid = prefs.uid;
    final show = prefs.showCaptureLiveActivity && minutes != null;
    try {
      final visible = await const MethodChannel(LiveActivityBridge.channelName).invokeMethod<bool>('firstHour', {
        if (show) 'minutes': minutes,
        'ready': ready,
        'end': deadline?.millisecondsSinceEpoch,
      });
      if (visible == true) return;
    } on MissingPluginException {
      // ActivityKit is not registered before iOS 16.1.
    } on PlatformException {
      // iOS can refuse an activity even with authorization.
    }
    if (!ready || minutes != 60 || deadline == null || uid.isEmpty) return;
    final key = 'firstHourNotified:$uid:${deadline.millisecondsSinceEpoch}';
    try {
      if (prefs.getBool(key) ||
          !await (allowed ?? NotificationService.instance.hasNotificationPermissions)() ||
          prefs.uid != uid ||
          prefs.getBool(key) ||
          !await prefs.saveBool(key, true)) {
        return;
      }
      if (prefs.uid != uid) return;
      final content = NotificationContent(
          id: 71938,
          channelKey: 'channel',
          title: 'Your first recap is ready',
          body: 'Open Omi to see your recap.',
          payload: {'navigate_to': '/conversations'});
      if (send == null) {
        await AwesomeNotifications().createNotification(content: content);
      } else {
        await send(content);
      }
    } on Exception {
      // The recap remains available on Home.
    }
  }
}
