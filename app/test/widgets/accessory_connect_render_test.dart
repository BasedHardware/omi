import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/capture/accessory_connect_panel.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// Renders Home's Connect panel (iOS 18+) idle and while connecting, and asserts the connecting
/// state draws one spinner: the status line, not a second one in an empty button under it. With
/// `--dart-define=ACCESSORY_CONNECT_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
const _output = String.fromEnvironment('ACCESSORY_CONNECT_RENDER_OUTPUT');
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

  testWidgets('connecting shows one spinner, not a second one in the button', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 420);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final previous = OmiColors.active;
    addTearDown(() => OmiColors.active = previous);
    OmiColors.active = OmiPalette.light;

    final connecting = Completer<bool>();
    final theme = buildOmiTheme(brightness: Brightness.light);
    await tester.pumpWidget(RepaintBoundary(
      key: _boundary,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: theme.copyWith(
          appBarTheme: theme.appBarTheme.copyWith(
            titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
          ),
        ),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Scaffold(
          backgroundColor: OmiColors.surface0,
          appBar: AppBar(title: const Text('Connect')),
          body: ListView(children: [
            const SizedBox(height: 160),
            AccessoryConnectPanel(
              onConnected: () {},
              pick: (_) async => AccessoryPick(
                AccessoryPickOutcome.picked,
                device: BtDevice(
                  name: 'Omi',
                  id: 'ID-1',
                  type: DeviceType.omi,
                  rssi: 0,
                  locator: DeviceLocator.bluetooth(deviceId: 'ID-1'),
                ),
              ),
              connect: (_) => connecting.future,
            ),
          ]),
        ),
      ),
    ));
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.byType(OmiSpinner), findsNothing);
    await _capture(tester, '001-mobile-ios-connect-idle.png');

    await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
    await tester.pump();
    await tester.pump();
    expect(find.text('Connecting…'), findsOneWidget);
    expect(find.byType(OmiSpinner), findsOneWidget);
    // Disabled in place (no blank gap), not a second spinner.
    expect(tester.widget<OmiButton>(find.byKey(const Key('connect_accessory_add_device'))).onPressed, isNull);
    expect(tester.takeException(), isNull);
    await tester.pump(const Duration(milliseconds: 350)); // past the spinner's first frame
    await _capture(tester, '002-mobile-ios-connect-connecting-one-spinner.png');

    connecting.complete(false);
    await tester.pump();
    await tester.pump();
    expect(tester.widget<OmiButton>(find.byKey(const Key('connect_accessory_add_device'))).onPressed, isNotNull);
    debugDefaultTargetPlatformOverride = null;
  });
}
