import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/double_press_config_step.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/ui/ui.dart';

void main() {
  for (final (firstRun, preselected) in [(true, 1), (false, 2)]) {
    testWidgets('new look, first run $firstRun: starts from ${firstRun ? 'Mute' : 'the action in use'}',
        (tester) async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().saveDoubleTapAction(2);
      final tour = DeviceOnboardingProvider();
      addTearDown(tour.dispose);
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceOnboardingProvider>.value(
          value: tour,
          child: MaterialApp(
            theme: buildOmiTheme(brightness: Brightness.light, fresh: true),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: const [Locale('en')],
            home: OmiFreshScope(child: DoublePressConfigStep(firstRun: firstRun, onComplete: () {})),
          ),
        ),
      );
      await tester.pump();
      expect(tour.selectedDoubleTapAction, preselected);
      expect(SharedPreferencesUtil().doubleTapAction, 2, reason: 'nothing is saved before a double tap');
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }
}
