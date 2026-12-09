import 'dart:async';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:flutter_provider_utilities/flutter_provider_utilities.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/base_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/find_device/pairing_failure_card.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/services/devices/pairing_failure.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../helpers/render_shells.dart';

typedef Reason = DeviceConnectFailureShownFailureReason;

Widget host(Widget child, {double scale = 1, TargetPlatform platform = TargetPlatform.iOS}) {
  final theme = buildOmiTheme(brightness: Brightness.light);
  final font = platform == TargetPlatform.iOS ? 'SF Pro Display' : 'Roboto';
  return MaterialApp(
    debugShowCheckedModeBanner: false,
    theme: theme.copyWith(
        platform: platform,
        textTheme: theme.textTheme.apply(fontFamily: font),
        appBarTheme: theme.appBarTheme.copyWith(titleTextStyle: OmiType.headline.copyWith(fontFamily: font))),
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: const [Locale('en')],
    home: Builder(
        builder: (context) => MediaQuery(
              data: MediaQuery.of(context).copyWith(
                  textScaler: TextScaler.linear(scale),
                  padding: const EdgeInsets.only(top: 59, bottom: 34),
                  viewPadding: const EdgeInsets.only(top: 59, bottom: 34)),
              child: Scaffold(body: child),
            )),
  );
}

Widget survey() => OnboardingStepShell(
      child: OnboardingStepLayout(
        reserveHeader: false,
        onBack: () {},
        child: FoundOmiWidget(goNext: () {}, saveSource: (_) async => true),
      ),
    );

class PairingProvider extends BaseProvider with MessageNotifierMixin implements OnboardingProvider {
  @override
  Reason? pairingFailureReason;
  @override
  int pairingFailureVersion = 0;
  @override
  bool isConnected = false;
  @override
  String deviceName = '';
  @override
  DeviceType? deviceType;
  @override
  bool enableInstructions = false;
  @override
  List<BtDevice> deviceList = [];
  @override
  List<BtDevice> get visibleDeviceList => [];
  @override
  int get nearbyDeviceCount => 0;
  @override
  void dismissPairingFailure() {
    pairingFailureReason = null;
    notifyListeners();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);

  @override
  Future<void> scanDevices({required VoidCallback onShowDialog, VoidCallback? onShowLocationDialog}) async {}
  @override
  void cancelActiveScan() {}
  @override
  bool get pairingBlockNeedsSettings => false;
  @override
  Future<bool> recheckPermissionBlock() async => false;
}

class ScanCountingPairingProvider extends PairingProvider {
  int scans = 0;
  @override
  Future<void> scanDevices({required VoidCallback onShowDialog, VoidCallback? onShowLocationDialog}) async => scans++;
}

class PairingHomeProvider extends HomeProvider {
  @override
  Future<void> setupHasSpeakerProfile() async {}
}

Widget connect(OnboardingProvider pairing, {DeviceProvider? device}) => MultiProvider(providers: [
      ChangeNotifierProvider<OnboardingProvider>.value(value: pairing),
      if (device == null)
        ChangeNotifierProvider<DeviceProvider>(create: (_) => AuditDeviceProvider())
      else
        ChangeNotifierProvider<DeviceProvider>.value(value: device),
      ChangeNotifierProvider<HomeProvider>(create: (_) => PairingHomeProvider()),
    ], child: const ConnectDevicePage());

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });
  void viewport(WidgetTester tester) {
    tester.view.physicalSize = const Size(1179, 2556);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
  }

  test('classification uses exposed states; null connection is one reachability bucket', () {
    expect(connectFailureReason(StateError('Device initialization did not complete')), Reason.notFoundOrDropped);
    expect(connectFailureReason(TimeoutException('timeout')), Reason.notFoundOrDropped);
    expect(
        connectFailureReason(StateError('Device initialization did not complete'), staleBond: true), Reason.staleBond);
    expect(connectFailureReason(const BluetoothAdapterUnavailableException(BluetoothAdapterState.off)),
        Reason.bluetoothOff);
    expect(connectFailureReason(const BluetoothAdapterUnavailableException(BluetoothAdapterState.unauthorized)),
        Reason.bluetoothPermissionDenied);
    for (final state in [BluetoothAdapterState.off, BluetoothAdapterState.unauthorized]) {
      expect(connectFailureReason(BluetoothAdapterUnavailableException(state), staleBond: true),
          state == BluetoothAdapterState.off ? Reason.bluetoothOff : Reason.bluetoothPermissionDenied);
    }
    expect(connectFailureReason(Exception('unknown')), Reason.unknown);
    expect(connectFailureReason(StateError('unrelated')), Reason.unknown);
    expect(blockedFailureReason(DevicePairingBlockedReason.nearbyDevicesDenied), Reason.nearbyDevicesDenied);
    expect(
        blockedFailureReason(DevicePairingBlockedReason.locationPermissionMissing), Reason.locationPermissionMissing);
    expect(blockedFailureReason(DevicePairingBlockedReason.bluetoothOff, adapterState: BluetoothAdapterState.off),
        Reason.bluetoothOff);
    for (final state in [
      BluetoothAdapterState.unknown,
      BluetoothAdapterState.unsupported,
      BluetoothAdapterState.resetting
    ]) {
      expect(blockedFailureReason(DevicePairingBlockedReason.bluetoothOff, adapterState: state), Reason.unknown);
    }
    expect(blockedFailureReason(DevicePairingBlockedReason.noAdapter), Reason.unknown);
    expect(blockedFailureReason(DevicePairingBlockedReason.scannerUnavailable), Reason.unknown);
  });

  testWidgets('every failure reason displays its actionable copy and emits once per presentation', (tester) async {
    viewport(tester);
    final l10n = AppLocalizationsEn();
    final copies = {
      Reason.bluetoothOff: 'Turn on Bluetooth on your phone, then try again.',
      Reason.bluetoothPermissionDenied: 'Allow Bluetooth access for Omi in Settings, then try again.',
      Reason.nearbyDevicesDenied: 'Allow Nearby devices access for Omi in Settings, then try again.',
      Reason.locationPermissionMissing:
          'Allow location access for Omi in Settings so this phone can find your device, then try again.',
      Reason.notFoundOrDropped:
          "Couldn't reach your Omi. Make sure it's charged, close to your phone, and its light is blinking, then try again.",
      Reason.staleBond: 'Forget Omi in your phone’s Bluetooth settings, then try pairing again.',
      Reason.unknown: 'An error occurred. Please try again.',
    };
    for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
      final events = <RegisteredEvent>[];
      for (final reason in Reason.values) {
        var dismissed = 0, guides = 0;
        Widget page() => Center(
            child: PairingFailureCard(
                key: ValueKey(reason),
                reason: reason,
                onDismiss: () => dismissed++,
                onGuide: () => guides++,
                emit: events.add));
        await tester.pumpWidget(host(page(), platform: platform));
        expect(pairingFailureCopy(l10n, reason), copies[reason]);
        expect(find.text(copies[reason]!), findsOneWidget);
        final count = events.length;
        await tester.pumpWidget(host(page(), platform: platform));
        await tester.pump();
        expect(events.length, count);
        expect(events.last.wireName, 'Device Connect Failure Shown');
        expect(events.last.properties,
            {'failure_reason': reason.wireName, 'platform': platform == TargetPlatform.iOS ? 'ios' : 'android'});
        await tester.tap(find.byKey(const Key('pairing_failure_guide')));
        await tester.pump();
        expect(guides, 1);
        await tester.tap(find.byKey(const Key('pairing_failure_dismiss')));
        expect(dismissed, 1);
        expect(tester.takeException(), isNull);
      }
      await tester.pumpWidget(const SizedBox());
    }
  });

  testWidgets('a Bluetooth permission block leads with Open Settings; Try Again and the guide stay under it',
      (tester) async {
    viewport(tester);
    for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
      for (final reason in Reason.values) {
        final events = <RegisteredEvent>[];
        var settings = 0, retries = 0;
        await tester.pumpWidget(host(
            Center(
                child: PairingFailureCard(
                    key: ValueKey('$platform$reason'),
                    reason: reason,
                    onDismiss: () {},
                    onGuide: () {},
                    onRetry: () async => retries++,
                    onOpenSettings: () async => settings++,
                    emit: events.add)),
            platform: platform));
        // MaterialApp animates the theme (and its platform) between iterations.
        await tester.pump(const Duration(milliseconds: 300));
        final permission = reason == Reason.bluetoothPermissionDenied || reason == Reason.nearbyDevicesDenied;
        final openSettings = find.byKey(const Key('pairing_failure_open_settings'));
        final retry = tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_retry')));
        expect(tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_guide'))).variant,
            OmiButtonVariant.secondary);
        if (!permission) {
          // Other blocks keep their own recovery: Try Again stays the one primary.
          expect(openSettings, findsNothing, reason: '$reason');
          expect(retry.variant, OmiButtonVariant.primary);
          continue;
        }
        expect(openSettings, findsOneWidget, reason: '$reason');
        expect(find.descendant(of: openSettings, matching: find.text('Open Settings')), findsOneWidget);
        expect(tester.widget<OmiButton>(openSettings).variant, OmiButtonVariant.primary);
        expect(retry.variant, OmiButtonVariant.secondary);
        expect(tester.getRect(openSettings).bottom,
            lessThan(tester.getRect(find.byKey(const Key('pairing_failure_retry'))).top));
        await tester.tap(openSettings);
        await tester.pump();
        expect(settings, 1);
        expect(events.last.wireName, 'Device Pairing Settings Opened');
        expect(events.last.properties, {
          'failure_reason': reason.wireName,
          'platform': platform == TargetPlatform.iOS ? 'ios' : 'android',
        });
        await tester.tap(find.byKey(const Key('pairing_failure_retry')));
        expect(retries, 1);
        expect(tester.takeException(), isNull);
      }
    }
    // Without a Settings route (the OS can still ask), the card is unchanged: Try Again leads.
    await tester.pumpWidget(host(Center(
        child: PairingFailureCard(
            reason: Reason.nearbyDevicesDenied,
            onDismiss: () {},
            onGuide: () {},
            onRetry: () async {},
            emit: (_) {}))));
    expect(find.byKey(const Key('pairing_failure_open_settings')), findsNothing);
    expect(tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_retry'))).variant, OmiButtonVariant.primary);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Android Bluetooth off leads with Turn On Bluetooth, then scans again once it is on', (tester) async {
    viewport(tester);
    for (final enabled in [true, false]) {
      final events = <RegisteredEvent>[];
      var retries = 0, requests = 0;
      final answer = Completer<bool>();
      await tester.pumpWidget(host(
          Center(
              child: PairingFailureCard(
                  key: ValueKey(enabled),
                  reason: Reason.bluetoothOff,
                  onDismiss: () {},
                  onGuide: () {},
                  onRetry: () async => retries++,
                  onTurnOnBluetooth: () {
                    requests++;
                    return answer.future;
                  },
                  emit: events.add)),
          platform: TargetPlatform.android));
      await tester.pump(const Duration(milliseconds: 300));
      final turnOn = find.byKey(const Key('pairing_failure_turn_on_bluetooth'));
      final retry = find.byKey(const Key('pairing_failure_retry'));
      expect(find.descendant(of: turnOn, matching: find.text('Turn On Bluetooth')), findsOneWidget);
      expect(tester.widget<OmiButton>(turnOn).variant, OmiButtonVariant.primary);
      expect(tester.widget<OmiButton>(retry).variant, OmiButtonVariant.secondary);
      expect(tester.getRect(turnOn).bottom, lessThan(tester.getRect(retry).top));

      events.clear();
      await tester.tap(turnOn);
      await tester.pump();
      // A second tap while the system prompt is up asks nothing more.
      await tester.tap(turnOn, warnIfMissed: false);
      await tester.pump();
      expect(requests, 1);
      expect(events.map((e) => e.wireName), ['Device Pairing Bluetooth Enable Tapped']);
      expect(retries, 0, reason: 'no scan before the answer');

      answer.complete(enabled);
      await tester.pump();
      await tester.pump();
      expect(events.last.wireName, 'Device Pairing Bluetooth Enable Result');
      expect(events.last.properties, {'outcome': enabled ? 'enabled' : 'declined'});
      expect(retries, enabled ? 1 : 0);
      // Declined: Try Again stays on the card as the fallback.
      expect(retry, findsOneWidget);
      expect(tester.takeException(), isNull);
    }
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a failing enable request reports declined and keeps Try Again', (tester) async {
    viewport(tester);
    final events = <RegisteredEvent>[];
    var retries = 0;
    await tester.pumpWidget(host(
        Center(
            child: PairingFailureCard(
                reason: Reason.bluetoothOff,
                onDismiss: () {},
                onGuide: () {},
                onRetry: () async => retries++,
                onTurnOnBluetooth: () async => throw Exception('no activity'),
                emit: events.add)),
        platform: TargetPlatform.android));
    await tester.tap(find.byKey(const Key('pairing_failure_turn_on_bluetooth')));
    await tester.pump();
    await tester.pump();
    expect(events.last.properties, {'outcome': 'declined'});
    expect(retries, 0);
    expect(find.byKey(const Key('pairing_failure_retry')), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Turn On Bluetooth shows only for Bluetooth off, and only when offered (iOS is unchanged)',
      (tester) async {
    viewport(tester);
    for (final reason in Reason.values) {
      await tester.pumpWidget(host(Center(
          child: PairingFailureCard(
              key: ValueKey(reason),
              reason: reason,
              onDismiss: () {},
              onGuide: () {},
              onRetry: () async {},
              onTurnOnBluetooth: () async => true,
              emit: (_) {}))));
      expect(find.byKey(const Key('pairing_failure_turn_on_bluetooth')),
          reason == Reason.bluetoothOff ? findsOneWidget : findsNothing,
          reason: '$reason');
    }
    // No enable request (iOS): Try Again stays the one primary.
    await tester.pumpWidget(host(Center(
        child: PairingFailureCard(
            reason: Reason.bluetoothOff, onDismiss: () {}, onGuide: () {}, onRetry: () async {}, emit: (_) {}))));
    expect(find.byKey(const Key('pairing_failure_turn_on_bluetooth')), findsNothing);
    expect(tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_retry'))).variant, OmiButtonVariant.primary);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('render the Android Bluetooth-off connect card (light, dark, large text, locales)', (tester) async {
    final out = Platform.environment['BT_ENABLE_RENDER_DIR'];
    if (out == null || out.isEmpty) return;
    viewport(tester);
    await tester.runAsync(() => loadFonts());
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final previousPalette = OmiColors.active;
    addTearDown(() => OmiColors.active = previousPalette);
    const boundary = Key('bt-enable-render');
    Future<void> render(String name,
        {Brightness brightness = Brightness.light, double scale = 1, Locale locale = const Locale('en')}) async {
      OmiColors.active = OmiColors.forBrightness(brightness);
      final theme = buildOmiTheme(brightness: brightness);
      final pairing = PairingProvider()..pairingFailureReason = Reason.bluetoothOff;
      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(RepaintBoundary(
          key: boundary,
          child: MaterialApp(
            debugShowCheckedModeBanner: false,
            theme: theme.copyWith(
                platform: TargetPlatform.android,
                textTheme: theme.textTheme.apply(fontFamily: 'Roboto'),
                appBarTheme:
                    theme.appBarTheme.copyWith(titleTextStyle: OmiType.headline.copyWith(fontFamily: 'Roboto'))),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            locale: locale,
            home: Builder(
                builder: (context) => MediaQuery(
                      data: MediaQuery.of(context).copyWith(
                          textScaler: TextScaler.linear(scale),
                          padding: const EdgeInsets.only(top: 24, bottom: 24),
                          viewPadding: const EdgeInsets.only(top: 24, bottom: 24)),
                      child: Scaffold(body: connect(pairing)),
                    )),
          )));
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
      await tester.pump(const Duration(milliseconds: 400));
      expect(tester.takeException(), isNull, reason: name);
      await tester.runAsync(() async {
        final image = tester.element(find.byKey(boundary)).renderObject! as RenderRepaintBoundary;
        final png = await (await image.toImage(pixelRatio: 3)).toByteData(format: ui.ImageByteFormat.png);
        final file = File('$out/$name.png');
        file.parent.createSync(recursive: true);
        file.writeAsBytesSync(png!.buffer.asUint8List());
      });
      await tester.pumpWidget(const SizedBox());
      pairing.dispose();
    }

    await render('light-connect');
    await render('dark-connect', brightness: Brightness.dark);
    await render('xxxl-connect', scale: 2);
    if (Platform.environment['BT_ENABLE_RENDER_LOCALES'] == '1') {
      for (final code in ['es', 'de', 'fr']) {
        await render('locale-$code-connect', locale: Locale(code));
      }
    }
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('all twelve survey choices fit above Continue at 393x852; large text scrolls', (tester) async {
    viewport(tester);
    await tester.runAsync(() => loadFonts());
    final l10n = AppLocalizationsEn();
    final labels = [
      l10n.tiktok,
      l10n.youtube,
      l10n.instagram,
      l10n.xTwitter,
      l10n.reddit,
      l10n.linkedIn,
      l10n.friendWordOfMouth,
      l10n.coworker,
      l10n.event,
      l10n.appStore,
      l10n.googleSearch,
      l10n.otherSource
    ];
    await tester.pumpWidget(host(survey()));
    final footerTop = tester.getRect(find.byKey(const Key('found_omi_continue'))).top;
    for (final label in labels) {
      expect(find.text(label).hitTestable(), findsOneWidget, reason: label);
      expect(tester.getRect(find.text(label)).bottom, lessThan(footerTop), reason: label);
    }
    final scroll = tester.state<ScrollableState>(find.byType(Scrollable));
    expect(scroll.position.maxScrollExtent, 0);
    await tester.pumpWidget(host(survey(), scale: 2));
    expect(tester.state<ScrollableState>(find.byType(Scrollable)).position.maxScrollExtent, greaterThan(0));
    expect(find.byKey(const Key('found_omi_continue')).hitTestable(), findsOneWidget);
    await tester.drag(find.byType(SingleChildScrollView), const Offset(0, -1600));
    await tester.pumpAndSettle();
    expect(find.text(l10n.otherSource).hitTestable(), findsOneWidget);
    expect(find.text(l10n.googleSearch).hitTestable(), findsOneWidget);
    await tester.tap(find.text(l10n.otherSource));
    await tester.pump();
    await tester.ensureVisible(find.byType(TextField));
    expect(find.byType(TextField).hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Android: Bluetooth turning on while the Bluetooth-off card shows closes it and searches once',
      (tester) async {
    viewport(tester);
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final readiness = BluetoothReadiness.instance;
    readiness.onNativeStateChangedForTesting('off');
    final pairing = ScanCountingPairingProvider()..pairingFailureReason = Reason.bluetoothOff;
    await tester.pumpWidget(host(connect(pairing), platform: TargetPlatform.android));
    await tester.pump();
    final scansAtStart = pairing.scans;
    expect(find.byType(PairingFailureCard), findsOneWidget);
    expect(find.byKey(const Key('pairing_failure_turn_on_bluetooth')), findsOneWidget);

    // Shared dialog accepted or Quick Settings flipped: the card's instruction is now wrong.
    readiness.onNativeStateChangedForTesting('on');
    await tester.pump();
    await tester.pump();
    expect(find.byType(PairingFailureCard), findsNothing);
    expect(pairing.scans - scansAtStart, 1);

    // Repeated "on" broadcasts start nothing more.
    readiness.onNativeStateChangedForTesting('on');
    await tester.pump();
    expect(pairing.scans - scansAtStart, 1);

    // Another failure reason is left alone when Bluetooth turns on.
    readiness.onNativeStateChangedForTesting('off');
    pairing
      ..pairingFailureReason = Reason.staleBond
      ..notifyListeners();
    await tester.pump();
    readiness.onNativeStateChangedForTesting('on');
    await tester.pump();
    expect(find.byType(PairingFailureCard), findsOneWidget);
    expect(pairing.scans - scansAtStart, 1);
    await tester.pumpWidget(const SizedBox());
    pairing.dispose();
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('connection card is in the connect flow and dismisses without leaving it', (tester) async {
    viewport(tester);
    final pairing = PairingProvider()..pairingFailureReason = Reason.staleBond;
    await tester.pumpWidget(host(connect(pairing)));
    await tester.pump();
    expect(find.byType(PairingFailureCard), findsOneWidget);
    await tester.tap(find.byKey(const Key('pairing_failure_dismiss')));
    await tester.pump();
    expect(find.byType(PairingFailureCard), findsNothing);
    expect(find.byType(ConnectDevicePage), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    pairing.dispose();
  });

  testWidgets('render onboarding polish with real fonts on both platforms', (tester) async {
    if (Platform.environment['ONB_POLISH_RENDER'] != '1') return;
    viewport(tester);
    await tester.runAsync(() => loadFonts());
    const boundary = Key('polish-render');
    for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
      debugDefaultTargetPlatformOverride = platform;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      final tag = platform == TargetPlatform.iOS ? 'ios' : 'android';
      Future<void> render(String name, Widget child, {double scale = 1, bool scrollToEnd = false}) async {
        await tester.pumpWidget(const SizedBox());
        await tester.pumpWidget(RepaintBoundary(key: boundary, child: host(child, platform: platform, scale: scale)));
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
        await tester.pump(const Duration(milliseconds: 400));
        if (scrollToEnd) {
          await tester.drag(find.byType(SingleChildScrollView), const Offset(0, -1600));
          await tester.pumpAndSettle();
        }
        expect(tester.takeException(), isNull, reason: '$tag-$name');
        await tester.runAsync(() async {
          final image = tester.element(find.byKey(boundary)).renderObject! as RenderRepaintBoundary;
          final png = await (await image.toImage(pixelRatio: 3)).toByteData(format: ui.ImageByteFormat.png);
          final ordinal = name.startsWith('connect-')
              ? Reason.values.indexWhere((reason) => name == 'connect-${reason.wireName}') +
                  (platform == TargetPlatform.iOS ? 2 : 12)
              : ['find-us', 'find-us-large', 'find-us-large-end'].indexOf(name) +
                  (platform == TargetPlatform.iOS ? 9 : 19);
          final filename = '${ordinal.toString().padLeft(3, '0')}-mobile-$tag-${name.replaceAll('_', '-')}.png';
          final file = File('../.agent-artifacts/ui-evidence/onb-polish/$filename');
          file.parent.createSync(recursive: true);
          file.writeAsBytesSync(png!.buffer.asUint8List());
        });
      }

      for (final reason in Reason.values) {
        final pairing = PairingProvider()..pairingFailureReason = reason;
        await render('connect-${reason.wireName}', connect(pairing));
        await tester.pumpWidget(const SizedBox());
        pairing.dispose();
      }
      await render('find-us', survey());
      await render('find-us-large', survey(), scale: 2);
      await render('find-us-large-end', survey(), scale: 2, scrollToEnd: true);
    }
    debugDefaultTargetPlatformOverride = null;
  });
}
