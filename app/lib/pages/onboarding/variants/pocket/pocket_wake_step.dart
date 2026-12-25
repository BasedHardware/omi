import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/omi_pairing_help_sheet.dart';

/// Before pairing: turn the Omi on and keep it close. Three short steps, and the render shows the
/// red light a switched-on, not-yet-connected pendant really shows, so a red light reads as "ready"
/// rather than as a fault (and one that is already red needs nothing). The press is a loop so the
/// reader knows what to do with the device in their hand; the scan starts on the next screen.
class PocketWakeStep extends StatefulWidget {
  const PocketWakeStep({super.key, required this.onNext, this.onSkip, this.gate})
      : assert((onSkip == null) != (gate == null));

  final VoidCallback onNext;

  /// "Not Now", in today's onboarding.
  final VoidCallback? onSkip;

  /// Connect-first onboarding: its page and its way off instead.
  final DeviceGate? gate;

  @override
  State<PocketWakeStep> createState() => _PocketWakeStepState();
}

class _PocketWakeStepState extends State<PocketWakeStep> with SingleTickerProviderStateMixin {
  late final AnimationController _loop = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800));

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !(MediaQuery.maybeDisableAnimationsOf(context) ?? false)) _loop.repeat();
    });
  }

  @override
  void dispose() {
    _loop.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final gate = widget.gate;
    if (gate != null) return _gatePage(context, gate);
    final picture = PressLoopIllustration(animation: _loop);
    final words = [
      Semantics(header: true, child: Text(l10n.pairingTitleOmi, style: OmiType.title1)),
      const SizedBox(height: OmiSpacing.md),
      _WakeStep(number: 1, text: l10n.pairingWakeStepPress),
      _WakeStep(number: 2, text: l10n.pairingWakeStepLight),
      _WakeStep(number: 3, text: l10n.pairingWakeStepClose),
    ];
    final buttons = [
      const SizedBox(height: OmiSpacing.xl),
      OmiButton(
        key: const Key('pairing_wake_next'),
        label: l10n.continueButton,
        expand: true,
        maxLines: null,
        onPressed: () {
          OmiHaptics.selection();
          widget.onNext();
        },
      ),
      const SizedBox(height: OmiSpacing.xxs),
      OmiButton.tertiary(
        key: const Key('pairing_wake_trouble'),
        label: l10n.pairingHavingTrouble,
        expand: true,
        maxLines: null,
        onPressed: () => OmiPairingHelpSheet.show(context),
      ),
      OmiButton.tertiary(
        key: const Key('pairing_wake_not_now'),
        label: l10n.notNow,
        expand: true,
        maxLines: null,
        onPressed: widget.onSkip,
      ),
    ];
    return OnboardingStep(
      card: OnboardingCard(
        crossAxisAlignment: CrossAxisAlignment.start,
        content: [picture, const SizedBox(height: OmiSpacing.xl), ...words],
        footer: buttons,
      ),
    );
  }

  /// Connect-first onboarding: one thing to do, and what the light will look like.
  Widget _gatePage(BuildContext context, DeviceGate gate) {
    final l10n = context.l10n;
    return OmiFreshPage(
      hero: const OmiFreshPendant(light: OmiLight.red, pressing: true),
      content: [
        OmiFreshHead(
          kicker: l10n.connect,
          // The sentence is shared with today's numbered steps; a headline carries no full stop.
          title: l10n.pairingWakeStepPress.replaceFirst(RegExp(r'[.。।։]\s*$'), ''),
          body: l10n.freshRedLightReady,
        ),
        const SizedBox(height: 28),
      ],
      footer: [
        OmiButton(
          key: const Key('pairing_wake_next'),
          label: l10n.continueButton,
          expand: true,
          maxLines: null,
          onPressed: () {
            OmiHaptics.selection();
            widget.onNext();
          },
        ),
        const SizedBox(height: 6),
        OmiButton.tertiary(
          key: const Key('pairing_wake_exit'),
          label: gate.exitLabel,
          expand: true,
          maxLines: null,
          onPressed: gate.onExit,
        ),
      ],
    );
  }
}

/// One numbered line of the wake instructions.
class _WakeStep extends StatelessWidget {
  const _WakeStep({required this.number, required this.text});

  final int number;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 22,
            height: 22,
            alignment: Alignment.center,
            decoration: BoxDecoration(shape: BoxShape.circle, color: OmiColors.surface2),
            child: Text('$number', style: OmiType.caption.copyWith(fontWeight: FontWeight.w600)),
          ),
          const SizedBox(width: OmiSpacing.sm),
          Expanded(
            child: Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45)),
          ),
        ],
      ),
    );
  }
}

/// The Omi with a ring that tightens and releases: a press, on a loop. Shared by the pairing
/// screens so the device looks the same from "turn it on" to "connected". The light matches the
/// pendant's own: red while it is on and waiting for the phone, blue once connected.
class PressLoopIllustration extends StatelessWidget {
  const PressLoopIllustration({super.key, required this.animation, this.connected = false});

  final Animation<double> animation;

  /// Connected: blue light, and the ring settles into a steady green outline.
  final bool connected;

  @override
  Widget build(BuildContext context) {
    final pixelRatio = MediaQuery.devicePixelRatioOf(context);
    const imageSize = 112.0;
    return ExcludeSemantics(
      child: SizedBox(
        height: 196,
        width: double.infinity,
        child: AnimatedBuilder(
          animation: animation,
          builder: (context, child) {
            // 0–0.35 press in, 0.35–0.55 hold, 0.55–1 release and ripple out.
            final t = animation.value;
            final press = t < 0.35 ? t / 0.35 : (t < 0.55 ? 1.0 : 1 - ((t - 0.55) / 0.45));
            final ripple = t < 0.55 ? 0.0 : (t - 0.55) / 0.45;
            return Stack(
              alignment: Alignment.center,
              children: [
                if (!connected && ripple > 0)
                  Container(
                    width: imageSize + 90 * ripple,
                    height: imageSize + 90 * ripple,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      border: Border.all(color: OmiColors.textPrimary.withValues(alpha: 0.35 * (1 - ripple)), width: 2),
                    ),
                  ),
                if (connected)
                  Container(
                    width: imageSize + 24,
                    height: imageSize + 24,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      border: Border.all(color: OmiColors.success, width: 2.5),
                    ),
                  ),
                Transform.scale(scale: connected ? 1 : 1 - 0.05 * press, child: child),
              ],
            );
          },
          child: Image.asset(
            connected ? Assets.images.omiWithoutRope.path : Assets.images.omiWithoutRopeRed.path,
            width: imageSize,
            height: imageSize,
            cacheWidth: (imageSize * pixelRatio).round(),
            cacheHeight: (imageSize * pixelRatio).round(),
          ),
        ),
      ),
    );
  }
}
