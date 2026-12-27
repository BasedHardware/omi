// Precondition for the age, ownership and disk policy suites. The warning
// delay itself is exercised with real SQLite files in wal_working_set_test.
import 'package:omi/services/notifications/audio_cleanup_notice.dart';

class PreviouslyWarned extends AudioCleanupNotice {
  @override
  int warnedThrough() => DateTime.utc(2100).millisecondsSinceEpoch ~/ 1000;
}
