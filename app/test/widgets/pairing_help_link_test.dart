// "Having trouble?" and the way out ("Don't have your Omi yet?") on the device steps must read in full:
// at the default size the first was cut to "Having troubl…" when the two shared a row. Laid out with
// the app's real fonts on the smallest iPhone (SE, 375 pt): the SF Pro Display fixture is a little
// narrower than iOS's text face.
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_page.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/real_fonts.dart';
import '../helpers/sfpro_font_fixtures.dart';

Widget _host(Widget child, Locale locale, double scale) => MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.light),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      locale: locale,
      home: Builder(
        builder: (context) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(scale), disableAnimations: true),
          child: Scaffold(body: child),
        ),
      ),
    );

PairingExit _exit(Locale locale) =>
    PairingExit(label: lookupAppLocalizations(locale).onboardingNoOmiYet, onPressed: () {});

void _expectWhole(WidgetTester tester, Key key) {
  final label = find.descendant(of: find.byKey(key), matching: find.byType(RichText));
  final paragraph = tester.renderObject<RenderParagraph>(label);
  expect(paragraph.didExceedMaxLines, isFalse, reason: '${paragraph.text.toPlainText()} is cut short');
  expect(tester.takeException(), isNull);
}

void main() {
  setUpAll(() async {
    await loadFonts();
    // iOS draws these labels in the system face; Flutter names it CupertinoSystemText.
    final system = FontLoader('CupertinoSystemText');
    for (final weight in ['REGULAR', 'MEDIUM', 'BOLD']) {
      system.addFont(sfProFont('SFPRODISPLAY$weight.OTF'));
    }
    await system.load();
  });

  // Default size, and iOS's largest accessibility size (body 17 → 53 pt).
  for (final scale in [1.0, 53 / 17]) {
    for (final locale in const [Locale('en'), Locale('de'), Locale('ja'), Locale('ar')]) {
      testWidgets('Turn on Omi: Having trouble and the way out read in full ($locale, x${scale.toStringAsFixed(2)})',
          (tester) async {
        tester.view.physicalSize = const Size(375 * 3, 667 * 3);
        tester.view.devicePixelRatio = 3;
        addTearDown(tester.view.reset);
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        await tester.pumpWidget(_host(PocketWakeStep(onNext: () {}, exit: _exit(locale)), locale, scale));
        await tester.pump();
        await tester.scrollUntilVisible(find.byKey(const Key('pairing_wake_exit')), 100,
            scrollable: find.byType(Scrollable).first);
        _expectWhole(tester, const Key('pairing_wake_trouble'));
        _expectWhole(tester, const Key('pairing_wake_exit'));
        debugDefaultTargetPlatformOverride = null;
      });

      testWidgets('Hold Omi close: Having trouble and the way out read in full ($locale, x${scale.toStringAsFixed(2)})',
          (tester) async {
        tester.view.physicalSize = const Size(375 * 3, 667 * 3);
        tester.view.devicePixelRatio = 3;
        addTearDown(tester.view.reset);
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        await tester.pumpWidget(_host(
            AccessoryPairingStep(
              onConnected: () {},
              exit: _exit(locale),
              pick: () async => const AccessoryPick(AccessoryPickOutcome.cancelled),
              connect: (_) async => false,
            ),
            locale,
            scale));
        await tester.pump();
        await tester.pump();
        await tester.scrollUntilVisible(find.byKey(const Key('pairing_accessory_exit')), 100,
            scrollable: find.byType(Scrollable).first);
        _expectWhole(tester, const Key('pairing_accessory_trouble'));
        _expectWhole(tester, const Key('pairing_accessory_exit'));
        debugDefaultTargetPlatformOverride = null;
      });
    }
  }
}
