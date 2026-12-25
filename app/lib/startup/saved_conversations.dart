// The reader's own conversations as this phone last saved them, to read while the launch checks run.
// Titles, days and lengths only: nothing opens, nothing is asked of the server, nothing is written.
import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/widgets/date_list_item.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/conversations/conversation_title.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Saved rows of [ownerUid] and nobody else. Unfinished and locked ones are left to Home, which knows
/// what they are now.
Future<List<ServerConversation>> readSavedConversations(String ownerUid) async {
  final prefs = SharedPreferencesUtil();
  if (ownerUid.isEmpty || prefs.uid != ownerUid) return const [];
  final rows = await prefs.loadCachedConversations(expectedOwnerUid: ownerUid);
  return rows
      .where((c) =>
          !c.deleted && !c.discarded && !c.isMergedDonor && !c.isLocked && c.status == ConversationStatus.completed)
      .toList()
    ..sort((a, b) => _at(b).compareTo(_at(a)));
}

DateTime _at(ServerConversation c) => (c.startedAt ?? c.createdAt).toLocal();

class SavedConversations extends StatelessWidget {
  const SavedConversations({super.key, required this.rows});

  final List<ServerConversation> rows;

  @override
  Widget build(BuildContext context) => ListView.builder(
        key: const Key('launch_saved_conversations'),
        padding: const EdgeInsets.only(bottom: OmiSpacing.xl),
        itemCount: rows.length,
        itemBuilder: (context, index) {
          final row = rows[index];
          final at = _at(row);
          final startsDay = index == 0 || !DateUtils.isSameDay(_at(rows[index - 1]), at);
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (startsDay) DateListItem(date: at, isFirst: index == 0),
              _row(context, row, at),
            ],
          );
        },
      );

  Widget _row(BuildContext context, ServerConversation row, DateTime at) {
    final l10n = context.l10n;
    final dates = OmiDateFormat.of(context);
    final title = presentableConversationTitle(row);
    final seconds = row.getDurationInSeconds();
    return HomeRowShell(
      tile: Container(
        width: HomeRowShell.tileExtent,
        height: HomeRowShell.tileExtent,
        alignment: Alignment.center,
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.mdAll),
        child: Text(row.structured.getEmoji(), textScaler: TextScaler.noScaling, style: OmiType.title3),
      ),
      title: title.isNotEmpty ? title : transcriptFallbackTitle(row) ?? recordingFallbackTitle(row, l10n, dates: dates),
      subtitle: [dates.time(at), if (seconds > 0) OmiDuration.compact(seconds, l10n)].join(' · '),
    );
  }
}
