// A one-time callout that points at Home's Settings gear: the page around it dims, the gear stays
// lit inside a ring, and a card under it says what lives there. Shown after someone dismisses
// Home's Connect an Agent card, so they learn where to find it again.

import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Home's Settings gear, while Home is mounted. Home sets it; a card inside Home points at it.
abstract final class SettingsGearAnchor {
  static GlobalKey? current;
}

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

class SettingsGearHint extends StatefulWidget {
  const SettingsGearHint({super.key, required this.anchor, required this.message});

  /// The gear's rectangle in the overlay's coordinates.
  final Rect anchor;
  final String message;

  @override
  State<SettingsGearHint> createState() => _SettingsGearHintState();
}

class _SettingsGearHintState extends State<SettingsGearHint> {
  static const double _ringPadding = 6;
  static const double _bubbleMaxWidth = 280;
  static const double _arrowSize = 10;

  bool _closed = false;

  /// Got It and the scrim both close; a second tap while the hint fades must not pop Home.
  void _close() {
    if (_closed) return;
    _closed = true;
    Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final anchor = widget.anchor;
    final l10n = context.l10n;
    final screen = MediaQuery.sizeOf(context);
    final hole = Rect.fromCircle(center: anchor.center, radius: anchor.longestSide / 2 + _ringPadding);
    final bubbleWidth = math.min(_bubbleMaxWidth, screen.width - OmiSpacing.lg * 2);
    // Right-aligned under the gear, kept on screen.
    final bubbleLeft = (anchor.center.dx + OmiSpacing.lg - bubbleWidth)
        .clamp(OmiSpacing.lg, screen.width - OmiSpacing.lg - bubbleWidth)
        .toDouble();
    final bubbleTop = hole.bottom + _arrowSize + OmiSpacing.xs;
    return Stack(
      children: [
        Positioned.fill(
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: _close,
            // The scrim is dark in both appearances, so the ring is white in both.
            child: CustomPaint(painter: _ScrimPainter(hole: hole, ring: Colors.white)),
          ),
        ),
        Positioned(
          left: anchor.center.dx - _arrowSize,
          top: hole.bottom + OmiSpacing.xs,
          child: CustomPaint(size: const Size(_arrowSize * 2, _arrowSize), painter: _ArrowPainter(OmiColors.surface1)),
        ),
        Positioned(
          left: bubbleLeft,
          top: bubbleTop,
          width: bubbleWidth,
          child: Material(
            // The page's card colour, so the standard text button reads on it in both appearances.
            color: OmiColors.surface1,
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
                        widget.message,
                        style: OmiType.subhead.copyWith(fontWeight: FontWeight.w500),
                      ),
                    ),
                  ),
                  Align(
                    alignment: Alignment.centerRight,
                    child: OmiButton.tertiary(
                      key: const ValueKey('settings_gear_hint_got_it'),
                      label: l10n.gotIt,
                      size: OmiButtonSize.compact,
                      onPressed: _close,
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
