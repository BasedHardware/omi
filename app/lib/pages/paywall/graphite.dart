// The black paywall look shared by the outline paywall and the end-of-cloud-window page: fixed colors
// in light and dark mode, the pendant header and the 54pt buttons. Appearance only; each page owns
// its prices, copy and what its buttons do.

import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';

/// Graphite tokens from the prototype: pure black, white and nothing else.
abstract final class Graphite {
  static const background = Color(0xFF000000); // omi-ux-allow: color-literal -- fixed black design canvas
  static const surface = Color(0xFF1C1C1E); // omi-ux-allow: color-literal -- fixed black design canvas
  static const surface2 = Color(0xFF2C2C2E); // omi-ux-allow: color-literal -- fixed black design canvas
  static const border = Color(0xFF38383A); // omi-ux-allow: color-literal -- fixed black design canvas
  static const text = Color(0xFFFFFFFF); // omi-ux-allow: color-literal -- fixed black design canvas
  static const textSecondary = Color(0xFFAEAEB2); // omi-ux-allow: color-literal -- fixed black design canvas
  static const textTertiary = Color(0xFF8E8E93); // omi-ux-allow: color-literal -- fixed black design canvas
  static const accent = Color(0xFFFFFFFF); // omi-ux-allow: color-literal -- fixed black design canvas
  static const onAccent = Color(0xFF000000); // omi-ux-allow: color-literal -- fixed black design canvas
  static const success = Color(0xFF30D158); // omi-ux-allow: color-literal -- fixed black design canvas
  static const double buttonRadius = 14;

  static TextStyle headline(double size) => TextStyle(
        fontSize: size,
        height: 1.1,
        fontWeight: FontWeight.w600,
        letterSpacing: -0.02 * size,
        color: text,
      );

  static TextStyle body({double size = 16, Color? color, double height = 1.4}) =>
      TextStyle(fontSize: size, height: height, fontWeight: FontWeight.w400, color: color ?? textSecondary);

  static TextStyle label({double size = 15, Color? color, FontWeight weight = FontWeight.w500}) =>
      TextStyle(fontSize: size, fontWeight: weight, color: color ?? text);
}

enum GraphiteButtonKind { primary, text }

class GraphiteButton extends StatelessWidget {
  const GraphiteButton(
      {super.key,
      required this.label,
      required this.onPressed,
      this.kind = GraphiteButtonKind.primary,
      this.busy = false});

  final String label;
  final VoidCallback? onPressed;
  final GraphiteButtonKind kind;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final primary = kind == GraphiteButtonKind.primary;
    final radius = BorderRadius.circular(Graphite.buttonRadius);
    return Opacity(
      opacity: onPressed == null && !busy ? 0.35 : 1,
      child: Material(
        color: primary ? Graphite.accent : Colors.transparent,
        borderRadius: radius,
        child: InkWell(
          borderRadius: radius,
          onTap: onPressed,
          child: SizedBox(
            height: 54,
            child: Center(
              child: busy
                  ? const OmiSpinner(size: OmiSpinnerSize.small, color: Graphite.onAccent)
                  : Text(
                      label,
                      style: Graphite.label(
                        size: 17,
                        color: primary ? Graphite.onAccent : Graphite.textSecondary,
                        weight: FontWeight.w600,
                      ),
                    ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The pendant on black behind the close button and an optional [trailing] action.
class GraphiteHero extends StatelessWidget {
  const GraphiteHero({
    super.key,
    required this.closeKey,
    required this.closeLabel,
    required this.onClose,
    this.trailing,
    this.height = 150,
    this.pendantHeight = 190,
  });

  final Key closeKey;
  final String closeLabel;
  final VoidCallback onClose;
  final Widget? trailing;

  /// Below the status bar.
  final double height;

  /// Taller than [height], the pendant is cropped at the bottom.
  final double pendantHeight;

  @override
  Widget build(BuildContext context) {
    final top = MediaQuery.paddingOf(context).top;
    return SizedBox(
      height: height + top,
      child: Stack(
        clipBehavior: Clip.none,
        children: [
          const Positioned.fill(
            child: OmiEdgeToEdge(
              background: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: RadialGradient(
                    center: Alignment(0.6, -0.2),
                    radius: 1,
                    colors: [Graphite.surface2, Graphite.background],
                  ),
                ),
              ),
              child: SizedBox.expand(),
            ),
          ),
          Positioned.fill(
            child: ClipRect(
              child: OmiReadableWidth(
                child: Stack(
                  clipBehavior: Clip.none,
                  children: [
                    Positioned(
                      right: -10,
                      top: top - 10,
                      child: Image.asset(
                        'assets/images/omi-with-rope-no-padding.webp',
                        height: pendantHeight,
                        fit: BoxFit.contain,
                        errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                      ),
                    ),
                    Positioned(
                      left: 8,
                      right: 20,
                      top: top + 8,
                      child: Row(
                        children: [
                          IconButton(
                            key: closeKey,
                            tooltip: closeLabel,
                            onPressed: onClose,
                            icon: const Icon(Icons.close, color: Graphite.text),
                          ),
                          const Spacer(),
                          if (trailing != null) trailing!,
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
