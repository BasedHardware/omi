import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';

const double _pillPadding = 14;
TextStyle get _pillStyle => OmiType.footnote.copyWith(fontWeight: FontWeight.w500);

/// A small tinted pill action on a sync status card ("Sync", "Cancel"). The painted pill is compact;
/// the touch target is at least 44pt tall and the pill is announced as a button.
Widget statusActionPill(String label, Color color, VoidCallback onTap) {
  return Semantics(
    button: true,
    child: GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: kOmiMinTapTarget, minWidth: kOmiMinTapTarget),
        child: Center(
          widthFactor: 1,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: _pillPadding, vertical: 7),
            decoration: BoxDecoration(color: color.withValues(alpha: 0.15), borderRadius: OmiRadius.pillAll),
            child: Text(label, style: _pillStyle.copyWith(color: color)),
          ),
        ),
      ),
    ),
  );
}

/// How wide [statusActionPill] is with [label] on one line.
double statusActionPillWidth(BuildContext context, String label) {
  final painter = TextPainter(
    text: TextSpan(
      text: label,
      style: DefaultTextStyle.of(context)
          .style
          .merge(_pillStyle)
          .copyWith(fontWeight: MediaQuery.boldTextOf(context) ? FontWeight.bold : null),
    ),
    textDirection: Directionality.of(context),
    textScaler: MediaQuery.textScalerOf(context),
  )..layout();
  final width = painter.width + 2 * _pillPadding;
  painter.dispose();
  return math.max(width, kOmiMinTapTarget);
}

/// Whether [title] keeps its words whole next to the action. Otherwise the action goes under it,
/// as it always does at the accessibility text sizes.
bool titleFitsBesideAction(BuildContext context, String title, TextStyle titleStyle, String actionLabel, double width) {
  final textScaler = MediaQuery.textScalerOf(context);
  if (textScaler.scale(1) > 1.6) return false;
  final painter = TextPainter(
    text: TextSpan(
      text: title,
      style: DefaultTextStyle.of(context)
          .style
          .merge(titleStyle)
          .copyWith(fontWeight: MediaQuery.boldTextOf(context) ? FontWeight.bold : null),
    ),
    textDirection: Directionality.of(context),
    textScaler: textScaler,
  )..layout();
  final longestWord = painter.minIntrinsicWidth;
  painter.dispose();
  return longestWord + statusActionPillWidth(context, actionLabel) <= width;
}
