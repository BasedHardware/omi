import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/action_items.dart' show ActionItemsApi;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/backend/schema/chat_content_block.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

import 'chat_block_chrome.dart';

/// Renders a `taskCard` block as a live, toggleable task row.
///
/// The loaded [ActionItemsProvider] list comes first. A task it does not hold (one chat has just
/// saved, or an older page) is read once by id, so only the server's 404 or a delete on this phone
/// says the task is gone.
class TaskCardBlock extends StatefulWidget {
  const TaskCardBlock({super.key, required this.block, this.fetchTask});

  final TaskCardContentBlock block;
  final Future<ApiResult<ActionItemWithMetadata>> Function(String id)? fetchTask;

  @override
  State<TaskCardBlock> createState() => _TaskCardBlockState();
}

class _TaskCardBlockState extends State<TaskCardBlock> {
  bool _isToggling = false;

  /// Null until the by-id read has answered.
  ChatBlockLookup? _lookup;
  ActionItemWithMetadata? _fetched;
  bool _wasListed = false;
  int _requestGeneration = 0;

  @override
  void initState() {
    super.initState();
    _scheduleLookup();
  }

  @override
  void didUpdateWidget(covariant TaskCardBlock oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.block.taskId == widget.block.taskId) return;
    _lookup = null;
    _fetched = null;
    _scheduleLookup();
  }

  void _scheduleLookup() {
    final generation = ++_requestGeneration;
    WidgetsBinding.instance.addPostFrameCallback((_) => _find(generation));
  }

  Future<void> _find(int generation) async {
    if (!mounted || generation != _requestGeneration) return;
    final provider = context.read<ActionItemsProvider>();
    await provider.ensureLoaded();
    if (!mounted || generation != _requestGeneration) return;
    final listed = _listed(provider);
    if (listed != null) {
      setState(() {
        _fetched = listed;
        _lookup = ChatBlockLookup.found;
      });
      return;
    }
    if (_lookup != null) setState(() => _lookup = null);
    final fetch = widget.fetchTask ?? ActionItemsApi(baseUrl: Env.apiBaseUrl ?? '').getById;
    final result = await fetch(widget.block.taskId);
    if (!mounted || generation != _requestGeneration) return;
    setState(() {
      _lookup = ChatBlockLookup.of(result);
      if (result case ApiSuccess(:final data)) _fetched = data;
      if (_lookup == ChatBlockLookup.gone) _fetched = null;
    });
  }

  ActionItemWithMetadata? _listed(ActionItemsProvider provider) {
    for (final item in provider.actionItems) {
      if (item.id == widget.block.taskId || item.taskId == widget.block.taskId) return item;
    }
    return null;
  }

  Future<void> _toggle(ActionItemsProvider provider, ActionItemWithMetadata item) async {
    if (_isToggling) return;
    setState(() => _isToggling = true);
    try {
      final saved = await provider.updateActionItemState(item, !item.completed);
      if (!mounted) return;
      if (saved) {
        _fetched = item.copyWith(completed: !item.completed);
      } else {
        OmiFeedback.error(context, context.l10n.failedToUpdateActionItem);
      }
    } finally {
      if (mounted) setState(() => _isToggling = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Consumer<ActionItemsProvider>(
      builder: (context, provider, _) {
        final deleted = provider.isDeletePending(widget.block.taskId);
        final listed = _listed(provider);
        // A list refresh can leave out a task that still exists, or one deleted elsewhere: ask again,
        // showing the last known row meanwhile.
        if (listed == null && _wasListed && !deleted) _scheduleLookup();
        _wasListed = listed != null;
        if (listed != null) _fetched = listed;
        final item = deleted ? null : listed ?? _fetched;
        if (item == null) {
          final lookup = deleted ? ChatBlockLookup.gone : _lookup;
          if (lookup == null) {
            return ChatBlockLoading(
              key: Key('chat-block-taskCard-${widget.block.id}-loading'),
              icon: Icons.checklist,
              label: l10n.chatBlockTask,
              message: l10n.loading,
            );
          }
          if (lookup == ChatBlockLookup.failed) {
            return ChatBlockLinkCard(
              key: Key('chat-block-taskCard-${widget.block.id}-unresolved'),
              icon: Icons.checklist,
              label: l10n.chatBlockTask,
              summary: lookup.message(context),
              actionTitle: l10n.tryAgain,
              actionIcon: Icons.refresh,
              actionKey: Key('chat-block-taskCard-${widget.block.id}-retry'),
              onAction: () => _find(++_requestGeneration),
            );
          }
          return ChatBlockUnavailable(
            key: Key('chat-block-taskCard-${widget.block.id}-unavailable'),
            icon: Icons.checklist,
            label: l10n.chatBlockTask,
            message: lookup.message(context),
          );
        }

        return ChatBlockCard(
          key: Key('chat-block-taskCard-${widget.block.id}'),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              ChatBlockEyebrow(icon: Icons.checklist, label: l10n.chatBlockTask),
              const SizedBox(height: 6),
              Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  OmiIconButton(
                    key: Key('chat-block-taskCard-${widget.block.id}-toggle'),
                    label: item.completed ? l10n.markIncomplete : l10n.markComplete,
                    onPressed: _isToggling ? null : () => _toggle(provider, item),
                    color: item.completed ? OmiColors.success : OmiColors.textSecondary,
                    icon: Icon(item.completed ? Icons.check_circle : Icons.circle_outlined, size: 20),
                  ),
                  const SizedBox(width: OmiSpacing.xxs),
                  Expanded(
                    child: Text(
                      item.description,
                      style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                            color: item.completed ? OmiColors.textSecondary : OmiColors.textPrimary,
                            decoration: item.completed ? TextDecoration.lineThrough : null,
                          ),
                    ),
                  ),
                ],
              ),
            ],
          ),
        );
      },
    );
  }
}
