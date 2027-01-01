import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';

import 'package:omi/ui/ui.dart';

/// Supplies Today's heading when a prompt is its only row. A prompt that decides to
/// hide itself never builds a row shell, so an empty day leaves no heading or gap.
class HomePromptHeading extends InheritedWidget {
  const HomePromptHeading({super.key, required this.heading, required super.child});
  final Widget? heading;

  @override
  bool updateShouldNotify(HomePromptHeading oldWidget) => oldWidget.heading != heading;
}

/// The one shape every Home row uses: an 8pt gap above, 16pt sides, a `surface1` card with
/// `OmiRadius.xl`, 14pt padding, a 36pt tile, a one-line title and subtitle, and an optional
/// trailing control. Conversation rows draw the same geometry themselves ([ConversationListItem]).
class HomeRowShell extends StatelessWidget {
  const HomeRowShell({
    super.key,
    this.tile,
    required this.title,
    this.subtitle,
    this.subtitleWidget,
    this.subtitleColor,
    this.trailing,
    this.onTap,
    this.semanticsLabel,
    this.semanticsHint,
    this.border,
    this.actionTrailing = false,
    this.margin = homeMargin,
    this.titleMaxLines = 1,
    this.alignContentToTop = false,
    this.subtitleMaxLines = 1,
    this.onDismiss,
    this.dismissLabel,
    this.inverted = false,
  });

  /// Home's gap above a row and its sides.
  static const EdgeInsets homeMargin = EdgeInsets.only(top: 8, left: 16, right: 16);

  /// Inside a list that already has its sides (Activity): the gap above only.
  static const EdgeInsets listMargin = EdgeInsets.only(top: 8);

  final Widget? tile;
  final String title;
  final String? subtitle;

  /// Replaces [subtitle] when the line is more than text (a chip, a live preview).
  final Widget? subtitleWidget;

  /// A subtitle that names a failure uses `OmiColors.danger`; delayed or pending states stay neutral.
  final Color? subtitleColor;
  final Widget? trailing;
  final VoidCallback? onTap;
  final String? semanticsLabel;
  final String? semanticsHint;

  /// The live row's outline; null for every other row.
  final BorderSide? border;

  /// [trailing] is its own button (Retry, play): screen readers reach it separately. Otherwise
  /// the row reads as one button with [semanticsLabel].
  final bool actionTrailing;

  /// Space around the card: [homeMargin] on Home, [listMargin] where the list has its own sides.
  final EdgeInsets margin;

  /// A prompt whose title is its whole message may wrap to two lines; list rows keep one. Null: no cap.
  final int? titleMaxLines;

  /// Aligns the tile and text at the top so the tile sits beside the first title line.
  final bool alignContentToTop;

  /// A prompt whose subtitle says what to do may wrap to two lines; list rows keep one.
  final int? subtitleMaxLines;

  /// Makes the row dismissible: swiping it toward the start retires it (screen readers get a
  /// Dismiss action). Null for a row that leaves only once it is resolved.
  final VoidCallback? onDismiss;

  /// The screen-reader name of the dismiss action; defaults to the platform's "Dismiss".
  final String? dismissLabel;

  /// The same row with its colors turned over (accent card, onAccent text), for the one prompt that
  /// is an offer. Its tile should be a [HomeRowTile] with `inverted: true` and its chevron
  /// [chevron] with `inverted: true`.
  final bool inverted;

  /// The subtitle style of every Home row, the conversation meta line included.
  static TextStyle get subtitleStyle => OmiType.subhead.copyWith(color: OmiColors.textTertiary);

  static const double tileExtent = 36;

  /// The least height of a row's content: one tap target, the height of its tallest action.
  static const double contentExtent = kOmiMinTapTarget;

  /// The chevron a prompt row ends with.
  static Widget chevron({bool inverted = false}) => Icon(
        Icons.chevron_right_rounded,
        color: inverted ? OmiColors.onAccent.withValues(alpha: 0.5) : OmiColors.textDisabled,
      );

  @override
  Widget build(BuildContext context) {
    final stackAction = trailing is HomeRowAction && MediaQuery.textScalerOf(context).scale(1) > 1.6;
    final line = subtitleWidget ??
        (subtitle == null || subtitle!.isEmpty
            ? null
            : Text(
                subtitle!,
                style: subtitleStyle.copyWith(
                  color: subtitleColor ?? (inverted ? OmiColors.onAccent.withValues(alpha: 0.65) : null),
                ),
                maxLines: subtitleMaxLines,
                overflow: subtitleMaxLines == null ? null : TextOverflow.ellipsis,
              ));
    final onDismiss = this.onDismiss;
    final dismissName = dismissLabel ?? MaterialLocalizations.of(context).modalBarrierDismissLabel;
    final card = Semantics(
      customSemanticsActions: onDismiss == null ? null : {CustomSemanticsAction(label: dismissName): onDismiss},
      child: Semantics(
        button: onTap != null,
        label: semanticsLabel ?? [title, if (subtitle != null) subtitle].join(', '),
        hint: semanticsHint,
        excludeSemantics: !actionTrailing,
        onTap: actionTrailing ? null : onTap,
        child: Material(
          color: inverted ? OmiColors.accent : OmiColors.surface1,
          shape: RoundedRectangleBorder(borderRadius: OmiRadius.xlAll, side: border ?? BorderSide.none),
          clipBehavior: Clip.antiAlias,
          child: InkWell(
            onTap: onTap,
            child: Padding(
              padding: const EdgeInsets.all(14),
              // Every row's content is one tap target tall, so a row with an action is the same height
              // as one without.
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: contentExtent),
                child: Row(
                  crossAxisAlignment: alignContentToTop ? CrossAxisAlignment.start : CrossAxisAlignment.center,
                  children: [
                    if (tile != null) ...[
                      tile!,
                      const SizedBox(width: 12),
                    ],
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(title,
                              style: inverted
                                  ? Theme.of(context).textTheme.titleMedium?.copyWith(color: OmiColors.onAccent)
                                  : Theme.of(context).textTheme.titleMedium,
                              maxLines: titleMaxLines,
                              overflow: titleMaxLines == null ? null : TextOverflow.ellipsis),
                          if (line != null) ...[const SizedBox(height: 3), line],
                          if (stackAction) ...[const SizedBox(height: OmiSpacing.sm), trailing!],
                        ],
                      ),
                    ),
                    if (trailing != null && !stackAction) ...[const SizedBox(width: 8), trailing!],
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
    final row = Padding(
      padding: margin,
      child: onDismiss == null
          ? card
          : _SwipeToDismiss(
              dismissKey: ValueKey('home_row_dismiss_$title'),
              onDismiss: onDismiss,
              background: _DismissBackground(label: dismissName),
              child: card,
            ),
    );
    final heading = context.dependOnInheritedWidgetOfExactType<HomePromptHeading>()?.heading;
    return heading == null ? row : Column(children: [heading, row]);
  }
}

/// A [Dismissible] that hides itself as soon as it is swiped away. The owner may take a frame (or
/// an async save) to drop the row, and a dismissed [Dismissible] must not stay in the tree.
class _SwipeToDismiss extends StatefulWidget {
  const _SwipeToDismiss({
    required this.dismissKey,
    required this.onDismiss,
    required this.background,
    required this.child,
  });

  final Key dismissKey;
  final VoidCallback onDismiss;
  final Widget background;
  final Widget child;

  @override
  State<_SwipeToDismiss> createState() => _SwipeToDismissState();
}

class _SwipeToDismissState extends State<_SwipeToDismiss> {
  bool _gone = false;

  @override
  Widget build(BuildContext context) {
    if (_gone) return const SizedBox.shrink();
    return Dismissible(
      key: widget.dismissKey,
      direction: DismissDirection.endToStart,
      onDismissed: (_) {
        setState(() => _gone = true);
        widget.onDismiss();
      },
      background: widget.background,
      child: widget.child,
    );
  }
}

/// What shows under a row while it is swiped away: a close glyph at the trailing edge.
class _DismissBackground extends StatelessWidget {
  const _DismissBackground({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) => Container(
        alignment: AlignmentDirectional.centerEnd,
        padding: const EdgeInsetsDirectional.only(end: OmiSpacing.xl),
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.xlAll),
        child: ExcludeSemantics(child: Icon(Icons.close_rounded, color: OmiColors.textSecondary)),
      );
}

/// The 36pt rounded tile at a row's start, holding an emoji, an icon, a dot or a ring.
class HomeRowTile extends StatelessWidget {
  const HomeRowTile({super.key, required this.child, this.outline, this.inverted = false});

  final Widget child;
  final Color? outline;

  /// On an inverted row: a faint onAccent wash instead of `surface2`.
  final bool inverted;

  @override
  Widget build(BuildContext context) => Container(
        width: HomeRowShell.tileExtent,
        height: HomeRowShell.tileExtent,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: inverted ? OmiColors.onAccent.withValues(alpha: 0.08) : OmiColors.surface2,
          borderRadius: OmiRadius.mdAll,
          border: outline == null ? null : Border.all(color: outline!, width: 1.5),
        ),
        // The tile is a fixed 36pt: an emoji that grew with the text was cut by its edges.
        child: MediaQuery.withNoTextScaling(child: child),
      );
}

/// A row's compact trailing action (Retry, Reconnect, Unlock): at least 44pt tall.
class HomeRowAction extends StatelessWidget {
  const HomeRowAction({super.key, required this.label, required this.onPressed, this.busy = false});

  final String label;
  final VoidCallback? onPressed;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final largeText = MediaQuery.textScalerOf(context).scale(1) > 1.6;
    final button = OmiButton.secondary(
      label: label,
      size: OmiButtonSize.compact,
      pill: true,
      isLoading: busy,
      maxLines: largeText ? null : 1,
      onPressed: busy ? null : onPressed,
    );
    if (largeText) {
      return ConstrainedBox(
        constraints: const BoxConstraints(minHeight: HomeRowShell.contentExtent),
        child: button,
      );
    }
    return SizedBox(height: HomeRowShell.contentExtent, child: button);
  }
}

/// Home's second prompt shape, for a prompt that needs a sentence and a button rather than one tap:
/// the same card as [HomeRowShell] (margin, `surface1`, `OmiRadius.xl`, 14pt padding, a tile at
/// the start), then a title of up to two lines, an optional body line, its actions under the text,
/// and an optional close button in the top corner.
class HomeCalloutCard extends StatelessWidget {
  const HomeCalloutCard({
    super.key,
    required this.tile,
    required this.title,
    this.body,
    this.actions = const [],
    this.onDismiss,
    this.dismissLabel,
    this.onTap,
    this.margin = HomeRowShell.homeMargin,
  });

  final Widget tile;
  final String title;
  final String? body;

  /// Compact pill buttons, the main one first.
  final List<Widget> actions;

  /// Shows the close button; null for a prompt that leaves only when it is resolved.
  final VoidCallback? onDismiss;
  final String? dismissLabel;

  /// The whole card's tap, usually the same as the main action.
  final VoidCallback? onTap;
  final EdgeInsets margin;

  @override
  Widget build(BuildContext context) {
    final body = this.body;
    return Padding(
      padding: margin,
      child: Material(
        color: OmiColors.surface1,
        shape: const RoundedRectangleBorder(borderRadius: OmiRadius.xlAll),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: onTap,
          child: Padding(
            // The close button's 44pt target sits in the corner, so its side gets less padding.
            padding: EdgeInsetsDirectional.fromSTEB(14, 14, onDismiss == null ? 14 : 4, 14),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                tile,
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(title, style: OmiType.headline, maxLines: 2, overflow: TextOverflow.ellipsis),
                      if (body != null) ...[
                        const SizedBox(height: 2),
                        Text(body, style: HomeRowShell.subtitleStyle),
                      ],
                      if (actions.isNotEmpty) ...[
                        const SizedBox(height: OmiSpacing.sm),
                        Wrap(spacing: OmiSpacing.xs, runSpacing: OmiSpacing.xs, children: actions),
                      ],
                    ],
                  ),
                ),
                if (onDismiss != null)
                  OmiIconButton(
                    icon: const Icon(Icons.close_rounded, size: 18),
                    label: dismissLabel ?? MaterialLocalizations.of(context).closeButtonTooltip,
                    color: OmiColors.textTertiary,
                    onPressed: onDismiss,
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
