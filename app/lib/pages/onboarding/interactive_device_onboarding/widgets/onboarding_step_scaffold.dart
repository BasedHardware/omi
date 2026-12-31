import 'package:flutter/material.dart';

import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

// Persistent, self-animating progress indicator. Rendered once in the wrapper
// (above the transitioning content) and driven live by provider.currentStep, so
// the active dot grows in place as the flow advances instead of being duplicated
// inside each step and sliding away with it.
class OnboardingProgressDots extends StatelessWidget {
  final int currentStep;

  const OnboardingProgressDots({super.key, required this.currentStep});

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.center,
      children: List.generate(DeviceOnboardingProvider.totalSteps - DeviceOnboardingProvider.askQuestionStep, (index) {
        final step = DeviceOnboardingProvider.askQuestionStep + index;
        final isActive = step == currentStep;
        final isCompleted = step < currentStep;
        return AnimatedContainer(
          duration: const Duration(milliseconds: 320),
          curve: Curves.easeOutCubic,
          margin: const EdgeInsets.symmetric(horizontal: 4),
          width: isActive ? 24 : 8,
          height: 8,
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(4),
            color: isActive
                ? OmiColors.textPrimary
                : isCompleted
                    ? OmiColors.textPrimary.withValues(alpha: 0.5)
                    : OmiColors.textPrimary.withValues(alpha: 0.2),
          ),
        );
      }),
    );
  }
}

class OnboardingStepScaffold extends StatelessWidget {
  final String title;
  final String subtitle;
  final Widget content;
  final Widget? bottomAction;

  const OnboardingStepScaffold({
    super.key,
    required this.title,
    required this.subtitle,
    required this.content,
    this.bottomAction,
  });

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 24),
      child: Column(
        children: [
          const SizedBox(height: 24),
          Text(
            title,
            style: TextStyle(color: OmiColors.textPrimary, fontSize: 28, fontWeight: FontWeight.bold),
            textAlign: TextAlign.center,
          ),
          if (subtitle.isNotEmpty) ...[
            const SizedBox(height: 12),
            Text(
              subtitle,
              style: TextStyle(color: OmiColors.textSecondary, fontSize: 16, height: 1.4),
              textAlign: TextAlign.center,
            ),
          ],
          const SizedBox(height: 40),
          // Fills the room there is; on a short window it scrolls instead of overflowing.
          Expanded(
            child: CustomScrollView(slivers: [SliverFillRemaining(hasScrollBody: false, child: content)]),
          ),
          if (bottomAction != null) ...[bottomAction!, const SizedBox(height: 24)],
        ],
      ),
    );
  }
}

class OnboardingContinueButton extends StatelessWidget {
  final VoidCallback onPressed;
  final String? label;

  const OnboardingContinueButton({super.key, required this.onPressed, this.label});

  @override
  Widget build(BuildContext context) {
    final words = label ?? context.l10n.deviceOnboardingContinue;
    if (OmiFreshScope.of(context)) {
      return OmiButton(label: words, expand: true, maxLines: null, haptic: OmiHaptic.medium, onPressed: onPressed);
    }
    return SizedBox(
      width: double.infinity,
      height: 56,
      child: ElevatedButton(
        onPressed: () {
          OmiHaptics.medium();
          onPressed();
        },
        style: ElevatedButton.styleFrom(
          backgroundColor: OmiColors.accent,
          foregroundColor: OmiColors.onAccent,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
          elevation: 0,
        ),
        child: Text(words, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
      ),
    );
  }
}
