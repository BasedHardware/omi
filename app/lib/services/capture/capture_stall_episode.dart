// SCA-6567: the capture-stall episodes of one evaluation as typed analytics, and what the day record
// keeps about sending them. A stall is judged only at existing events (the sync inventory refresh,
// an upload completing, a connectivity restore): no timer, no BLE read, no request. Entry and clear
// are each sent at most once per local day and condition, so a long stall is one entry and one
// clear, not a row per refresh; a clear never goes out without the entry of the same episode.
// Nothing is shown (SCA-6567 ruling 15, 2026-12-04).

import 'package:flutter/foundation.dart';

import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_stall_ledger.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

/// One episode transition of one condition, in the state the evaluation saw. [toEvent] is the
/// registered `Capture Stall Episode`: pending audio as a closed bucket, never a recording, WAL or
/// device identifier.
@immutable
class CaptureStallTransition {
  const CaptureStallTransition({
    required this.transition,
    required this.condition,
    required this.pendingSeconds,
    required this.stalledHours,
    required this.networkUp,
    required this.deviceConnected,
  });

  final CaptureStallEpisodeTransition transition;
  final CaptureStallEpisodeCondition condition;

  /// Kept audio waiting at the evaluation, in seconds.
  final int pendingSeconds;

  /// Whole hours without progress at entry; at clear, the whole hours from the entry to the clear.
  final int stalledHours;
  final bool networkUp;
  final bool deviceConnected;

  /// An episode's entry, as against its clear.
  bool get isEntry => transition == CaptureStallEpisodeTransition.entered;

  CaptureStallEpisode toEvent() => CaptureStallEpisode(
        transition: transition,
        condition: condition,
        pendingSecondsBucket: captureStallPendingBucket(pendingSeconds),
        stalledHours: stalledHours,
        networkUp: networkUp,
        deviceConnected: deviceConnected,
      );

  @override
  bool operator ==(Object other) =>
      other is CaptureStallTransition &&
      other.transition == transition &&
      other.condition == condition &&
      other.pendingSeconds == pendingSeconds &&
      other.stalledHours == stalledHours &&
      other.networkUp == networkUp &&
      other.deviceConnected == deviceConnected;

  @override
  int get hashCode => Object.hash(transition, condition, pendingSeconds, stalledHours, networkUp, deviceConnected);

  @override
  String toString() => '${condition.wireName} ${transition.wireName}';
}

/// The episode transitions of one evaluation, condition A's before condition B's. An entry is a
/// condition firing with no episode open before it ([prior]'s episode start is null, or that
/// episode cleared on this same evaluation); a clear is the episode start the verdict reports as
/// ended by real progress, and only for an episode whose entry was sent ([prior]'s mark): one
/// opened while the flag was unresolved, or past the day's cap, has no entry row, so it never ends
/// in a clear row without one. A condition still firing in an open episode, or lapsed with the
/// episode still open, reports nothing.
List<CaptureStallTransition> captureStallTransitions(
  CaptureStallSnapshot snapshot,
  CaptureStallClocks? prior,
  CaptureStallVerdict verdict,
  DateTime now,
) {
  final transitions = <CaptureStallTransition>[];

  void judge({
    required CaptureStallEpisodeCondition condition,
    required bool fired,
    required DateTime? openEpisode,
    required bool entrySent,
    required DateTime? clearedEpisode,
    required Duration pending,
    required Duration stalledFor,
  }) {
    void add(CaptureStallEpisodeTransition transition, int stalledHours) {
      transitions.add(CaptureStallTransition(
        transition: transition,
        condition: condition,
        pendingSeconds: pending.inSeconds,
        stalledHours: stalledHours,
        networkUp: snapshot.hasNetwork,
        deviceConnected: snapshot.connectedDeviceId != null,
      ));
    }

    // Clear before entry: one evaluation can end an episode and start the next, in that order.
    if (clearedEpisode != null && entrySent) {
      add(CaptureStallEpisodeTransition.cleared, now.difference(clearedEpisode).inHours);
    }
    if (fired && (openEpisode == null || clearedEpisode != null)) {
      add(CaptureStallEpisodeTransition.entered, stalledFor.inHours);
    }
  }

  judge(
    condition: CaptureStallEpisodeCondition.phoneQueue,
    fired: verdict.phoneFired,
    openEpisode: prior?.phoneFiredAt,
    entrySent: prior?.phoneEpisodeEntrySent ?? false,
    clearedEpisode: verdict.phoneClearedFiredAt,
    pending: verdict.phonePending,
    stalledFor: verdict.phoneStalledFor,
  );
  judge(
    condition: CaptureStallEpisodeCondition.deviceAudio,
    fired: verdict.deviceFired,
    openEpisode: prior?.deviceFiredAt,
    entrySent: prior?.deviceEpisodeEntrySent ?? false,
    clearedEpisode: verdict.deviceClearedFiredAt,
    pending: verdict.devicePending,
    stalledFor: verdict.deviceStalledFor,
  );
  return transitions;
}

/// Pending audio in widening buckets. Each bound is exclusive: `to_15_min` is under 15 min,
/// `over_480_min` is 8 h or more.
CaptureStallEpisodePendingSecondsBucket captureStallPendingBucket(int seconds) {
  if (seconds < 15 * 60) return CaptureStallEpisodePendingSecondsBucket.to15Min;
  if (seconds < 30 * 60) return CaptureStallEpisodePendingSecondsBucket.to30Min;
  if (seconds < 60 * 60) return CaptureStallEpisodePendingSecondsBucket.to60Min;
  if (seconds < 120 * 60) return CaptureStallEpisodePendingSecondsBucket.to120Min;
  if (seconds < 240 * 60) return CaptureStallEpisodePendingSecondsBucket.to240Min;
  if (seconds < 480 * 60) return CaptureStallEpisodePendingSecondsBucket.to480Min;
  return CaptureStallEpisodePendingSecondsBucket.over480Min;
}

/// Which of the day's episodes the device already sent. The marks stay local: the daily event
/// reports whether a condition held, never what was sent.
extension CaptureStallDaySent on CaptureStallDay {
  /// Whether [transition] was already sent on this day.
  bool alreadySent(CaptureStallTransition transition) => switch (transition.transition) {
        CaptureStallEpisodeTransition.entered => switch (transition.condition) {
            CaptureStallEpisodeCondition.phoneQueue => phoneEntrySent,
            CaptureStallEpisodeCondition.deviceAudio => deviceEntrySent,
          },
        CaptureStallEpisodeTransition.cleared => switch (transition.condition) {
            CaptureStallEpisodeCondition.phoneQueue => phoneClearSent,
            CaptureStallEpisodeCondition.deviceAudio => deviceClearSent,
          },
      };

  /// This record with [transitions] marked sent.
  CaptureStallDay withSent(Iterable<CaptureStallTransition> transitions) {
    bool any(CaptureStallEpisodeTransition transition, CaptureStallEpisodeCondition condition) =>
        transitions.any((t) => t.transition == transition && t.condition == condition);
    return CaptureStallDay(
      variant: variant,
      phoneFired: phoneFired,
      deviceFired: deviceFired,
      phoneCleared24h: phoneCleared24h,
      deviceCleared24h: deviceCleared24h,
      phoneEntrySent:
          phoneEntrySent || any(CaptureStallEpisodeTransition.entered, CaptureStallEpisodeCondition.phoneQueue),
      deviceEntrySent:
          deviceEntrySent || any(CaptureStallEpisodeTransition.entered, CaptureStallEpisodeCondition.deviceAudio),
      phoneClearSent:
          phoneClearSent || any(CaptureStallEpisodeTransition.cleared, CaptureStallEpisodeCondition.phoneQueue),
      deviceClearSent:
          deviceClearSent || any(CaptureStallEpisodeTransition.cleared, CaptureStallEpisodeCondition.deviceAudio),
    );
  }
}

/// The episode a clear may follow. The day record caps a transition per day; the detector keeps,
/// per episode, whether its entry went out, because only that episode may send a clear.
extension CaptureStallTransitionSent on CaptureStallTransition {
  /// Keeps it in [detector] that this entry was sent, so its episode may send its clear. Nothing
  /// to keep for a clear.
  void markSentIn(CaptureStallDetector detector) {
    if (!isEntry) return;
    detector.markEpisodeEntrySent(
      phone: condition == CaptureStallEpisodeCondition.phoneQueue,
      device: condition == CaptureStallEpisodeCondition.deviceAudio,
    );
  }
}
