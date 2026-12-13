// Home capture pieces that outlive the capture card: the live pill's layout (LiveCaptureCard, used by
// the live page) and the header chip's battery glyph.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/widgets/live_capture_card.dart';
import 'package:omi/pages/home/widgets/battery_info_widget.dart';
import 'package:omi/ui/ui.dart';

void main() {
  final en = lookupAppLocalizations(const Locale('en'));

  testWidgets('photo-capture devices have no Pause', (tester) async {
    expect(
        LiveCaptureCard.canPause(BtDevice(id: 'g', name: 'Glass', type: DeviceType.openglass, rssi: -40),
            source: 'openglass'),
        isFalse);
    expect(LiveCaptureCard.canPause(null, source: 'omi'), isTrue);
  });

  group('pill fits small screens and large text', () {
    Future<void> pumpPill(WidgetTester tester,
        {required double width, required double textScale, required String status}) async {
      tester.view.physicalSize = Size(width, 200);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(),
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(
          body: Align(
            alignment: Alignment.topLeft,
            child: LiveCaptureCard(
              source: 'omi',
              status: status,
              lastLine: 'Keep the pendant flow as it is.',
              compact: true,
              onPauseToggle: () {},
            ),
          ),
        ),
      ));
      await tester.pump();
    }

    testWidgets('a long localized status yields before the pause, never overflows', (tester) async {
      // A fold-cover-class width: after the pill's own padding the row is 266pt, so the old
      // 168pt status cap alone overflowed it. The cap must shrink to what is left.
      const status = 'Verbindung wird wiederhergestellt';
      await pumpPill(tester, width: 280, textScale: 1.0, status: status);
      expect(tester.takeException(), isNull, reason: 'the pill row must not overflow');
      expect(tester.getSize(find.text(status)).width, lessThanOrEqualTo(166),
          reason: 'the status cap yields on a narrow row');
      final pause = tester.getRect(find.byIcon(Icons.pause_rounded));
      expect(pause.right, lessThanOrEqualTo(278), reason: 'the pause control stays inside the row');

      await pumpPill(tester, width: 280, textScale: 2.0, status: status);
      expect(tester.takeException(), isNull, reason: 'large text must not overflow the pill either');
      expect(tester.getSize(find.text(status)).width, lessThanOrEqualTo(166));
    });

    testWidgets('an English status that fits keeps its whole width', (tester) async {
      await pumpPill(tester, width: 296, textScale: 1.0, status: en.listening);
      expect(tester.takeException(), isNull);
      // Not split to an even share of the row (which would starve a status that fits):
      // "Listening" is ~137pt whole at 1.0x.
      expect(tester.getSize(find.text(en.listening)).width, greaterThan(130));
      await pumpPill(tester, width: 296, textScale: 2.0, status: en.listening);
      expect(tester.takeException(), isNull);
    });
  });

  group('battery glyph', () {
    testWidgets('red only when critically low', (tester) async {
      await tester.pumpWidget(const Directionality(
        textDirection: TextDirection.ltr,
        child: Row(children: [BatteryGlyph(level: 72, critical: false), BatteryGlyph(level: 12, critical: true)]),
      ));
      final glyphs = tester.widgetList<BatteryGlyph>(find.byType(BatteryGlyph)).toList();
      expect(glyphs.map((g) => g.critical), [false, true]);
      expect(tester.getSize(find.byType(BatteryGlyph).first), const Size(20, 10));
    });
  });
}
