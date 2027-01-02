import 'package:omi/services/pending_work/pending_work_store.dart';
import '../helpers/render_shells.dart';
import '../support/typed_conversation_screen.dart' show inertPendingWorkStore;
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/device/device_control_sheets.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/capture/pendant_button_mapping.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/ui/ui.dart';

class _StubDeviceProvider extends ChangeNotifier implements DeviceProvider {
  _StubDeviceProvider(
      {this.device, this.connected = true, this.findResult = true, this.findCompleter, this.offersRollback = false});

  final BtDevice? device;
  final bool connected;
  final bool findResult;
  final Completer<bool>? findCompleter;
  final bool offersRollback;
  int findCalls = 0;

  @override
  bool get isConnected => connected;

  @override
  bool get supportsMultiFileSync => true;

  @override
  OfflineStorageCapability get offlineStorageCapability => OfflineStorageCapability.unverified;

  @override
  bool get isSyncStalled => false; // The watchdog's stall (#15501) is not under test here.

  @override
  bool get supportsInteractiveTutorial => connected && device != null;

  @override
  BtDevice? get connectedDevice => device;

  @override
  BtDevice? get pairedDevice => null;

  @override
  int get batteryLevel => -1;

  @override
  int get displayBatteryLevel => batteryLevel;

  @override
  bool get batteryReadingStuck => false;
  @override
  bool get awaitingFirstBatteryReading => false;
  @override
  int get settingsBatteryLevel => batteryLevel;

  @override
  bool get isCharging => false;

  @override
  bool get havingNewFirmware => false;

  @override
  String get latestStableFirmwareVersion => '';
  @override
  bool get offersStableFirmwareRollback => offersRollback;

  @override
  Future<void> getDeviceInfo({bool forceRefresh = false}) async {}

  @override
  Future<bool> findDevice() {
    findCalls++;
    return findCompleter?.future ?? Future.value(findResult);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Widget _app(DeviceProvider provider) {
  return MaterialApp(
    localizationsDelegates: const [
      AppLocalizations.delegate,
      GlobalMaterialLocalizations.delegate,
      GlobalWidgetsLocalizations.delegate,
      GlobalCupertinoLocalizations.delegate,
    ],
    supportedLocales: AppLocalizations.supportedLocales,
    // The device picture pulses while connected; Reduce Motion stops it so pumpAndSettle settles.
    builder: (context, child) => MediaQuery(
      data: MediaQuery.of(context).copyWith(disableAnimations: true),
      child: child!,
    ),
    home: ChangeNotifierProvider<DeviceProvider>.value(value: provider, child: const DeviceSettings()),
  );
}

void main() {
  setUpAll(loadFonts);

  setUp(() async {
    final previousStore = PendingWorkStore.instance;
    final store = inertPendingWorkStore();
    PendingWorkStore.instance = store;
    addTearDown(() {
      PendingWorkStore.instance = previousStore;
      store.dispose();
    });
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({'doubleTapAction': 1});
    await SharedPreferencesUtil.init();
  });

  for (final brightness in [true, false]) {
    testWidgets('device level sheet updates confirmed values and closes when readback is unknown (LED: $brightness)',
        (tester) async {
      final initial = brightness ? 30.0 : 3.0;
      final show = brightness ? showLedBrightnessSheet : showMicGainSheet;
      double? readBack;
      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
            body: Builder(
                builder: (context) => TextButton(
                      onPressed: () =>
                          show(context, initial: initial, onChanged: (_) {}, onChangeEnd: (_) async => readBack),
                      child: const Text('Open'),
                    ))),
      ));
      await tester.tap(find.text('Open'));
      await tester.pumpAndSettle();
      Slider slider() => tester.widget<Slider>(find.byType(Slider));
      for (final actual in [initial, initial + 1]) {
        readBack = actual;
        slider().onChanged!(initial + 2);
        await tester.pump();
        expect(slider().value, initial + 2);
        slider().onChangeEnd!(initial + 2);
        await tester.pumpAndSettle();
        expect(slider().value, actual);
      }
      readBack = null;
      slider().onChangeEnd!(initial + 2);
      await tester.pumpAndSettle();
      expect(find.byType(Slider), findsNothing);
    });
  }

  testWidgets('mic gain preset buttons disable while a device write is pending', (tester) async {
    final pending = Completer<double?>();
    var commits = 0;
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(
          body: Builder(
              builder: (context) => TextButton(
                    onPressed: () => showMicGainSheet(
                      context,
                      initial: 4.0,
                      onChanged: (_) {},
                      onChangeEnd: (_) {
                        commits++;
                        return pending.future;
                      },
                    ),
                    child: const Text('Open'),
                  ))),
    ));
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Quiet'));
    await tester.pump();
    expect(commits, 1);
    final highButton = tester.widget<OmiButton>(find.widgetWithText(OmiButton, 'High'));
    expect(highButton.onPressed, isNull);
    pending.complete(2.0);
    await tester.pumpAndSettle();
    expect(tester.widget<OmiButton>(find.widgetWithText(OmiButton, 'High')).onPressed, isNotNull);
  });

  testWidgets('Offline Sync in Device Settings guides disconnected users to connect', (tester) async {
    final provider = _StubDeviceProvider(connected: false);
    addTearDown(provider.dispose);
    await tester.pumpWidget(_app(provider));

    final offlineSync = find.text('Offline Sync');
    await tester.scrollUntilVisible(offlineSync.hitTestable(), 150);
    await tester.tap(offlineSync);
    await tester.pumpAndSettle();

    expect(find.text('Connect your Omi to sync.'), findsOneWidget);
    expect(find.text('Offline Sync unavailable'), findsNothing);
  });

  testWidgets('Offline Sync in Device Settings offers verification for an unresolved connected CV1', (tester) async {
    final provider = _StubDeviceProvider(
      device: BtDevice(id: 'omi-1', name: 'Omi CV1', type: DeviceType.omi, rssi: -40),
    );
    addTearDown(provider.dispose);
    await tester.pumpWidget(_app(provider));

    final offlineSync = find.text('Offline Sync');
    await tester.scrollUntilVisible(offlineSync.hitTestable(), 150);
    await tester.tap(offlineSync);
    await tester.pumpAndSettle();

    expect(find.text("Can't check storage"), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
    expect(find.text('Offline Sync unavailable'), findsNothing);
  });

  testWidgets('double-tap action 1 uses mute and unmute terminology', (tester) async {
    final provider = _StubDeviceProvider();
    addTearDown(provider.dispose);

    await tester.pumpWidget(_app(provider));
    await tester.pump();

    expect(find.text('Mute / Unmute'), findsOneWidget);
    expect(find.text('Pause/Resume'), findsNothing);

    await tester.tap(find.text('Mute / Unmute'));
    await tester.pumpAndSettle();

    expect(find.text('Mute / Unmute'), findsNWidgets(2));
    expect(find.text('Pause/Resume Recording'), findsNothing);
  });

  testWidgets('selecting Ask Omi saves double-tap action 3 and shows that single tap is off', (tester) async {
    final provider = _StubDeviceProvider();
    addTearDown(provider.dispose);
    await tester.pumpWidget(_app(provider));
    await tester.pump();
    await tester.tap(find.text('Mute / Unmute'));
    await tester.pumpAndSettle();

    final ask = find.text('Ask Omi (single tap off)');
    await tester.tap(ask);
    await tester.pumpAndSettle();
    expect(SharedPreferencesUtil().doubleTapAction, 3);
    expect(SharedPreferencesUtil().pendantButtonMapping, PendantButtonMapping.doubleTapAskOnly);
    expect(ask, findsOneWidget);
    expect(find.text('Mute / Unmute'), findsNothing);
  });

  testWidgets('Find triggers one guarded request for a connected Omi', (tester) async {
    final findCompleter = Completer<bool>();
    final provider = _StubDeviceProvider(
      device: BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40),
      findCompleter: findCompleter,
    );
    addTearDown(provider.dispose);

    await tester.pumpWidget(_app(provider));
    await tester.pump();

    expect(find.text('Find'), findsOneWidget);

    await tester.tap(find.byKey(const Key('find_device_button')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('find_device_button')));
    await tester.pump();

    expect(provider.findCalls, 1);
    expect(find.byType(CircularProgressIndicator), findsOneWidget);

    findCompleter.complete(true);
    await tester.pumpAndSettle();

    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets('Find reports when the pendant cannot be reached', (tester) async {
    final provider = _StubDeviceProvider(
      device: BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40),
      findResult: false,
    );
    addTearDown(provider.dispose);

    await tester.pumpWidget(_app(provider));
    await tester.pump();
    await tester.tap(find.byKey(const Key('find_device_button')));
    await tester.pumpAndSettle();

    expect(provider.findCalls, 1);
    expect(find.text('An error occurred. Please try again.'), findsOneWidget);
  });

  testWidgets('Find clears its loading state when the provider throws', (tester) async {
    final findCompleter = Completer<bool>();
    final provider = _StubDeviceProvider(
      device: BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40),
      findCompleter: findCompleter,
    );
    addTearDown(provider.dispose);

    await tester.pumpWidget(_app(provider));
    await tester.pump();
    await tester.tap(find.byKey(const Key('find_device_button')));
    await tester.pump();

    findCompleter.completeError(StateError('find failed'));
    await tester.pumpAndSettle();

    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.text('An error occurred. Please try again.'), findsOneWidget);
  });

  testWidgets('Find times out a stalled provider request', (tester) async {
    final findCompleter = Completer<bool>();
    final provider = _StubDeviceProvider(
      device: BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40),
      findCompleter: findCompleter,
    );
    addTearDown(provider.dispose);

    await tester.pumpWidget(_app(provider));
    await tester.pump();
    await tester.tap(find.byKey(const Key('find_device_button')));
    await tester.pump();

    await tester.pump(const Duration(seconds: 30));
    await tester.pumpAndSettle();

    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.text('An error occurred. Please try again.'), findsOneWidget);

    findCompleter.complete(true);
  });

  // DeviceProvider.offersStableFirmwareRollback decides the rollback (device_provider_stable_rollback_test.dart);
  // Device Settings shows the row exactly when it says so.
  for (final offered in [true, false]) {
    testWidgets('Device Settings ${offered ? 'shows' : 'hides'} the stable firmware rollback row', (tester) async {
      final provider = _StubDeviceProvider(
        device: BtDevice(id: 'omi-1', name: 'Omi CV1', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.21'),
        offersRollback: offered,
      );
      addTearDown(provider.dispose);
      await tester.pumpWidget(_app(provider));
      await tester.pumpAndSettle();
      final row = find.text('Roll Back to Stable Firmware', skipOffstage: false);
      expect(row, offered ? findsOneWidget : findsNothing);
    });
  }

  testWidgets('renders Double Tap sheet with Ask Omi (single tap off) selected', (tester) async {
    await SharedPreferencesUtil().saveDoubleTapAction(3);
    final provider = _StubDeviceProvider(
      device: BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40),
    );
    addTearDown(provider.dispose);
    await pumpSheetOnShell(
      tester,
      (context) => unawaited(showDoubleTapActionSheet(context, current: 3)),
      background: const DeviceSettings(),
      providers: [ChangeNotifierProvider<DeviceProvider>.value(value: provider)],
    );
    expect(find.text('Ask Omi (single tap off)'), findsWidgets);
    await captureRenderFrame(tester, '001-mobile-ios-double-tap-ask-omi');
  });

  testWidgets('Single Tap Off saves, survives a Double Tap change, and keeps double tap', (tester) async {
    final provider = _StubDeviceProvider();
    addTearDown(provider.dispose);
    await tester.pumpWidget(_app(provider));
    await tester.pump();

    final row = find.byKey(const Key('single_tap_row'));
    await tester.tap(row);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Off'));
    await tester.pumpAndSettle();
    expect(
      SharedPreferencesUtil().pendantButtonMapping,
      const PendantButtonMapping(singleTap: PendantButtonAction.none, doubleTap: PendantButtonAction.muteUnmute),
    );
    expect(find.descendant(of: row, matching: find.text('Off')), findsOneWidget);

    await tester.tap(find.text('Mute / Unmute'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Star Ongoing Conversation'));
    await tester.pumpAndSettle();
    expect(
      SharedPreferencesUtil().pendantButtonMapping,
      const PendantButtonMapping(singleTap: PendantButtonAction.none, doubleTap: PendantButtonAction.starConversation),
    );
  });

  testWidgets('leaving the Ask Omi double tap preset turns single tap back on', (tester) async {
    await SharedPreferencesUtil().saveDoubleTapAction(3);
    final provider = _StubDeviceProvider();
    addTearDown(provider.dispose);
    await tester.pumpWidget(_app(provider));
    await tester.pump();
    expect(find.byKey(const Key('single_tap_row')), findsNothing);

    await tester.tap(find.text('Ask Omi (single tap off)'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('End & Process Conversation'));
    await tester.pumpAndSettle();
    expect(
      SharedPreferencesUtil().pendantButtonMapping,
      PendantButtonMapping.standard(doubleTap: PendantButtonAction.endConversation),
    );
    expect(find.byKey(const Key('single_tap_row')), findsOneWidget);
  });

  for (final sheet in [false, true]) {
    testWidgets('renders Single Tap ${sheet ? 'sheet' : 'row'}', (tester) async {
      await SharedPreferencesUtil().savePendantButtonMapping(const PendantButtonMapping(
        singleTap: PendantButtonAction.none,
        doubleTap: PendantButtonAction.muteUnmute,
      ));
      final provider = _StubDeviceProvider(
        device: BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40),
      );
      addTearDown(provider.dispose);
      await pumpSheetOnShell(
        tester,
        sheet
            ? (context) => unawaited(showSingleTapActionSheet(context, current: PendantButtonAction.none))
            : (context) {},
        background: const DeviceSettings(),
        providers: [ChangeNotifierProvider<DeviceProvider>.value(value: provider)],
      );
      expect(find.byKey(const Key('single_tap_row')), findsOneWidget);
      await captureRenderFrame(tester, sheet ? 'single-tap-sheet' : 'single-tap-settings');
    });
  }
}
