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
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/settings/settings_attention.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/header_circle_button.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// Home's Settings gear and the Settings rows it points to (David, 2026-12-06): an orange dot when
/// something needs the reader (here a failed summary), an accent dot for an update (here pendant
/// firmware), and none otherwise. With `--dart-define=SETTINGS_ATTENTION_RENDER_OUTPUT=<dir>` it
/// writes the PNGs used as PR evidence.

class _Device extends ChangeNotifier implements DeviceProvider {
  _Device({this.firmware = false});

  final bool firmware;

  @override
  bool get havingNewFirmware => firmware;

  @override
  BtDevice? get pairedDevice => null;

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
  const output = String.fromEnvironment('SETTINGS_ATTENTION_RENDER_OUTPUT');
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
    PendingWorkStore.instance = PendingWorkStore();
    AppUpdateNotice.instance.clear();
  });
  tearDown(AppUpdateNotice.instance.clear);

  ServerConversation summaryFailed() => ServerConversation(
        id: 'summary-1',
        createdAt: DateTime.utc(2026, 12, 6, 9),
        structured: Structured('Standup', ''),
        status: ConversationStatus.completed,
        summaryRetryable: true,
      );

  Future<void> pumpScreen(WidgetTester tester, Widget home,
      {bool firmware = false, List<ServerConversation> conversations = const []}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    final list = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
      isSignedIn: () => true,
    )..conversations = [...conversations];
    addTearDown(list.dispose);
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MultiProvider(
        providers: [
          ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device(firmware: firmware)),
          ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
          ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
          ChangeNotifierProvider<AppearanceProvider>(create: (_) => AppearanceProvider()),
          ChangeNotifierProvider<ConversationProvider>.value(value: list),
        ],
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: _evidenceTheme(Brightness.dark),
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

  /// Home's header row as the shell draws it, with the real gear.
  Widget header() => Builder(
        builder: (context) => Scaffold(
          backgroundColor: OmiColors.surface0,
          appBar: AppBar(
            backgroundColor: OmiColors.surface0,
            elevation: 0,
            title: Text('Home', style: OmiType.title3.copyWith(fontFamily: 'SF Pro Display')),
            centerTitle: false,
            actions: [
              SettingsGearButton(fill: OmiColors.surface1, onTap: () {}),
              const SizedBox(width: OmiSpacing.md),
            ],
          ),
          body: const SizedBox.expand(),
        ),
      );

  Widget settings() => Scaffold(backgroundColor: OmiColors.surface0, body: const SafeArea(child: SettingsDrawer()));

  Color? dotColor(WidgetTester tester, Finder finder) => tester.widget<HeaderDot>(finder).color;
  Finder gearDot() => find.descendant(of: find.byType(SettingsGearButton), matching: find.byType(HeaderDot));

  testWidgets('a failed summary lights the gear orange and the Activity log row with it', (tester) async {
    await pumpScreen(tester, header(), conversations: [summaryFailed()]);
    expect(gearDot(), findsOneWidget);
    expect(dotColor(tester, gearDot()), OmiColors.warning);
    expect(find.bySemanticsLabel('Settings, Needs attention'), findsOneWidget);
    await shoot(tester, '001-mobile-ios-gear-dot-needs-attention');

    await pumpScreen(tester, settings(), conversations: [summaryFailed()]);
    final dot = find.byKey(const ValueKey('activity_log_attention_dot'));
    expect(dot, findsOneWidget);
    expect(dotColor(tester, dot), OmiColors.warning);
    await tester.scrollUntilVisible(dot, 200);
    await tester.pump();
    await shoot(tester, '002-mobile-ios-settings-activity-log-dot');
  });

  testWidgets('a seen failure no longer lights the gear', (tester) async {
    PendingWorkStore.instance.markFailedConversationsSeen(['summary-1']);
    await pumpScreen(tester, header(), conversations: [summaryFailed()]);
    expect(gearDot(), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('a firmware update lights the gear in the accent colour and leads Settings', (tester) async {
    await pumpScreen(tester, header(), firmware: true);
    expect(gearDot(), findsOneWidget);
    expect(dotColor(tester, gearDot()), isNull, reason: 'accent');
    expect(find.bySemanticsLabel('Settings, Update available'), findsOneWidget);
    await shoot(tester, '003-mobile-ios-gear-dot-update');

    await pumpScreen(tester, settings(), firmware: true);
    final row = find.byKey(const ValueKey('settings_row_firmware'));
    expect(row, findsOneWidget);
    expect(find.text('Update Omi firmware'), findsOneWidget);
    expect(tester.getTopLeft(row).dy, lessThan(tester.getTopLeft(find.byKey(const ValueKey('settings_account'))).dy));
    expect(find.byKey(const ValueKey('activity_log_attention_dot')), findsNothing);
    await shoot(tester, '004-mobile-ios-settings-firmware-row');
  });

  testWidgets('something to do wins over an update', (tester) async {
    AppUpdateNotice.instance.offer('1.0.605', openStore: () {});
    await pumpScreen(tester, header(), firmware: true, conversations: [summaryFailed()]);
    expect(dotColor(tester, gearDot()), OmiColors.warning);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('nothing waiting: no dot and no firmware row', (tester) async {
    await pumpScreen(tester, header());
    expect(gearDot(), findsNothing);
    expect(find.bySemanticsLabel('Settings'), findsOneWidget);
    await pumpScreen(tester, settings());
    expect(find.byKey(const ValueKey('settings_row_firmware')), findsNothing);
    expect(find.byKey(const ValueKey('activity_log_attention_dot')), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });
}
