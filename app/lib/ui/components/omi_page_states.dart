import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/ui/components/omi_button.dart';
import 'package:omi/ui/components/omi_spinner.dart';
import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/utils/l10n_extensions.dart';

// A page body (or a section of one) that has no rows yet is in exactly one of three states,
// each with one component: first load [OmiLoadingState], load failed [OmiErrorState], nothing
// here / nothing matches [OmiEmptyState]. Do not hand-draw an icon-title-button stack.
//
// Each state centres itself in the space it is given. Inside a scroll view (for example under a
// `RefreshIndicator`) give it a height, e.g. wrap it in `SliverFillRemaining(hasScrollBody: false)`.

/// First load of a page or section: one regular spinner, optionally with a label
/// ("Loading tasks…").
class OmiLoadingState extends StatelessWidget {
  const OmiLoadingState({super.key, this.label});

  final String? label;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(OmiSpacing.xl),
        child: OmiSpinner(label: label),
      ),
    );
  }
}

/// Nothing here yet, or nothing matches the search/filter.
///
/// Title is Title Case ("No Tasks Yet", "No Matching Memories"); [message] says what to do next.
/// [action] is usually a compact secondary [OmiButton] ("Clear Search"), or one compact primary
/// when the action is how the page gets its first row ("New Memory").
///
/// The glyph is either a Material [icon] or any [glyph] widget — for example
/// `FaIcon(FontAwesomeIcons.key)` when the screen's other controls use FontAwesome. Exactly one of
/// the two is given; either way it is drawn 40pt in [OmiColors.textTertiary].
class OmiEmptyState extends StatelessWidget {
  const OmiEmptyState({
    super.key,
    this.icon,
    this.glyph,
    required this.title,
    this.titleLayoutReference,
    this.message,
    this.messageLayoutReference,
    this.action,
  }) : assert((icon == null) != (glyph == null), 'Give OmiEmptyState exactly one of icon or glyph');

  final IconData? icon;

  /// A glyph that is not a Material [IconData], sized and coloured through [IconTheme].
  final Widget? glyph;

  final String title;

  /// Another tab’s title used only to reserve matching space when either wraps.
  final String? titleLayoutReference;
  final String? message;

  /// Reserves space for another tab’s guidance to keep headings aligned when
  /// the messages wrap differently, including when this state has no message.
  /// Only [message] is displayed or announced.
  final String? messageLayoutReference;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    return _StateLayout(
      glyph: glyph ?? Icon(icon),
      title: title,
      titleLayoutReference: titleLayoutReference,
      message: message,
      messageLayoutReference: messageLayoutReference,
      action: action,
    );
  }
}

/// A load failed. Shows what went wrong and a **Try Again** button (compact, secondary).
///
/// [message] is the reader-facing reason; [title] is optional ("Couldn't Load Tasks"). When
/// [onRetry] returns a [Future] the button spins until it completes. Without [onRetry] no button
/// is drawn — only do that when retrying is impossible.
class OmiErrorState extends StatelessWidget {
  const OmiErrorState({super.key, required this.message, this.onRetry, this.title, this.retryLabel, this.messageColor});

  final String message;
  final String? title;
  final FutureOr<void> Function()? onRetry;

  /// Defaults to the localized "Try Again".
  final String? retryLabel;
  final Color? messageColor;

  @override
  Widget build(BuildContext context) {
    return _StateLayout(
      glyph: const Icon(Icons.error_outline),
      title: title,
      message: message,
      messageColor: messageColor,
      action: onRetry == null
          ? null
          : OmiButton.secondary(
              label: retryLabel ?? context.l10n.tryAgain,
              onPressed: onRetry,
              size: OmiButtonSize.compact,
            ),
    );
  }
}

class _StateLayout extends StatelessWidget {
  const _StateLayout(
      {required this.glyph,
      this.title,
      this.titleLayoutReference,
      this.message,
      this.messageLayoutReference,
      this.messageColor,
      this.action});

  final Color? messageColor;
  final Widget glyph;
  final String? title;
  final String? titleLayoutReference;
  final String? message;
  final String? messageLayoutReference;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final messageStyle = OmiType.subhead.copyWith(color: messageColor ?? OmiColors.textSecondary);
    return Center(
      // Taller than its space at large text sizes or on a short phone: scrolls, so the action is reachable.
      child: SingleChildScrollView(
        primary: false,
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxl, vertical: OmiSpacing.xl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ExcludeSemantics(
              child: IconTheme.merge(
                data: IconThemeData(size: 40, color: OmiColors.textTertiary),
                child: glyph,
              ),
            ),
            if (title != null) ...[
              const SizedBox(height: OmiSpacing.md),
              Semantics(
                header: true,
                child: titleLayoutReference == null
                    ? Text(title!, textAlign: TextAlign.center, style: OmiType.headline)
                    : IndexedStack(
                        index: 0,
                        alignment: Alignment.topCenter,
                        children: [
                          Text(title!, textAlign: TextAlign.center, style: OmiType.headline),
                          Text(titleLayoutReference!, textAlign: TextAlign.center, style: OmiType.headline),
                        ],
                      ),
              ),
            ],
            if (message != null || messageLayoutReference != null) ...[
              SizedBox(height: title != null ? OmiSpacing.xs : OmiSpacing.md),
              if (messageLayoutReference == null)
                Text(message!, textAlign: TextAlign.center, style: messageStyle)
              else
                // IndexedStack sizes to either localized message but only paints
                // and exposes semantics for the current tab's guidance.
                IndexedStack(
                  index: message == null ? null : 0,
                  alignment: Alignment.topCenter,
                  children: [
                    if (message != null) Text(message!, textAlign: TextAlign.center, style: messageStyle),
                    Text(messageLayoutReference!, textAlign: TextAlign.center, style: messageStyle),
                  ],
                ),
            ],
            if (action != null) ...[
              const SizedBox(height: OmiSpacing.lg),
              action!,
            ],
          ],
        ),
      ),
    );
  }
}
