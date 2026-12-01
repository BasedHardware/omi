import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/ui/ui.dart';

/// A top-aligned step (Yinka's connect page is one): a heading, then content that scrolls past the
/// screen, then its action at the end.
class _TopAlignedStep extends StatelessWidget {
  const _TopAlignedStep();

  @override
  Widget build(BuildContext context) {
    return ListView(
      key: const Key('step_scroll'),
      padding: const EdgeInsets.only(top: OmiSpacing.lg, left: OmiSpacing.lg, right: OmiSpacing.lg),
      children: [
        Text('Step heading', style: OmiType.title2),
        for (var i = 0; i < 12; i++)
          Padding(
            padding: const EdgeInsets.only(top: OmiSpacing.md),
            child: Text('Line $i of the step body, long enough to wrap on a small phone.', style: OmiType.body),
          ),
        const SizedBox(height: OmiSpacing.md),
        OmiButton(key: const Key('step_action'), label: 'Continue', onPressed: () {}),
      ],
    );
  }
}

void main() {
  for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
    for (final largeText in [false, true]) {
      testWidgets('$platform top-aligned step stays below navigation, large text: $largeText', (tester) async {
        tester.view.physicalSize = largeText ? const Size(320, 568) : const Size(390, 844);
        tester.view.devicePixelRatio = 1;
        tester.view.padding = FakeViewPadding(top: platform == TargetPlatform.iOS ? 59 : 24, bottom: 34);
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPadding);
        var backs = 0;
        await tester.pumpWidget(
          MaterialApp(
            theme: buildOmiTheme().copyWith(platform: platform),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            builder: (context, child) => MediaQuery(
              data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(largeText ? 2 : 1)),
              child: child!,
            ),
            home: Scaffold(
              body: OnboardingStepLayout(
                reserveHeader: true,
                onBack: () => backs++,
                progress: const OnboardingProgressDots(current: 4, total: 6),
                child: const _TopAlignedStep(),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        final back = find.byKey(const Key('onboarding_back'));
        final title = find.text('Step heading');
        final scroll = find.byKey(const Key('step_scroll'));
        final headerBottom = tester.getRect(find.byType(OnboardingProgressDots)).bottom;
        expect(tester.getRect(title).top, greaterThanOrEqualTo(headerBottom));
        expect(tester.getRect(title).overlaps(tester.getRect(back)), isFalse);
        // SafeArea is consumed by the host once; the page starts directly below its header.
        expect(tester.getRect(title).top - headerBottom, moreOrLessEquals(20));
        await tester.tap(back);
        expect(backs, 1);
        await tester.dragUntilVisible(find.byKey(const Key('step_action')), scroll, const Offset(0, -200));
        await tester.pumpAndSettle();
        expect(tester.getRect(scroll).top, greaterThanOrEqualTo(headerBottom));
        expect(find.byKey(const Key('step_action')).hitTestable(), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }
  }

  testWidgets('bottom-card steps retain their full-screen content and floating navigation', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: OnboardingStepLayout(
            reserveHeader: false,
            onBack: () {},
            child: const SizedBox.expand(key: Key('step_content')),
          ),
        ),
      ),
    );
    expect(tester.getRect(find.byKey(const Key('step_content'))), tester.getRect(find.byType(Scaffold)));
  });
}
