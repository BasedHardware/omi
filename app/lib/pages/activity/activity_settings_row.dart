// Opens Activity from Notifications & Display.
// Its indicator follows the signed-in owner's notifications and recordings needing attention.
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/activity/activity_seen.dart';
import 'package:omi/pages/activity/on_this_phone_section.dart';
import 'package:omi/pages/conversations/home_rows.dart' show isFailedConversation;
import 'package:omi/pages/held_audio/processing_backlog_view.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The Activity entry in Notifications & Display. Its dot reflects the same state as the feed.
class ActivitySettingsRow extends StatelessWidget {
  const ActivitySettingsRow({super.key, this.seen, this.pendingWork, this.captureMonitor});

  final ActivitySeen? seen;

  /// Injectable for tests; defaults to [PendingWorkStore.instance].
  final PendingWorkStore? pendingWork;

  /// Injectable for tests; defaults to [CaptureWedgeMonitor.instance].
  final CaptureWedgeMonitor? captureMonitor;

  @override
  Widget build(BuildContext context) {
    final state = seen ?? ActivitySeen.instance;
    final store = pendingWork ?? PendingWorkStore.instance;
    final monitor = captureMonitor ?? CaptureWedgeMonitor.instance;
    // Selected as a joined id string so a list read with the same failures does not rebuild the row.
    final failedIds = context.select<ConversationProvider?, String>((p) => [
          for (final c in p?.conversations ?? const <ServerConversation>[])
            if (isFailedConversation(c) && !c.deleted && !c.discarded) c.id,
        ].join(','));
    final onPhone = context.select<LocalRecordingsProvider?, bool>(OnThisPhoneSection.hasContent);
    final waitingOnServer = context.select<UsageProvider?, bool>(ProcessingBacklogChoiceCard.hasContent);
    return ListenableBuilder(
      listenable:
          Listenable.merge([state.hasNew, store, monitor.hasUnseenCaptureAttention, store.failedConversationsSeen]),
      builder: (context, child) {
        // A failure Activity lists under its attention row, or not at all once dismissed, is not a
        // failed row there, so it does not keep the dot lit.
        final hidden = failedIds.isEmpty ? const <String>{} : store.attentionConversationIds;
        final failedUnseen = failedIds.isNotEmpty &&
            store.hasUnseenFailedConversation(failedIds.split(',').where((id) => !hidden.contains(id)));
        final attention = store.attention.any((item) => !item.seen) ||
            monitor.hasUnseenCaptureAttention.value ||
            failedUnseen ||
            onPhone ||
            waitingOnServer;
        final hasNew = (state.hasNew.value && state.describesCurrentOwner) || attention;
        void open() => openSettingsDestination(context, SettingsDestination.activity);
        return Semantics(
          label: attention
              ? context.l10n.activityAttentionSemantics
              : hasNew
                  ? context.l10n.activityNewSemantics
                  : context.l10n.activity,
          button: true,
          excludeSemantics: true,
          onTap: open,
          child: OmiSettingsRow(
            key: const ValueKey('settings_row_activity'),
            title: context.l10n.activity,
            leading: const FaIcon(FontAwesomeIcons.bell),
            trailing: hasNew
                ? Container(
                    key: ValueKey(attention ? 'activity_attention_dot' : 'activity_unread_dot'),
                    width: 8,
                    height: 8,
                    decoration: BoxDecoration(
                      color: attention ? OmiColors.warning : OmiColors.accent,
                      shape: BoxShape.circle,
                    ),
                  )
                : null,
            showChevron: true,
            onTap: open,
          ),
        );
      },
    );
  }
}
