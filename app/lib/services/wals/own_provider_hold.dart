// Keeps audio recorded with the user's own transcription provider out of automatic uploads.
// Decided per recording, whatever provider or account is active now.
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal.dart';

/// Only a Sync the user confirms sends such a recording to Omi. Audio still on the pendant is not
/// held: it moves to the phone and gets its mark there.
abstract final class OwnProviderHold {
  static int? _session;
  static final Set<String> _approvedIds = {};

  /// Changes with every approval, for callers that memoize an answer.
  static int revision = 0;

  static bool holds(Wal wal) {
    if (wal.storage == WalStorage.sdcard || wal.storage == WalStorage.flashPage) return false;
    final mark = wal.ownProviderAt;
    final own = mark == null ? OwnProviderPeriods.covers(wal.timerStart, wal.seconds) : mark > 0;
    return own && !_approved(wal, mark);
  }

  /// The user confirmed a Sync: it covers everything recorded so far, also on the pendant, and
  /// goes on after a restart.
  static void approveRecorded() {
    revision++;
    OwnProviderPeriods.approveRecorded();
  }

  /// The user confirmed this recording's own action. Kept until the app closes.
  static void approve(Wal wal) {
    final session = SharedPreferencesUtil().accountSession;
    if (_session != session) _approvedIds.clear();
    _session = session;
    revision++;
    _approvedIds.add(wal.id);
  }

  static bool _approved(Wal wal, int? mark) {
    if (_approvedIds.contains(wal.id) && _session == SharedPreferencesUtil().accountSession) return true;
    final until = OwnProviderPeriods.approvedUntil;
    // A row without a mark is older than marks, so than any approval.
    return until > 0 && (mark ?? 0) <= until;
  }
}
