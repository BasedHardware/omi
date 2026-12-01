import 'package:omi/services/experiments/phone_first_gate.dart';
import 'dart:convert';

import 'package:omi/backend/preferences.dart';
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
  static const _capablePref = 'phoneFirstCapable';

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

  /// Last capability the on-device controller computed, persisted so an upload that starts before
  /// the controller loads still carries the right header.
  static bool get capable {
    try {
      return SharedPreferencesUtil().getBool(_capablePref);
    } catch (_) {
      return false;
    }
  }

  static Future<void> setCapable(bool value) async {
    if (capable == value) return;
    try {
      await SharedPreferencesUtil().saveBool(_capablePref, value);
    } catch (_) {
      // The header falls back to absent (server parks as today).
    }
  }

  /// Headers for sync uploads: only a phone that can transcribe kept audio asks for it.
  static Map<String, String> headers() => capable ? const {header: '1'} : const {};

  /// Headers for the subscription read. There the header only says "this app reads
  /// `cloud_held_audio`" (contract §3), which every build with this code does, capable or not.
  static const subscriptionHeaders = {header: '1'};
}

/// A recording the server kept on this phone that still waits for on-device transcription.
bool isPhoneKeptWaiting(Wal wal) =>
    wal.keptForAllowance &&
    wal.onDeviceOnly &&
    wal.status == WalStatus.miss &&
    wal.onDeviceConversation == null &&
    wal.onDevicePreparedUpload == null;

/// Total seconds of [wals] still waiting on this phone.
int phoneKeptSeconds(Iterable<Wal> wals) =>
    wals.where(isPhoneKeptWaiting).fold(0, (sum, wal) => sum + (wal.seconds > 0 ? wal.seconds : 0));
