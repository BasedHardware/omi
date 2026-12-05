import 'package:omi/backend/schema/review.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/review/widgets/recent_change_groups.dart';

/// Changes Omi made on its own in one pass: the same kind of change on the same local day. Dream
/// tidies many people (or memories, or tasks) at once, and the Activity log shows that pass as one
/// row ("Tidied up 24 people") with one Review and one Undo.
class ChangeBatch {
  ChangeBatch(this.section, this.day, this.changes);

  final RecentChangeSection section;

  /// The local day the batch ran.
  final DateTime day;

  /// Newest first.
  final List<ReviewChange> changes;

  ReviewChange get latest => changes.first;
  List<ReviewChange> get active => changes.where((c) => !c.undone).toList(growable: false);
  bool get allUndone => changes.every((c) => c.undone);

  String get key => '${section.name}:${day.toIso8601String()}';

  /// What the batch did, in a few words.
  String title(AppLocalizations l10n) {
    if (changes.length == 1) return latest.title;
    final n = changes.length;
    return switch (section) {
      RecentChangeSection.people => l10n.activityLogTidiedPeople(n),
      RecentChangeSection.memories => l10n.activityLogChangedMemories(n),
      RecentChangeSection.tasks => l10n.activityLogChangedTasks(n),
      RecentChangeSection.terms => l10n.activityLogFixedTerms(n),
      RecentChangeSection.titles || RecentChangeSection.conversations => l10n.activityLogChangedConversations(n),
      RecentChangeSection.other => l10n.activityLogMadeChanges(n),
    };
  }
}

/// Whether Omi made [change] itself. A transcript the user corrected is journaled as a change too
/// (`edit_kind: transcript`, authority user, so it can be undone), but it is not Omi's.
bool madeByOmi(ReviewChange change) => change.editKind != 'transcript';

DateTime _localDay(DateTime at) {
  final local = at.toLocal();
  return DateTime(local.year, local.month, local.day);
}

/// [changes] Omi made in batches, newest batch first.
List<ChangeBatch> batchChanges(Iterable<ReviewChange> changes) {
  final byKey = <(RecentChangeSection, DateTime), List<ReviewChange>>{};
  for (final change in changes.where(madeByOmi)) {
    (byKey[(recentChangeSection(change), _localDay(change.createdAt))] ??= []).add(change);
  }
  return [
    for (final MapEntry(key: (section, day), value: list) in byKey.entries)
      ChangeBatch(section, day, [...list]..sort((a, b) => b.createdAt.compareTo(a.createdAt))),
  ]..sort((a, b) => b.latest.createdAt.compareTo(a.latest.createdAt));
}

/// The Day page's one-line note: how many people Omi tidied up that day and how many other changes
/// it made, from changes not undone.
({int people, int other}) dayChangeCounts(Iterable<ReviewChange> changes, DateTime day) {
  var people = 0;
  var other = 0;
  final target = DateTime(day.year, day.month, day.day);
  for (final change in changes) {
    if (change.undone || !madeByOmi(change) || _localDay(change.createdAt) != target) continue;
    if (recentChangeSection(change) == RecentChangeSection.people) {
      people++;
    } else {
      other++;
    }
  }
  return (people: people, other: other);
}
