import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';

/// First load of Tasks: a few quiet rows with the circle, left edge and height of real ones.
class ActionItemsShimmerList extends StatelessWidget {
  const ActionItemsShimmerList({super.key});

  /// How much of the text column each row's line fills, so the rows read as different tasks.
  static const _lineWidths = [0.68, 0.46, 0.8, 0.56, 0.38];

  @override
  Widget build(BuildContext context) {
    final color = OmiColors.surface2;
    final textScaler = MediaQuery.textScalerOf(context);
    // A real row: one line of text with 10 above and below, never lower than its 44pt circle target.
    final rowHeight = math.max(44.0, textScaler.scale(20) + 20);
    // One shimmer over all the rows, so a single soft light passes instead of a band in each. The
    // light moves over the drawn rows; the boundary keeps them from being drawn again each frame.
    return ShimmerWithTimeout(
      baseColor: color,
      highlightColor: OmiColors.surface3,
      child: RepaintBoundary(
          child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md + OmiSpacing.xxs),
        child: Column(
          children: [
            for (final width in _lineWidths)
              SizedBox(
                height: rowHeight,
                child: Row(
                  children: [
                    SizedBox(
                      width: 44,
                      child: Center(
                        child: Container(
                          width: 22,
                          height: 22,
                          decoration: BoxDecoration(color: color, shape: BoxShape.circle),
                        ),
                      ),
                    ),
                    Expanded(
                      child: FractionallySizedBox(
                        alignment: AlignmentDirectional.centerStart,
                        widthFactor: width,
                        child: Container(
                          height: textScaler.scale(12),
                          decoration: BoxDecoration(color: color, borderRadius: OmiRadius.pillAll),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ),
      )),
    );
  }
}
