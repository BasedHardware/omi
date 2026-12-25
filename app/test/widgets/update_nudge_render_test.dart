import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/header_circle_button.dart';
import 'package:omi/widgets/upgrade_alert.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// Renders the update surfaces on an iPhone-sized screen with the app's real fonts and checks each
/// lays out without overflow: the dot on Home's Settings gear, the Update Omi row in Settings, the
/// offer toast, and the required-update sheet. With `--dart-define=UPDATE_NUDGE_RENDER_OUTPUT=<dir>`
/// it also writes the PNGs used as PR evidence.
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

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  bool get hasNativeBackgroundStreamRoute => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Usage extends ChangeNotifier implements UsageProvider {
  @override
  UserSubscriptionResponse? get subscription => null;

  @override
  bool get showSubscriptionUI => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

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

/// On a phone, text with no family (the toast message, a bar title) uses the system font; the test
/// engine's default is a placeholder face, so the evidence theme names SF Pro for it.
ThemeData _evidenceTheme(Brightness brightness) {
  final theme = buildOmiTheme(brightness: brightness);
  return theme.copyWith(
    snackBarTheme: theme.snackBarTheme.copyWith(
      contentTextStyle: theme.snackBarTheme.contentTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
    ),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const output = String.fromEnvironment('UPDATE_NUDGE_RENDER_OUTPUT');
  final boundary = GlobalKey();

  setUpAll(() async {
    try {
      Env.init(_EnvFields());
    } catch (_) {}
    await _loadFonts();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'givenName': 'Sam', 'email': 'sam@example.com', 'uid': 'render-uid'});
    await SharedPreferencesUtil.init();
    PackageInfo.setMockInitialValues(
      appName: 'Omi',
      packageName: 'com.example.omi',
      version: '1.0.604',
      buildNumber: '1688',
      buildSignature: '',
    );
    await PlatformManager.initializeServices();
    AppUpdateNotice.instance.offer('1.0.605', openStore: () {});
  });
  tearDown(AppUpdateNotice.instance.clear);

  Future<void> pumpScreen(WidgetTester tester, Widget home, {Brightness brightness = Brightness.dark}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(brightness);
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MultiProvider(
        providers: [
          ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device()),
          ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
          ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
          ChangeNotifierProvider<AppearanceProvider>(create: (_) => AppearanceProvider()),
        ],
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: _evidenceTheme(brightness),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          locale: const Locale('en'),
          home: home,
        ),
      ),
    ));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
  }

  Future<void> shoot(WidgetTester tester, String name) async {
    expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
    if (output.isNotEmpty) {
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(output).create(recursive: true);
        await File('$output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }
    debugDefaultTargetPlatformOverride = null;
  }

  /// Home's header row as the shell draws it: the screen title, then the Settings gear. Built
  /// lazily so it reads the palette [pumpScreen] sets.
  Widget header() => Builder(
        builder: (context) => Scaffold(
          backgroundColor: OmiColors.surface0,
          appBar: AppBar(
            backgroundColor: OmiColors.surface0,
            elevation: 0,
            title: Text('Home', style: OmiType.title3.copyWith(fontFamily: 'SF Pro Display')),
            centerTitle: false,
            actions: [
              ListenableBuilder(
                listenable: AppUpdateNotice.instance,
                builder: (context, _) => HeaderCircleButton(
                  color: OmiColors.surface1,
                  semanticLabel: 'Settings, Update available',
                  showDot: AppUpdateNotice.instance.available,
                  icon: FaIcon(FontAwesomeIcons.gear, size: 16, color: OmiColors.textSecondary),
                  onTap: () {},
                ),
              ),
              const SizedBox(width: OmiSpacing.md),
            ],
          ),
          body: const SizedBox.expand(),
        ),
      );

  testWidgets('the Settings gear carries a dot while an update waits', (tester) async {
    await pumpScreen(tester, header());
    expect(find.byKey(const ValueKey('header_dot')), findsOneWidget);
    await shoot(tester, '001-mobile-ios-update-gear-dot');
  });

  testWidgets('Settings opens with Update Omi on top', (tester) async {
    await pumpScreen(
        tester, Scaffold(backgroundColor: OmiColors.surface0, body: const SafeArea(child: SettingsDrawer())));
    final row = find.byKey(const ValueKey('settings_row_update'));
    expect(row, findsOneWidget);
    expect(find.text('Update Omi'), findsOneWidget);
    expect(find.text('Version 1.0.605 is ready'), findsOneWidget);
    expect(tester.getTopLeft(row).dy, lessThan(tester.getTopLeft(find.byKey(const ValueKey('settings_account'))).dy));
    await shoot(tester, '002-mobile-ios-update-settings-row');
  });

  testWidgets('Settings in light mode', (tester) async {
    await pumpScreen(
      tester,
      Scaffold(
          backgroundColor: OmiColors.forBrightness(Brightness.light).surface0,
          body: const SafeArea(child: SettingsDrawer())),
      brightness: Brightness.light,
    );
    expect(find.byKey(const ValueKey('settings_row_update')), findsOneWidget);
    await shoot(tester, '003-mobile-ios-update-settings-row-light');
  });

  testWidgets('no row and no dot when there is nothing to install', (tester) async {
    AppUpdateNotice.instance.clear();
    await pumpScreen(tester, const Scaffold(body: SafeArea(child: SettingsDrawer())));
    expect(find.byKey(const ValueKey('settings_row_update')), findsNothing);
    await pumpScreen(tester, header());
    expect(find.byKey(const ValueKey('header_dot')), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('a stale update gets one toast with Update', (tester) async {
    await pumpScreen(
      tester,
      Scaffold(
        body: Builder(builder: (context) {
          Future.microtask(() {
            if (!context.mounted) return;
            OmiFeedback.offer(
              context,
              context.l10n.updateReadyToast('1.0.605'),
              icon: Icons.system_update_rounded,
              actionLabel: context.l10n.update,
              onAction: () {},
            );
          });
          return const SizedBox.expand();
        }),
      ),
    );
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('Omi 1.0.605 is ready'), findsOneWidget);
    await shoot(tester, '004-mobile-ios-update-toast');
    await tester.pump(const Duration(seconds: 7));
  });

  testWidgets('a required update keeps the blocking sheet', (tester) async {
    await pumpScreen(
      tester,
      Scaffold(
        body: Builder(builder: (context) {
          Future.microtask(() {
            if (!context.mounted) return;
            showUpdatePrompt(context, required: true, onUpdate: () {}, onLater: () {});
          });
          return const SizedBox.expand();
        }),
      ),
    );
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Update required'), findsOneWidget);
    await shoot(tester, '005-mobile-ios-update-required-sheet');
  });
}
