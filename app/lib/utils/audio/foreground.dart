import 'dart:io';

import 'package:flutter_foreground_task/flutter_foreground_task.dart';

import 'package:omi/utils/logger.dart';
import 'package:omi/utils/notification_channel_strings.dart';

@pragma('vm:entry-point')
void _startMicrophoneForegroundCallback() {
  FlutterForegroundTask.setTaskHandler(MicrophoneTaskHandler());
}

class MicrophoneTaskHandler extends TaskHandler {
  @override
  Future<void> onStart(DateTime timestamp, TaskStarter taskStarter) async {
    Logger.debug("Starting foreground task");
  }

  @override
  void onRepeatEvent(DateTime timestamp) {
    // The main isolate owns WAL state. Never boot a headless capture engine for recovery.
    FlutterForegroundTask.sendDataToMain({'recordingSyncWake': true});
  }

  @override
  Future<void> onDestroy(DateTime timestamp, bool isTimeout) async {
    Logger.debug("Destroying foreground task");
    // The plugin owns native teardown. An old isolate must not issue a stop
    // against a service that has since been started again.
  }
}

class ForegroundUtil {
  static Future<void> _operations = Future<void>.value();
  static bool _ownsMicrophoneTask = false;

  static Future<T> _serialize<T>(Future<T> Function() operation) {
    final next = _operations.then((_) => operation());
    _operations = next.then<void>((_) {}, onError: (Object _, StackTrace __) {});
    return next;
  }

  static Future<void> _initializeForegroundService() async {
    await NotificationChannelStrings.loadAppLocale();
    FlutterForegroundTask.init(
      androidNotificationOptions: AndroidNotificationOptions(
        channelId: 'foreground_service',
        channelName: NotificationChannelStrings.foregroundServiceChannelName,
        channelDescription: NotificationChannelStrings.foregroundServiceChannelDescription,
        channelImportance: NotificationChannelImportance.LOW,
        priority: NotificationPriority.HIGH,
      ),
      iosNotificationOptions: const IOSNotificationOptions(showNotification: false, playSound: false),
      foregroundTaskOptions: ForegroundTaskOptions(
        eventAction: ForegroundTaskEventAction.repeat(const Duration(minutes: 5).inMilliseconds),
        autoRunOnBoot: false,
        allowWakeLock: false,
        allowWifiLock: false,
      ),
    );
  }

  static Future<void> startMicrophoneTask() async {
    if (!Platform.isAndroid) return;
    final result = await startForegroundTask();
    if (result is ServiceRequestFailure) throw StateError(result.error.toString());
  }

  static Future<ServiceRequestResult> startForegroundTask() => _serialize(() async {
        try {
          if (await FlutterForegroundTask.isRunningService) {
            if (_ownsMicrophoneTask) return const ServiceRequestSuccess();
            await _stopRunningService();
          }
          _ownsMicrophoneTask = false;
          await _initializeForegroundService();
          final ServiceRequestResult result = await FlutterForegroundTask.startService(
            // shortService is only for native cold-start promotion.
            serviceTypes: [ForegroundServiceTypes.microphone],
            notificationTitle: 'Recording with your phone',
            notificationText: 'Transcription service is running in the background.',
            callback: _startMicrophoneForegroundCallback,
          );
          if (result is ServiceRequestSuccess) _ownsMicrophoneTask = true;
          return result;
        } catch (e) {
          Logger.debug('ForegroundTask start failed: $e');
          return ServiceRequestFailure(error: e.toString());
        }
      });

  static Future<void> stopForegroundTask({bool onlyIfUnowned = false}) => _serialize(() async {
        // A service can outlive its Flutter engine. Startup cleanup must never stop this engine's recording.
        if (onlyIfUnowned && _ownsMicrophoneTask) return;
        try {
          if (await FlutterForegroundTask.isRunningService) await _stopRunningService();
          _ownsMicrophoneTask = false;
        } catch (e) {
          Logger.debug('ForegroundTask stop failed: $e');
        }
      });

  static Future<void> _stopRunningService() async {
    final result = await FlutterForegroundTask.stopService();
    if (result is ServiceRequestFailure) throw StateError(result.error.toString());
    _ownsMicrophoneTask = false;
  }
}
