// Keeps audio recorded with the user's own transcription provider out of automatic uploads.
// Decided per recording, whatever provider or account is active now.
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal.dart';

/// Only a Sync the user confirms sends such a recording to Omi, and only the recordings that
/// question was about ([approve]). While an own provider or on-device transcription is selected
/// this holds every recording.
/// Audio still on the pendant is not held: it moves to the phone and gets its mark there.
abstract final class OwnProviderHold {
  /// Changes with every approval, for callers that memoize an answer.
  static int revision = 0;

  static bool holds(Wal wal) {
    if (onPendant(wal)) return false;
    final mark = wal.ownProviderAt;
    final own = OwnProviderPeriods.isOpen ||
        OwnProviderPeriods.onPhone ||
        (mark == null ? OwnProviderPeriods.covers(wal.timerStart, wal.seconds) : mark > 0);
    return own && !approved(wal);
  }

  /// The user confirmed sending [wal]. Saved with the recording, until the sign-out.
  static bool approved(Wal wal) => wal.syncApproval != null && wal.syncApproval == OwnProviderPeriods.approval;

  /// What a Sync has to ask about although Omi is selected. A Sync also takes pendant sound kept
  /// for on-device transcription, and downloads what may still be on the pendant from the period.
  static bool asksBeforeSync(Wal wal) {
    if (keptForPhone(wal)) return !approved(wal);
    if (onPendant(wal)) return OwnProviderPeriods.stamp(wal.timerStart, wal.seconds, pendant: wal.device) > 0;
    return !wal.onDeviceOnly && !wal.holdForUser && holds(wal);
  }

  /// Pendant sound for on-device transcription, on the phone or still on the pendant.
  static bool keptForPhone(Wal wal) => onPendant(wal)
      ? OwnProviderPeriods.keepsOnPhone(wal.timerStart, wal.device)
      : wal.processing == WalProcessing.phoneDrain;

  /// Called with the answer to the question, for exactly the [rows] it named. [pendant]: it was
  /// also about what is still on the pendant, up to now. One recording there cannot be named: its
  /// own action only moves it to the phone, where the next question is about it.
  static void approve(Iterable<Wal> rows, {bool pendant = false}) {
    final approval = OwnProviderPeriods.approve(pendant: pendant);
    revision++;
    for (final wal in rows) {
      if (!onPendant(wal)) wal.syncApproval = approval;
    }
  }

  static bool onPendant(Wal wal) => wal.storage == WalStorage.sdcard || wal.storage == WalStorage.flashPage;
}
