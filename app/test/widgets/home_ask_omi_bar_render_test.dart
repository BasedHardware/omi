import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/page.dart' show detailFloatingBarBottom, detailFloatingBarHeight;
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/footer_glass.dart';
import 'package:omi/widgets/home_bottom_bar.dart';

import '../helpers/sfpro_font_fixtures.dart';

// Home's bottom bar is the Listening page's Ask Omi pill at full width (SCA-4440): the same height,
// glass and resting line in both designs. Laid out the way HomePage lays it out, over an iPhone
// home indicator. The layout check runs everywhere; with
// --dart-define=HOME_ASK_OMI_RENDER_OUTPUT=<dir> the PNGs used as PR evidence are written there.

const _output = String.fromEnvironment('HOME_ASK_OMI_RENDER_OUTPUT');
const _inset = 34.0;
// The bottom of an iPhone screen: the bar and the home indicator below it.
const _size = Size(393, 220);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() async {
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
  });

  // The test engine draws glass flat, so both designs render alike: only the default one is written.
  for (final (experimental, file) in [(false, '003-mobile-ios-home-ask-omi-bar'), (true, null)]) {
    testWidgets('Home bottom bar matches the Listening bar (experimental: $experimental)', (tester) async {
      ExperimentalDesign.debugOverride = experimental;
      addTearDown(() => ExperimentalDesign.debugOverride = null);
      final palette = OmiColors.active;
      addTearDown(() => OmiColors.active = palette);
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      tester.view.physicalSize = _size;
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final boundary = GlobalKey();

      await tester.pumpWidget(RepaintBoundary(
        key: boundary,
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: buildOmiTheme(brightness: Brightness.dark),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context).copyWith(viewPadding: const EdgeInsets.only(bottom: _inset)),
            child: child!,
          ),
          home: Builder(
            builder: (context) => Scaffold(
              backgroundColor: OmiColors.surface0,
              // As HomePage: one glass group, the backdrop, then the bar 16 points from each edge.
              body: FooterGlassGroup(
                child: Stack(
                  children: [
                    const HomeChatBarBackdrop(),
                    Positioned(
                      left: 16,
                      right: 16,
                      bottom: homeChatBarOffset(context),
                      child: HomeAskOmiButton(onTap: () {}),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ));
      await tester.pump(const Duration(milliseconds: 300));

      expect(tester.takeException(), isNull);
      final bar = tester.getRect(find.byKey(const ValueKey('home_ask_omi_bar')));
      // The Listening page's bar: 56 points tall, resting at max(32, inset) from the bottom edge.
      expect(bar.height, detailFloatingBarHeight);
      expect(_size.height - bar.bottom, detailFloatingBarBottom(_inset));
      expect(bar.left, 16);
      expect(bar.right, _size.width - 16);
      expect(find.text('Ask Omi'), findsOneWidget);
      expect(find.byType(FooterGlassSurface), findsOneWidget);

      if (_output.isNotEmpty && file != null) {
        await tester.runAsync(() async {
          final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
          final image = await render.toImage(pixelRatio: 3);
          final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
          await Directory(_output).create(recursive: true);
          await File('$_output/$file.png').writeAsBytes(bytes!.buffer.asUint8List());
        });
      }
    });
  }
}
