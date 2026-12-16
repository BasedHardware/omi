import 'package:omi/env/physical_qualification.dart';
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:device_info_plus/device_info_plus.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/notifications/klaviyo_push_service.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/debugging/crashlytics_manager.dart';
import 'package:omi/utils/platform/platform_service.dart';
import 'package:omi/env/outbound_policy.dart';

/// Centralized platform manager for all platform-specific services
/// This provides a single point of access for all platform services
class PlatformManager {
  static final PlatformManager _instance = PlatformManager._internal();
  late PackageInfo _packageInfo;
  late String _deviceIdHash;

  factory PlatformManager() => _instance;
  PlatformManager._internal();

  static PlatformManager get instance => _instance;

  // Service instances
  String get appNamespace => _packageInfo.packageName;

  AnalyticsManager get analytics => AnalyticsManager();
  IntercomManager get intercom => IntercomManager.instance;
  CrashlyticsManager get crashReporter => CrashlyticsManager.instance;

  static Future<void> initializeServices() async {
    _instance._packageInfo = await PackageInfo.fromPlatform();
    _instance._deviceIdHash = await _instance._getDeviceIdHash();
    // Omi's analytics only on Omi's data plane (see OutboundPolicy). Suspending also keeps
    // device-health stats from being recorded on the device for a later upload.
    if (OutboundPolicy.thirdPartyServicesAllowed) {
      unawaited(AnalyticsManager.init());
      unawaited(KlaviyoPushService.instance.initialize());
    } else {
      AnalyticsManager.suspendForSession();
    }
    await IntercomManager.instance.initIntercom();
  }

  /// Stops the services [OutboundPolicy.backendChanged] just turned off, for the rest of the session.
  /// Each step is best-effort: a vendor SDK failure must not block the caller or skip the others.
  static Future<void> stopThirdPartyServices() async {
    for (final stop in <FutureOr<void> Function()>[
      AnalyticsManager.suspendForSession,
      CrashlyticsManager.stopCollection,
      IntercomManager.instance.endSessionForPolicy,
      // Clears the profile and cancels pending token syncs; a no-op if Klaviyo never started.
      KlaviyoPushService.instance.resetProfile,
    ]) {
      try {
        await stop();
      } catch (_) {}
    }
  }

  /// Synchronous initialization for the local hermetic journey lane
  /// (SCA-488): no platform plugins, no analytics, no Intercom — only the
  /// fields request headers read. The full app boot still uses
  /// [initializeServices]; this seam exists so production HTTP paths can run
  /// inside a host test without plugin channels.
  @visibleForTesting
  static void initializeForLocalHarness({String deviceIdHash = 'journey-device-hash'}) {
    assert(() {
      _instance._packageInfo = PackageInfo(
        appName: 'Omi Journey Harness',
        packageName: 'dev.omi.journey',
        version: '0.0.0+journey',
        buildNumber: '0',
      );
      _instance._deviceIdHash = deviceIdHash;
      return true;
    }());
  }

  Future<String> _getDeviceIdHash() async {
    // Check if already stored
    String storedHash = SharedPreferencesUtil().deviceIdHash;
    if (storedHash.isNotEmpty) {
      return storedHash;
    }

    // Generate hash from device info
    final deviceInfo = DeviceInfoPlugin();
    String deviceIdentifier = '';

    try {
      if (Platform.isIOS) {
        final iosInfo = await deviceInfo.iosInfo;
        deviceIdentifier = iosInfo.identifierForVendor ?? '';
      } else if (Platform.isAndroid) {
        final androidInfo = await deviceInfo.androidInfo;
        deviceIdentifier = androidInfo.id;
      }
    } catch (e) {
      // Fallback to timestamp if device info fails
      deviceIdentifier = DateTime.now().millisecondsSinceEpoch.toString();
    }

    // Hash it (first 8 chars of SHA256)
    final hash = sha256.convert(utf8.encode(deviceIdentifier)).toString().substring(0, 8);
    SharedPreferencesUtil().deviceIdHash = hash;
    return hash;
  }

  String get platform => Platform.operatingSystem;
  String get appVersion => '${_packageInfo.version}+${_packageInfo.buildNumber}';
  String get appBuild => _packageInfo.buildNumber;
  String get deviceIdHash => _deviceIdHash;

  bool get isAnalyticsSupported => PlatformService.isAnalyticsSupported;
  bool get isDebuggingSupported => PlatformService.isCrashlyticsSupported;
  bool get isFCMSupported => !PhysicalQualification.enabled && (Platform.isAndroid || Platform.isIOS);
}
