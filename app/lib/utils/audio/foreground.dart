import 'dart:io';

import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:geolocator/geolocator.dart';

import 'package:omi/utils/audio/background_location_cadence.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/notification_channel_strings.dart';

@pragma('vm:entry-point')
void _startForegroundCallback() {
  FlutterForegroundTask.setTaskHandler(
    _ForegroundFirstTaskHandler(location: !ForegroundUtil.lazyAndroidLocationEnabled),
  );
}

@pragma('vm:entry-point')
void _startMicrophoneForegroundCallback() {
  FlutterForegroundTask.setTaskHandler(_ForegroundFirstTaskHandler(location: false));
}

class _ForegroundFirstTaskHandler extends TaskHandler {
  _ForegroundFirstTaskHandler({required this.location})
      : _locationCadence = BackgroundLocationCadence(locationEnabled: location);
  final bool location;
  DateTime? _locationUpdatedAt;
  final BackgroundLocationCadence _locationCadence;

  static const Duration _lastKnownMaxAge = Duration(minutes: 5);

  bool _isLastKnownFresh(Position position) {
    final age = DateTime.now().toUtc().difference(position.timestamp.toUtc());
    return !age.isNegative && age <= _lastKnownMaxAge;
  }

  @override
  Future<void> onStart(DateTime timestamp, TaskStarter taskStarter) async {
    Logger.debug("Starting foreground task");
    await _locationCadence.onStart(refreshLocation: _locationInBackground);
  }

  Future _locationInBackground() async {
    if (!location) return;
    // Periodic refresh from FOREGROUND_SERVICE_LOCATION. while-in-use is
    // enough; do not request ACCESS_BACKGROUND_LOCATION (Play Store
    // prominent-disclosure). This isolate has no Activity, so it never prompts.
    if (await Geolocator.isLocationServiceEnabled()) {
      final permission = await Geolocator.checkPermission();
      if (permission == LocationPermission.always || permission == LocationPermission.whileInUse) {
        Position? lastKnown;
        try {
          lastKnown = await Geolocator.getLastKnownPosition() ??
              await Geolocator.getLastKnownPosition(forceAndroidLocationManager: true);
        } catch (_) {}
        late final Position locationData;
        if (lastKnown != null && _isLastKnownFresh(lastKnown)) {
          locationData = lastKnown;
        } else {
          try {
            locationData = await Geolocator.getCurrentPosition(
              locationSettings: const LocationSettings(accuracy: LocationAccuracy.medium),
            ).timeout(const Duration(seconds: 8));
          } catch (e) {
            if (lastKnown == null) {
              Object loc = {'error': 'Location fix failed: $e'};
              FlutterForegroundTask.sendDataToMain(loc);
              return;
            }
            locationData = lastKnown;
          }
        }
        if (_locationUpdatedAt == null ||
            _locationUpdatedAt!.isBefore(DateTime.now().subtract(const Duration(minutes: 5)))) {
          Object loc = {
            "latitude": locationData.latitude,
            "longitude": locationData.longitude,
            'altitude': locationData.altitude,
            'accuracy': locationData.accuracy,
            'time': locationData.timestamp.toUtc().toIso8601String(),
          };
          FlutterForegroundTask.sendDataToMain(loc);
          _locationUpdatedAt = DateTime.now();
        }
      } else {
        Object loc = {'error': 'Location permission is not granted'};
        FlutterForegroundTask.sendDataToMain(loc);
      }
    } else {
      Object loc = {'error': 'Location service is not enabled'};
      FlutterForegroundTask.sendDataToMain(loc);
    }
  }

  @override
  void onReceiveData(Object data) async {
    Logger.debug('onReceiveData: $data');
    await _locationInBackground();
  }

  @override
  void onRepeatEvent(DateTime timestamp) async {
    Logger.debug("Foreground repeat event triggered");
    // The main isolate owns WAL state. A fresh headless capture engine must
    // never be booted for this opportunistic recovery pass.
    final now = DateTime.now();
    await _locationCadence.onRepeat(
      now: now,
      sendSyncWake: () {
        FlutterForegroundTask.sendDataToMain({'recordingSyncWake': true});
      },
      refreshLocation: _locationInBackground,
    );
  }

  @override
  Future<void> onDestroy(DateTime timestamp, bool isTimeout) async {
    Logger.debug("Destroying foreground task");
    // The plugin owns native teardown. An old isolate must not issue a stop
    // against a service that has since been started again.
  }
}

class ForegroundUtil {
  static const lazyAndroidLocationEnabled = bool.fromEnvironment('OMI_LAZY_ANDROID_LOCATION', defaultValue: true);

  static Future<void> _operations = Future<void>.value();
  static bool _ownsMicrophoneTask = false;

  static Future<T> _serialize<T>(Future<T> Function() operation) {
    final next = _operations.then((_) => operation());
    _operations = next.then<void>((_) {}, onError: (Object _, StackTrace __) {});
    return next;
  }

  static Future<void> requestPermissions() async {
    // Android 13+, you need to allow notification permission to display foreground service notification.
    //
    // iOS: If you need notification, ask for permission.
    final NotificationPermission notificationPermissionStatus =
        await FlutterForegroundTask.checkNotificationPermission();
    if (notificationPermissionStatus != NotificationPermission.granted) {
      await FlutterForegroundTask.requestNotificationPermission();
    }

    if (Platform.isAndroid) {
      // if (!await FlutterForegroundTask.canDrawOverlays) {
      //   await FlutterForegroundTask.openSystemAlertWindowSettings();
      // }
      if (!await FlutterForegroundTask.isIgnoringBatteryOptimizations) {
        await FlutterForegroundTask.requestIgnoreBatteryOptimization();
      }
    }
  }

  Future<bool> get isIgnoringBatteryOptimizations async => await FlutterForegroundTask.isIgnoringBatteryOptimizations;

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
        // The active microphone task keeps the WAL sync wake without location.
        eventAction: ForegroundTaskEventAction.repeat(60 * 1000 * 5),
        autoRunOnBoot: false,
        allowWakeLock: false,
        allowWifiLock: false,
      ),
    );
  }

  static Future<void> startMicrophoneTask() async {
    if (!Platform.isAndroid) return;
    final result = await startForegroundTask(microphone: true);
    if (result is ServiceRequestFailure) throw StateError(result.error.toString());
  }

  static Future<ServiceRequestResult> startForegroundTask({bool microphone = false}) => _serialize(() async {
        try {
          final running = await FlutterForegroundTask.isRunningService;
          if (!microphone && lazyAndroidLocationEnabled) {
            // A legacy OS service can survive its original Flutter engine.
            // Retire it without touching a microphone task owned by this engine.
            if (running && !_ownsMicrophoneTask) await _stopRunningService();
            return const ServiceRequestSuccess();
          }
          if (running) {
            if (!microphone || _ownsMicrophoneTask) return const ServiceRequestSuccess();
            await _stopRunningService();
          }
          _ownsMicrophoneTask = false;
          await _initializeForegroundService();
          final ServiceRequestResult result = await FlutterForegroundTask.startService(
            // Explicit location. The manifest also lists shortService as the
            // timeout fallback; omitting serviceTypes makes the plugin pass
            // FOREGROUND_SERVICE_TYPE_MANIFEST and adopt both, which imposes
            // the 3-minute shortService limit on this task.
            serviceTypes: [microphone ? ForegroundServiceTypes.microphone : ForegroundServiceTypes.location],
            notificationTitle: microphone ? 'Recording with your phone' : 'Your Omi Device is connected.',
            notificationText: 'Transcription service is running in the background.',
            callback: microphone ? _startMicrophoneForegroundCallback : _startForegroundCallback,
          );
          if (result is ServiceRequestSuccess) _ownsMicrophoneTask = microphone;
          return result;
        } catch (e) {
          Logger.debug('ForegroundTask start failed: $e');
          return ServiceRequestFailure(error: e.toString());
        }
      });

  static Future<void> stopForegroundTask() => _serialize(() async {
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
