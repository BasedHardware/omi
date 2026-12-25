// Keeps audio recorded with the user's own transcription provider out of automatic uploads.
// Decided per recording, whatever provider or account is active now.
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal.dart';

/// Only a Sync the user taps sends such a recording to Omi. The approval lives in memory for one
/// account session: after a restart or a sign-out, what is left waits for the next tap.
abstract final class OwnProviderHold {
  static int? _session;
  static int _approvedUntil = 0;
  static final Set<String> _approvedIds = {};

  static bool holds(Wal wal) =>
      !OwnProviderPeriods.isEmpty && OwnProviderPeriods.covers(wal.timerStart, wal.seconds) && !_approved(wal);

  /// The user confirmed a Sync: it covers everything recorded so far, also on the pendant.
  static void approveRecorded() {
    _enterSession();
    _approvedUntil = _nowSeconds();
  }

  /// The user tapped this recording's own action.
  static void approve(Wal wal) {
    _enterSession();
    _approvedIds.add(wal.id);
  }

  static bool _approved(Wal wal) {
    if (_session != SharedPreferencesUtil().accountSession) return false;
    // A wrong pendant clock can date audio in the future; it existed at the tap all the same.
    return _approvedIds.contains(wal.id) ||
        (_approvedUntil > 0 && (wal.timerStart <= _approvedUntil || wal.timerStart > _nowSeconds()));
  }

  static void _enterSession() {
    final session = SharedPreferencesUtil().accountSession;
    if (_session == session) return;
    _session = session;
    _approvedUntil = 0;
    _approvedIds.clear();
  }

  static int _nowSeconds() => DateTime.now().millisecondsSinceEpoch ~/ 1000;
}
