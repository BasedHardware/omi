import 'package:flutter/material.dart';

import 'package:omi/ui/components/omi_icon_button.dart';
import 'package:omi/ui/components/omi_spinner.dart';
import 'package:omi/ui/omi_tokens.dart';

/// Text with one action beside it ("Couldn't load … Try Again").
///
/// At the accessibility text sizes the action goes under the text: side by side, the button took the
/// row and left the words one letter wide.
class OmiActionRow extends StatelessWidget {
  const OmiActionRow({super.key, required this.child, this.leading, this.action, this.gap = OmiSpacing.xs});

  /// An icon before the text; carries its own spacing.
  final Widget? leading;
  final Widget child;
  final Widget? action;

  /// Space between the text and the action.
  final double gap;

  /// Whether [action] goes under the text. A glyph stays beside it: it does not grow with the text.
  static bool stacks(BuildContext context, Widget? action) =>
      action != null && action is! Icon && action is! OmiSpinner && action is! OmiIconButton && isLargeText(context);

  @override
  Widget build(BuildContext context) {
    final below = stacks(context, action);
    return Row(
      children: [
        if (leading != null) leading!,
        Expanded(
          child: below
              ? Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [child, SizedBox(height: gap), action!],
                )
              : child,
        ),
        if (action != null && !below) ...[SizedBox(width: gap), action!],
      ],
    );
  }
}
