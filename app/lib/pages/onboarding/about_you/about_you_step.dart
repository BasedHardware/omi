import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Connect-first onboarding: what the reader does and what they want Omi for. Both can be skipped; the
/// answers go to analytics only.
class AboutYouStep extends StatefulWidget {
  const AboutYouStep({super.key, required this.goNext, this.emit});

  final VoidCallback goNext;

  /// Tests replace the analytics.
  final void Function(RegisteredEvent event)? emit;

  @override
  State<AboutYouStep> createState() => _AboutYouStepState();
}

enum _Reason { meetings, memory, tasks, studying }

class _AboutYouStepState extends State<AboutYouStep> {
  OnboardingAboutYouAnsweredWork? _work;
  final Set<_Reason> _reasons = {};
  bool _left = false;

  void _next({required bool answered}) {
    if (_left) return;
    _left = true;
    if (answered) {
      (widget.emit ?? const TypedEvents().emit)(OnboardingAboutYouAnswered(
        work: _work ?? OnboardingAboutYouAnsweredWork.unanswered,
        meetings: _reasons.contains(_Reason.meetings),
        memory: _reasons.contains(_Reason.memory),
        tasks: _reasons.contains(_Reason.tasks),
        studying: _reasons.contains(_Reason.studying),
      ));
    }
    widget.goNext();
  }

  Widget _chip(String key, String icon, String label, bool selected, VoidCallback pick) => OmiFreshChip(
        key: Key('about_you_$key'),
        leading: OmiFreshIcon(icon, size: 20, color: selected ? OmiFresh.blue : OmiFresh.muted),
        label: label,
        selected: selected,
        onTap: () {
          OmiHaptics.rigid();
          setState(pick);
        },
      );

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    Widget work(OnboardingAboutYouAnsweredWork work, String icon, String label) =>
        _chip(work.name, icon, label, _work == work, () => _work = _work == work ? null : work);
    Widget reason(_Reason reason, String icon, String label) => _chip(reason.name, icon, label,
        _reasons.contains(reason), () => _reasons.remove(reason) ? null : _reasons.add(reason));
    return OmiFreshPage(
      content: [
        OmiFreshHead(kicker: l10n.aboutYou, title: l10n.freshWorkTitle),
        const SizedBox(height: OmiSpacing.lg),
        OmiFreshChipGrid(children: [
          work(OnboardingAboutYouAnsweredWork.founder, 'rocket', l10n.freshWorkFounder),
          work(OnboardingAboutYouAnsweredWork.sales, 'trending-up', l10n.professionSales),
          work(OnboardingAboutYouAnsweredWork.manager, 'users', l10n.freshWorkManager),
          work(OnboardingAboutYouAnsweredWork.engineer, 'code', l10n.freshWorkEngineer),
          work(OnboardingAboutYouAnsweredWork.student, 'graduation-cap', l10n.professionStudent),
          work(OnboardingAboutYouAnsweredWork.other, 'plus', l10n.otherSource),
        ]),
        const SizedBox(height: 28),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.end,
          spacing: OmiSpacing.sm,
          children: [
            Semantics(header: true, child: OmiFreshHeadline(l10n.freshWhyTitle, size: 24)),
            Text(l10n.freshChooseAny, style: OmiFresh.rowDetail),
          ],
        ),
        const SizedBox(height: OmiSpacing.md),
        OmiFreshChipGrid(children: [
          reason(_Reason.meetings, 'calendar', l10n.freshWhyMeetings),
          reason(_Reason.memory, 'brain', l10n.memoryDetailsTitle),
          reason(_Reason.tasks, 'list-checks', l10n.tasks),
          reason(_Reason.studying, 'book-open', l10n.freshWhyStudying),
        ]),
        const SizedBox(height: OmiSpacing.md),
      ],
      footer: [
        OmiButton(
          key: const Key('about_you_continue'),
          label: l10n.continueButton,
          expand: true,
          maxLines: null,
          haptic: OmiHaptic.medium,
          onPressed: _work == null && _reasons.isEmpty ? null : () => _next(answered: true),
        ),
        const SizedBox(height: 6),
        OmiButton.tertiary(
          key: const Key('about_you_skip'),
          label: l10n.skip,
          expand: true,
          maxLines: null,
          onPressed: () => _next(answered: false),
        ),
      ],
    );
  }
}
