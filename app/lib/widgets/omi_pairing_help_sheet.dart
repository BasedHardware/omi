// Omi pairing help: what the pendant's light means, how to turn it on and off, and what to try when
// it will not connect. Pairing screens open it from "Having trouble?" instead of the all-brands
// connection guide, which stays one tap away for readers with another device. The light colors
// follow the firmware (main.c set_led_state): red on and not connected, blue connected, blinking red
// clock not set; power on is a press, power off a 3 s hold, and a press right after power-off is
// ignored until the button is released and the pendant has settled (button.c).
import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';

class OmiPairingHelpSheet extends StatelessWidget {
  const OmiPairingHelpSheet({super.key});

  static Future<void> show(BuildContext context) {
    return showOmiSheet<void>(
      context: context,
      title: context.l10n.pairingHelpTitle,
      builder: (_) => const OmiPairingHelpSheet(),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * 0.75),
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xs, OmiSpacing.xs, OmiSpacing.xs, OmiSpacing.xl),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _Section(title: l10n.pairingHelpLightTitle),
            _LightRow(asset: Assets.images.omiWithoutRopeRed.path, text: l10n.pairingHelpLightRed),
            _LightRow(asset: Assets.images.omiWithoutRopeRed.path, text: l10n.pairingHelpLightBlinking, blinking: true),
            _LightRow(asset: Assets.images.omiWithoutRope.path, text: l10n.pairingHelpLightBlue),
            _LightRow(asset: Assets.images.omiWithoutRopeTurnedOff.path, text: l10n.pairingHelpLightOff),
            const SizedBox(height: OmiSpacing.lg),
            _Section(title: l10n.pairingHelpPowerTitle),
            _TipRow(icon: Icons.power_settings_new_rounded, text: l10n.pairingHelpTurnOn),
            _TipRow(icon: Icons.touch_app_outlined, text: l10n.pairingHelpTurnOff),
            _TipRow(icon: Icons.hourglass_bottom_rounded, text: l10n.pairingHelpWaitAfterOff),
            const SizedBox(height: OmiSpacing.lg),
            _Section(title: l10n.pairingHelpStillTitle),
            _TipRow(icon: Icons.bluetooth_rounded, text: l10n.pairingHelpKeepClose),
            _TipRow(icon: Icons.restart_alt_rounded, text: l10n.pairingHelpRestart),
            const SizedBox(height: OmiSpacing.md),
            OmiButton.tertiary(
              key: const Key('pairing_help_other_devices'),
              label: l10n.pairingHelpOtherDevices,
              expand: true,
              maxLines: null,
              onPressed: () {
                final navigator = Navigator.of(context);
                navigator.pop();
                ConnectionGuideSheet.show(navigator.context);
              },
            ),
          ],
        ),
      ),
    );
  }
}

class _Section extends StatelessWidget {
  const _Section({required this.title});

  final String title;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
      child: Semantics(header: true, child: Text(title, style: OmiType.headline)),
    );
  }
}

/// A small pendant render showing one light state, beside what it means. Blinking red pulses.
class _LightRow extends StatelessWidget {
  const _LightRow({required this.asset, required this.text, this.blinking = false});

  final String asset;
  final String text;
  final bool blinking;

  @override
  Widget build(BuildContext context) {
    final pixelRatio = MediaQuery.devicePixelRatioOf(context);
    const size = 40.0;
    Widget image = Image.asset(
      asset,
      width: size,
      height: size,
      cacheWidth: (size * pixelRatio).round(),
      cacheHeight: (size * pixelRatio).round(),
    );
    if (blinking && !(MediaQuery.maybeDisableAnimationsOf(context) ?? false)) image = _Blink(child: image);
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
      child: Row(
        children: [
          ExcludeSemantics(child: image),
          const SizedBox(width: OmiSpacing.md),
          Expanded(child: Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4))),
        ],
      ),
    );
  }
}

class _Blink extends StatefulWidget {
  const _Blink({required this.child});

  final Widget child;

  @override
  State<_Blink> createState() => _BlinkState();
}

class _BlinkState extends State<_Blink> with SingleTickerProviderStateMixin {
  late final AnimationController _controller =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 700))..repeat(reverse: true);

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) =>
      FadeTransition(opacity: Tween(begin: 0.45, end: 1.0).animate(_controller), child: widget.child);
}

class _TipRow extends StatelessWidget {
  const _TipRow({required this.icon, required this.text});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(width: 40, child: Icon(icon, size: 20, color: OmiColors.textTertiary)),
          const SizedBox(width: OmiSpacing.md),
          Expanded(child: Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4))),
        ],
      ),
    );
  }
}
