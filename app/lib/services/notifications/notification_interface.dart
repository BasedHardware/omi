import 'dart:async';

import 'package:awesome_notifications/awesome_notifications.dart';

import 'package:omi/backend/schema/message.dart';

/// Common interface for notification services across all platforms
abstract class NotificationInterface {
  Future<void> initialize();
  Future<void> setActionListener(ActionHandler listener);

  Future<void> showNotification({
    required int id,
    required String title,
    required String body,
    Map<String, String?>? payload,
    bool wakeUpScreen = false,
    NotificationSchedule? schedule,
    NotificationLayout layout = NotificationLayout.Default,
  });

  Future<bool> requestNotificationPermissions({bool onboarding = false});
  Future<void> register();
  Future<String> getTimeZone();
  Future<void> saveFcmToken(String? token);
  void saveNotificationToken();
  Future<bool> hasNotificationPermissions();

  /// True only when the local plugin accepts the post. Revalidate after permission checks.
  Future<bool> createNotification({
    String title = '',
    String body = '',
    int notificationId = 1,
    Future<bool> Function()? beforePost,
    Map<String, String?>? payload,
  });

  Future<void> clearNotification(int id);
  Future<void> listenForMessages();

  Stream<ServerMessage> get listenForServerMessages;
}
