// Internal iPhone pilot. The server owns assignment and decisions
// so reinstalling cannot start a second experiment.
import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/flavors.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/first_hour.dart';

class FirstHourSession {
  static bool get enabled =>
      const bool.fromEnvironment('OMI_FIRST_HOUR_QA') &&
      !kIsWeb &&
      defaultTargetPlatform == TargetPlatform.iOS &&
      F.env == Environment.dev;

  static Future<bool> isPhone() async {
    if (!enabled) return false;
    final ios = await DeviceInfoPlugin().iosInfo;
    return ios.isPhysicalDevice && ios.utsname.machine.startsWith('iPhone');
  }

  static void presented(String source, String variant) {
    if (!enabled || source != 'onboarding') return;
    final prefs = SharedPreferencesUtil();
    if (prefs.uid.isNotEmpty) unawaited(prefs.saveString('firstHourPro:${prefs.uid}', variant));
  }

  FirstHourSession.fromJson(Map<String, dynamic> data)
      : assignedAt = DateTime.parse(data['assigned_at'] as String).toUtc(),
        firstPairedAt = DateTime.parse(data['first_paired_at'] as String).toUtc(),
        deviceHash = data['device_hash'] as String,
        arm = FirstHourArm.values.byName(data['arm'] as String),
        baseline = data['baseline'] as bool,
        decision = data['decision'] as String,
        startedAt = data['started_at'] == null ? null : DateTime.parse(data['started_at'] as String).toUtc(),
        returned = data['returned_at'] != null;

  final DateTime firstPairedAt, assignedAt;
  final DateTime? startedAt;
  final FirstHourArm arm;
  final bool baseline, returned;
  final String decision, deviceHash;

  bool matches(String deviceId) =>
      deviceId.trim().isNotEmpty &&
      sha256.convert(utf8.encode(deviceId.trim().toLowerCase())).toString().substring(0, 16) == deviceHash;

  bool visible(DateTime now) =>
      !baseline &&
      arm == FirstHourArm.invitation &&
      (decision == 'pending' || (decision == 'started' && startedAt != null)) &&
      !now.isBefore(assignedAt) &&
      now.difference(assignedAt) < FirstHour.day;

  static Future<FirstHourSession?> request(String uid, String action, String deviceId, {DateTime? returnedAt}) async {
    if (!enabled || uid.isEmpty) return null;
    final auth = AuthService.instance;
    final snapshot = auth.captureSessionSnapshot(expectedUid: uid);
    if (snapshot == null) return null;
    bool current() => auth.isSessionSnapshotCurrent(snapshot) && SharedPreferencesUtil().uid == uid;
    final response = await makeApiCall(
        url: '${Env.apiBaseUrl}v1/users/me/first-hour',
        headers: const {},
        method: 'POST',
        timeout: const Duration(seconds: 8),
        retries: 0,
        retryServerErrors: false,
        signOutOn401: false,
        canSend: current,
        body: jsonEncode({
          'action': action,
          if (action == 'assign' || action == 'return') 'device_id': deviceId,
          if (action == 'assign')
            'paywall': SharedPreferencesUtil().getString('firstHourPro:$uid', defaultValue: 'none'),
          if (returnedAt != null) 'session_started_at': returnedAt.toUtc().toIso8601String(),
        }));
    if (!current() || response?.statusCode != 200) return null;
    final state = jsonDecode(response!.body)['state'];
    return state == null ? null : FirstHourSession.fromJson(state as Map<String, dynamic>);
  }
}
