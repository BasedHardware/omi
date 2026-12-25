import 'package:flutter/material.dart';

import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Onboarding's first question: with a pendant, or as the memory of an AI the person already uses.
class SetupChoiceStep extends StatelessWidget {
  const SetupChoiceStep({super.key, required this.onPendant, required this.onAi});

  final VoidCallback onPendant;
  final VoidCallback onAi;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OnboardingStep(
      card: OnboardingCard(
        padding: const EdgeInsets.all(OmiSpacing.xl),
        crossAxisAlignment: CrossAxisAlignment.stretch,
        content: [
          Semantics(
            header: true,
            child: Text(l10n.setupChoiceTitle, style: OmiType.title1, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.xl),
          OmiSettingsGroup(
            children: [
              OmiSettingsRow(
                key: const Key('setup_choice_pendant'),
                leading: const Icon(Icons.radio_button_checked),
                title: l10n.setupChoicePendant,
                subtitle: l10n.setupChoicePendantDetail,
                onTap: onPendant,
              ),
              OmiSettingsRow(
                key: const Key('setup_choice_ai'),
                leading: const Icon(Icons.chat_bubble_outline),
                title: l10n.setupChoiceAi,
                subtitle: l10n.setupChoiceAiDetail,
                onTap: onAi,
              ),
            ],
          ),
        ],
      ),
    );
  }
}
