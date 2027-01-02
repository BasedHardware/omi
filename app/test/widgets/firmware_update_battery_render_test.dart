import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/utils/firmware_update_hold.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/utils/firmware_update_battery.dart';
import 'package:omi/pages/home/firmware_update.dart';
import 'package:omi/pages/home/firmware_mixin.dart';
import 'package:omi/pages/home/firmware_update_dialog.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/devices/battery_display_policy.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/firmware_zip_fixture.dart';
import '../helpers/sfpro_font_fixtures.dart';

bool _offerZip = false;
int _downloadStatus = 200;
List<int>? _downloadBytes;
void Function()? _onDownload;
Map<String, dynamic> _lookupBody = const {};
int _lookupRequests = 0;

class _EnvFields implements EnvFields {
  const _EnvFields();
  @override
  String get apiBaseUrl => 'http://firmware.test/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _DeviceProvider extends DeviceProvider {
  _DeviceProvider({int batteryLevel = -1, bool isCharging = false}) {
    this.batteryLevel = batteryLevel;
    this.isCharging = isCharging;
  }
  int handoffs = 0;
  @override
  Future<void> prepareDFU(String targetId) async {
    handoffs++;
  }

  int updateStarts = 0;
  int updateResets = 0;

  void sample(int battery, {bool charging = false}) {
    final chargingChanged = isCharging != charging;
    isCharging = charging;
    if (!updateBatteryLevelForTesting(battery) && chargingChanged) notifyListeners();
  }

  @override
  void setFirmwareUpdateInProgress(bool value) {
    if (value) updateStarts++;
  }

  @override
  void setOnFirmwareUpdatePage(bool value) {}
  @override
  void resetFirmwareUpdateState() => updateResets++;
}

/// A pendant whose low reading the battery display guard withholds (stuck or not yet seen to fall).
class _HiddenReadingProvider extends _DeviceProvider {
  _HiddenReadingProvider() : super(batteryLevel: 1);
  BatteryHideReason? hideReason = BatteryHideReason.unconfirmed;
  @override
  BatteryHideReason? get batteryHideReason => hideReason;
}

class _NoConnectivity extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const output = String.fromEnvironment('FIRMWARE_BATTERY_RENDER_OUTPUT');
  final en = lookupAppLocalizations(const Locale('en'));
  final boundary = GlobalKey();

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _NoConnectivity();
    await ServiceManager.init();
    Env.init(const _EnvFields());
    // All requests are answered in memory below, without credentials or sockets.
    Env.overrideApiBaseUrl('http://firmware.test/');
    PlatformManager.initializeForLocalHarness();
    PackageInfo.setMockInitialValues(
      appName: 'Omi',
      packageName: 'com.friend.ios.dev',
      version: '9.0.0',
      buildNumber: '9999',
      buildSignature: '',
    );
    HttpOverrides.runWithHttpOverrides(() => HttpPoolManager.instance, _FirmwareHttpOverrides());
    if (output.isNotEmpty) await _loadFonts();
  });
  tearDownAll(() {
    HttpPoolManager.instance.dispose();
    Env.clearApiBaseUrlOverrideForTesting();
  });
  setUp(() {
    _offerZip = false;
    _downloadStatus = 200;
    _downloadBytes = null;
    _onDownload = null;
    _lookupBody = const {};
    _lookupRequests = 0;
  });

  Future<void> pumpPage(WidgetTester tester, _DeviceProvider provider,
      {bool rollback = false,
      Locale locale = const Locale('en'),
      String firmwareVersion = '2.0.10',
      String modelNumber = 'Omi CV 1',
      String deviceName = 'Omi',
      bool expectOffer = true}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final previousPalette = OmiColors.active;
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    addTearDown(() => OmiColors.active = previousPalette);
    addTearDown(provider.dispose);
    final theme = buildOmiTheme(brightness: Brightness.dark);
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: ChangeNotifierProvider<DeviceProvider>.value(
        value: provider,
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          locale: locale,
          theme: theme.copyWith(
              appBarTheme: theme.appBarTheme.copyWith(
            titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
          )),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: FirmwareUpdate(
            isRollback: rollback,
            device: BtDevice(
                id: 'fixture-pendant',
                name: deviceName,
                type: DeviceType.omi,
                rssi: -50,
                modelNumber: modelNumber,
                firmwareRevision: firmwareVersion),
          ),
        ),
      ),
    ));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.byKey(const Key('firmware_update_start')), expectOffer ? findsOneWidget : findsNothing);
  }

  OmiButton startButton(WidgetTester tester) => tester.widget(find.byKey(const Key('firmware_update_start')));

  Future<void> capture(WidgetTester tester, String filename) async {
    if (output.isEmpty) return;
    final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    _paintProductFont(render);
    await tester.pump();
    await tester.runAsync(() async {
      final image = await render.toImage(pixelRatio: 3);
      final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
      await Directory(output).create(recursive: true);
      await File('$output/$filename').writeAsBytes(bytes!.buffer.asUint8List());
      image.dispose();
    });
  }

  testWidgets('a CV1 release that uploaded but did not install shows as the newest supported firmware', (tester) async {
    final holds = await FirmwareUpdateHold.load();
    await holds.hold(deviceId: 'fixture-pendant', version: '3.0.1');
    addTearDown(() => holds.clear('fixture-pendant'));
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80), expectOffer: false);
    expect(find.text(en.firmwareNewestSupportedForDevice), findsOneWidget);
    expect(find.text(en.yourDeviceIsUpToDate), findsNothing);
    await capture(tester, '001-mobile-ios-cv1-held-newest-supported.png');
    expect(find.byKey(const Key('firmware_update_try_again')), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('recordings still on the pendant block the update before the sheet opens', (tester) async {
    var pending = 2;
    debugUnsyncedDeviceRecordings = () => pending;
    addTearDown(() => debugUnsyncedDeviceRecordings = null);
    final provider = _DeviceProvider(batteryLevel: 80);
    await pumpPage(tester, provider);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.text(en.firmwareSyncRecordingsFirstTitle), findsOneWidget);
    // Firmware 2.0.10 keeps recordings in the old card layout, which an update does not carry over.
    expect(find.text(en.firmwareUpdateWithoutSyncing), findsNothing);
    expect(find.byKey(const Key('firmware_update_sheet_start')), findsNothing);
    expect(provider.updateStarts, 0);
    debugDefaultTargetPlatformOverride = null;
  });

  // The start button keeps its spinner while a question is open, so the page never settles.
  Future<void> pumpFrames(WidgetTester tester) async {
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<_DeviceProvider> startWithRecordingsOnRing(WidgetTester tester, {bool rollback = false}) async {
    debugUnsyncedDeviceRecordings = () => 2;
    addTearDown(() => debugUnsyncedDeviceRecordings = null);
    _lookupBody = <String, dynamic>{'version': '3.0.26'};
    final provider = _DeviceProvider(batteryLevel: 80);
    await pumpPage(tester, provider, firmwareVersion: '3.0.24', rollback: rollback);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    await pumpFrames(tester);
    expect(find.text(en.firmwareSyncRecordingsFirstTitle), findsOneWidget);
    return provider;
  }

  testWidgets('updating without syncing asks twice, then starts without asking again', (tester) async {
    final provider = await startWithRecordingsOnRing(tester);
    await capture(tester, '001-mobile-ios-update-sync-first.png');
    await tester.tap(find.text(en.firmwareUpdateWithoutSyncing));
    await pumpFrames(tester);
    expect(find.text(en.firmwareUpdateWithoutSyncingTitle), findsOneWidget);
    expect(find.text(en.firmwareUpdateWithoutSyncingMessage), findsOneWidget);
    expect(provider.updateStarts, 0);
    await capture(tester, '002-mobile-ios-update-without-syncing.png');
    await tester.tap(find.descendant(of: find.byType(OmiAlertDialog), matching: find.text(en.updateNow)));
    await pumpFrames(tester);
    await tester.tap(find.byKey(const Key('firmware_update_sheet_start')));
    await pumpFrames(tester);
    expect(find.text(en.firmwareSyncRecordingsFirstTitle), findsNothing);
    expect(provider.updateStarts, 1);

    // The download failed here; a second attempt asks again.
    await tester.tap(find.byKey(const Key('firmware_update_try_again')));
    await pumpFrames(tester);
    expect(find.text(en.firmwareSyncRecordingsFirstTitle), findsOneWidget);
    expect(provider.updateStarts, 1);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('OK and Cancel both leave the recordings and the pendant alone', (tester) async {
    final provider = await startWithRecordingsOnRing(tester);
    await tester.tap(find.text(en.ok));
    await pumpFrames(tester);
    expect(find.byType(OmiAlertDialog), findsNothing);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    await pumpFrames(tester);
    await tester.tap(find.text(en.firmwareUpdateWithoutSyncing));
    await pumpFrames(tester);
    await tester.tap(find.text(en.cancel));
    await pumpFrames(tester);
    expect(find.byKey(const Key('firmware_update_sheet_start')), findsNothing);
    expect(provider.updateStarts, 0);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('a rollback never offers to skip syncing', (tester) async {
    await startWithRecordingsOnRing(tester, rollback: true);
    expect(find.text(en.firmwareUpdateWithoutSyncing), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('recordings that appear while the sheet is open block the start with the same message', (tester) async {
    var pending = 0;
    debugUnsyncedDeviceRecordings = () => pending;
    addTearDown(() => debugUnsyncedDeviceRecordings = null);
    final provider = _DeviceProvider(batteryLevel: 80);
    await pumpPage(tester, provider);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    await tester.pumpAndSettle();
    pending = 1;
    await tester.tap(find.byKey(const Key('firmware_update_sheet_start')));
    await tester.pumpAndSettle();
    expect(find.text(en.firmwareSyncRecordingsFirstTitle), findsOneWidget);
    expect(provider.updateStarts, 0);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('a hold for an older release does not hide a newer one', (tester) async {
    final holds = await FirmwareUpdateHold.load();
    await holds.hold(deviceId: 'fixture-pendant', version: '3.0.0');
    addTearDown(() => holds.clear('fixture-pendant'));
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80));
    expect(find.text(en.firmwareNewestSupportedForDevice), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });

  for (final status in ['verifying', 'not-installed', 'no-reconnect', 'installed', 'bluetooth-off']) {
    testWidgets('OTA outcome renders $status', (tester) async {
      await pumpPage(tester, _DeviceProvider(batteryLevel: 80));
      final dynamic state = tester.state(find.byType(FirmwareUpdate));
      state.setState(() {
        state.isInstalling = status == 'verifying';
        state.isVerifying = status == 'verifying';
        state.installProgress = 100;
        state.isInstalled = status == 'installed';
        state.observedFirmwareVersion = status == 'no-reconnect'
            ? null
            : status == 'installed'
                ? '3.0.1'
                : '2.0.10';
        state.updateFailure = switch (status) {
          'bluetooth-off' => FirmwareUpdateFailure.bluetoothOff,
          'not-installed' => FirmwareUpdateFailure.notInstalled,
          'no-reconnect' => FirmwareUpdateFailure.noReconnect,
          _ => null,
        };
      });
      await tester.pump();
      expect(tester.takeException(), isNull);
      if (status == 'bluetooth-off') {
        expect(find.text(en.pairingBluetoothOff), findsOneWidget);
        expect(find.text(en.firmwareUpdateFailedMessage), findsNothing);
        expect(tester.widget<OmiButton>(find.byKey(const Key('firmware_update_try_again'))).onPressed, isNotNull);
      }
      if (status == 'not-installed') {
        expect(find.text(en.firmwareUpdateNotInstalledCv1Message('2.0.10')), findsOneWidget);
      }
      if (status == 'no-reconnect') expect(find.text(en.firmwareUpdateUnconfirmedMessage), findsOneWidget);
      if (status == 'verifying') expect(find.text(en.firmwareVerifyingInstallation), findsOneWidget);
      if (status == 'installed') expect(find.text('${en.currentVersion}: 3.0.1'), findsOneWidget);
      await capture(tester, 'ota-$status.png');
      debugDefaultTargetPlatformOverride = null;
    });
  }

  Future<void> showNotInstalled(WidgetTester tester) async {
    final dynamic state = tester.state(find.byType(FirmwareUpdate));
    state.setState(() {
      state.installProgress = 100;
      state.observedFirmwareVersion = '2.0.10';
      state.updateFailure = FirmwareUpdateFailure.notInstalled;
    });
    await tester.pump();
    expect(tester.takeException(), isNull);
  }

  testWidgets('CV1 rollback not_installed says the pendant still works and points to support, not a retry',
      (tester) async {
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80), rollback: true);
    await showNotInstalled(tester);
    expect(
        en.firmwareUpdateNotInstalledCv1Message('2.0.10'),
        "The update didn't install. Your pendant still works on its current firmware (2.0.10). "
        'Please contact support rather than retrying the update.');
    expect(find.text(en.firmwareUpdateNotInstalledCv1Message('2.0.10')), findsOneWidget);
    expect(find.text(en.firmwareUpdateNotInstalledMessage('2.0.10')), findsNothing);
    await capture(tester, '003-mobile-ios-firmware-cv1-rollback-not-installed.png');
    debugDefaultTargetPlatformOverride = null;
  });

  for (final (model, name) in [('Omi DevKit 2', 'Omi DevKit 2'), ('Omi Glass', 'Omi Glass'), ('Neo', 'Omi Neo')]) {
    testWidgets('$model not_installed keeps the try-again copy', (tester) async {
      await pumpPage(tester, _DeviceProvider(batteryLevel: 80), modelNumber: model, deviceName: name);
      await showNotInstalled(tester);
      expect(find.text(en.firmwareUpdateNotInstalledMessage('2.0.10')), findsOneWidget);
      expect(find.text(en.firmwareUpdateNotInstalledCv1Message('2.0.10')), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });
  }

  testWidgets('rollback already on stable suppresses the installation offer', (tester) async {
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80),
        rollback: true, firmwareVersion: '3.0.1', expectOffer: false);
    expect(find.text(en.alreadyOnStableFirmware), findsOneWidget);
    await capture(tester, 'ota-already-stable.png');
    debugDefaultTargetPlatformOverride = null;
  });

  // #25375: an answered lookup whose release can't be used is as inconclusive as no answer, so it gets
  // the failed-check state with Try Again (#25757), never the green "up to date" status.
  for (final (name, body) in [
    ('draft release', <String, dynamic>{'draft': true}),
    ('missing minimum version', <String, dynamic>{'min_version': null}),
    ('unparsable latest version', <String, dynamic>{'version': 'not-a-version'}),
  ]) {
    testWidgets('$name shows the failed check, not up to date', (tester) async {
      _lookupBody = body;
      await pumpPage(tester, _DeviceProvider(batteryLevel: 80), expectOffer: false);
      expect(find.text(en.yourDeviceIsUpToDate), findsNothing);
      expect(find.byKey(const Key('firmware_check_failed')), findsOneWidget);
      expect(find.text(en.firmwareCheckFailed), findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });
  }

  // A usable release that can't be offered (device below its minimum, or a newer app needed) is not
  // "up to date" either.
  for (final (name, body, message) in [
    ('below minimum version', <String, dynamic>{'min_version': '2.5.0'}, en.firmwareUpdateFirmwareTooOld),
    (
      'newer app required',
      <String, dynamic>{'min_app_version': '99.0.0', 'min_app_version_code': '999999'},
      en.firmwareUpdateAppRequired,
    ),
  ]) {
    testWidgets('$name is not reported as up to date', (tester) async {
      _lookupBody = body;
      await pumpPage(tester, _DeviceProvider(batteryLevel: 80), expectOffer: false);
      expect(find.text(en.yourDeviceIsUpToDate), findsNothing);
      expect(find.byKey(const Key('firmware_update_check_not_confirmed')), findsOneWidget);
      expect(find.text(message), findsOneWidget);
      if (name == 'below minimum version') await capture(tester, '001-mobile-ios-firmware-below-minimum.png');
      debugDefaultTargetPlatformOverride = null;
    });
  }

  // A non-empty but unparsable revision (e.g. the 'Unknown' sentinel after a failed BLE read) is a
  // device-side failure, so the page must say the version is unknown, not report it as up to date.
  for (final revision in ['', 'Unknown', 'not-a-version']) {
    testWidgets('unparsable firmware revision "$revision" is reported as unknown version', (tester) async {
      await pumpPage(tester, _DeviceProvider(batteryLevel: 80), firmwareVersion: revision, expectOffer: false);
      expect(find.text(en.yourDeviceIsUpToDate), findsNothing);
      expect(find.text(en.unableToDetermineFirmwareVersion), findsOneWidget);
      // Re-running the server lookup cannot fix a revision that failed to read over BLE, so the
      // failed-check state and its Try Again are not shown for this outcome.
      expect(find.byKey(const Key('firmware_check_failed')), findsNothing);
      expect(_lookupRequests, 0, reason: 'A server retry cannot repair a failed device revision read');
      debugDefaultTargetPlatformOverride = null;
    });
  }

  testWidgets('firmware at the latest version is still reported as up to date', (tester) async {
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80), firmwareVersion: '3.0.1', expectOffer: false);
    expect(find.text(en.yourDeviceIsUpToDate), findsOneWidget);
    expect(find.byKey(const Key('firmware_update_check_not_confirmed')), findsNothing);
    expect(find.byKey(const Key('firmware_check_failed')), findsNothing);
    await capture(tester, '002-mobile-ios-firmware-up-to-date.png');
    debugDefaultTargetPlatformOverride = null;
  });

  // The stable lookup ignores minimum_firmware_required, so the rollback page applies min_version itself.
  testWidgets('rollback refuses a stable release whose minimum is above the pendant firmware', (tester) async {
    _offerZip = true;
    _lookupBody = <String, dynamic>{'version': 'v3.0.26', 'min_version': ' v3.0.22 '};
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80),
        rollback: true, firmwareVersion: '3.0.21', expectOffer: false);
    expect(find.text(en.firmwareUpdateFirmwareTooOld), findsOneWidget);
    expect(find.text(en.alreadyOnStableFirmware), findsNothing);
    await capture(tester, '001-mobile-ios-rollback-firmware-too-old.png');
    debugDefaultTargetPlatformOverride = null;
  });

  for (final firmware in ['3.0.22', '3.0.27']) {
    testWidgets('rollback from $firmware, at or above the stable minimum, is offered', (tester) async {
      _offerZip = true;
      _lookupBody = <String, dynamic>{'version': '3.0.26', 'min_version': '3.0.22'};
      await pumpPage(tester, _DeviceProvider(batteryLevel: 80), rollback: true, firmwareVersion: firmware);
      expect(find.text(en.firmwareUpdateFirmwareTooOld), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });
  }

  // The DIS read-failure sentinels say nothing about the pendant's firmware, so a release with a minimum is
  // not offered over them. A custom non-semver build may still roll back.
  for (final (revision, offered) in [('', false), ('Unknown', false), ('not-a-version', true)]) {
    testWidgets('rollback from revision "$revision" against a stable minimum offers=$offered', (tester) async {
      _offerZip = true;
      _lookupBody = <String, dynamic>{'version': '3.0.26', 'min_version': '3.0.22'};
      await pumpPage(tester, _DeviceProvider(batteryLevel: 80),
          rollback: true, firmwareVersion: revision, expectOffer: offered);
      expect(find.text(en.unableToDetermineFirmwareVersion), offered ? findsNothing : findsOneWidget);
      expect(find.text(en.alreadyOnStableFirmware), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });
  }

  testWidgets('rollback refuses a stable release whose minimum does not parse', (tester) async {
    _offerZip = true;
    _lookupBody = <String, dynamic>{'version': '3.0.26', 'min_version': 'not-a-version'};
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80),
        rollback: true, firmwareVersion: '3.0.27', expectOffer: false);
    expect(find.text(en.noStableFirmwareFound), findsOneWidget);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('rollback with no usable stable version is not reported as already stable', (tester) async {
    _lookupBody = <String, dynamic>{'version': null};
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80), rollback: true, expectOffer: false);
    expect(find.text(en.alreadyOnStableFirmware), findsNothing);
    expect(find.text(en.noStableFirmwareFound), findsOneWidget);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('rollback with an unparsable stable version does not offer installation', (tester) async {
    _lookupBody = <String, dynamic>{'version': 'not-a-version'};
    await pumpPage(tester, _DeviceProvider(batteryLevel: 80), rollback: true, expectOffer: false);
    expect(find.text(en.alreadyOnStableFirmware), findsNothing);
    expect(find.text(en.noStableFirmwareFound), findsOneWidget);
    debugDefaultTargetPlatformOverride = null;
  });

  for (final rollback in [false, true]) {
    testWidgets('unknown battery renders waiting message and refreshes (rollback=$rollback)', (tester) async {
      final provider = _DeviceProvider();
      await pumpPage(tester, provider, rollback: rollback);
      expect(find.text(en.firmwareBatteryUnavailable), findsOneWidget);
      expect(find.text(en.firmwareBatteryTooLow(-1)), findsNothing);
      expect(startButton(tester).onPressed, isNull);
      if (!rollback) await capture(tester, '001-mobile-ios-firmware-battery-unavailable.png');
      provider.sample(kFirmwareUpdateMinBattery);
      await tester.pumpAndSettle();
      expect(find.text(en.firmwareBatteryUnavailable), findsNothing);
      expect(startButton(tester).onPressed, isNotNull);
      debugDefaultTargetPlatformOverride = null;
    });
  }

  for (final (locale, ordinal) in [('ro', '002'), ('hu', '003'), ('et', '004')]) {
    testWidgets('unknown battery guidance renders in $locale', (tester) async {
      await pumpPage(tester, _DeviceProvider(), locale: Locale(locale));
      expect(find.text(lookupAppLocalizations(Locale(locale)).firmwareBatteryUnavailable), findsOneWidget);
      expect(startButton(tester).onPressed, isNull);
      expect(tester.takeException(), isNull);
      await capture(tester, '$ordinal-mobile-ios-firmware-battery-unavailable-$locale.png');
      debugDefaultTargetPlatformOverride = null;
    });
  }

  testWidgets('a withheld 1% reading asks for the charger instead of quoting the number', (tester) async {
    final provider = _HiddenReadingProvider();
    await pumpPage(tester, provider);
    expect(find.text(en.firmwareBatteryNeedsCharger), findsOneWidget);
    expect(find.text(en.firmwareBatteryTooLow(1)), findsNothing);
    expect(startButton(tester).onPressed, isNull, reason: 'the gate still uses the raw reading');
    await capture(tester, '001-mobile-ios-firmware-battery-needs-charger.png');
    provider.sample(1, charging: true);
    await tester.pumpAndSettle();
    expect(startButton(tester).onPressed, isNotNull, reason: 'charging is always enough to start');
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('a believable low reading is still quoted', (tester) async {
    final provider = _HiddenReadingProvider()..hideReason = null;
    await pumpPage(tester, provider);
    expect(find.text(en.firmwareBatteryTooLow(1)), findsOneWidget);
    expect(find.text(en.firmwareBatteryNeedsCharger), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('charging enables unknown battery; unplugging blocks it again', (tester) async {
    final provider = _DeviceProvider(isCharging: true);
    await pumpPage(tester, provider);
    expect(startButton(tester).onPressed, isNotNull);
    expect(find.text(en.firmwareBatteryUnavailable), findsNothing);
    provider.sample(-1);
    await tester.pumpAndSettle();
    expect(startButton(tester).onPressed, isNull);
    expect(find.text(en.firmwareBatteryUnavailable), findsOneWidget);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('stale enabled callback cannot open sheet after battery becomes unknown', (tester) async {
    final provider = _DeviceProvider(batteryLevel: kFirmwareUpdateMinBattery);
    await pumpPage(tester, provider);
    final start = startButton(tester).onPressed!;
    provider.sample(-1);
    start();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('firmware_update_sheet_start')), findsNothing);
    expect(provider.updateStarts, 0);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('disconnect clears cached battery and charging; reconnect waits for a fresh sample', (tester) async {
    final provider = _DeviceProvider(batteryLevel: 80, isCharging: true);
    await pumpPage(tester, provider);
    final staleStart = startButton(tester).onPressed!;
    provider.setIsConnected(false);
    expect(provider.batteryLevel, -1);
    expect(provider.isCharging, isFalse);
    await staleStart();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('firmware_update_sheet_start')), findsNothing);
    expect(startButton(tester).onPressed, isNull);
    expect(find.text(en.firmwareBatteryUnavailable), findsOneWidget);
    provider.setIsConnected(true);
    await tester.pumpAndSettle();
    expect(startButton(tester).onPressed, isNull);
    provider.sample(80);
    await tester.pumpAndSettle();
    expect(startButton(tester).onPressed, isNotNull);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('one-point threshold crossings refresh the update and failure screens', (tester) async {
    final provider = _DeviceProvider();
    await pumpPage(tester, provider);
    provider.sample(kFirmwareUpdateMinBattery - 1);
    await tester.pumpAndSettle();
    expect(startButton(tester).onPressed, isNull);
    expect(find.text(en.firmwareBatteryTooLow(29)), findsOneWidget);
    expect(en.firmwareBatteryTooLow(29), contains('at least 30%'));
    provider.sample(kFirmwareUpdateMinBattery);
    await tester.pumpAndSettle();
    expect(startButton(tester).onPressed, isNotNull);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('firmware_update_sheet_start')));
    await tester.pumpAndSettle();
    final retry = find.byKey(const Key('firmware_update_try_again'));
    expect(find.text(en.firmwareDownloadFailedMessage), findsOneWidget);
    provider.sample(kFirmwareUpdateMinBattery - 1);
    await tester.pumpAndSettle();
    expect(tester.widget<OmiButton>(retry).onPressed, isNull);
    provider.sample(kFirmwareUpdateMinBattery);
    await tester.pumpAndSettle();
    expect(tester.widget<OmiButton>(retry).onPressed, isNotNull);
    expect(find.text(en.firmwareBatteryTooLow(kFirmwareUpdateMinBattery - 1)), findsNothing);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('disconnect while the confirmation sheet is open blocks a cached charging battery', (tester) async {
    final provider = _DeviceProvider(batteryLevel: 80, isCharging: true);
    await pumpPage(tester, provider);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    await tester.pumpAndSettle();
    provider.setIsConnected(false);
    await tester.tap(find.byKey(const Key('firmware_update_sheet_start')));
    await tester.pumpAndSettle();
    expect(provider.updateStarts, 0);
    expect(startButton(tester).onPressed, isNull);
    expect(find.text(en.firmwareBatteryUnavailable), findsOneWidget);
    debugDefaultTargetPlatformOverride = null;
  });

  for (final battery in [-1, 0, 15, kFirmwareUpdateMinBattery - 1]) {
    testWidgets('sheet confirmation rechecks battery $battery before starting', (tester) async {
      final provider = _DeviceProvider(batteryLevel: kFirmwareUpdateMinBattery);
      await pumpPage(tester, provider);
      await tester.tap(find.byKey(const Key('firmware_update_start')));
      await tester.pumpAndSettle();
      provider.sample(battery);
      await tester.tap(find.byKey(const Key('firmware_update_sheet_start')));
      await tester.pumpAndSettle();
      expect(provider.updateStarts, 0, reason: 'Must block before download or native DFU');
      expect(startButton(tester).onPressed, isNull);
      expect(
          find.text(battery < 0 ? en.firmwareBatteryUnavailable : en.firmwareBatteryTooLow(battery)), findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });
  }

  testWidgets('charging allows unknown battery confirmation; retry honors the gate', (tester) async {
    final provider = _DeviceProvider(isCharging: true);
    await pumpPage(tester, provider);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('firmware_update_sheet_start')));
    await tester.pumpAndSettle();
    expect(provider.updateStarts, 1);
    // Missing ZIP URL intentionally stops this permitted start before a download or native DFU.
    expect(find.text(en.firmwareDownloadFailedMessage), findsOneWidget);
    final retry = find.byKey(const Key('firmware_update_try_again'));
    expect(tester.widget<OmiButton>(retry).onPressed, isNotNull);
    provider.sample(-1);
    await tester.pumpAndSettle();
    expect(tester.widget<OmiButton>(retry).onPressed, isNull);
    expect(find.text(en.firmwareBatteryUnavailable), findsOneWidget);
    provider.sample(kFirmwareUpdateMinBattery);
    await tester.pumpAndSettle();
    expect(tester.widget<OmiButton>(retry).onPressed, isNotNull);
    debugDefaultTargetPlatformOverride = null;
  });

  final zip = firmwareZipFixture();
  for (final (reason, status, bytes, previous) in [
    ('HTTP 503', 503, zip, null),
    ('truncated HTTP 200', 200, zip.sublist(0, zip.length - 12), null),
    ('unknown Nordic component', 200, firmwareZipFixture(nordicComponent: 'unknown'), zip),
  ]) {
    testWidgets('a refused firmware download ($reason) keeps the pendant connected and offers retry', (tester) async {
      const paths = MethodChannel('plugins.flutter.io/path_provider');
      final directory = Directory.systemTemp.createTempSync('omi-fw-refusal-');
      addTearDown(() => directory.deleteSync(recursive: true));
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(paths, (_) async => directory.path);
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(paths, null));
      _offerZip = true;
      _downloadStatus = status;
      _downloadBytes = bytes;
      final cached = File('${directory.path}/firmware.zip');
      if (previous != null) cached.writeAsBytesSync(previous);
      var requests = 0;
      _onDownload = () => requests++;
      final provider = _DeviceProvider(batteryLevel: 80);
      await pumpPage(tester, provider);
      await tester.tap(find.byKey(const Key('firmware_update_start')));
      await tester.pumpAndSettle();
      final sheet = tester.widget<FirmwareUpdateSheet>(find.byType(FirmwareUpdateSheet));
      Navigator.of(tester.element(find.byType(FirmwareUpdateSheet))).pop();
      await tester.runAsync(sheet.onUpdateStart);
      await tester.pumpAndSettle();
      expect(requests, 1);
      expect(provider.updateStarts, 1);
      expect(provider.handoffs, 0);
      if (previous == null) {
        expect(directory.listSync(), isEmpty);
      } else {
        expect(cached.readAsBytesSync(), previous);
      }
      expect(provider.updateResets, 1);
      expect(find.text(en.firmwareDownloadFailedMessage), findsOneWidget);
      if (status == 503) await capture(tester, 'firmware-refused-download.png');
      await tester.tap(find.byKey(const Key('firmware_update_try_again')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('firmware_update_sheet_start')), findsOneWidget);
      expect(requests, 1, reason: 'Retry requires confirmation before fetching another file');
      debugDefaultTargetPlatformOverride = null;
    });
  }
  testWidgets('battery becoming unknown during download prevents bootloader handoff', (tester) async {
    final directory = (await tester.runAsync(() => Directory.systemTemp.createTemp('omi-firmware-gate-')))!;
    addTearDown(() => tester.runAsync(() => directory.delete(recursive: true)));
    const paths = MethodChannel('plugins.flutter.io/path_provider');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(paths, (_) async => directory.path);
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(paths, null));

    _offerZip = true;
    final provider = _DeviceProvider(batteryLevel: kFirmwareUpdateMinBattery);
    _onDownload = () => provider.sample(-1);
    await pumpPage(tester, provider);
    await tester.tap(find.byKey(const Key('firmware_update_start')));
    await tester.pumpAndSettle();
    final sheet = tester.widget<FirmwareUpdateSheet>(find.byType(FirmwareUpdateSheet));
    // Await the real download callback in real time, including its temporary file write.
    await tester.runAsync(sheet.onUpdateStart);
    await tester.pump();
    expect(provider.updateStarts, 1);
    expect(provider.updateResets, 1, reason: 'A rejected handoff must release the update-in-progress flag');
    final dynamic state = tester.state(find.byType(FirmwareUpdate));
    expect(state.isDownloaded, isTrue);
    expect(state.isInstalling, isFalse);
    expect(state.updateFailure, isNull, reason: 'No native DFU should have been attempted');
    expect(tester.takeException(), isNull);
    debugDefaultTargetPlatformOverride = null;
  });
}

// Evidence only: the widget-test engine's system face is not the phone's font.
// Repaint paragraphs explicitly in the loaded product fixture for every locale.
void _paintProductFont(RenderObject object) {
  if (object is RenderParagraph) object.text = _productFont(object.text);
  object.visitChildren(_paintProductFont);
  object.markNeedsPaint();
}

InlineSpan _productFont(InlineSpan span) {
  if (span is! TextSpan) return span;
  final style = span.style ?? const TextStyle();
  final family = style.fontFamily;
  if (family != null && (family.startsWith('packages/') || family.contains('Icons'))) return span;
  return TextSpan(
    text: span.text,
    style: style.copyWith(fontFamily: 'SF Pro Display'),
    children: span.children?.map(_productFont).toList(),
    recognizer: span.recognizer,
    semanticsLabel: span.semanticsLabel,
    locale: span.locale,
  );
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
    for (final weight in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$weight.OTF'));
    }
    await loader.load();
  }
  // Flutter's built-in Material font is outside FontManifest.json in widget tests.
  // Register it explicitly so every locale's platform back glyph is captured.
  var directory = File(Platform.resolvedExecutable).absolute.parent;
  for (var i = 0; i < 10; i++, directory = directory.parent) {
    for (final path in ['artifacts/material_fonts', 'material_fonts']) {
      final icons = File('${directory.path}/$path/MaterialIcons-Regular.otf');
      if (!icons.existsSync()) continue;
      await (FontLoader('MaterialIcons')..addFont(Future.value(ByteData.sublistView(await icons.readAsBytes()))))
          .load();
      return;
    }
  }
  throw StateError('MaterialIcons-Regular.otf not found above ${Platform.resolvedExecutable}');
}

class _FirmwareHttpOverrides extends HttpOverrides {
  @override
  HttpClient createHttpClient(SecurityContext? context) => _FirmwareHttpClient();
}

class _FirmwareHttpClient implements HttpClient {
  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) async {
    expect(method, 'GET');
    expect(url.path, anyOf('/v2/firmware/latest', '/v2/firmware/stable', '/firmware.zip'));
    if (url.path.startsWith('/v2/firmware/')) {
      _lookupRequests++;
    }
    return _FirmwareRequest(url);
  }

  @override
  int? maxConnectionsPerHost;
  @override
  Duration idleTimeout = const Duration(seconds: 15);
  @override
  Duration? connectionTimeout;
  @override
  void close({bool force = false}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FirmwareRequest implements HttpClientRequest {
  _FirmwareRequest(this.url);
  final Uri url;
  @override
  HttpHeaders get headers => _FirmwareHeaders();
  @override
  bool followRedirects = false;
  @override
  int maxRedirects = 5;
  @override
  bool persistentConnection = true;
  @override
  int contentLength = -1;
  @override
  Future<void> addStream(Stream<List<int>> stream) => stream.drain<void>();
  @override
  Future<HttpClientResponse> close() async {
    if (url.path == '/firmware.zip') {
      _onDownload?.call();
      return _FirmwareResponse(_downloadBytes ?? firmwareZipFixture(), statusCode: _downloadStatus);
    }
    return _FirmwareResponse(utf8.encode(jsonEncode({
      'version': '3.0.1',
      'min_version': '2.0.0',
      'draft': false,
      if (_offerZip) 'zip_url': 'http://firmware.test/firmware.zip',
      ..._lookupBody,
    })));
  }

  @override
  Future<HttpClientResponse> get done => close();
  @override
  void abort([Object? error, StackTrace? stackTrace]) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FirmwareResponse extends Stream<List<int>> implements HttpClientResponse {
  _FirmwareResponse(this._body, {this.statusCode = 200});
  final List<int> _body;
  @override
  final int statusCode;
  @override
  int get contentLength => _body.length;
  @override
  HttpHeaders get headers => _FirmwareHeaders();
  @override
  String get reasonPhrase => 'OK';
  @override
  bool get isRedirect => false;
  @override
  List<RedirectInfo> get redirects => const [];
  @override
  bool get persistentConnection => true;
  @override
  StreamSubscription<List<int>> listen(void Function(List<int>)? onData,
          {Function? onError, void Function()? onDone, bool? cancelOnError}) =>
      Stream.value(_body).listen(onData, onError: onError, onDone: onDone, cancelOnError: cancelOnError);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FirmwareHeaders implements HttpHeaders {
  @override
  void forEach(void Function(String, List<String>) action) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}
