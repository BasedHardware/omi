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

  /// The row came from the list, or was deleted here: once neither holds, only the server knows.
  bool _askAgain = false;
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
    _askAgain = false;
    _isToggling = false;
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
    // A deleted task stays gone while the server is asked.
    if (_lookup == ChatBlockLookup.failed) setState(() => _lookup = null);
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
    final taskId = widget.block.taskId;
    setState(() => _isToggling = true);
    try {
      final saved = await provider.updateActionItemState(item, !item.completed);
      if (!mounted) return;
      if (saved) {
        // Deleted, or another task on this card, by now.
        if (_fetched?.id == item.id) _fetched = item.copyWith(completed: !item.completed);
      } else {
        OmiFeedback.error(context, context.l10n.failedToUpdateActionItem);
      }
    } finally {
      if (mounted && taskId == widget.block.taskId) setState(() => _isToggling = false);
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
        if (listed == null && !deleted && _askAgain) _scheduleLookup();
        _askAgain = listed != null || deleted;
        if (listed != null) _fetched = listed;
        if (deleted) {
          // Nothing read up to now may bring it back; see [_find] for what may.
          _requestGeneration++;
          _fetched = null;
          _lookup = ChatBlockLookup.gone;
        }
        final item = _fetched;
        if (item == null) {
          final lookup = _lookup;
          if (lookup == null) {
            return ChatBlockLoading(
              key: Key('chat-block-taskCard-${widget.block.id}-loading'),
              icon: Icons.checklist,
              label: l10n.chatBlockTask,
              message: l10n.loading,
            );
          }
          if (lookup == ChatBlockLookup.failed) {
            return ChatBlockActionCard(
              key: Key('chat-block-taskCard-${widget.block.id}-retry'),
              actionTitle: l10n.tryAgain,
              actionIcon: Icons.refresh,
              onAction: () => _find(++_requestGeneration),
              child: Text(
                l10n.couldNotLoadTask,
                style: Theme.of(context).textTheme.bodyMedium?.copyWith(color: OmiColors.textSecondary),
              ),
            );
          }
          return ChatBlockUnavailable(
            key: Key('chat-block-taskCard-${widget.block.id}-unavailable'),
            icon: Icons.checklist,
            label: l10n.chatBlockTask,
            message: lookup.message(context),
          );
        }

        // The tick box says what this is, and its tap target already holds the space around it.
        return ChatBlockCard(
          key: Key('chat-block-taskCard-${widget.block.id}'),
          padding: const EdgeInsets.only(right: OmiSpacing.sm),
          child: Row(
            children: [
              OmiIconButton(
                key: Key('chat-block-taskCard-${widget.block.id}-toggle'),
                label: item.completed ? l10n.markIncomplete : l10n.markComplete,
                onPressed: _isToggling ? null : () => _toggle(provider, item),
                color: item.completed ? OmiColors.success : OmiColors.textSecondary,
                icon: Icon(item.completed ? Icons.check_circle : Icons.circle_outlined, size: 20),
              ),
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  child: Text(
                    item.description,
                    style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                          color: item.completed ? OmiColors.textSecondary : OmiColors.textPrimary,
                          decoration: item.completed ? TextDecoration.lineThrough : null,
                        ),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}
