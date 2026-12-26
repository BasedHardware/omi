// The short in-app answers behind "Why?" and the (i) on kept recordings: why this phone cannot
// transcribe, how phone transcription works, and why audio of a saved conversation needs the cloud.
// Text only, no external help link; the one action is Upgrade, which the caller opens.

import 'package:flutter/material.dart';

import 'package:omi/services/on_device/on_device_capability_telemetry.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';

enum PhoneTranscriptionHelp {
  /// Android 17: the offline decoder is held back there.
  android17,

  /// The phone does not run arm64 code, the only build the speech engine ships in.
  processor,

  /// Any other reason, or one this phone could not work out.
  unavailable,

  /// How a capable phone transcribes, and what Omi Pro adds.
  howItWorks,

  /// Audio of a conversation already saved in the cloud.
  linked;

  /// Why [controller]'s phone cannot transcribe: the same reason the capability event reports.
  static PhoneTranscriptionHelp unsupportedReason(OnDeviceTranscriptionController controller) =>
      switch (OnDeviceCapabilityTelemetry.blockedReason(controller)) {
        OnDeviceCapabilityObservedBlockedReason.android17 => android17,
        OnDeviceCapabilityObservedBlockedReason.notArm64 => processor,
        _ => unavailable,
      };
}

/// Opens the sheet for [help]. Completes with true when the reader taps Upgrade; the caller opens
/// the plans. [canUpgrade] false hides that button (a build or account with no plans to show).
Future<bool> showPhoneTranscriptionHelp(
  BuildContext context,
  PhoneTranscriptionHelp help, {
  required bool canUpgrade,
}) async {
  final l = context.l10n;
  final upgrade = await showOmiSheet<bool>(
    context: context,
    title: switch (help) {
      PhoneTranscriptionHelp.howItWorks => l.phoneHelpHowTitle,
      PhoneTranscriptionHelp.linked => l.phoneHelpLinkedTitle,
      _ => l.phoneHelpUnsupportedTitle,
    },
    builder: (_) => _HelpBody(help: help, canUpgrade: canUpgrade),
  );
  return upgrade ?? false;
}

class _HelpBody extends StatelessWidget {
  const _HelpBody({required this.help, required this.canUpgrade});

  final PhoneTranscriptionHelp help;
  final bool canUpgrade;

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final body = OmiType.body.copyWith(color: OmiColors.textSecondary);
    final how = help == PhoneTranscriptionHelp.howItWorks;
    return SingleChildScrollView(
      child: Column(
        key: ValueKey('phone_transcription_help_${help.name}'),
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (how)
            for (final (icon, title, text) in [
              (Icons.battery_charging_full, l.phoneHelpChargingTitle, l.phoneHelpChargingBody),
              (Icons.touch_app_outlined, l.phoneHelpOnDemandTitle, l.phoneHelpOnDemandBody(l.processOnPhoneNow)),
              (Icons.cloud_outlined, l.phoneHelpProTitle, l.phoneHelpProBody),
            ])
              Padding(
                padding: const EdgeInsets.only(bottom: OmiSpacing.md),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Padding(
                      padding: const EdgeInsets.only(top: 2),
                      child: Icon(icon, size: 20, color: OmiColors.textPrimary),
                    ),
                    const SizedBox(width: OmiSpacing.sm),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(title, style: OmiType.headline),
                          const SizedBox(height: 2),
                          Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                        ],
                      ),
                    ),
                  ],
                ),
              )
          else
            Text(
              switch (help) {
                PhoneTranscriptionHelp.android17 => l.phoneHelpAndroid17Body,
                PhoneTranscriptionHelp.processor => l.phoneHelpProcessorBody,
                PhoneTranscriptionHelp.linked => l.phoneHelpLinkedBody,
                _ => l.phoneHelpUnavailableBody,
              },
              style: body,
            ),
          const SizedBox(height: OmiSpacing.lg),
          if (canUpgrade)
            OmiButton(
              key: const Key('phone_transcription_help_upgrade'),
              label: l.upgradeToPro,
              expand: true,
              maxLines: null,
              onPressed: () => Navigator.of(context).pop(true),
            ),
          if (how || !canUpgrade)
            OmiButton.tertiary(
              key: const Key('phone_transcription_help_dismiss'),
              label: l.gotIt,
              expand: true,
              onPressed: () => Navigator.of(context).pop(false),
            ),
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}

/// [text] followed by a quiet "Why?". The whole paragraph answers the tap, so the target is never
/// as small as the word.
class WhyLine extends StatelessWidget {
  const WhyLine({super.key, required this.text, required this.style, required this.onWhy});

  final String text;
  final TextStyle style;
  final VoidCallback onWhy;

  @override
  Widget build(BuildContext context) => Semantics(
        button: true,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onWhy,
          child: Text.rich(
              TextSpan(text: '$text ', children: [
                TextSpan(
                  text: context.l10n.personWhyConfidence,
                  style: TextStyle(decoration: TextDecoration.underline, decorationColor: style.color),
                ),
              ]),
              style: style),
        ),
      );
}
