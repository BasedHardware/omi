import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/devices/pendant_pairing_dialog.dart';
import 'package:omi/services/devices/secure_link.dart';
import 'package:omi/pages/onboarding/find_device/pairing_failure_card.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';

const _output = String.fromEnvironment('PENDANT_PAIRING_RENDER_OUTPUT');
final _boundary = GlobalKey();

Future<void> _loadFonts() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in [
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'SF Pro Display',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    'FlutterTest',
    'Roboto',
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

Future<void> _capture(WidgetTester tester, String file) async {
  if (_output.isEmpty) return;
  await tester.runAsync(() async {
    final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final image = await render.toImage(pixelRatio: 3);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    await Directory(_output).create(recursive: true);
    await File('$_output/$file').writeAsBytes(bytes!.buffer.asUint8List());
  });
}

void main() {
  setUpAll(_loadFonts);
  for (final (platform, file, prompt) in [
    (TargetPlatform.iOS, '001-mobile-ios-first-enrollment.png', PendantPrompt.firstSetup),
    (TargetPlatform.iOS, '004-mobile-ios-confirm-another-device.png', PendantPrompt.addDevice),
    (TargetPlatform.iOS, '005-mobile-ios-repair-pairing.png', PairingLoss.staleKey),
    (TargetPlatform.iOS, '009-mobile-ios-retry-pairing.png', PairingLoss.cancelled),
    (TargetPlatform.android, '010-mobile-android-retry-pairing.png', PairingLoss.refused),
    (TargetPlatform.iOS, '006-mobile-ios-forget-this-device.png', PendantPrompt.forgetIos),
    (TargetPlatform.android, '007-mobile-android-forget-pendant.png', PendantPrompt.forgetAndroid),
  ]) {
    testWidgets('pendant pairing dialog $file', (tester) async {
      debugDefaultTargetPlatformOverride = platform;
      tester.view.physicalSize = const Size(393, 852);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final previous = OmiColors.active;
      addTearDown(() => OmiColors.active = previous);
      OmiColors.active = OmiPalette.light;
      late BuildContext context;
      await tester.pumpWidget(RepaintBoundary(
          key: _boundary,
          child: MaterialApp(
            debugShowCheckedModeBanner: false,
            theme: buildOmiTheme(brightness: Brightness.light),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: const [Locale('en')],
            home: Builder(builder: (ctx) {
              context = ctx;
              return const Scaffold();
            }),
          )));
      var retries = 0;
      if (prompt is PairingLoss) {
        unawaited(showDialog<void>(
            context: context,
            builder: (_) => PendantRecoveryDialog(loss: prompt, onRepair: () {}, onRetry: () => retries++)));
      } else {
        unawaited(showPendantPrompt(context, prompt as PendantPrompt));
      }
      await tester.pumpAndSettle();
      expect(find.byType(OmiAlertDialog), findsOneWidget);
      expect(tester.takeException(), isNull);
      await _capture(tester, file);
      if (prompt == PairingLoss.refused || prompt == PairingLoss.cancelled) {
        await tester.tap(find.text("Try Again"));
        await tester.pumpAndSettle();
        expect(retries, 1);
      }
      debugDefaultTargetPlatformOverride = null;
    });
  }
  testWidgets('pairing guidance after a refused enrollment', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(RepaintBoundary(
        key: _boundary,
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: buildOmiTheme(brightness: Brightness.light),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(
              body: Center(
                  child: PairingFailureCard(
                      reason: DeviceConnectFailureShownFailureReason.staleBond,
                      pendantLoss: PairingLoss.refused,
                      onGuide: () {},
                      onDismiss: () {},
                      onRetry: () async {},
                      emit: (_) {}))),
        )));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    await _capture(tester, '008-mobile-android-pairing-guidance.png');
    debugDefaultTargetPlatformOverride = null;
  });
}
