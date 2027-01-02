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

  /// Ignores token refreshes until the next [register].
  void stopTokenRegistration();
  Future<String> getTimeZone();
  Future<void> saveFcmToken(String? token);
  void saveNotificationToken();
  Future<bool> hasNotificationPermissions();

  /// Completes when the phone has taken the notification; false means it was not presented.
  /// [canPost] is asked last, after the permission check.
  Future<bool> createNotification({
    String title = '',
    String body = '',
    int notificationId = 1,
    Map<String, String?>? payload,
    bool Function()? canPost,
  });

  void clearNotification(int id);
  Future<void> listenForMessages();

  Stream<ServerMessage> get listenForServerMessages;
}
