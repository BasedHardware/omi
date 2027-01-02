import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/backend/schema/chat_content_block.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

import 'chat_block_chrome.dart';

/// Renders a `goalLink` block.
///
/// Mobile has no goal detail route (goals live as a flat list behind
/// [GoalsProvider] and are rendered inline by the goals widget), so the block
/// opens a bottom sheet with the resolved goal's title and progress instead of
/// inventing a navigation destination. A goal missing from the loaded list asks for
/// the list once more (chat may have just made it); only a list that was read and
/// does not hold it renders the unavailable state. When the list could not be read the
/// card still names its goal, and a tap reads the list again.
class GoalLinkBlock extends StatefulWidget {
  const GoalLinkBlock({super.key, required this.block});

  final GoalLinkContentBlock block;

  @override
  State<GoalLinkBlock> createState() => _GoalLinkBlockState();
}

class _GoalLinkBlockState extends State<GoalLinkBlock> {
  GoalLinkContentBlock get block => widget.block;
  bool _reread = false;
  Future<void>? _reading;
  bool _opening = false;

  Future<void> _load(GoalsProvider provider) async {
    _reread = true;
    final reading = _reading ??= provider.loadGoals();
    await reading;
    if (mounted) setState(() => _reading = null);
  }

  Future<void> _open(GoalsProvider provider) async {
    var goal = _resolve(provider);
    if (goal == null) {
      setState(() => _opening = true);
      await _load(provider);
      if (!mounted) return;
      setState(() => _opening = false);
      goal = _resolve(provider);
    }
    if (goal != null) return _showGoalSheet(context, goal);
    if (provider.loadFailed) {
      ChatBlockLookup.failed.show(context, onRetry: () {
        if (mounted) _open(provider);
      });
    }
  }

  Goal? _resolve(GoalsProvider provider) {
    for (final goal in provider.goals) {
      if (goal.id == block.goalId) return goal;
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Consumer<GoalsProvider>(
      builder: (context, provider, _) {
        final goal = _resolve(provider);
        final settled = goal == null && !provider.isLoading && _reading == null;
        if (settled && !_reread) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted && !_reread) unawaited(_load(provider));
          });
        } else if (settled && !provider.loadFailed) {
          return ChatBlockUnavailable(
            key: Key('chat-block-goalLink-${block.id}-unavailable'),
            icon: Icons.flag_outlined,
            label: l10n.chatBlockGoal,
            message: l10n.chatBlockUnavailable,
          );
        }

        return ChatBlockLinkCard(
          key: Key('chat-block-goalLink-${block.id}'),
          icon: Icons.flag_outlined,
          label: l10n.chatBlockGoal,
          summary: block.summary,
          actionTitle: l10n.chatBlockOpenInGoals,
          actionKey: Key('chat-block-goalLink-${block.id}-open'),
          isOpening: _opening,
          onAction: () => unawaited(_open(provider)),
        );
      },
    );
  }

  void _showGoalSheet(BuildContext context, Goal goal) {
    showOmiSheet<void>(
      context: context,
      title: goal.title,
      builder: (sheetContext) {
        final unit = goal.unit?.trim();
        final progress = '${_format(goal.currentValue)} / ${_format(goal.targetValue)}'
            '${unit == null || unit.isEmpty ? '' : ' $unit'}';
        return Padding(
          padding: const EdgeInsets.only(bottom: OmiSpacing.xl),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              ChatBlockEyebrow(icon: Icons.flag_outlined, label: sheetContext.l10n.chatBlockGoal),
              const SizedBox(height: OmiSpacing.xs),
              Text(
                progress,
                key: Key('chat-block-goalLink-${block.id}-progress'),
                style: OmiType.body.copyWith(color: OmiColors.textSecondary),
              ),
            ],
          ),
        );
      },
    );
  }

  static String _format(double value) {
    return value == value.roundToDouble() ? value.toStringAsFixed(0) : value.toStringAsFixed(1);
  }
}
