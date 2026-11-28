import 'dart:math' as math;

import 'package:flutter/cupertino.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

/// Selection handles whose whole grab area takes the touch.
///
/// Flutter draws a handle about 12pt wide and surrounds it with a 48pt grab area that lets the
/// touch through to the page under it. On a page that swipes between tabs and scrolls, those two
/// drags then claim the finger before the handle does (they need half the movement), so the
/// handle can only be moved by landing exactly on its painted strip. Here the handle reports the
/// grab area as its own size and fills it, so a touch there reaches nothing but the handle.
///
/// Null where the platform has no touch handles; the selection area then keeps its defaults.
TextSelectionControls? solidGrabSelectionControls() => switch (defaultTargetPlatform) {
      TargetPlatform.iOS => _CupertinoSolidGrabControls(),
      TargetPlatform.android || TargetPlatform.fuchsia => _MaterialSolidGrabControls(),
      _ => null,
    };

// The selection area takes its menu from the handle-only controls, as Flutter's own defaults do.
// ignore: deprecated_member_use
class _CupertinoSolidGrabControls extends CupertinoTextSelectionHandleControls with _SolidGrabArea {}

// ignore: deprecated_member_use
class _MaterialSolidGrabControls extends MaterialTextSelectionHandleControls with _SolidGrabArea {}

mixin _SolidGrabArea on TextSelectionControls {
  static const double _side = kMinInteractiveDimension;

  /// The room added on each side of the drawn handle.
  Offset _room(double textLineHeight) {
    final drawn = super.getHandleSize(textLineHeight);
    return Offset(math.max((_side - drawn.width) / 2, 0), math.max((_side - drawn.height) / 2, 0));
  }

  @override
  Size getHandleSize(double textLineHeight) {
    final drawn = super.getHandleSize(textLineHeight);
    return Size(math.max(drawn.width, _side), math.max(drawn.height, _side));
  }

  @override
  Offset getHandleAnchor(TextSelectionHandleType type, double textLineHeight) =>
      super.getHandleAnchor(type, textLineHeight) + _room(textLineHeight);

  @override
  Widget buildHandle(BuildContext context, TextSelectionHandleType type, double textLineHeight, [VoidCallback? onTap]) {
    final room = _room(textLineHeight);
    return MetaData(
      behavior: HitTestBehavior.opaque,
      child: SizedBox.fromSize(
        size: getHandleSize(textLineHeight),
        child: Padding(
          padding: EdgeInsets.symmetric(horizontal: room.dx, vertical: room.dy),
          child: super.buildHandle(context, type, textLineHeight, onTap),
        ),
      ),
    );
  }
}
