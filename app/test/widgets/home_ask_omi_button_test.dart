import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/page.dart' show detailFloatingBarHeight;
import 'package:omi/widgets/footer_glass.dart';
import 'package:omi/widgets/home_bottom_bar.dart';

// Home's bottom bar is the Listening page's Ask Omi pill at full width (#19854, SCA-4440): the
// localized label centred, no icon or microphone inside, the same glass and height in both designs,
// and a tap opens the chat.

Widget _buildHarness({required Widget child, Brightness brightness = Brightness.light}) {
  return MaterialApp(
    theme: ThemeData(brightness: brightness),
    localizationsDelegates: const [
      AppLocalizations.delegate,
      GlobalMaterialLocalizations.delegate,
      GlobalWidgetsLocalizations.delegate,
      GlobalCupertinoLocalizations.delegate,
    ],
    supportedLocales: AppLocalizations.supportedLocales,
    home: Scaffold(
      body: Center(
        child: SizedBox(
          width: 300,
          child: child,
        ),
      ),
    ),
  );
}

void main() {
  for (final experimental in [false, true]) {
    for (final brightness in Brightness.values) {
      testWidgets('one glass Ask Omi pill that opens the chat (experimental: $experimental, $brightness)',
          (tester) async {
        ExperimentalDesign.debugOverride = experimental;
        addTearDown(() => ExperimentalDesign.debugOverride = null);
        var tapped = false;
        await tester.pumpWidget(
          _buildHarness(brightness: brightness, child: HomeAskOmiButton(onTap: () => tapped = true)),
        );
        await tester.pump(const Duration(milliseconds: 300));

        expect(find.byType(FooterGlassSurface), findsOneWidget, reason: 'the Listening page bar\'s glass');
        expect(find.text('Ask Omi'), findsOneWidget);
        expect(find.text('Ask anything'), findsNothing);
        expect(tester.widget<Text>(find.text('Ask Omi')).textAlign, TextAlign.center);
        expect(find.byType(FaIcon), findsNothing);
        expect(find.byIcon(Icons.mic), findsNothing);
        expect(tester.getSize(find.byKey(const ValueKey('home_ask_omi_bar'))), const Size(300, kHomeChatBarHeight));
        expect(kHomeChatBarHeight, detailFloatingBarHeight, reason: 'as tall as the Listening page bar');
        // One accessibility node: a button that carries the label and the tap.
        final node = tester.getSemantics(find.byKey(const ValueKey('home_ask_omi_bar')));
        expect(node.label, 'Ask Omi', reason: 'read once, not twice');
        expect(node.flagsCollection.isButton, isTrue);
        expect(node.getSemanticsData().hasAction(SemanticsAction.tap), isTrue);

        await tester.tap(find.byKey(const ValueKey('home_ask_omi_bar')));
        expect(tapped, isTrue);
        expect(tester.takeException(), isNull);
      });
    }
  }

  group('experimental design', () {
    setUp(() => ExperimentalDesign.debugOverride = true);
    tearDown(() => ExperimentalDesign.debugOverride = null);

    testWidgets('the solid backdrop is not painted, so the list shows behind the row', (tester) async {
      await tester.pumpWidget(_buildHarness(child: const Stack(children: [HomeChatBarBackdrop()])));
      expect(find.byType(DecoratedBox), findsNothing);
      ExperimentalDesign.debugOverride = false;
      await tester
          .pumpWidget(_buildHarness(child: const Stack(key: ValueKey('off'), children: [HomeChatBarBackdrop()])));
      expect(
          find.descendant(of: find.byType(HomeChatBarBackdrop), matching: find.byType(DecoratedBox)), findsOneWidget);
    });

    testWidgets('without the backdrop the footer row keeps its place and width', (tester) async {
      // Home lays the row out against a Stack whose other child is the backdrop. With glass on the
      // backdrop paints nothing, but it must not let that Stack collapse to nothing.
      const row = ValueKey('row');
      await tester.pumpWidget(_buildHarness(
        child: const Stack(children: [
          Stack(children: [
            HomeChatBarBackdrop(),
            Positioned(left: 16, right: 16, bottom: 8, child: SizedBox(key: row, height: kHomeChatBarHeight)),
          ]),
        ]),
      ));
      // The harness is 300 points wide and as tall as the screen.
      final rect = tester.getRect(find.byKey(row));
      expect(rect.width, 300 - 32);
      expect(rect.bottom, tester.getSize(find.byType(MaterialApp)).height - 8);
    });

    test('off unless the setting or the flag turns it on', () {
      ExperimentalDesign.debugOverride = null;
      expect(ExperimentalDesign.enabled, isFalse);
    });
  });
}
