import 'package:omi/services/recap_events.dart';
import 'package:omi/env/physical_qualification.dart';
import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:flutter/foundation.dart' show defaultTargetPlatform;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:awesome_notifications/awesome_notifications.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter_timezone/flutter_timezone.dart';

import 'package:omi/backend/http/api/notifications.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/notifications/fcm_token_registration.dart';
import 'package:omi/services/notifications/klaviyo_push_service.dart';
import 'package:omi/services/notifications.dart' show NotificationUtil;
import 'package:omi/services/notifications/action_item_notification_handler.dart';
import 'package:omi/services/notifications/chat_answer_notification_handler.dart';
import 'package:omi/services/notifications/important_conversation_notification_handler.dart';
import 'package:omi/services/notifications/merge_notification_handler.dart';
import 'package:omi/services/notifications/notification_interface.dart';
import 'package:omi/services/voice_playback/omi_voice_playback_service.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/analytics/onboarding_notification_request.dart';
import 'package:omi/utils/debugging/crashlytics_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/notification_channel_strings.dart';

/// Firebase Cloud Messaging enabled notification service
/// Supports iOS, Android, macOS, web, and Linux with full FCM functionality
class _FCMNotificationService with WidgetsBindingObserver implements NotificationInterface {
  _FCMNotificationService._();

  late final FirebaseMessaging _firebaseMessaging = FirebaseMessaging.instance;
  static const _pushRegistrationChannel = MethodChannel('com.omi/push_registration');

  // Resolved in initialize() after NotificationChannelStrings.loadAppLocale().
  late final NotificationChannel channel = NotificationChannel(
    channelGroupKey: 'channel_group_key',
    channelKey: 'channel',
    channelName: NotificationChannelStrings.omiChannelName,
    channelDescription: NotificationChannelStrings.omiChannelDescription,
    ledColor: Colors.white,
  );
  bool _localReady = false;
  bool _reportedMissingCore = false;
  ActionHandler? _actionListener;
  Future<void>? _localInitialization;

  final AwesomeNotifications _awesomeNotifications = AwesomeNotifications();
  bool _registrationReady = false;
  bool _registrationListenersInstalled = false;
  bool _messageListenersInstalled = false;
  bool _opened = false;
  Future<void>? _tokenDeletion;
  late final FcmTokenRegistration _registration = FcmTokenRegistration(
    capture: () {
      final owner = AuthService.instance.captureSessionSnapshot();
      // Capturing may synchronously report an account change and revoke the
      // admission flag. A refresh event must not admit that replacement user.
      return _registrationReady ? owner : null;
    },
    isCurrent: (owner) => AuthService.instance.isSessionSnapshotCurrent(owner),
    readApns: _firebaseMessaging.getAPNSToken,
    readToken: () async {
      // A deletion that takes longer does not hold this person back. When it ends, they register again.
      await _tokenDeletion?.timeout(const Duration(seconds: 5), onTimeout: () {});
      return _firebaseMessaging.getToken();
    },
    readTimeZone: getTimeZone,
    requiresApns: Platform.isIOS,
    requestApns:
        Platform.isIOS ? () => _pushRegistrationChannel.invokeMethod<void>('registerForRemoteNotifications') : null,
    persist: (token, zone, owner, canLogDiagnostic) async {
      bool current() => AuthService.instance.isSessionSnapshotCurrent(owner);
      final accepted =
          await saveFcmTokenServer(token: token, timeZone: zone, canSend: current, canLogDiagnostic: canLogDiagnostic);
      if (!accepted || !current()) return false;
      unawaited(Future<void>.sync(() async {
        try {
          if (current()) await IntercomManager.instance.sendTokenToIntercom(token);
        } catch (error) {
          Logger.debug('Intercom push registration deferred: ${error.runtimeType}');
        }
      }));
      unawaited(Future<void>.sync(() async {
        try {
          if (!current() || !KlaviyoPushService.instance.isEnabled) return;
          // Klaviyo communicates directly with APNs on iOS (raw hex APNs token)
          // and FCM on Android (FCM registration token).
          final klaviyoToken = Platform.isIOS ? await _firebaseMessaging.getAPNSToken() : token;
          if (!current() || klaviyoToken == null || klaviyoToken.isEmpty) return;
          final prefs = SharedPreferencesUtil();
          await KlaviyoPushService.instance.syncIdentityAndPushToken(
            uid: owner.ownerUid,
            email: prefs.email,
            name: prefs.fullName,
            pushToken: klaviyoToken,
          );
        } catch (error) {
          Logger.debug('Klaviyo push registration deferred: ${error.runtimeType}');
        }
      }));
      return current();
    },
  );

  @override
  Future<void> initialize() async {
    await NotificationChannelStrings.loadAppLocale();
    await _ensureLocalNotifications();
    if (PhysicalQualification.enabled) return;
    if (!_registrationListenersInstalled) {
      _registrationListenersInstalled = true;
      WidgetsBinding.instance.addObserver(this);
      // Install before the first token lookup; startup/permission timing cannot
      // lose a rotation, and repeated sign-ins cannot add duplicate listeners.
      _firebaseMessaging.onTokenRefresh.listen((token) {
        if (_registrationReady) unawaited(saveFcmToken(token));
      }, onError: (Object error) {
        Logger.debug('Push token stream deferred: ${error.runtimeType}');
      });
      AuthService.instance.sessionGenerationEvents.listen((_) {
        _registrationReady = false;
        _registration.invalidateSession();
        PausedPendantReminder.instance.sessionChanged();
        unawaited(KlaviyoPushService.instance.resetProfile());
      });
    }
    listenForMessages();
  }

  Future<void> _ensureLocalNotifications() {
    if (_localReady) return Future.value();
    return _localInitialization ??= _initializeAwesomeNotifications().whenComplete(() => _localInitialization = null);
  }

  Future<void> _initializeAwesomeNotifications() async {
    try {
      final initialized = await _awesomeNotifications.initialize(
        'resource://drawable/icon',
        [channel],
        channelGroups: [
          NotificationChannelGroup(channelGroupKey: channel.channelKey!, channelGroupName: channel.channelName!),
        ],
      );
      if (!initialized) {
        Logger.warning('Local notifications deferred: initialization declined');
        return;
      }
      // The iOS badge getter blocks the main thread. Clear asynchronously on the first usable screen.
      if (defaultTargetPlatform != TargetPlatform.iOS && await _awesomeNotifications.getGlobalBadgeCounter() > 0) {
        await _awesomeNotifications.resetGlobalBadge();
      }
      final listener = _actionListener;
      if (listener != null) await _awesomeNotifications.setListeners(onActionReceivedMethod: listener);
      _localReady = true;
    } on PlatformException catch (error, stack) {
      // Android rejects every method, including setListeners, when engine attachment left the core null.
      if (error.code != 'INITIALIZATION_EXCEPTION' || error.details != 'initialization.awesomeNotifications.core') {
        rethrow;
      }
      if (!_reportedMissingCore) {
        _reportedMissingCore = true;
        unawaited(CrashlyticsManager.instance.reportNonFatal(
          PlatformException(code: error.code, details: 'initialization.awesomeNotifications.core'),
          stack,
        ));
      }
    }
  }

  @override
  Future<void> setActionListener(ActionHandler listener) async {
    _actionListener = listener;
    if (_localReady) await _awesomeNotifications.setListeners(onActionReceivedMethod: listener);
  }

  @override
  Future<void> showNotification({
    required int id,
    required String title,
    required String body,
    Map<String, String?>? payload,
    bool wakeUpScreen = false,
    NotificationSchedule? schedule,
    NotificationLayout layout = NotificationLayout.Default,
  }) async {
    await _post(id: id, title: title, body: body, payload: payload, layout: layout);
  }

  Future<bool> _post({
    required int id,
    required String title,
    required String body,
    Map<String, String?>? payload,
    NotificationLayout layout = NotificationLayout.Default,
    bool Function()? canPost,
  }) async {
    if (!await hasNotificationPermissions()) return false;
    if (canPost != null && !canPost()) return false;
    try {
      await _awesomeNotifications.createNotification(
        content: NotificationContent(
          id: id,
          channelKey: channel.channelKey!,
          actionType: ActionType.Default,
          title: title,
          body: body,
          payload: payload,
          notificationLayout: layout,
        ),
      );
      return true;
    } catch (e) {
      Logger.debug('Failed to create notification (channel may be disabled): $e');
      return false;
    }
  }

  OnboardingNotificationObserver? _captureNotificationObserver() {
    try {
      if (!AnalyticsManager.trackingEnabled) return null;
      final session = AuthService.instance.cachedAccountSession;
      if (session == null) return null;
      return OnboardingNotificationObserver.begin(
        enabled: () => AnalyticsManager.trackingEnabled && AuthService.instance.isSessionSnapshotCurrent(session),
      );
    } catch (_) {
      return null;
    }
  }

  @override
  Future<bool> requestNotificationPermissions({bool onboarding = false}) async {
    final observer = onboarding ? _captureNotificationObserver() : null;
    if (!_localReady) {
      // A first-launch ask can arrive before startup finished local setup; finish it rather than
      // report "not allowed" for a prompt that was never shown. A missing Android core only
      // recovers on resume, so the ask does not retry it.
      if (_reportedMissingCore) return false;
      try {
        await _ensureLocalNotifications();
      } catch (error) {
        Logger.debug('Local notifications not ready for the permission ask: ${error.runtimeType}');
      }
      if (!_localReady) return false;
    }
    final owner = AuthService.instance.captureSessionSnapshot();
    bool isAllowed = await _awesomeNotifications.isNotificationAllowed();
    if (!isAllowed) {
      Future<bool> request() => _awesomeNotifications.requestPermissionToSendNotifications();
      isAllowed = await (observer?.observe(request) ?? request());
    }
    if (isAllowed && owner != null && AuthService.instance.isSessionSnapshotCurrent(owner)) {
      unawaited(register());
    }
    return isAllowed;
  }

  @override
  Future<void> register() async {
    if (PhysicalQualification.enabled) return;
    // Existing sign-in/restored-shell/permission entry points admit the owner.
    // Settle a newly observed auth generation before enabling token callbacks.
    final owner = AuthService.instance.captureSessionSnapshot();
    if (owner == null) {
      _registrationReady = false;
      _registration.invalidateSession();
      return;
    }
    _registrationReady = true;
    await _registration.refresh();
  }

  @override
  Future<void> deleteTokenIfSignedOut() =>
      _tokenDeletion ??= _deleteTokenIfSignedOut().whenComplete(() => _tokenDeletion = null);

  Future<void> _deleteTokenIfSignedOut() async {
    // iOS can start the app in the background before the phone is first unlocked. Who is signed in is
    // not known then, so nothing is deleted until the app has been open.
    if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) _opened = true;
    if (PhysicalQualification.enabled || !_opened || AuthService.instance.isSignedIn()) return;
    try {
      await _firebaseMessaging.deleteToken();
    } catch (error) {
      Logger.debug('Push token not deleted yet: ${error.runtimeType}');
      // Firebase needs the APNs token for this too, and a launch can miss it (see requestApns).
      if (Platform.isIOS) {
        unawaited(_pushRegistrationChannel.invokeMethod<void>('registerForRemoteNotifications').catchError((_) {}));
      }
      return;
    }
    // Somebody may have signed in meanwhile and registered the token that is now dead.
    _registration.invalidateSession();
    unawaited(register());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    unawaited(deleteTokenIfSignedOut());
    if (!_localReady) unawaited(_ensureLocalNotifications());
    if (_registrationReady) {
      unawaited(register());
    } else {
      unawaited(_recoverRegistration());
    }
  }

  /// A session event (cold-start auth settling, a token refresh) revokes admission and cancels the
  /// registration in flight. Home only re-registers when notifications were off, so without this a
  /// signed-in reader who already allowed notifications keeps no push token for the whole session.
  Future<void> _recoverRegistration() async {
    if (PhysicalQualification.enabled) return;
    final owner = AuthService.instance.captureSessionSnapshot();
    if (owner == null || !SharedPreferencesUtil().notificationsEnabled) return;
    try {
      await _ensureLocalNotifications();
      if (!await hasNotificationPermissions()) return;
    } catch (error) {
      Logger.debug('Push registration recovery deferred: ${error.runtimeType}');
      return;
    }
    // The permission read is async: an account that changed meanwhile is admitted by its own entry.
    if (_registrationReady || !AuthService.instance.isSessionSnapshotCurrent(owner)) return;
    await register();
  }

  @override
  Future<String> getTimeZone() async {
    final timezone = await FlutterTimezone.getLocalTimezone();
    return timezone.identifier;
  }

  @override
  Future<void> saveFcmToken(String? token) async {
    if (PhysicalQualification.enabled || !_registrationReady || token == null || token.isEmpty) return;
    await _registration.refresh(token: token);
  }

  @override
  void saveNotificationToken() async {
    await register();
  }

  @override
  Future<bool> hasNotificationPermissions() async {
    return _localReady && await _awesomeNotifications.isNotificationAllowed();
  }

  @override
  Future<bool> createNotification({
    String title = '',
    String body = '',
    int notificationId = 1,
    Map<String, String?>? payload,
    bool Function()? canPost,
  }) =>
      _post(id: notificationId, title: title, body: body, payload: payload, canPost: canPost);

  @override
  void clearNotification(int id) {
    if (_localReady) unawaited(_awesomeNotifications.cancel(id));
  }

  bool _shouldShowForegroundNotificationOnFCMMessageReceived() {
    return Platform.isAndroid;
  }

  @override
  Future<void> listenForMessages() async {
    if (PhysicalQualification.enabled) return;
    if (_messageListenersInstalled) return;
    _messageListenersInstalled = true;
    FirebaseMessaging.onMessage.listen((RemoteMessage message) {
      final data = message.data;
      final noti = message.notification;

      // Plugin
      if (data.isNotEmpty) {
        final Map<String, String> payload = <String, String>{
          for (final entry in data.entries)
            if (entry.value != null) entry.key: '${entry.value}',
        };

        // Handle action item data messages
        final messageType = data['type'];
        if (messageType == 'apple_reminders_sync') {
          // Handled natively by AppDelegate; foreground resume catches missed FCM
          return;
        } else if (messageType == 'action_item_reminder') {
          ActionItemNotificationHandler.handleReminderMessage(data, channel.channelKey!);
          return;
        } else if (messageType == 'action_item_update') {
          ActionItemNotificationHandler.handleUpdateMessage(data, channel.channelKey!);
          return;
        } else if (messageType == 'action_item_delete') {
          ActionItemNotificationHandler.handleDeletionMessage(data);
          return;
        } else if (messageType == 'action_item_batch_delete') {
          ActionItemNotificationHandler.handleBatchDeletionMessage(data);
          return;
        } else if (messageType == 'merge_completed') {
          MergeNotificationHandler.handleMergeCompleted(data, channel.channelKey!, isAppInForeground: true);
          return;
        } else if (messageType == 'important_conversation') {
          ImportantConversationNotificationHandler.handleImportantConversation(
            data,
            channel.channelKey!,
            isAppInForeground: true,
          );
          return;
        }

        // plugin, daily summary
        final notificationType = data['notification_type'];
        if (notificationType == 'plugin' || notificationType == 'daily_summary') {
          data['from_integration'] = data['from_integration'] == 'true';
          _serverMessageStreamController.add(ServerMessage.fromJson(data));
          if (notificationType == 'daily_summary') announceRecapArrived();
        }

        // Click-to-talk / chat answers: BigText + navigate_to payload (#4375).
        // Keep ServerMessage emission above so in-app consumers still receive it.
        // Match the legacy foreground path: suppress shade noise while Omi speaks.
        if (ChatAnswerNotificationHandler.isChatAnswerData(data) && !OmiVoicePlaybackService.instance.isSpeaking) {
          ChatAnswerNotificationHandler.handle(data, channel.channelKey!, isAppInForeground: true);
          return;
        }

        if (noti != null && _shouldShowForegroundNotificationOnFCMMessageReceived()) {
          if (!OmiVoicePlaybackService.instance.isSpeaking) {
            final route = payload['navigate_to'] ?? '';
            final layout = route.startsWith('/chat/') ? NotificationLayout.BigText : NotificationLayout.Default;
            _showForegroundNotification(noti: noti, layout: layout, payload: payload);
          }
        }
        return;
      }

      // Announcement likes
      if (noti != null && _shouldShowForegroundNotificationOnFCMMessageReceived()) {
        if (!OmiVoicePlaybackService.instance.isSpeaking) {
          _showForegroundNotification(noti: noti, layout: NotificationLayout.BigText);
        }
        return;
      }
    });

    Future<void> handleNotificationTap(RemoteMessage? message) async {
      if (message == null) return;
      final objectId = _notificationObjectId(message.data);
      await NotificationUtil.handleFcmDataTap(message.data, objectId: objectId);
    }

    // Background: app is backgrounded and the user taps a push notification (#5126).
    FirebaseMessaging.onMessageOpenedApp.listen(handleNotificationTap);

    // Terminated: app was killed and opened via notification tap (#5126).
    FirebaseMessaging.instance.getInitialMessage().then(handleNotificationTap);
  }

  RecordReference? _notificationObjectId(Map<String, dynamic> data) {
    for (final key in const ['conversation_id', 'summary_id', 'message_id']) {
      final value = data[key];
      if (value is! String || value.isEmpty) continue;
      try {
        return RecordReference.fromId(value);
      } catch (_) {
        return null;
      }
    }
    return null;
  }

  final _serverMessageStreamController = StreamController<ServerMessage>.broadcast();

  @override
  Stream<ServerMessage> get listenForServerMessages => _serverMessageStreamController.stream;

  Future<void> _showForegroundNotification({
    required RemoteNotification noti,
    NotificationLayout layout = NotificationLayout.Default,
    Map<String, String?>? payload,
  }) async {
    if (noti.title == null || noti.body == null) return;
    final id = Random().nextInt(10000);
    showNotification(id: id, title: noti.title!, body: noti.body!, layout: layout, payload: payload);
  }
}

/// Factory function to create the FCM notification service
NotificationInterface createNotificationService() => _FCMNotificationService._();
