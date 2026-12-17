import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Text that never breaks a word in two: at accessibility sizes, when its longest word is wider than
/// the line, the whole text is drawn just small enough for that word to fit, and never smaller than
/// its size with no text scaling. It grows with the reader's text size as usual until then.
class WholeWordText extends StatelessWidget {
  const WholeWordText(this.text, {super.key, required this.style});

  final String text;
  final TextStyle style;

  @override
  Widget build(BuildContext context) {
    final scaler = MediaQuery.textScalerOf(context);
    // No scaling up, nothing to take back.
    final size = style.fontSize ?? DefaultTextStyle.of(context).style.fontSize ?? 14;
    final scale = scaler.scale(size) / size;
    if (scale <= 1) return Text(text, style: style);
    return LayoutBuilder(builder: (context, constraints) {
      var resolved = DefaultTextStyle.of(context).style.merge(style);
      if (MediaQuery.boldTextOf(context)) resolved = resolved.merge(const TextStyle(fontWeight: FontWeight.bold));
      final painter = TextPainter(
        text: TextSpan(text: text, style: resolved),
        textDirection: Directionality.of(context),
        textScaler: scaler,
        locale: Localizations.maybeLocaleOf(context),
      )..layout();
      if (painter.minIntrinsicWidth <= constraints.maxWidth) {
        painter.dispose();
        return Text(text, style: style);
      }
      // Measured again after each step: letter spacing and hinting do not shrink with the letters.
      var fitted = scale;
      for (var step = 0; step < 6 && fitted > 1 && painter.minIntrinsicWidth > constraints.maxWidth; step++) {
        fitted = math.max(1, fitted * constraints.maxWidth / painter.minIntrinsicWidth * 0.99);
        painter
          ..textScaler = TextScaler.linear(fitted)
          ..layout();
      }
      painter.dispose();
      return Text(text, style: style, textScaler: TextScaler.linear(fitted));
    });
  }
}
