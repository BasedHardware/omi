import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/pages/conversations/home/home_older_notes_row.dart' show showOlderNotesInfo;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// What reading the item behind a block ended in. Only [gone] may say it no longer exists.
enum ChatBlockLookup {
  found,

  /// The server answered 404, or this phone deleted it.
  gone,

  /// The server answered 402: it exists but needs a plan to open.
  locked,

  /// A conversation older than the free plan shows. It still exists.
  olderThanPlan,

  /// No usable answer: offline, a timeout or a server error. Trying again can help.
  failed;

  static ChatBlockLookup of(ApiResult<Object?> result) => switch (result) {
        ApiSuccess() => found,
        ApiFailure(:final problem) when problem.kind == ApiProblemKind.notFound => gone,
        ApiFailure(:final problem) when problem.kind == ApiProblemKind.paymentRequired => locked,
        ApiFailure() => failed,
      };

  String message(BuildContext context) => switch (this) {
        gone => context.l10n.chatBlockUnavailable,
        locked => context.l10n.upgradeToOpenThisOne,
        olderThanPlan => context.l10n.olderNotesTitle,
        found || failed => context.l10n.cantConnectRightNow,
      };

  /// Says why a tap opened nothing, with Try Again only where it can help.
  void show(BuildContext context, {required VoidCallback onRetry}) {
    if (this == found) return;
    if (this == olderThanPlan) return unawaited(showOlderNotesInfo(context));
    if (this != failed) return OmiFeedback.info(context, message(context));
    OmiFeedback.error(
      context,
      message(context),
      actionLabel: context.l10n.tryAgain,
      onAction: onRetry,
      icon: Icons.cloud_off_rounded,
    );
  }
}

/// Shared visual chrome for chat content-block components.
///
/// Deliberately uses compact link-card paddings, radius, and colors so
/// structured blocks read as one family inside the transcript.
class ChatBlockCard extends StatelessWidget {
  const ChatBlockCard({
    super.key,
    required this.child,
    this.onTap,
    this.semanticsLabel,
    this.explicitChildNodes = false,
    this.padding = const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 10),
  });

  final Widget child;
  final VoidCallback? onTap;
  final String? semanticsLabel;

  /// Keep inner controls (an Undo button) as their own accessibility nodes
  /// instead of folding them into the card's label.
  final bool explicitChildNodes;
  final EdgeInsetsGeometry padding;

  static const BorderRadius radius = OmiRadius.mdAll;

  @override
  Widget build(BuildContext context) {
    final card = Container(
      width: double.infinity,
      // One line of text gets the height of a tick-box row, so a card keeps its size as it loads.
      constraints: const BoxConstraints(minHeight: kOmiMinTapTarget + 2),
      padding: padding,
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: radius,
        border: Border.all(color: OmiColors.border),
      ),
      child: child,
    );

    final content = onTap == null
        ? card
        : InkWell(
            onTap: onTap,
            borderRadius: radius,
            child: card,
          );

    if (semanticsLabel == null) return content;
    return Semantics(
      container: true,
      explicitChildNodes: explicitChildNodes,
      label: semanticsLabel,
      button: onTap != null,
      enabled: onTap != null,
      child: content,
    );
  }
}

/// Small caption row naming the block's entity ("Task", "Goal", ...).
class ChatBlockEyebrow extends StatelessWidget {
  const ChatBlockEyebrow({super.key, required this.icon, required this.label, this.ellipsis = false});

  final IconData icon;
  final String label;

  /// Ellipsize [label] when the row is narrower than the text, as at a large
  /// text scale beside another control.
  final bool ellipsis;

  @override
  Widget build(BuildContext context) {
    final text = Text(
      label,
      maxLines: ellipsis ? 1 : null,
      overflow: ellipsis ? TextOverflow.ellipsis : null,
      style: OmiType.caption.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w600),
    );
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        ExcludeSemantics(child: Icon(icon, size: 14, color: OmiColors.textSecondary)),
        const SizedBox(width: 6),
        if (ellipsis) Flexible(child: text) else text,
      ],
    );
  }
}

/// Terminal state for a block whose entity cannot be resolved any more.
class ChatBlockUnavailable extends StatelessWidget {
  const ChatBlockUnavailable({
    super.key,
    required this.icon,
    required this.label,
    required this.message,
  });

  final IconData icon;
  final String label;
  final String message;

  @override
  Widget build(BuildContext context) {
    return ChatBlockCard(
      semanticsLabel: '$label: $message',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          ChatBlockEyebrow(icon: icon, label: label),
          const SizedBox(height: 6),
          Text(message, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
        ],
      ),
    );
  }
}

/// Placeholder while the owning store is still hydrating the entity.
class ChatBlockLoading extends StatelessWidget {
  const ChatBlockLoading({
    super.key,
    required this.icon,
    required this.label,
    required this.message,
  });

  final IconData icon;
  final String label;
  final String message;

  @override
  Widget build(BuildContext context) {
    return ChatBlockCard(
      semanticsLabel: '$label: $message',
      child: Row(
        children: [
          OmiSpinner(size: OmiSpinnerSize.small, color: OmiColors.textSecondary),
          const SizedBox(width: 10),
          Expanded(
            child: Text(message, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
          ),
        ],
      ),
    );
  }
}

/// Caption, summary and one action, shared by the goal/capture/conversation/memory link blocks.
///
/// The whole card is the button; the mark at its right end says that it opens something.
class ChatBlockLinkCard extends StatelessWidget {
  const ChatBlockLinkCard({
    super.key,
    required this.icon,
    required this.label,
    required this.summary,
    required this.actionTitle,
    required this.actionKey,
    required this.onAction,
    this.isOpening = false,
    this.footer,
  });

  final IconData icon;
  final String label;
  final String summary;

  /// Read to a screen reader after the summary ("Open in Goals"), not drawn.
  final String actionTitle;
  final Key actionKey;
  final VoidCallback onAction;
  final bool isOpening;
  final Widget? footer;

  @override
  Widget build(BuildContext context) {
    return ChatBlockActionCard(
      key: actionKey,
      actionTitle: actionTitle,
      actionIcon: Icons.chevron_right,
      onAction: onAction,
      isBusy: isOpening,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          ChatBlockEyebrow(icon: icon, label: label),
          const SizedBox(height: 6),
          Text(summary, style: Theme.of(context).textTheme.bodyMedium),
          if (footer != null) ...[const SizedBox(height: 8), footer!],
        ],
      ),
    );
  }
}

/// A card that is one button: [child], then [actionIcon] at the right end, or a spinner while busy. Without an icon
/// the action is spelled out there.
class ChatBlockActionCard extends StatelessWidget {
  const ChatBlockActionCard({
    super.key,
    required this.actionTitle,
    required this.onAction,
    required this.child,
    this.actionIcon,
    this.isBusy = false,
  });

  final String actionTitle;
  final IconData? actionIcon;
  final VoidCallback onAction;
  final bool isBusy;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return MergeSemantics(
      child: Semantics(
        button: true,
        child: ChatBlockCard(
          onTap: isBusy ? null : onAction,
          child: Row(
            children: [
              Expanded(child: child),
              const SizedBox(width: OmiSpacing.sm),
              if (actionIcon == null && !isBusy)
                Text(actionTitle, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600))
              else
                SizedBox.square(
                  dimension: 20,
                  child: Center(
                    child: isBusy
                        ? OmiSpinner(size: OmiSpinnerSize.small, color: OmiColors.textSecondary)
                        : Icon(actionIcon, size: 20, color: OmiColors.textSecondary, semanticLabel: actionTitle),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
