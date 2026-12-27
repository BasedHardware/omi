import 'package:flutter/material.dart';

import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/pages/voice_profile/teach_voice_view.dart';
import 'package:omi/ui/ui.dart';

/// First recording in onboarding: [TeachVoiceView] in the onboarding card. The
/// reader's talk becomes their first conversation on Home and, through an Omi, their voice profile.
class FirstMemoryStep extends StatelessWidget {
  const FirstMemoryStep({
    super.key,
    required this.deviceConnected,
    required this.onDone,
    this.capture,
    this.listensThroughPhone = false,
    this.onPhoneBack,
  });

  /// An Omi is paired and should be streaming.
  final bool deviceConnected;

  /// No Omi, and the phone may record: the step listens through the phone microphone.
  final bool listensThroughPhone;
  final VoidCallback? onPhoneBack;

  /// [made] is true when the reader's talk was handed over to become a conversation.
  final void Function({required bool made}) onDone;

  /// Tests and the visual audit pass a fake; otherwise the app's capture pipeline.
  final ActivationCapture? capture;

  @override
  Widget build(BuildContext context) {
    return TeachVoiceView(
      deviceConnected: deviceConnected,
      listensThroughPhone: listensThroughPhone,
      onPhoneBack: onPhoneBack,
      onDone: onDone,
      capture: capture,
      events: TeachVoiceEvents.onboarding,
      frame: (context, content, footer) => OmiFreshScope.of(context)
          ? OmiFreshPage(aura: OmiAura.bottom, content: content, footer: footer)
          : OnboardingStep(
              card: OnboardingCard(crossAxisAlignment: CrossAxisAlignment.start, content: content, footer: footer),
            ),
    );
  }
}
