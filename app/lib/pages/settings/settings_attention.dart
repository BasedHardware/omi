// What the dot on Home's gear says, and which Settings row it leads to (David, 2026-12-06).
//
// Home stays calm: a failed summary, a recording kept only on this phone or an update waiting does
// not get a Home row. Instead the gear carries one small dot. It is orange when something in Settings
// needs the reader: a failed conversation or summary, or a failed recording they can retry, that
// Activity log has not shown yet, or recordings kept only on this phone. It is the accent colour for
// news: an app update, or a firmware update for the paired device. Audio waiting on the server never
// lights it: that wait is normal and shows on most days (David, 2026-12-04).

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversations/home_rows.dart' show isFailedConversation;
import 'package:omi/pages/conversations/recording_blocks.dart' show failedRecordings;
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/header_circle_button.dart';

/// The gear dot: none, news (accent) or something to do (orange).
enum SettingsAttention { none, info, action }

/// Pure, so the precedence is tested without widgets: something to do wins over news.
SettingsAttention settingsAttention({
  required bool failedUnseen,
  required bool onlyOnPhone,
  required bool appUpdate,
  required bool firmwareUpdate,
}) {
  if (failedUnseen || onlyOnPhone) return SettingsAttention.action;
  if (appUpdate || firmwareUpdate) return SettingsAttention.info;
  return SettingsAttention.none;
}

/// A conversation Activity log lists with Try Again: it failed, or its summary did. Home shows
/// neither as a problem any more.
bool needsRetryInActivity(ServerConversation c) =>
    !c.deleted && !c.discarded && (isFailedConversation(c) || c.showsSummaryRetry);

/// What lights Activity log's row and the action half of the gear dot.
typedef ActivityLogAttention = ({bool failedUnseen, bool onlyOnPhone});

/// Rebuilds [builder] with the gear's state and Activity log's part of it. Reads the conversation
/// list, failed recordings, recordings on this phone, the paired device and the app update notice;
/// [store] and [appUpdate] are injectable for tests.
class SettingsAttentionBuilder extends StatelessWidget {
  const SettingsAttentionBuilder({super.key, required this.builder, this.store, this.appUpdate});

  final Widget Function(BuildContext context, SettingsAttention attention, ActivityLogAttention activity) builder;
  final PendingWorkStore? store;
  final AppUpdateNotice? appUpdate;

  @override
  Widget build(BuildContext context) {
    final pending = store ?? PendingWorkStore.instance;
    final update = appUpdate ?? AppUpdateNotice.instance;
    // Selected as a joined id string so a list read with the same failures does not rebuild.
    final failedIds = context.select<ConversationProvider?, String>((p) => [
          for (final c in p?.conversations ?? const <ServerConversation>[])
            if (needsRetryInActivity(c)) c.id,
        ].join(','));
    FailedRecordings failedOnPhone(SyncProvider? p) =>
        p == null ? FailedRecordings.none : failedRecordings(p.derivedWals, pending.session?.ownerUid);
    context.select<SyncProvider?, FailedRecordings>(failedOnPhone);
    final sync = Provider.of<SyncProvider?>(context, listen: false);
    final onlyOnPhone = context
        .select<LocalRecordingsProvider?, bool>((provider) => provider?.recordings.any((r) => !r.isBusy) == true);
    final firmware = context.select<DeviceProvider?, bool>((d) => d?.havingNewFirmware == true);
    Widget attentionNow() => ListenableBuilder(
          listenable: Listenable.merge([pending, pending.failedConversationsSeen, update]),
          builder: (context, _) {
            // Recordings are read here too: a session change resets the store without a sync change.
            // A failure Activity lists under its attention row, or not at all once dismissed, does not
            // keep the dot lit.
            final hidden = failedIds.isEmpty ? const <String>{} : pending.attentionConversationIds;
            final failedUnseen = pending.hasUnseenFailedRecording(failedOnPhone(sync)) ||
                (failedIds.isNotEmpty &&
                    pending.hasUnseenFailedConversation(failedIds.split(',').where((id) => !hidden.contains(id))));
            final attention = settingsAttention(
              failedUnseen: failedUnseen,
              onlyOnPhone: onlyOnPhone,
              appUpdate: update.available,
              firmwareUpdate: firmware,
            );
            return builder(context, attention, (failedUnseen: failedUnseen, onlyOnPhone: onlyOnPhone));
          },
        );
    // The cached uid can be written after the session change that reset the store.
    return StreamBuilder<void>(
      stream: SharedPreferencesUtil().accountBtDeviceChanges,
      builder: (context, _) => attentionNow(),
    );
  }
}

/// Home's Settings gear with its dot: orange when something in Settings needs the reader, accent for
/// an update, none otherwise. The screen reader hears the same.
class SettingsGearButton extends StatelessWidget {
  const SettingsGearButton(
      {super.key, this.fill, this.diameter = kHeaderCircleDiameter, required this.onTap, this.store, this.appUpdate});

  final Color? fill;
  final double diameter;
  final VoidCallback onTap;
  final PendingWorkStore? store;
  final AppUpdateNotice? appUpdate;

  @override
  Widget build(BuildContext context) {
    return SettingsAttentionBuilder(
      store: store,
      appUpdate: appUpdate,
      builder: (context, attention, _) {
        final l10n = context.l10n;
        final note = switch (attention) {
          SettingsAttention.action => l10n.activityNeedsAttention,
          SettingsAttention.info => l10n.updateAvailableTitle,
          SettingsAttention.none => null,
        };
        return HeaderCircleButton(
          color: fill,
          diameter: diameter,
          semanticLabel: note == null ? l10n.settings : '${l10n.settings}, $note',
          showDot: attention != SettingsAttention.none,
          dotColor: attention == SettingsAttention.action ? OmiColors.warning : null,
          icon: FaIcon(FontAwesomeIcons.gear, size: 16, color: OmiColors.textSecondary),
          onTap: onTap,
        );
      },
    );
  }
}
