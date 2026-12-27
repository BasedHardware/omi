// Shared radio row for the pendant tutorial's voice and recording choices.
// Tapping anywhere on the card selects the option.
import 'package:flutter/material.dart';
import 'package:omi/ui/ui.dart';

class OnboardingModeCard extends StatelessWidget {
  const OnboardingModeCard({
    super.key,
    required this.selected,
    required this.title,
    required this.description,
    required this.onTap,
  });

  final bool selected;
  final String title;
  final String description;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final foreground = selected ? OmiColors.onAccent : OmiColors.textPrimary;
    return Semantics(
      button: true,
      selected: selected,
      child: Material(
        color: selected ? OmiColors.accent : OmiColors.surface1,
        shape: RoundedRectangleBorder(
          borderRadius: OmiRadius.lgAll,
          side: BorderSide(color: selected ? OmiColors.accent : OmiColors.border),
        ),
        child: InkWell(
          onTap: onTap,
          borderRadius: OmiRadius.lgAll,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 76),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
              child: Row(
                children: [
                  Container(
                    width: 22,
                    height: 22,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      border: Border.all(color: selected ? OmiColors.onAccent : OmiColors.textTertiary, width: 2),
                    ),
                    alignment: Alignment.center,
                    child: AnimatedContainer(
                      duration: OmiMotion.of(context).quick,
                      width: selected ? 10 : 0,
                      height: selected ? 10 : 0,
                      decoration: BoxDecoration(shape: BoxShape.circle, color: OmiColors.onAccent),
                    ),
                  ),
                  const SizedBox(width: OmiSpacing.sm),
                  Expanded(
                    child: Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          title,
                          style: OmiType.callout.copyWith(color: foreground, fontWeight: FontWeight.w600),
                        ),
                        const SizedBox(height: OmiSpacing.xxs),
                        Text(
                          description,
                          style: OmiType.footnote.copyWith(
                            color: selected ? OmiColors.surface3 : OmiColors.textSecondary,
                            height: 1.25,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
