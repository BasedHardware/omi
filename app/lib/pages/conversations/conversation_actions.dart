import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversation_detail/capture_group_separation.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversation_detail/share.dart';
import 'package:omi/pages/conversation_detail/share_flow.dart';
import 'package:omi/pages/conversation_detail/widgets/capture_recordings.dart';
import 'package:omi/pages/conversations/conversation_action_analytics.dart';
import 'package:omi/pages/conversations/widgets/move_to_folder_sheet.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart' show ConversationUntitledRenderedSurface;
import 'package:omi/utils/conversations/capture_groups.dart';
import 'package:omi/utils/conversations/conversation_title.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

// The conversation actions every surface shares (docs/ux-contract.md §4, D5): one delete path for a
// swiped row, the row's context menu, the selection bar and the detail page, and the row menu itself.

bool _deletesCloudCopy(ServerConversation conversation) => !conversation.id.startsWith('ondevice-');

String conversationDeleteMessage(BuildContext context, List<ServerConversation> targets) {
  final l10n = context.l10n;
  final related = targets.length == 1 ? l10n.deleteConversationMessage : l10n.deleteConversationsMessage;
  return targets.any(_deletesCloudCopy) ? '$related ${l10n.conversationDeleteCloudWarning}' : related;
}

/// Asks before deleting one conversation. The "Don't ask again" row is allowed because every
/// conversation delete is backed by an Undo toast; once ticked, this returns `true` without asking.
/// Offline it explains why the delete cannot happen and returns `false`.
///
/// With an [anchor] (a swiped row's delete button) the question is a menu that pops from it;
/// without one it is the dialog card.
Future<bool> confirmConversationDelete(BuildContext context, ServerConversation conversation, {Rect? anchor}) async {
  final l10n = context.l10n;
  if (!context.read<ConnectivityProvider>().isConnected) {
    await showOmiAlert(
      context,
      title: l10n.unableToDeleteConversation,
      message: l10n.pleaseCheckInternetConnectionAndTryAgain,
    );
    return false;
  }
  final prefs = SharedPreferencesUtil();
  final cloud = _deletesCloudCopy(conversation);
  if (!(cloud ? prefs.showCloudConversationDeleteConfirmation : prefs.showConversationDeleteConfirmation)) return true;
  final message = conversationDeleteMessage(context, [conversation]);
  final result = anchor != null
      ? await showOmiConfirmMenu(
          context,
          anchor: anchor,
          title: l10n.deleteConversationTitle,
          message: message,
          confirmLabel: l10n.deleteConversation,
          confirmIcon: const FaIcon(FontAwesomeIcons.trashCan),
          offerOptOut: true,
        )
      : await showOmiConfirmWithOptOut(
          context,
          title: l10n.deleteConversationTitle,
          message: message,
          confirmLabel: l10n.delete,
          destructive: true,
        );
  if (result.confirmed && result.dontAskAgain) {
    if (cloud) {
      prefs.showCloudConversationDeleteConfirmation = false;
    } else {
      prefs.showConversationDeleteConfirmation = false;
    }
  }
  return result.confirmed;
}

/// Removes [conversations] from the list now, offers Undo for 5 s, and sends the server DELETE when
/// the toast closes without Undo (or when the provider's pending window runs out first).
///
/// [context] only needs a `ScaffoldMessenger` and the providers above it; after a page pops, pass a
/// context that outlives it (for example `Navigator.of(context).context`).
Future<void> deleteConversationsWithUndo(BuildContext context, List<ServerConversation> conversations) async {
  if (conversations.isEmpty) return;
  final provider = context.read<ConversationProvider>();
  final l10n = context.l10n;
  // The row that triggered deletion can unmount as soon as it is hidden.
  final messenger = ScaffoldMessenger.maybeOf(context);
  final failureSnackBar = OmiFeedback.buildSnackBar(
    context,
    l10n.unableToDeleteConversation,
    kind: OmiFeedbackKind.error,
    duration: OmiFeedbackTiming.error,
    showClose: true,
  );
  var reportedFailure = false;
  void reportFailure() {
    if (reportedFailure || messenger == null || !messenger.mounted) return;
    reportedFailure = true;
    // Queue behind any other active Undo toast so its window stays open.
    messenger.showSnackBar(failureSnackBar);
  }

  final pendingIndexDeletes = conversations
      .map((conversation) => provider.deleteConversationLocally(conversation, onFailure: reportFailure))
      .toList();
  final pendingRestores = <Future<void>>[];
  final undone = await OmiFeedback.undo(
    context,
    conversations.length == 1 ? l10n.conversationDeleted : l10n.conversationsDeletedCount(conversations.length),
    onUndo: () {
      for (final conversation in conversations) {
        pendingRestores.add(provider.undoDeletedConversation(conversation));
      }
    },
  );
  await Future.wait(pendingIndexDeletes);
  await Future.wait(pendingRestores);
  if (undone) return;
  for (final conversation in conversations) {
    provider.commitPendingDelete(conversation.id);
  }
}

/// Deletes the selected conversations after one confirmation. A bulk delete is always confirmed
/// (never "Don't ask again"); it is still backed by Undo.
Future<void> confirmAndDeleteSelectedConversations(BuildContext context) async {
  final provider = context.read<ConversationProvider>();
  final selected = provider.selectedConversations;
  if (selected.isEmpty) return;
  final l10n = context.l10n;
  if (!context.read<ConnectivityProvider>().isConnected) {
    await showOmiAlert(
      context,
      title: l10n.unableToDeleteConversation,
      message: l10n.pleaseCheckInternetConnectionAndTryAgain,
    );
    return;
  }
  final confirmed = await showOmiConfirm(
    context,
    title: l10n.deleteConversationsTitle(selected.length),
    message: conversationDeleteMessage(context, selected),
    confirmLabel: l10n.delete,
    destructive: true,
  );
  if (!confirmed || !context.mounted) return;
  trackConversationDeleteConfirmed(ConversationActionSurface.selectionToolbar, selected.length);
  provider.exitSelectionMode();
  await deleteConversationsWithUndo(context, selected);
}

/// Moves the selected conversations into a folder the reader picks, then leaves selection mode.
Future<void> moveSelectedConversationsToFolder(BuildContext context) async {
  final provider = context.read<ConversationProvider>();
  final folderProvider = context.read<FolderProvider>();
  final selected = provider.selectedConversations;
  if (selected.isEmpty) return;
  if (folderProvider.folders.isEmpty) await folderProvider.loadFolders();
  if (!context.mounted) return;
  final folderId = await showMoveConversationsToFolderSheet(context, count: selected.length);
  if (folderId == null || !context.mounted) return;
  final l10n = context.l10n;
  provider.exitSelectionMode();
  final moved = await folderProvider.bulkMoveConversations([for (final c in selected) c.id], folderId);
  if (!context.mounted) return;
  if (moved <= 0) {
    OmiFeedback.error(context, l10n.failedToMoveConversations);
    return;
  }
  for (final conversation in selected) {
    conversation.folderId = folderId;
    PlatformManager.instance.analytics.conversationMovedToFolder(
      conversationId: conversation.id,
      toFolderId: folderId,
      source: 'list_selection_bar',
    );
  }
  provider.groupConversationsByDate();
  OmiFeedback.confirm(context, l10n.conversationsMovedCount(moved));
}

/// Stars or unstars [conversation] and updates the list.
Future<void> toggleConversationStarred(BuildContext context, ServerConversation conversation, {String? source}) async {
  final provider = context.read<ConversationProvider>();
  final l10n = context.l10n;
  final starred = !conversation.starred;
  final ok = await setConversationStarred(conversation.id, starred);
  if (!context.mounted) return;
  if (!ok) {
    OmiFeedback.error(context, l10n.failedToUpdateStarred);
    return;
  }
  conversation.starred = starred;
  provider.updateConversationInSortedList(conversation);
  PlatformManager.instance.analytics.conversationStarToggled(
    conversation: conversation,
    starred: starred,
    source: source ?? 'list_context_menu',
  );
}

/// Shares [conversation]'s link, the same way the conversation page does: a private conversation
/// first asks ("Anyone with the link can view"), becomes shared, and goes back to private when the
/// share sheet is dismissed without sharing.
///
/// It ends the way the page does too: a failure, or a conversation that could not be made private
/// again, is said out loud. [setVisibility] and [openSheet] are the server and the system sheet.
Future<void> shareConversation(
  BuildContext context,
  ServerConversation conversation, {
  Future<bool> Function(ConversationVisibility visibility)? setVisibility,
  Future<ShareResultStatus> Function(Rect? origin)? openSheet,
}) async {
  final l10n = context.l10n;
  final set = setVisibility ?? (visibility) => setConversationVisibility(conversation.id, visibility: visibility.value);
  final open =
      openSheet ?? (origin) async => (await shareConversationLink(conversation, sharePositionOrigin: origin)).status;

  final end = await runConversationShare(
    wasPrivate: conversation.visibility != ConversationVisibility.shared,
    confirm: () => showOmiConfirm(
      context,
      title: l10n.shareConversationQuestion,
      message: l10n.anyoneWithLinkCanView,
      confirmLabel: l10n.share,
    ),
    setVisibility: set,
    onVisibility: (visibility) => conversation.visibility = visibility,
    openSheet: () {
      final box = context.mounted ? context.findRenderObject() as RenderBox? : null;
      return open(box == null || !box.hasSize ? null : box.localToGlobal(Offset.zero) & box.size);
    },
  );

  Future<void> makePrivate() async {
    final ok = await set(ConversationVisibility.private_);
    if (ok) conversation.visibility = ConversationVisibility.private_;
    if (!ok && context.mounted) showShareFlowEnd(context, ShareFlowEnd.stillPublic, makePrivate: makePrivate);
  }

  if (context.mounted) showShareFlowEnd(context, end, makePrivate: makePrivate);
}

/// Moves one conversation into a folder the reader picks. The row moves at once; a move the server
/// did not take puts it back and says so.
Future<void> moveConversationToFolder(BuildContext context, ServerConversation conversation) async {
  final provider = context.read<ConversationProvider>();
  final folderProvider = context.read<FolderProvider>();
  if (folderProvider.folders.isEmpty) await folderProvider.loadFolders();
  if (!context.mounted) return;
  final previousFolderId = conversation.folderId;
  final folderId = await showMoveToFolderSheet(context, currentFolderId: previousFolderId);
  if (folderId == null) return;
  conversation.folderId = folderId;
  provider.groupConversationsByDate();
  if (!await folderProvider.moveConversation(conversation.id, folderId)) {
    if (conversation.folderId == folderId) {
      conversation.folderId = previousFolderId;
      provider.groupConversationsByDate();
    }
    if (!context.mounted) return;
    OmiFeedback.error(
      context,
      context.l10n.failedToUpdateFolder,
      actionLabel: context.l10n.tryAgain,
      onAction: () => moveConversationToFolder(context, conversation),
    );
    return;
  }
  PlatformManager.instance.analytics.conversationMovedToFolder(
    conversationId: conversation.id,
    fromFolderId: previousFolderId,
    toFolderId: folderId,
    source: 'list_context_menu',
  );
}

/// The actions a conversation row's long-press offers.
enum ConversationRowAction { open, star, move, share, recordings, separate, select, delete }

/// Long-press menu of a conversation row: Open, Star / Unstar, Move to Folder, Share, Select
/// (enters multi-select) and Delete. A row that stands for an event several devices recorded also
/// offers Recordings and Separate… (design ruling 2026-09-24). Resolves the chosen action, or null
/// when dismissed.
Future<ConversationRowAction?> showConversationActionsSheet(
  BuildContext context,
  ServerConversation conversation, {
  bool canSelect = true,
}) {
  final l10n = context.l10n;
  return showOmiSheet<ConversationRowAction>(
    context: context,
    title: conversationDisplayTitle(
      conversation,
      l10n,
      surface: ConversationUntitledRenderedSurface.actions,
      dates: OmiDateFormat.of(context),
    ),
    padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.md),
    builder: (sheetContext) {
      // FontAwesome glyphs, the same ones the conversation page's "…" menu uses for the same actions.
      Widget row(ConversationRowAction action, FaIconData icon, String label, {bool destructive = false}) {
        return OmiSettingsRow(
          key: ValueKey('conversation_action_${action.name}'),
          leading: FaIcon(icon, size: 18),
          title: label,
          showChevron: false,
          isDestructive: destructive,
          onTap: () => Navigator.of(sheetContext).pop(action),
        );
      }

      return SingleChildScrollView(
        child: OmiSettingsGroup(
          children: [
            row(ConversationRowAction.open, FontAwesomeIcons.upRightAndDownLeftFromCenter, l10n.open),
            row(
              ConversationRowAction.star,
              conversation.starred ? FontAwesomeIcons.solidStar : FontAwesomeIcons.star,
              conversation.starred ? l10n.unstarConversation : l10n.starConversation,
            ),
            row(ConversationRowAction.move, FontAwesomeIcons.folder, l10n.moveToFolder),
            row(ConversationRowAction.share, FontAwesomeIcons.arrowUpFromBracket, l10n.share),
            if (CaptureGroupPresentation.recordings(conversation).length > 1) ...[
              row(ConversationRowAction.recordings, FontAwesomeIcons.layerGroup, l10n.recordings),
              row(ConversationRowAction.separate, FontAwesomeIcons.codeBranch, l10n.captureRecordingSeparate),
            ],
            if (canSelect) row(ConversationRowAction.select, FontAwesomeIcons.circleCheck, l10n.selectOption),
            row(ConversationRowAction.delete, FontAwesomeIcons.trashCan, l10n.delete, destructive: true),
          ],
        ),
      );
    },
  );
}

/// Builds the separation controller the row menu uses; tests inject a fake server call.
@visibleForTesting
CaptureGroupSeparationController Function() rowSeparationController = CaptureGroupSeparationController.new;

/// The recordings of a grouped row's event, in the same sheet the conversation page uses: a row opens
/// that recording's conversation; Separate… confirms, separates and reloads the list.
Future<void> showConversationRowRecordings(BuildContext context, ServerConversation conversation) async {
  final recordings = CaptureGroupPresentation.recordings(conversation);
  if (recordings.length < 2) return;
  final list = context.read<ConversationProvider>();
  final controller = rowSeparationController();
  try {
    await showCaptureRecordingsSheet(
      context,
      recordings: recordings,
      controller: controller,
      onOpen: (recording) => _openRowRecording(context, list, recording),
      onSeparate: (recording) => controller.separate(recording.id, reload: () => _reloadConversationList(list)),
    );
  } finally {
    controller.dispose();
  }
}

/// Separate… from a grouped row. With one other recording it asks the page's "Separate this
/// recording?" and separates it; with several, the recordings sheet lets the reader pick which.
Future<void> separateFromConversationRow(BuildContext context, ServerConversation conversation) async {
  final others = CaptureGroupPresentation.recordings(conversation).where((r) => !r.isCurrent).toList();
  if (others.isEmpty) return;
  if (others.length > 1) return showConversationRowRecordings(context, conversation);
  final recording = others.single;
  if (!await confirmCaptureRecordingSeparation(context, recording) || !context.mounted) return;
  final list = context.read<ConversationProvider>();
  final failed = context.l10n.captureRecordingSeparateFailed;
  final controller = rowSeparationController();
  final bool separated;
  try {
    separated = await controller.separate(recording.id, reload: () => _reloadConversationList(list));
  } finally {
    controller.dispose();
  }
  if (!separated && context.mounted) OmiFeedback.error(context, failed);
}

Future<void> _openRowRecording(BuildContext context, ConversationProvider list, CaptureRecording recording) async {
  final target = await CaptureGroupPresentation.resolveMember(
    recording.id,
    loaded: list.conversations.followedBy(list.searchedConversations),
    fetch: getConversationById,
  );
  if (!context.mounted) return;
  if (target == null) {
    OmiFeedback.error(context, context.l10n.captureRecordingOpenFailed);
    return;
  }
  await routeToPage(context, ConversationDetailPage(conversation: target));
}

Future<void> _reloadConversationList(ConversationProvider list) =>
    list.hasActiveSearch ? list.searchConversations(list.previousQuery) : list.forceRefreshConversations();
