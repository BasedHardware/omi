import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_meta.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/share.dart';
import 'package:omi/pages/conversation_detail/share_flow.dart';
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/conversation_detail/widgets/calendar_event_sheets.dart';
import 'package:omi/pages/conversation_detail/widgets/capture_recordings.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_chip.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_entity_chips.dart';
import 'package:omi/pages/conversations/conversation_action_analytics.dart';
import 'package:omi/pages/conversations/home/home_model.dart' show isUnnamedUnfinishedRecording;
import 'package:omi/pages/conversations/widgets/move_to_folder_sheet.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/utils/conversations/capture_groups.dart';
import 'package:omi/utils/conversations/conversation_title.dart';
import 'package:omi/utils/folders/folder_icon_mapper.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_pause_button.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The conversation page's header (v3), shared by both tabs so switching between Summary and
/// Transcript never loses the title or the facts.
///
/// The title in large type (tap to rename), then one row of outlined chips: when it started and how
/// long it ran, and — when they apply — its folder, who spoke and the event's recordings. Visibility
/// lives in the ⋯ menu ([ConversationVisibilitySheet]).
class ConversationDetailHeader extends StatelessWidget {
  const ConversationDetailHeader({super.key, required this.onOpenRecordings, this.onSelectPeople, this.ended = false});

  /// Reliability experiment fast_end_feedback: End was pressed on this page, which stays. The header
  /// stops saying Live from that tap, before the server reports the conversation ended.
  final bool ended;
  final VoidCallback? onSelectPeople;

  /// Opens the recordings sheet for an event several devices recorded.
  final void Function(List<CaptureRecording> recordings) onOpenRecordings;

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<ConversationDetailProvider>();
    final conversation = provider.conversationOrNull;
    if (conversation == null) return const SizedBox.shrink();
    final paused = !ended &&
        conversation.v3?.tileState == ConversationTileState.live &&
        LiveConversationPauseButton.pausedFor(context, conversation);
    final recordings = CaptureGroupPresentation.recordings(conversation);
    final incomplete = context.select<SyncProvider?, bool>(
        (sync) => sync?.derivedWals.hasIncompleteTranscript(SharedPreferencesUtil().uid, conversation.id) ?? false);
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.md, OmiSpacing.sm),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _titleRow(context, provider, conversation, paused: paused),
          const SizedBox(height: 14),
          Consumer<FolderProvider>(
            builder: (context, folderProvider, _) {
              final folderId = conversation.folderId;
              final folder = folderId == null ? null : folderProvider.getFolderById(folderId);
              final people = _people(context, conversation);
              final peopleLabel = ConversationDetailMeta.peopleLabel(
                people.named,
                people.unnamed,
                uncounted: people.uncounted,
                summary: (first, others) => context.l10n.participantsSummary(first, others),
                uncountedSummary: context.l10n.participantsSummaryUncounted,
              );
              return Wrap(
                spacing: 8,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  _whenChip(context, conversation, paused: paused),
                  if (conversation.captureCoverage == 'incomplete' || incomplete)
                    ConversationDetailChip(
                      key: const Key('conversation_partial_recording'),
                      icon: const Icon(Icons.mic_none_outlined),
                      label: context.l10n.partialRecording,
                    ),
                  // Only a filed conversation shows its folder; Move to Folder is in the ⋯ menu.
                  if (folder != null) _FolderChip(conversation: conversation, folder: folder),
                  if (peopleLabel != null)
                    _peopleChip(
                      context,
                      conversation,
                      peopleLabel,
                      ConversationDetailMeta.avatars(people.named, people.unnamed, uncounted: people.uncounted),
                    ),
                  if (recordings.isNotEmpty)
                    CaptureRecordingsChip(
                      recordings: recordings,
                      onTap: () {
                        trackConversationAction(
                          ConversationActionAction.recordingsOpen,
                          ConversationActionSurface.detailBody,
                        );
                        onOpenRecordings(recordings);
                      },
                    ),
                ],
              );
            },
          ),
          ConversationEntityChips(conversationId: conversation.id),
        ],
      ),
    );
  }

  Widget _titleRow(BuildContext context, ConversationDetailProvider provider, ServerConversation conversation,
      {required bool paused}) {
    final v3 = context.watch<ConversationsV3Provider?>();
    final titleStyle = OmiType.title1.copyWith(height: 1.15, letterSpacing: -0.4);
    if (conversation.discarded) return Text(context.l10n.discardedConversation, style: titleStyle);
    // The title field falls back to the recording date when an older status placeholder would
    // contradict the current admission shown in Summary.
    return ValueListenableBuilder<Map<String, DateTime>>(
      valueListenable: TranscriptionPendingConversations.ids,
      builder: (context, _, __) {
        final transcriptTitle = transcriptFallbackTitle(conversation);
        // An empty display shows the hint: "Listening" while the conversation awaits its name
        // (always, with the reliability experiment title_at_end, until it ends).
        String display(String stored) {
          final canonical = TranscriptionPendingConversations.replacesTitle(conversation, title: stored) ||
                  awaitsLiveTitle(conversation, title: stored) ||
                  isUnnamedUnfinishedRecording(conversation, title: stored)
              ? ''
              : presentableConversationTitle(conversation, title: stored);
          return v3?.endTitleFor(conversation.id, canonicalTitle: canonical) ?? canonical;
        }

        // While the summary is written, the first transcript words are no name, whether the server
        // stored them as one or this page would fall back to them.
        final naming = _isNaming(provider, conversation, v3: v3?.v3 ?? false);
        bool unnamed(String stored) {
          if (!naming || conversation.v3?.titleLocked == true) return false;
          final shown = display(stored);
          return shown.isEmpty || shown == transcriptTitle;
        }

        final early = provider.generatingTitle;
        return ConversationTitleField(
          focusNode: provider.titleFocusNode,
          controller: provider.titleController,
          style: titleStyle,
          displayText: (stored) => early != null && unnamed(stored) ? early : display(stored),
          generatingLabel: (stored) => early == null && unnamed(stored) ? context.l10n.summaryGeneratingTitle : null,
          // A hint shows only while the field is empty, so a live conversation's empty field reads
          // Listening even if the server named it during an edit that skipped the server title.
          hintText: conversation.v3?.tileState == ConversationTileState.live && !ended
              ? (paused ? context.l10n.conversationTab : context.l10n.listening)
              : naming
                  ? early ?? context.l10n.summaryGeneratingTitle
                  : conversation.structured.title.isNotEmpty && isUnnamedUnfinishedRecording(conversation)
                      ? unfinishedRecordingTitle(conversation, context.l10n, OmiDateFormat.of(context))
                      : transcriptTitle ??
                          recordingFallbackTitle(conversation, context.l10n, dates: OmiDateFormat.of(context)),
        );
      },
    );
  }

  /// Whether a summary being written may still name the conversation: the reader's own request, or
  /// the server's after a v3 conversation ended.
  bool _isNaming(ConversationDetailProvider provider, ServerConversation conversation, {required bool v3}) {
    if (provider.isReprocessingOpenConversation) return true;
    // A name that arrived stays up until the stored one replaces it, even once the stream is over.
    if (!v3 || (provider.generatingTitle == null && (provider.liveSummarySettled || provider.processingReadsPaused))) {
      return false;
    }
    final state = conversation.v3?.tileState;
    return state == ConversationTileState.writing || (ended && state == ConversationTileState.live);
  }

  /// "Today 12:40 PM · 14m": when it started and how long it ran, the list row's length rule. A
  /// linked calendar event shows its logo and opens the event. A v3 conversation still in progress
  /// shows "● Live · 11m": the running length its Home row shows.
  Widget _whenChip(BuildContext context, ServerConversation conversation, {required bool paused}) {
    final live = !ended &&
        context.select<ConversationsV3Provider?, bool>((p) => p?.v3 ?? false) &&
        conversation.v3?.tileState == ConversationTileState.live;
    if (live) {
      Widget tag(BuildContext context, String duration) => ConversationDetailChip.liveStatus(context,
          key: const Key('conversation_when_live'), paused: paused, length: duration);
      if (paused) return tag(context, '');

      if (ExperimentalDesign.of(context)) {
        return LiveRunningLength.forConversation(
          context,
          conversation: conversation,
          builder: (context, length) =>
              tag(context, length.isEmpty ? conversationDurationLabel(conversation, context.l10n) : length),
        );
      }
      return tag(context, conversationDurationLabel(conversation, context.l10n));
    }
    final dates = OmiDateFormat.of(context);
    final start = conversation.startedAt ?? conversation.createdAt;
    final duration = conversationDurationLabel(conversation, context.l10n);
    final label = ['${dates.dayHeader(start)} ${dates.time(start)}', if (duration.isNotEmpty) duration].join(' · ');
    final calendarEvent = conversation.calendarEvent;
    final chip = ConversationDetailChip(
      key: const Key('conversation_when'),
      icon: calendarEvent == null
          ? const Icon(Icons.calendar_today_outlined)
          : ClipRRect(
              borderRadius: const BorderRadius.all(Radius.circular(3)),
              child: Image.asset('assets/integration_app_logos/google-calendar.png', width: 15, height: 15),
            ),
      label: label,
    );
    if (calendarEvent == null) return Semantics(label: label, excludeSemantics: true, child: chip);
    return Semantics(
      button: true,
      label: label,
      excludeSemantics: true,
      child: GestureDetector(onTap: () => _showCalendarEvent(context, calendarEvent), child: chip),
    );
  }

  /// Who spoke, by name only: the owner as "You" and named people, plus how many unnamed voices
  /// took part. When the transcript names nobody, a linked calendar event's attendees.
  static ({List<String> named, int unnamed, bool uncounted}) _people(
    BuildContext context,
    ServerConversation conversation,
  ) {
    final speakers = ConversationDetailMeta.participants(
      conversation.transcriptSegments,
      you: context.l10n.you,
      personName: (personId) => SharedPreferencesUtil().getPersonById(personId)?.name,
      speakers: conversation.speakerResolution,
    );
    if (speakers.named.isNotEmpty) return speakers;
    final attendees = (conversation.calendarEvent?.attendees ?? const []).map(_attendeeName).toList();
    return attendees.isEmpty ? speakers : (named: attendees, unnamed: 0, uncounted: false);
  }

  static String _attendeeName(String attendee) {
    if (attendee.contains('@')) {
      final local = attendee.split('@')[0];
      return local.isEmpty ? local : local[0].toUpperCase() + local.substring(1);
    }
    return attendee.split(' ')[0];
  }

  /// Who spoke: their avatars, overlapping, then "You + 1 other".
  Widget _peopleChip(BuildContext context, ServerConversation conversation, String label, List<String> avatars) {
    final chip = ConversationDetailChip(
      key: const Key('conversation_people'),
      icon: _PeopleAvatars(avatars),
      label: label,
      startPadding: 6,
    );
    if (onSelectPeople != null) {
      return Semantics(
          button: true,
          label: '$label, ${context.l10n.nameSpeakerTitle}',
          excludeSemantics: true,
          child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: onSelectPeople,
              child: ConstrainedBox(
                  constraints: const BoxConstraints(minHeight: kOmiMinTapTarget),
                  child: Center(widthFactor: 1, child: chip))));
    }
    final calendarEvent = conversation.calendarEvent;
    if (calendarEvent == null) return Semantics(label: label, excludeSemantics: true, child: chip);
    return Semantics(
      button: true,
      label: label,
      excludeSemantics: true,
      child: GestureDetector(onTap: () => _showCalendarEvent(context, calendarEvent), child: chip),
    );
  }

  static void _showCalendarEvent(BuildContext context, CalendarEventLink calendarEvent) {
    final provider = context.read<ConversationDetailProvider>();
    showCalendarEventDetailsSheet(context, calendarEvent, onUnlink: provider.unlinkCalendarEvent);
  }
}

/// Overlapping 22 pt circles, the first on top: the first person in the primary ink with a ring of
/// the page colour, the rest in a quieter grey.
class _PeopleAvatars extends StatelessWidget {
  const _PeopleAvatars(this.glyphs);

  final List<String> glyphs;

  static const double _diameter = 22;
  static const double _step = 15;

  @override
  Widget build(BuildContext context) {
    if (glyphs.isEmpty) return const Icon(Icons.people_outline);
    Widget circle(int index) {
      final first = index == 0;
      return PositionedDirectional(
        start: index * _step,
        child: Container(
          width: _diameter,
          height: _diameter,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: first ? OmiColors.accent : OmiColors.textPrimary.withValues(alpha: 0.32),
            border: first
                ? Border.all(color: OmiColors.surface0, width: 2, strokeAlign: BorderSide.strokeAlignOutside)
                : null,
          ),
          child: Text(
            glyphs[index],
            // The circle is a fixed 22pt.
            textScaler: TextScaler.noScaling,
            style: OmiType.caption.copyWith(
              color: first ? OmiColors.onAccent : OmiColors.textPrimary,
              fontWeight: FontWeight.w700,
              height: 1,
            ),
          ),
        ),
      );
    }

    return SizedBox(
      width: _diameter + _step * (glyphs.length - 1),
      height: _diameter,
      // Painted last to first so the first person sits on top.
      child: Stack(clipBehavior: Clip.none, children: [for (var i = glyphs.length - 1; i >= 0; i--) circle(i)]),
    );
  }
}

/// The conversation's folder; opens the move-to-folder sheet. The folder glyph keeps its colour.
class _FolderChip extends StatelessWidget {
  const _FolderChip({required this.conversation, required this.folder});

  final ServerConversation conversation;
  final Folder folder;

  @override
  Widget build(BuildContext context) {
    final label = folder.name;
    return Semantics(
      button: true,
      label: '${context.l10n.moveToFolder}: $label',
      excludeSemantics: true,
      child: GestureDetector(
        onTap: () {
          trackConversationAction(ConversationActionAction.moveFolder, ConversationActionSurface.detailBody);
          showConversationFolderSheet(context, conversation, source: 'detail_page_sheet');
        },
        child: ConversationDetailChip(
          key: const Key('conversation_folder'),
          icon: FaIcon(folderIconToFa(folder.icon), size: 13, color: folder.colorValue),
          label: label,
        ),
      ),
    );
  }
}

/// Moves [conversation] to a folder through the shared sheet and updates the
/// page immediately. Used by the header chip and the overflow menu.
Future<void> showConversationFolderSheet(
  BuildContext context,
  ServerConversation conversation, {
  required String source,
}) async {
  OmiHaptics.selection();
  final currentFolderId = conversation.folderId;
  PlatformManager.instance.analytics.conversationDetailFolderChipClicked(
    conversationId: conversation.id,
    currentFolderId: currentFolderId,
  );
  final folderProvider = Provider.of<FolderProvider>(context, listen: false);
  if (folderProvider.folders.isEmpty) {
    await folderProvider.loadFolders();
  }
  if (!context.mounted) return;
  final newFolderId = await showMoveToFolderSheet(context, currentFolderId: currentFolderId);
  if (newFolderId == null || !context.mounted) return;
  // Update locally at once for instant feedback; a failed move puts the old folder back and says so.
  final detailProvider = context.read<ConversationDetailProvider>();
  detailProvider.updateFolderIdLocally(newFolderId);
  final moved = await folderProvider.moveConversation(conversation.id, newFolderId);
  if (!context.mounted) return;
  if (!moved) {
    if (detailProvider.conversationOrNull?.id == conversation.id &&
        detailProvider.conversationOrNull?.folderId == newFolderId) {
      detailProvider.updateFolderIdLocally(currentFolderId);
    }
    OmiFeedback.error(
      context,
      context.l10n.failedToUpdateFolder,
      actionLabel: context.l10n.tryAgain,
      onAction: () => showConversationFolderSheet(context, conversation, source: source),
    );
    return;
  }
  PlatformManager.instance.analytics.conversationMovedToFolder(
    conversationId: conversation.id,
    fromFolderId: currentFolderId,
    toFolderId: newFolderId,
    source: source,
  );
}

/// Private or Shared, opened from the conversation's ⋯ menu.
abstract final class ConversationVisibilitySheet {
  static void show(BuildContext context, ServerConversation conversation) {
    final provider = context.read<ConversationDetailProvider>();

    Future<void> makePrivate() async {
      final ok = await setConversationVisibility(conversation.id, visibility: ConversationVisibility.private_.value);
      if (ok) provider.updateVisibilityLocally(ConversationVisibility.private_);
      if (!ok && context.mounted) showShareFlowEnd(context, ShareFlowEnd.stillPublic, makePrivate: makePrivate);
    }

    Future<void> choose(BuildContext sheetContext, ConversationVisibility target) async {
      if (conversation.visibility == target) {
        Navigator.pop(sheetContext);
        return;
      }
      final previousVisibility = conversation.visibility;
      if (target == ConversationVisibility.shared) {
        // Making it shared is Share: the same consent step, sheet and revert (ux-contract §17.7).
        Navigator.pop(sheetContext); // omi-ux-allow: pop-before-await -- the next step is the share consent dialog
        final end = await runConversationShare(
          wasPrivate: true,
          confirm: () => showOmiConfirm(
            context,
            title: context.l10n.shareConversationQuestion,
            message: context.l10n.anyoneWithLinkCanView,
            confirmLabel: context.l10n.share,
          ),
          setVisibility: (visibility) => setConversationVisibility(conversation.id, visibility: visibility.value),
          onVisibility: provider.updateVisibilityLocally,
          openSheet: () async => (await shareConversationLink(conversation)).status,
        );
        if (end == ShareFlowEnd.shared) {
          PlatformManager.instance.analytics.conversationVisibilityChanged(
            conversationId: conversation.id,
            fromVisibility: previousVisibility.value,
            toVisibility: target.value,
          );
        }
        if (context.mounted) showShareFlowEnd(context, end, makePrivate: makePrivate);
        return;
      }
      provider.updateVisibilityLocally(target);
      Navigator.pop(sheetContext);
      final success = await setConversationVisibility(conversation.id, visibility: target.value);
      if (!success) {
        provider.updateVisibilityLocally(previousVisibility);
        if (context.mounted) OmiFeedback.error(context, context.l10n.failedToSaveCheckConnection);
        return;
      }
      PlatformManager.instance.analytics.conversationVisibilityChanged(
        conversationId: conversation.id,
        fromVisibility: previousVisibility.value,
        toVisibility: target.value,
      );
    }

    showOmiSheet<void>(
      context: context,
      title: context.l10n.visibility,
      padding: const EdgeInsets.only(bottom: OmiSpacing.md),
      builder: (sheetContext) => Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          _option(
            icon: Icons.lock_outline,
            label: context.l10n.private,
            description: context.l10n.onlyYouCanSeeConversation,
            isSelected: conversation.visibility == ConversationVisibility.private_,
            onTap: () => choose(sheetContext, ConversationVisibility.private_),
          ),
          _option(
            icon: Icons.public,
            label: context.l10n.shared,
            description: context.l10n.anyoneWithLinkCanView,
            isSelected: conversation.visibility == ConversationVisibility.shared,
            onTap: () => choose(sheetContext, ConversationVisibility.shared),
          ),
        ],
      ),
    );
  }

  static Widget _option({
    required IconData icon,
    required String label,
    required String description,
    required bool isSelected,
    required VoidCallback onTap,
  }) {
    return Semantics(
      button: true,
      selected: isSelected,
      child: InkWell(
        onTap: onTap,
        borderRadius: OmiRadius.mdAll,
        child: Container(
          margin: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.xxs),
          padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: 14),
          decoration: BoxDecoration(
            color: isSelected ? OmiColors.surface2 : Colors.transparent,
            borderRadius: OmiRadius.mdAll,
            border: isSelected ? Border.all(color: OmiColors.border) : null,
          ),
          child: Row(
            children: [
              Icon(icon, size: 22, color: isSelected ? OmiColors.textPrimary : OmiColors.textTertiary),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(label, style: OmiType.callout.copyWith(fontWeight: FontWeight.w500)),
                    const SizedBox(height: 2),
                    Text(description, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
                  ],
                ),
              ),
              if (isSelected) Icon(Icons.check_circle, color: OmiColors.textPrimary, size: 22),
            ],
          ),
        ),
      ),
    );
  }
}
