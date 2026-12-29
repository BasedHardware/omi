import 'package:flutter/widgets.dart';

/// Centres [child] in a column at most [maxWidth] wide, for a page or control that takes the whole
/// window: on an unfolded phone that is up to 890pt, and a button or a line of text that long is hard
/// to read. Put it inside whatever paints the background, so that still reaches both edges.
///
/// Where the space is no wider than [maxWidth] (every closed phone) the child is laid out exactly as
/// it would be without this.
class OmiReadableWidth extends StatelessWidget {
  const OmiReadableWidth({super.key, this.maxWidth = page, required this.child});

  /// A first-run step, a paywall, an announcement.
  static const double page = 480;

  /// A lone control: a full-width button, the floating Ask Omi bar, a month of days.
  static const double control = 440;

  final double maxWidth;
  final Widget child;

  BoxConstraints _cap(BoxConstraints constraints) =>
      constraints.maxWidth <= maxWidth ? constraints : constraints.copyWith(minWidth: maxWidth, maxWidth: maxWidth);

  @override
  Widget build(BuildContext context) => SizedBox(
        width: double.infinity,
        child: ConstraintsTransformBox(constraintsTransform: _cap, alignment: Alignment.topCenter, child: child),
      );
}
