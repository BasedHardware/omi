// A one-time callout that points at Home's Settings gear: the page around it dims, the gear stays
// lit inside a ring, and a bubble under it says what lives there. Shown after someone closes the
// Connect AI page with the X, so they learn where to find it again.

import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Points at the widget behind [anchorKey] with [message] until the reader taps anywhere or
/// Got It. Returns false without showing anything when the anchor is not on screen, so the caller
/// can fall back to a plain notice.
Future<bool> showSettingsGearHint(BuildContext context, {required GlobalKey anchorKey, required String message}) async {
  final anchorBox = anchorKey.currentContext?.findRenderObject();
  final overlay = Navigator.of(context, rootNavigator: true).overlay?.context.findRenderObject();
  if (anchorBox is! RenderBox || !anchorBox.attached || overlay is! RenderBox) return false;
  final topLeft = anchorBox.localToGlobal(Offset.zero, ancestor: overlay);
  final anchor = topLeft & anchorBox.size;
  final l10n = context.l10n;
  await showGeneralDialog<void>(
    context: context,
    useRootNavigator: true,
    barrierDismissible: true,
    barrierLabel: l10n.gotIt,
    barrierColor: Colors.transparent,
    transitionDuration: OmiMotion.of(context).standard,
    pageBuilder: (context, _, __) => SettingsGearHint(anchor: anchor, message: message),
    transitionBuilder: (context, animation, _, child) => FadeTransition(opacity: animation, child: child),
  );
  return true;
}

class SettingsGearHint extends StatelessWidget {
  const SettingsGearHint({super.key, required this.anchor, required this.message});

  /// The gear's rectangle in the overlay's coordinates.
  final Rect anchor;
  final String message;

  static const double _ringPadding = 6;
  static const double _bubbleMaxWidth = 280;
  static const double _arrowSize = 10;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final screen = MediaQuery.sizeOf(context);
    final hole = Rect.fromCircle(center: anchor.center, radius: anchor.longestSide / 2 + _ringPadding);
    final bubbleWidth = math.min(_bubbleMaxWidth, screen.width - OmiSpacing.lg * 2);
    // Right-aligned under the gear, kept on screen.
    final bubbleLeft = (anchor.center.dx + OmiSpacing.lg - bubbleWidth)
        .clamp(OmiSpacing.lg, screen.width - OmiSpacing.lg - bubbleWidth)
        .toDouble();
    final bubbleTop = hole.bottom + _arrowSize + OmiSpacing.xs;
    final close = Navigator.of(context).pop;
    return Stack(
      children: [
        Positioned.fill(
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: close,
            // The scrim is dark in both appearances, so the ring is white in both.
            child: CustomPaint(painter: _ScrimPainter(hole: hole, ring: Colors.white)),
          ),
        ),
        Positioned(
          left: anchor.center.dx - _arrowSize,
          top: hole.bottom + OmiSpacing.xs,
          child: CustomPaint(size: const Size(_arrowSize * 2, _arrowSize), painter: _ArrowPainter(OmiColors.accent)),
        ),
        Positioned(
          left: bubbleLeft,
          top: bubbleTop,
          width: bubbleWidth,
          child: Material(
            color: OmiColors.accent,
            borderRadius: OmiRadius.lgAll,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.md, OmiSpacing.xs, OmiSpacing.xs),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Semantics(
                    liveRegion: true,
                    child: Padding(
                      padding: const EdgeInsets.only(right: OmiSpacing.sm),
                      child: Text(
                        message,
                        style: OmiType.subhead.copyWith(color: OmiColors.onAccent, fontWeight: FontWeight.w500),
                      ),
                    ),
                  ),
                  Align(
                    alignment: Alignment.centerRight,
                    child: OmiButton(
                      key: const ValueKey('settings_gear_hint_got_it'),
                      label: l10n.gotIt,
                      size: OmiButtonSize.compact,
                      // Text-only on the accent bubble.
                      colors: OmiButtonColors(background: Colors.transparent, foreground: OmiColors.onAccent),
                      onPressed: close,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}

/// Dims everything except a circle around the anchor, and rings that circle.
class _ScrimPainter extends CustomPainter {
  _ScrimPainter({required this.hole, required this.ring});

  final Rect hole;
  final Color ring;

  @override
  void paint(Canvas canvas, Size size) {
    final scrim = Path.combine(
      PathOperation.difference,
      Path()..addRect(Offset.zero & size),
      Path()..addOval(hole),
    );
    canvas.drawPath(scrim, Paint()..color = Colors.black.withValues(alpha: 0.55));
    canvas.drawOval(
      hole,
      Paint()
        ..color = ring
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );
  }

  @override
  bool shouldRepaint(_ScrimPainter old) => old.hole != hole || old.ring != ring;
}

class _ArrowPainter extends CustomPainter {
  _ArrowPainter(this.color);

  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final path = Path()
      ..moveTo(size.width / 2, 0)
      ..lineTo(size.width, size.height)
      ..lineTo(0, size.height)
      ..close();
    canvas.drawPath(path, Paint()..color = color);
  }

  @override
  bool shouldRepaint(_ArrowPainter old) => old.color != color;
}
