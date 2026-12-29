// First-hour experiment eligibility and measurement for new iPhone owners.
// Recorded time and next-day return both use device time, so late sync cannot move a session.
import 'dart:convert';

import 'package:crypto/crypto.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/capture_coordinator.dart';

enum FirstHourArm { usualHome, invitation }

typedef FirstHourSpan = ({DateTime start, DateTime end, CaptureSource source, DeviceType? device, bool sample});

/// Evaluate at the first unobstructed Home opportunity, before drawing either arm.
abstract final class FirstHour {
  static const day = Duration(hours: 24);
  static const goal = Duration(hours: 1);

  static FirstHourArm? assignment({
    required String uid,
    required bool isIPhone,
    required bool enabled,
    required DateTime? firstPairedAt,
    required DateTime now,
    required bool onboardingComplete,
    required DeviceType? connectedDevice,
    required bool homeUnobstructed,
  }) {
    if (!enabled ||
        !isIPhone ||
        uid.isEmpty ||
        firstPairedAt == null ||
        !onboardingComplete ||
        connectedDevice != DeviceType.omi ||
        !homeUnobstructed) {
      return null;
    }
    final elapsed = now.difference(firstPairedAt);
    if (elapsed.isNegative || elapsed >= day) return null;

    // Independent of paywall assignment, including accounts that never saw a paywall.
    final bytes = sha256.convert(utf8.encode('first-hour-v1:$uid')).bytes;
    final bucket = (bytes[0] << 8) | bytes[1];
    return bucket < 6554 ? FirstHourArm.usualHome : FirstHourArm.invitation;
  }

  /// Use the original start of a distinct speech session, never the time of a sync or resume.
  static bool countsAsReturn({
    required DateTime assignedAt,
    required DateTime sessionStartedAt,
    required CaptureSource source,
    required DeviceType? device,
    required bool hasSpeech,
  }) {
    if (source != CaptureSource.pendant || device != DeviceType.omi || !hasSpeech) return false;
    final elapsed = sessionStartedAt.difference(assignedAt);
    return elapsed >= day && elapsed < day * 2;
  }

  /// Merge overlapping live and synced audio for this account in the data isolate.
  /// Disconnected and muted gaps have no recorded spans.
  static Duration progress({
    required DateTime assignedAt,
    required DateTime? startedAt,
    required DateTime now,
    required Iterable<FirstHourSpan> spans,
  }) {
    if (startedAt == null || startedAt.isBefore(assignedAt)) return Duration.zero;
    final deadline = assignedAt.add(day);
    final until = now.isBefore(deadline) ? now : deadline;
    if (!startedAt.isBefore(until)) return Duration.zero;
    final recorded = spans
        .where((span) =>
            !span.sample &&
            span.source == CaptureSource.pendant &&
            span.device == DeviceType.omi &&
            span.end.isAfter(startedAt) &&
            span.start.isBefore(until))
        .toList()
      ..sort((a, b) => a.start.compareTo(b.start));
    var cursor = startedAt;
    var total = Duration.zero;
    for (final span in recorded) {
      final start = span.start.isAfter(cursor) ? span.start : cursor;
      final end = span.end.isBefore(until) ? span.end : until;
      if (!end.isAfter(start)) continue;
      total += end.difference(start);
      if (total >= goal) return goal;
      cursor = end;
    }
    return total;
  }
}
