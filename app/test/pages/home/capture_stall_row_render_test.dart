import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/widgets/capture_stall_row.dart';
import 'package:omi/services/capture/capture_stall_notice.dart';
import 'package:omi/ui/ui.dart';

import '../../helpers/sfpro_font_fixtures.dart';

/// Renders Home's capture-stall row (SCA-6567) for both conditions at iPhone width with the app's
/// real fonts and asserts each lays out without overflow. With
/// `--dart-define=CAPTURE_STALL_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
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
    'Roboto'
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

const _phone = CaptureStallNotice(
  condition: CaptureStallCondition.phoneQueueNotUploading,
  pendingAudio: Duration(minutes: 12),
  stalledFor: Duration(hours: 6),
);

const _device = CaptureStallNotice(
  condition: CaptureStallCondition.audioStuckOnDevice,
  pendingAudio: Duration(minutes: 35),
  stalledFor: Duration(hours: 6),
);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(_loadFonts);
  const output = String.fromEnvironment('CAPTURE_STALL_RENDER_OUTPUT');
  final boundary = GlobalKey();

  Future<void> render(WidgetTester tester, String file, CaptureStallNotice notice, {double textScale = 1}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = Size(393, textScale > 1 ? 300 : 220);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);

    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: buildOmiTheme(brightness: Brightness.dark),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(
          body: SafeArea(
            child: Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.md),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  CaptureStallRow(notice: notice, openPhoneQueue: (_) {}, retryTransfer: () {}),
                ],
              ),
            ),
          ),
        ),
      ),
    ));
    await tester.pump();

    expect(tester.takeException(), isNull);
    if (output.isNotEmpty) {
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(output).create(recursive: true);
        await File('$output/$file').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }
    debugDefaultTargetPlatformOverride = null;
  }

  testWidgets('phone queue not uploading', (tester) async {
    await render(tester, '001-mobile-ios-capture-stall-phone-queue.png', _phone);
  });

  testWidgets('audio stuck on the Omi', (tester) async {
    await render(tester, '002-mobile-ios-capture-stall-on-omi.png', _device);
  });

  testWidgets('phone queue, large text', (tester) async {
    await render(tester, '003-mobile-ios-capture-stall-large-text.png', _phone, textScale: 1.6);
  });
}
