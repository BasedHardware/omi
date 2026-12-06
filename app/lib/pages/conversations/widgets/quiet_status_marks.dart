import 'package:flutter/widgets.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/ambient_motion.dart';

/// Home's live mark. [OmiBreathingDot] repeats a vsync ticker for a 2.4s ring,
/// which keeps the GPU compositing for the whole recording. The mark stays
/// that dot, held still, and steps its opacity so recording still reads as active.
class QuietLiveMark extends StatelessWidget {
  const QuietLiveMark({super.key});

  @override
  Widget build(BuildContext context) {
    return AmbientMotion(
      builder: (context, active, phase) {
        return RepaintBoundary(
          child: Opacity(
            opacity: active && phase.isOdd ? 0.45 : 1,
            child: const TickerMode(enabled: false, child: OmiBreathingDot()),
          ),
        );
      },
    );
  }
}

/// A home-row activity spinner that does not run [CircularProgressIndicator]'s
/// vsync ticker. The arc stays put; opacity steps while work is on screen.
class QuietSpinner extends StatelessWidget {
  const QuietSpinner({super.key, this.size = OmiSpinnerSize.small});

  final OmiSpinnerSize size;

  @override
  Widget build(BuildContext context) {
    return AmbientMotion(
      builder: (context, active, phase) {
        return RepaintBoundary(
          child: Opacity(
            opacity: active && phase.isOdd ? 0.55 : 1,
            child: TickerMode(enabled: false, child: OmiSpinner(size: size)),
          ),
        );
      },
    );
  }
}
