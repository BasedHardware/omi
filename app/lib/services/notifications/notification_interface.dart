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

  /// Deletes this phone's push token when nobody is signed in, so that whatever still holds it reaches
  /// nobody and the next person gets a new one. Never throws; a failure is tried again on the next
  /// return to the app.
  Future<void> deleteTokenIfSignedOut();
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
