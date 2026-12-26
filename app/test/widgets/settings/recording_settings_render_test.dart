import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/sfpro_font_fixtures.dart';

// Recording & Transcription after Transcribe Later was retired (SCA-4440): on iOS the page has no
// Recording section at all, since Background Mode is Android only. The layout check runs
// everywhere; with --dart-define=RECORDING_SETTINGS_RENDER_OUTPUT=<dir> the PNG used as PR evidence
// is written there too. All data is synthetic.

const _output = String.fromEnvironment('RECORDING_SETTINGS_RENDER_OUTPUT');
final _boundary = GlobalKey();

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;

  final paired = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  @override
  bool get isConnected => true;
  @override
  bool get hasRememberedDevice => true;
  @override
  BtDevice? get pairedDevice => paired;
  @override
  BtDevice? get capabilityNormalizedDevice => paired;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Usage extends ChangeNotifier implements UsageProvider {
  @override
  UserSubscriptionResponse? get subscription => null;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  bool get hasNativeBackgroundStreamRoute => true;
  @override
  BtDevice? get recordingDevice => null;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _EnvFields implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';
  @override
  String? get intercomAppId => null;
  @override
  String? get intercomIOSApiKey => null;
  @override
  String? get intercomAndroidApiKey => null;
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

/// The app bar title names no family, which the test engine draws in its box font; on iOS it is SF.
ThemeData _theme() {
  final theme = buildOmiTheme(brightness: Brightness.dark);
  return theme.copyWith(
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: '.SF Pro Text'),
    ),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final en = lookupAppLocalizations(const Locale('en'));

  setUpAll(() async {
    try {
      Env.init(_EnvFields());
    } catch (_) {}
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

  setUp(() async {
    SharedPreferences.setMockInitialValues({'givenName': 'Ada', 'uid': 'uid-1234567'});
    await SharedPreferencesUtil.init();
    PackageInfo.setMockInitialValues(
      appName: 'Omi',
      packageName: 'com.friend.ios',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await PlatformManager.initializeServices();
  });

  testWidgets('iOS Recording & Transcription has no Transcribe Later switch', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final palette = OmiColors.active;
    addTearDown(() => OmiColors.active = palette);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);

    await tester.pumpWidget(RepaintBoundary(
      key: _boundary,
      child: MultiProvider(
        providers: [
          ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device()),
          ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
          ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
          ChangeNotifierProvider<AppearanceProvider>(create: (_) => AppearanceProvider()),
        ],
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: _theme(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          locale: const Locale('en'),
          home: const Scaffold(body: SettingsDrawer()),
        ),
      ),
    ));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('settings_group_recording')));
    await tester.pumpAndSettle();

    expect(tester.takeException(), isNull);
    expect(find.byKey(const ValueKey('settings_page_recording')), findsOneWidget);
    expect(find.text(en.transcribeLaterTitle), findsNothing);
    expect(find.byKey(const ValueKey('settings_row_backgroundMode')), findsNothing, reason: 'Android only');

    if (_output.isNotEmpty) {
      await tester.runAsync(() async {
        final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(_output).create(recursive: true);
        await File('$_output/002-mobile-ios-recording-settings.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }
    debugDefaultTargetPlatformOverride = null;
  });
}
