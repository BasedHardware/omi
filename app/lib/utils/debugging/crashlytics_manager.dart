import 'dart:async';

import 'package:omi/env/physical_qualification.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_crashlytics/firebase_crashlytics.dart';

import 'package:omi/utils/build_provenance.dart';
import 'package:omi/utils/debugging/non_fatal_reporter.dart';

class CrashlyticsManager {
  static final CrashlyticsManager _instance = CrashlyticsManager._internal();
  static CrashlyticsManager get instance => _instance;

  CrashlyticsManager._internal();

  factory CrashlyticsManager() {
    return _instance;
  }

  static Future<void> init() async {
    if (PhysicalQualification.enabled) return;
    // Earlier versions stored these. Clear any value the reporter still holds
    // before a startup failure can be reported with it.
    _instance.setUserAttribute('user_email', '');
    _instance.setUserAttribute('user_name', '');
    // Disable Crashlytics collection in debug mode
    if (kDebugMode) {
      await FirebaseCrashlytics.instance.setCrashlyticsCollectionEnabled(false);
    } else {
      await FirebaseCrashlytics.instance.setCrashlyticsCollectionEnabled(true);
    }
    // Must run after Firebase.initializeApp (main.dart calls this after
    // _ensureFirebaseApp). applyBuildProvenanceKeys no-ops when no Firebase
    // app exists so host tests do not throw [core/no-app].
    await applyBuildProvenanceKeys();
    // Flush any OS-delivered MetricKit diagnostics queued before Firebase came up.
    if (!kDebugMode && defaultTargetPlatform == TargetPlatform.iOS) {
      unawaited(
        const MethodChannel('com.omi/phone_battery')
            .invokeMethod<void>('flushMetricKitCrashlytics')
            .catchError((Object _) {}),
      );
    }
  }

  /// Attach git SHA / build number so a Crashlytics issue resolves to a
  /// commit. Safe to call only after [Firebase.initializeApp].
  static Future<void> applyBuildProvenanceKeys() async {
    if (!_deliverable) return;
    final keys = BuildProvenance.fromEnvironment().asProperties;
    for (final entry in keys.entries) {
      await FirebaseCrashlytics.instance.setCustomKey(entry.key, entry.value);
    }
  }

  void identifyUser(String userId) {
    if (!_deliverable) return;
    FirebaseCrashlytics.instance.setUserIdentifier(userId);
  }

  void logInfo(String message) {
    if (PhysicalQualification.enabled) return;
    FirebaseCrashlytics.instance.log(message);
  }

  void logError(String message) {
    if (PhysicalQualification.enabled) return;
    FirebaseCrashlytics.instance.log('ERROR: $message');
  }

  void logWarn(String message) {
    if (PhysicalQualification.enabled) return;
    FirebaseCrashlytics.instance.log('WARN: $message');
  }

  void logDebug(String message) {
    if (PhysicalQualification.enabled) return;
    FirebaseCrashlytics.instance.log('DEBUG: $message');
  }

  void logVerbose(String message) {
    if (PhysicalQualification.enabled) return;
    FirebaseCrashlytics.instance.log('VERBOSE: $message');
  }

  /// No Firebase app means there is no Crashlytics to talk to (host test
  /// lane). Same guard main.dart's zone handler uses; without it the report
  /// throws [core/no-app] and masks the original error.
  static bool get _deliverable => !PhysicalQualification.enabled && Firebase.apps.isNotEmpty;

  void setUserAttribute(String key, String value) {
    if (!_deliverable) return;
    try {
      unawaited(FirebaseCrashlytics.instance.setCustomKey(key, value).catchError((Object _) {}));
    } catch (_) {
      // Diagnostics must not create a recursive uncaught-error report.
    }
  }

  void setEnabled(bool isEnabled) {
    if (!_deliverable) return;
    FirebaseCrashlytics.instance.setCrashlyticsCollectionEnabled(isEnabled && !PhysicalQualification.enabled);
  }

  Future<void> reportCrash(
    Object exception,
    StackTrace stackTrace, {
    Map<String, String>? userAttributes,
  }) =>
      reportNonFatal(exception, stackTrace, userAttributes: userAttributes ?? const {});

  Future<void> reportNonFatal(
    Object exception,
    StackTrace stackTrace, {
    Map<String, String> userAttributes = const {},
  }) async {
    if (!_deliverable) return;
    await recordNonFatalFailure(
      exception,
      stackTrace,
      record: (error, stack, {required fatal}) => FirebaseCrashlytics.instance.recordError(error, stack, fatal: fatal),
      setAttribute: (key, value) => FirebaseCrashlytics.instance.setCustomKey(key, value),
      attributes: userAttributes,
    );
  }

  NavigatorObserver? getNavigatorObserver() {
    return null;
  }

  bool get isSupported => true;
}
