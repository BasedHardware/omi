import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/phone_first_gate.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';

/// Phone-first free tier (SCA-6157 C, David 2026-12-01).
///
/// A free user's audio goes to the cloud only while this month's cloud minutes last. Past that,
/// sync intake answers `kept_on_device` to a client that sent [header]: the server keeps nothing,
/// and the phone transcribes the recording itself (the on-device runner, while charging by default)
/// and uploads only the transcript, which costs no minutes.
///
/// The client advertises the header only when it can honour that answer: the on-device runner is
/// on, [PhoneFirstGate] is not killed, and this phone can run a speech engine. Otherwise the server keeps
/// today's behaviour (it parks the upload in the cloud), so nothing is ever stranded on a phone
/// that cannot transcribe it.
abstract final class PhoneFirst {
  static const header = 'X-Omi-Phone-First';
  static const keptStatus = 'kept_on_device';
  static const keptReasonCode = 'keep_on_device';

  /// Whether a sync answer (upload or job status) tells the phone to keep the recording.
  static bool isKeptOnDevice({String? status, String? reasonCode}) =>
      status == keptStatus || reasonCode == keptReasonCode;

  /// A synchronous `kept_on_device` answer in a 200/202 upload body (contract §2, wire v2: 202).
  static bool isKeptOnDeviceBody(String body) {
    try {
      // omi-perf-allow: history-json-on-ui -- one small upload status object, read once per upload; not history
      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic>) return false;
      final status = decoded['status'], reason = decoded['reason_code'];
      return isKeptOnDevice(status: status is String ? status : null, reasonCode: reason is String ? reason : null);
    } catch (_) {
      return false;
    }
  }

  static bool _evaluated = false;
  static bool _active = false;
  static bool _capable = false;

  /// Phone-first is on in this process: the on-device controller evaluated the runner and
  /// `mobile-phone-first-disabled` kill gates since launch, and neither is killed. False until then,
  /// so a kill flipped while the app was closed takes effect before the first request.
  static bool get active => _evaluated && _active;

  /// [active], and this phone can run a speech engine, so it can honour `kept_on_device`. Kept in
  /// memory only: an upload that starts before the controller has evaluated the gates in this process
  /// goes without the header, and the server parks it in the cloud as before.
  static bool get capable => _evaluated && _capable;

  /// Called by the on-device controller after it evaluated the gates (and on every change).
  static void update({required bool active, required bool capable}) {
    _evaluated = true;
    _active = active;
    _capable = active && capable;
    // An upload sent before this answer went without [header] and may have been refused for the plan.
    if (_capable) SyncRateLimiter.instance.clearPlanRefusal();
  }

  static int _sessionGeneration = 0;
  static const _outOfMinutesAtPref = 'phoneFirstFreeOutOfMinutes';
  static const _legacyOutOfMinutesAtPref = 'phoneFirstFreeOutOfMinutesAtMs';

  static void _resetCapability() {
    _evaluated = false;
    _active = false;
    _capable = false;
  }

  @visibleForTesting
  static void debugReset() => _resetCapability();

  /// Invalidate capabilities and in-flight allowance reads at the auth generation boundary.
  static Future<void> resetSession({required bool clearAllowance}) async {
    _sessionGeneration++;
    _resetCapability();
    if (!clearAllowance) return;
    try {
      final preferences = SharedPreferencesUtil();
      await Future.wait([
        preferences.remove(_outOfMinutesAtPref),
        preferences.remove(_legacyOutOfMinutesAtPref),
      ]);
    } catch (_) {
      // The saved account is still checked before using any cached allowance.
    }
  }

  static ({String uid, int generation})? captureAllowanceOwner() {
    final uid = SharedPreferencesUtil().uid;
    return uid.isEmpty ? null : (uid: uid, generation: _sessionGeneration);
  }

  /// How long a subscription read stays trusted for skipping uploads. Past this, or with no read
  /// at all, the app uploads and lets the server decide (it answers `kept_on_device` if needed).
  static const allowanceFreshness = Duration(minutes: 15);

  /// Records what a successful subscription read said: a free plan with 0 cloud seconds left this
  /// month ([freeOutOfMinutes]) at [at]. Anything else clears it.
  static Future<void> recordAllowance({
    required ({String uid, int generation}) owner,
    required bool freeOutOfMinutes,
    required DateTime at,
  }) async {
    if (owner != captureAllowanceOwner()) return;
    try {
      final preferences = SharedPreferencesUtil();
      if (freeOutOfMinutes) {
        await preferences.saveString(_outOfMinutesAtPref, '${at.millisecondsSinceEpoch}:${owner.uid}');
      } else {
        await preferences.remove(_outOfMinutesAtPref);
      }
    } catch (_) {
      // Unknown means upload; the server still answers kept_on_device.
    }
  }

  /// The last subscription read, however old, said this account was free with no cloud minutes left.
  static bool get lastReadWasOut {
    try {
      final stored = SharedPreferencesUtil().getString(_outOfMinutesAtPref);
      final uid = SharedPreferencesUtil().uid;
      return uid.isNotEmpty && stored.endsWith(':$uid');
    } catch (_) {
      return false;
    }
  }

  /// The phone can honour phone-first and a read from the last [allowanceFreshness], in the same UTC
  /// month as [now], said this free account has no cloud minutes left. Uploads then are skipped
  /// and the recording goes straight to on-device transcription (David 2026-12-01).
  static bool knownOutOfMinutes(DateTime now) {
    if (!capable) return false;
    final owner = captureAllowanceOwner();
    if (owner == null) return false;
    int ms;
    try {
      final stored = SharedPreferencesUtil().getString(_outOfMinutesAtPref);
      final separator = stored.indexOf(':');
      if (separator < 0 || stored.substring(separator + 1) != owner.uid) return false;
      ms = int.tryParse(stored.substring(0, separator)) ?? 0;
    } catch (_) {
      return false;
    }
    if (ms <= 0) return false;
    final at = DateTime.fromMillisecondsSinceEpoch(ms, isUtc: true);
    final utcNow = now.toUtc();
    final age = utcNow.difference(at);
    return !age.isNegative && age <= allowanceFreshness && at.year == utcNow.year && at.month == utcNow.month;
  }

  /// Headers for sync uploads: only a phone that can transcribe kept audio asks for it.
  static Map<String, String> headers() => capable ? const {header: '1'} : const {};

  /// Headers for the subscription read, where the header asks for `cloud_held_audio` (contract §3).
  /// Sent while phone-first is [active] in this process, capable or not, so the kill drops it too.
  static Map<String, String> subscriptionHeaders() => active ? const {header: '1'} : const {};
}

/// A recording the server kept on this phone that still waits for on-device transcription.
bool isPhoneKeptWaiting(Wal wal) => wal.processing == WalProcessing.phoneAllowance;

/// Total seconds of [wals] still waiting on this phone.
int phoneKeptSeconds(Iterable<Wal> wals) =>
    wals.where(isPhoneKeptWaiting).fold(0, (sum, wal) => sum + (wal.seconds > 0 ? wal.seconds : 0));
