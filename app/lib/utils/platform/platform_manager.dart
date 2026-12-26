import 'package:omi/env/physical_qualification.dart';
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:device_info_plus/device_info_plus.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/notifications/klaviyo_push_service.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/start_measure.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/debugging/crashlytics_manager.dart';
import 'package:omi/utils/platform/platform_service.dart';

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
    _instance._deviceIdHash = await loadDeviceIdHash();
    unawaited(AnalyticsManager.init());
    RetentionTuning.start();
    unawaited(KlaviyoPushService.instance.initialize());
    await StartMeasure.load();
    if (StartMeasure.order != StartOrder.afterPendant) IntercomManager.instance.allowStart();
    final intercomStarted = IntercomManager.instance.initIntercom();
    if (StartMeasure.order == StartOrder.main) await intercomStarted;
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

  /// This phone's upload identity (`X-Device-Id-Hash`), fixed on first launch. The server refuses a
  /// recording sent under another identity than the one it began with, and what it is derived from
  /// moves under an installed app: `identifierForVendor` between App Store and other builds, Android's
  /// `Build.ID` with every OS update. So it is derived once and pinned.
  ///
  /// Reads the store directly because this runs before `SharedPreferencesUtil.init`; through that
  /// wrapper the saved value always read empty and every launch derived a new one. An unpinned saved
  /// value is from those builds and may be older than what they last sent, so the derived one wins.
  @visibleForTesting
  static Future<String> loadDeviceIdHash({Future<String> Function() readIdentifier = _platformIdentifier}) async {
    final prefs = await SharedPreferences.getInstance();
    final value = prefs.get(SharedPreferencesUtil.deviceIdHashKey);
    final stored = value is String ? value : '';
    if (stored.isNotEmpty && prefs.get(SharedPreferencesUtil.deviceIdHashPinnedKey) == true) return stored;

    String identifier;
    try {
      identifier = await readIdentifier();
    } catch (_) {
      if (stored.isNotEmpty) return stored;
      return _hash(DateTime.now().millisecondsSinceEpoch.toString());
    }
    // iOS has no identifier until the first unlock after a restart: never pin that.
    if (identifier.isEmpty) return stored.isNotEmpty ? stored : _hash('');
    final hash = _hash(identifier);
    await prefs.setString(SharedPreferencesUtil.deviceIdHashKey, hash);
    await prefs.setBool(SharedPreferencesUtil.deviceIdHashPinnedKey, true);
    return hash;
  }

  static Future<String> _platformIdentifier() async {
    if (Platform.isIOS) return (await DeviceInfoPlugin().iosInfo).identifierForVendor ?? '';
    if (Platform.isAndroid) return (await DeviceInfoPlugin().androidInfo).id;
    return '';
  }

  static String _hash(String identifier) => sha256.convert(utf8.encode(identifier)).toString().substring(0, 8);

  String get platform => Platform.operatingSystem;
  String get appVersion => '${_packageInfo.version}+${_packageInfo.buildNumber}';
  String get appBuild => _packageInfo.buildNumber;
  String get deviceIdHash => _deviceIdHash;

  bool get isAnalyticsSupported => PlatformService.isAnalyticsSupported;
  bool get isDebuggingSupported => PlatformService.isCrashlyticsSupported;
  bool get isFCMSupported => !PhysicalQualification.enabled && (Platform.isAndroid || Platform.isIOS);
}
