import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/pages/action_items/widgets/task_projects_sheet.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Bottom-anchored selection action bar for the action items page.
/// Same visual language as `MergeActionBar` for the conversations page —
/// dark sheet with rounded top corners, slide-up animation, single primary
/// pill action.
///
/// Mounted at the home page's outer Stack so it paints above the bottom
/// nav bar (mirrors `MergeActionBar`). Selection state lives in
/// `ActionItemsProvider`. Bulk delete confirms (it cannot be undone); single
/// deletes elsewhere are immediate with Undo.
class TaskSelectionActionBar extends StatefulWidget {
  const TaskSelectionActionBar({super.key});

  @override
  State<TaskSelectionActionBar> createState() => _TaskSelectionActionBarState();
}

class _TaskSelectionActionBarState extends State<TaskSelectionActionBar> with SingleTickerProviderStateMixin {
  Future<TaskIntegrationApp?>? _destinationRead;
  bool _writing = false;
  bool get _busy => _destinationRead != null || _writing;

  late final AnimationController _animationController;
  late final Animation<Offset> _slideAnimation;

  @override
  void initState() {
    super.initState();
    _animationController = AnimationController(vsync: this, duration: OmiMotion.standardDuration);
    _slideAnimation = Tween<Offset>(
      begin: const Offset(0, 1),
      end: Offset.zero,
    ).animate(CurvedAnimation(parent: _animationController, curve: Curves.easeOutCubic));
  }

  @override
  void dispose() {
    _animationController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<ActionItemsProvider>(
      builder: (context, provider, _) {
        final isActive = provider.isSelectionMode;
        final taskCount = provider.selectedCount;
        final canExport = taskCount > 0 && !_busy;
        final width = MediaQuery.sizeOf(context).width;
        // A narrow pane has no room for Export's glyph beside Cancel.
        final narrow = width < 360;

        if (isActive) {
          _animationController.forward();
        } else {
          _animationController.reverse();
        }

        final exportButton = OmiButton(
          icon: narrow ? null : Icons.ios_share_rounded,
          size: OmiButtonSize.compact,
          label: canExport ? '${context.l10n.exportButton} · $taskCount' : context.l10n.exportButton,
          onPressed: canExport ? () => _handleExport(context, provider) : null,
        );

        // Off-screen the bar's shadow would still show along the bottom edge, so it is not painted there.
        return AnimatedBuilder(
          animation: _animationController,
          builder: (context, child) => !isActive && _animationController.isDismissed ? const SizedBox.shrink() : child!,
          child: IgnorePointer(
            ignoring: !isActive,
            child: SlideTransition(
              position: _slideAnimation,
              child: Container(
                decoration: BoxDecoration(
                  color: OmiColors.surface1,
                  borderRadius: const BorderRadius.vertical(top: Radius.circular(OmiRadius.lg)),
                  boxShadow: [
                    BoxShadow(
                      color: Colors.black.withValues(alpha: OmiColors.isFresh ? 0.12 : 0.5),
                      blurRadius: 20,
                      offset: const Offset(0, -4),
                    ),
                  ],
                ),
                child: SafeArea(
                  top: false,
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(12, 16, 20, 16),
                    child: Row(
                      children: [
                        Flexible(
                          child: OmiButton.tertiary(
                            label: context.l10n.cancel,
                            size: narrow ? OmiButtonSize.compact : OmiButtonSize.regular,
                            onPressed: _writing
                                ? null
                                : () {
                                    if (_writing) return;
                                    OmiHaptics.light();
                                    // A late lookup must not export a new selection, even of the same tasks.
                                    _destinationRead = null;
                                    provider.endSelection();
                                  },
                          ),
                        ),
                        const Spacer(),
                        OmiIconButton(
                            icon: const Icon(Icons.drive_file_move_outline),
                            label: context.l10n.taskProjectMove,
                            onPressed: canExport ? () => _move(provider) : null),
                        // Destructive secondary: bulk delete. Icon-only on purpose so Export stays
                        // the visual primary; the count lives on that button.
                        OmiIconButton(
                          icon: const Icon(Icons.delete_outline_rounded),
                          label: context.l10n.deleteSelected,
                          isDestructive: true,
                          onPressed: canExport ? () => _handleDelete(context, provider, taskCount) : null,
                        ),
                        const SizedBox(width: 8),
                        // A long translation ellipsizes on narrow screens instead of pushing Cancel out.
                        if (width < 460)
                          ConstrainedBox(constraints: BoxConstraints(maxWidth: width * 0.45), child: exportButton)
                        else
                          exportButton,
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }

  Future<void> _handleExport(BuildContext context, ActionItemsProvider provider,
      {TaskIntegrationApp? retryTarget}) async {
    if (_busy) return;
    OmiHaptics.light();
    final selection = provider.selectedItems;
    final ids = Set<String>.of(selection);
    final integrations = context.read<TaskIntegrationProvider>();
    final read = integrations.resolveExportTarget();
    setState(() {
      _destinationRead = read;
    });
    try {
      final target = await read;
      bool sameSelection() =>
          provider.isSelectionMode &&
          identical(selection, provider.selectedItems) &&
          setEquals(ids, provider.selectedItems);
      if (!context.mounted || !identical(read, _destinationRead) || !sameSelection()) return;

      if (target == null) {
        if (integrations.hasLoadError) {
          OmiFeedback.error(context, context.l10n.somethingWentWrongTryAgain, actionLabel: context.l10n.tryAgain,
              onAction: () {
            if (context.mounted && sameSelection()) _handleExport(context, provider, retryTarget: retryTarget);
          });
          return;
        }
        OmiFeedback.error(
          context,
          context.l10n.connectTaskAppToExport,
          actionLabel: context.l10n.connectAction,
          onAction: () => routeToPage(context, const TaskIntegrationsPage()),
        );
        return;
      }
      // A retry belongs to the destination named in its error message.
      // A newly selected default requires a fresh Export gesture.
      if (retryTarget != null && target != retryTarget) {
        OmiFeedback.info(context, context.l10n.tasksExportedOneApp);
        return;
      }
      if (retryTarget == null && provider.canExportSelection) {
        if (!await ValueMomentPaywall.proMoment(context, ProMoment.taskIntegration)) return;
        if (!context.mounted || !identical(read, _destinationRead) || !sameSelection()) return;
      }
      setState(() => _writing = true);
      await provider.bulkExportSelected(context, target,
          onRetry: () => _handleExport(context, provider, retryTarget: target));
    } finally {
      if (mounted && identical(read, _destinationRead)) {
        setState(() {
          _destinationRead = null;
          _writing = false;
        });
      }
    }
  }

  Future<void> _move(ActionItemsProvider provider) async {
    final current = provider.projectSession();
    final tasks = provider.actionItems.where((t) => provider.selectedItems.contains(t.id)).toList();
    if (tasks.isEmpty) return;
    final choice = await showTaskProjects(context, tasks: tasks);
    if (!mounted || choice == null || !current()) return;
    setState(() => _writing = true);
    final failed = <String>[];
    for (final task in tasks) {
      if (!current()) break;
      if (task.id == choice.anchor || task.workstreamId == choice.id) continue;
      if (!await provider.moveToProject(task.id, choice.id, current: current)) failed.add(task.id);
    }
    if (!mounted) return;
    setState(() => _writing = false);
    if (!current()) return;
    if (failed.isEmpty) {
      provider.endSelection();
    } else {
      provider.clearSelection();
      for (final id in failed) {
        provider.toggleItemSelection(id);
      }
      OmiFeedback.error(context, context.l10n.taskProjectPartial);
    }
  }

  /// Bulk delete cannot be undone: confirm every time (docs/ux-contract.md §4).
  Future<void> _handleDelete(BuildContext context, ActionItemsProvider provider, int taskCount) async {
    OmiHaptics.light();
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.deleteTasksTitle(taskCount),
      message: l10n.thisActionCannotBeUndone,
      confirmLabel: l10n.delete,
      destructive: true,
    );
    if (!confirmed || !context.mounted) return;
    await provider.deleteSelectedItems(context: context);
  }
}
