import 'dart:convert';

import 'package:flutter/material.dart';

import 'package:collection/collection.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/app.dart';
import 'package:omi/pages/apps/app_detail/widgets/app_permissions_card.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/extensions/string.dart';

// The app store's shared actions. Every surface that enables or disables an app goes through
// these, so an app reads and behaves the same in the store lists, the chat drawer and its
// detail page:
//
// * enabling an app that works outside Omi asks once, with [confirmAppDataAccess];
// * disabling is immediate with a 5 s Undo, via [disableAppWithUndo];
// * a list row's button is [AppListActionButton]: Open / Enable / View.

/// Whether enabling [app] needs more than a tap: a paid app the reader has not bought, or an
/// integration with setup steps. Those are enabled from the app's detail page.
bool appNeedsDetailToEnable(App app) {
  if (app.isPaid && !app.isUserPaid) return true;
  final integration = app.externalIntegration;
  if (integration == null) return false;
  // `setupCompletedUrl` alone must NOT route to the detail page: the detail view
  // probes that developer URL with the user's UID on arrival (before the data-access
  // consent dialog), and without auth steps or instructions it shows no setup UI —
  // only a dead end. The backend enable gate returns the honest failure instead.
  return integration.authSteps.isNotEmpty || (integration.setupInstructionsFilePath?.isNotEmpty ?? false);
}

/// Ask before enabling an external app or renewing an installed app’s permissions.
///
/// For an initial install inside Omi, resolves `true` straight away. Otherwise asks
/// "Allow {app} Access?" with what leaves Omi and where it goes, and resolves `true` only when the
/// reader chose Enable.
Future<bool> confirmAppDataAccess(BuildContext context, App app) async {
  final review = app.accessReview;
  if (!app.worksExternally() && review == null) return true;
  final l10n = context.l10n;
  final name = app.name.decodeString;
  final permissions = review == null ? <String>[] : (jsonDecode(review) as List).cast<String>();
  // Review keys are sorted hashes, so show the detail list as a group without pairing names to keys.
  bool isTool(String key) => key.startsWith('chat_tool:');
  final toolCount = permissions.where(isTool).length;
  final toolNames = <String>[];
  if (toolCount > 0) {
    for (final tool in app.chatTools ?? const <ChatTool>[]) {
      final label = AppChatToolsCard.formatToolName(tool.name.trim()).trim();
      toolNames.add(label.isEmpty ? l10n.unknown : label);
    }
    while (toolNames.length < toolCount) {
      toolNames.add(l10n.unknown);
    }
  }

  String label(String access) => switch (access) {
        'capability:external_integration' => l10n.externalAppAccess,
        'capability:proactive_notification' => l10n.notifications,
        'scope:user_name' => l10n.name,
        'scope:user_facts' => l10n.memories,
        'capability:chat' || 'scope:user_chat' => l10n.chat,
        'capability:memories' || 'scope:user_context' || 'trigger:memory_creation' => l10n.conversations,
        'trigger:transcript_processed' => l10n.liveTranscript,
        'action:read_conversations' => l10n.permissionReadConversations,
        'action:read_memories' => l10n.permissionReadMemories,
        'action:read_tasks' => l10n.permissionReadTasks,
        'action:create_conversation' => l10n.permissionCreateConversations,
        'action:create_facts' => l10n.permissionCreateMemories,
        'trigger:audio_bytes' => l10n.realtimeListening,
        _ => access.split(':').last.replaceAll('_', ' '),
      };
  return showOmiConfirm(
    context,
    title: l10n.appDataAccessTitle(name),
    message: [
      if (app.worksExternally()) l10n.appDataAccessMessage(name),
      for (final permission in permissions.whereNot(isTool).map(label).toSet()) '• $permission',
      if (toolNames.isNotEmpty) '• ${l10n.chatFeatures}: ${toolNames.join(', ')}',
    ].join('\n'),
    confirmLabel: l10n.enable,
  );
}

/// Disables [app] with a 5 s Undo toast instead of a confirmation (docs/ux-contract.md §4).
///
/// [onHidden] runs at once so the surface can show the app as disabled; [onRestored] runs when the
/// reader taps Undo or the server refuses. The server call is made only when the toast resolves
/// without Undo. Returns whether the app ended up disabled.
Future<bool> disableAppWithUndo(
  BuildContext context,
  App app, {
  VoidCallback? onHidden,
  VoidCallback? onRestored,
}) async {
  final provider = context.read<AppProvider>();
  provider.pendingDisables.add(app.id);
  onHidden?.call();
  final undone = await OmiFeedback.undo(
    context,
    context.l10n.appDisabledNamed(app.name.decodeString),
    onUndo: () {},
  );
  // Enabled again inside the Undo window (e.g. the detail page's Enable): that choice wins.
  if (!provider.pendingDisables.remove(app.id)) return false;
  if (undone) {
    onRestored?.call();
    return false;
  }
  final disabled = await provider.toggleApp(app.id, false, null);
  if (!disabled) onRestored?.call();
  return disabled;
}

/// The action button on an app row in the store, the same everywhere a row appears.
///
/// * enabled → **Open**, which opens the app ([onOpen]);
/// * can be enabled with a tap → **Enable**, which asks for data access when the app works outside
///   Omi ([confirmAppDataAccess]) and enables it in place, spinning until the server answers;
/// * needs payment or setup ([appNeedsDetailToEnable]) → **View**, which opens the app's detail
///   page where that happens.
///
/// The button is compact (36 pt tall in a 48 pt target) and as wide as its label.
class AppListActionButton extends StatefulWidget {
  const AppListActionButton({super.key, required this.app, required this.onOpen, this.loadingIndex});

  final App app;

  /// Opens the app's detail page (each list decides how it navigates).
  final VoidCallback onOpen;

  /// The row's slot in [AppProvider.appLoading], when the list tracks per-row loading.
  final int? loadingIndex;

  @override
  State<AppListActionButton> createState() => _AppListActionButtonState();
}

class _AppListActionButtonState extends State<AppListActionButton> {
  // Spins only while the server enables the app — not while the consent question is open.
  bool _enabling = false;

  Future<void> _enable() async {
    final provider = context.read<AppProvider>();
    if (!await confirmAppDataAccess(context, widget.app)) return;
    if (!mounted) return;
    setState(() => _enabling = true);
    try {
      await provider.toggleApp(widget.app.id, true, widget.loadingIndex);
    } finally {
      if (mounted) setState(() => _enabling = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final app = widget.app;
    final state = context.select<AppProvider, ({bool enabled, bool loading})>((provider) {
      final current = provider.apps.firstWhereOrNull((a) => a.id == app.id) ?? app;
      final index = widget.loadingIndex;
      final loading = index != null && index >= 0 && index < provider.appLoading.length && provider.appLoading[index];
      return (enabled: current.enabled, loading: loading);
    });

    if (state.enabled) {
      return OmiButton.secondary(label: l10n.open, onPressed: widget.onOpen, size: OmiButtonSize.compact);
    }
    if (appNeedsDetailToEnable(app)) {
      return OmiButton.secondary(label: l10n.view, onPressed: widget.onOpen, size: OmiButtonSize.compact);
    }
    return OmiButton(
      label: l10n.enable,
      size: OmiButtonSize.compact,
      isLoading: _enabling || state.loading,
      onPressed: () {
        _enable();
      },
    );
  }
}
