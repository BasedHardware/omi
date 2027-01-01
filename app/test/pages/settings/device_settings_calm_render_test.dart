import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

import '../../helpers/sfpro_font_fixtures.dart';

// Device Settings stays calm: routine BLE drops are not listed on the page (the WAL keeps
// recording through them; the raw history lives in Diagnostics and its Send to support bundle),
// and uploads awaiting server acceptance are handled through Offline Sync. The layout assertions run
// everywhere; with --dart-define=DEVICE_SETTINGS_RENDER_OUTPUT=<dir> the PNG used as PR evidence is
// written there too. All data is synthetic.

const _output = String.fromEnvironment('DEVICE_SETTINGS_RENDER_OUTPUT');
const _frame = Key('device_settings_frame');

class _TestConnectivityPlatform extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.wifi];

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

class _Device extends ChangeNotifier implements DeviceProvider {
  _Device(this.batteryLevel, {required bool firstChargePending, String? firmwareRevision})
      : settingsBatteryLevel = firstChargePending ? -1 : batteryLevel,
        device = BtDevice(
          id: 'omi-evidence',
          name: 'Omi',
          type: DeviceType.omi,
          rssi: -40,
          firmwareRevision: firmwareRevision,
        );

  final BtDevice device;
  @override
  bool get supportsInteractiveTutorial => true;

  @override
  BtDevice? get connectedDevice => device;
  @override
  BtDevice? get pairedDevice => null; // No BLE feature discovery in a hermetic test.
  @override
  bool get isConnected => true;
  @override
  bool get isSyncStalled => false;
  @override
  bool get isConnecting => false;
  @override
  int batteryLevel;

  @override
  int get displayBatteryLevel => batteryReadingStuck ? -1 : batteryLevel;

  @override
  bool batteryReadingStuck = false;
  @override
  bool awaitingFirstBatteryReading = false;
  @override
  int settingsBatteryLevel;

  void publishBatteryLevel(int level) {
    batteryLevel = level;
    settingsBatteryLevel = level;
    notifyListeners();
  }

  @override
  bool isCharging = false;
  @override
  bool get havingNewFirmware => false;
  @override
  String get latestStableFirmwareVersion => '';
  @override
  bool get offersStableFirmwareRollback => false;
  @override
  Future<void> getDeviceInfo({bool forceRefresh = false}) async {}
  @override
  void markDisconnectIntentional(String deviceId) {}
  @override
  void setIsConnected(bool value) {}
  @override
  Future<void> setConnectedDevice(BtDevice? device) async {}
  @override
  void updateConnectingStatus(bool value) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  bool get pendantCaptureActionRequired => false;
  @override
  bool get pendantCaptureVerified => true;
  @override
  bool get pendantReconnectInFlight => false;
  @override
  BtDevice? get recordingDevice => null;
  @override
  double get bleReceiveRateKbps => 0;
  @override
  double get wsSendRateKbps => 0;
  _Capture({this.pausePending = false, this.resumePending = false});

  /// The reader paused the pendant, which has not confirmed it.
  @override
  final bool pausePending;

  /// And then resumed it, which is not confirmed either.
  @override
  final bool resumePending;
  @override
  String? get liveCaptureSource => pausePending ? 'omi' : null;
  @override
  bool get isPaused => pausePending;
  @override
  bool get isCallActive => false;
  @override
  bool get havingRecordingDevice => pausePending;
  @override
  List<TranscriptSegment> get segments => const [];
  @override
  DateTime? get liveCaptureStartedAt => null;
  @override
  void addMetricsListener() {}
  @override
  void removeMetricsListener() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals);

  final List<Wal> wals;

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  bool get isRateLimited => false;
  @override
  int get missingWalsInSeconds => 0;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => [...wals]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// An upload the server took but never turned into a conversation: past its pending window, so
/// Device Settings shows the stalled-upload row. The audio stays on the phone.
Wal _stalledUpload() => Wal(
      timerStart: DateTime.now().subtract(const Duration(days: 40)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: 3600,
      status: WalStatus.uploaded,
      uploadedAt: 0,
      storage: WalStorage.disk,
      device: 'pendant',
    );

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

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Future<void> writeFrame(WidgetTester tester, String name) async {
    expect(tester.takeException(), isNull);
    debugDefaultTargetPlatformOverride = null;
    if (_output.isEmpty) return;
    await tester.runAsync(() async {
      for (final element in find.byType(Image).evaluate()) {
        await precacheImage((element.widget as Image).image, element);
      }
    });
    await tester.pump();
    await tester.runAsync(() async {
      final render = tester.renderObject<RenderRepaintBoundary>(find.byKey(_frame));
      final image = await render.toImage(pixelRatio: 3);
      final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
      await Directory(_output).create(recursive: true);
      await File('$_output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
    });
  }

  Future<_Device> pumpDevice(WidgetTester tester,
      {int batteryLevel = 72,
      bool firstChargePending = false,
      String? firmwareRevision,
      bool pausePending = false,
      bool resumePending = false}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.light);
    final theme = buildOmiTheme(brightness: Brightness.light);

    final store = PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
    );
    final device = _Device(batteryLevel, firstChargePending: firstChargePending, firmwareRevision: firmwareRevision);
    final capture = _Capture(pausePending: pausePending, resumePending: resumePending);
    final sync = _Sync([_stalledUpload()]);
    final conversations = ConversationProvider(isSignedIn: () => false);
    final home = HomeProvider();
    for (final d in [
      store.dispose,
      device.dispose,
      capture.dispose,
      sync.dispose,
      conversations.dispose,
      home.dispose
    ]) {
      addTearDown(d);
    }
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<DeviceProvider>.value(value: device),
        ChangeNotifierProvider<CaptureProvider>.value(value: capture),
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
        ChangeNotifierProvider<HomeProvider>.value(value: home),
      ],
      child: RepaintBoundary(
        key: _frame,
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          // AppBar supplies a non-inheriting style; pin the loaded fixture font.
          theme: theme.copyWith(
              appBarTheme: theme.appBarTheme.copyWith(
            titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'Roboto'),
          )),
          home: DeviceSettings(pendingWork: store),
        ),
      ),
    ));
    await tester.pump(const Duration(milliseconds: 120));
    return device;
  }

  testWidgets('Device Settings omits routine disconnects and the stalled upload card', (tester) async {
    await pumpDevice(tester);
    final en = lookupAppLocalizations(const Locale('en'));
    expect(find.text('Recently'), findsNothing, reason: 'routine BLE drops are not a device-page section');
    expect(find.textContaining('Disconnected for'), findsNothing);
    expect(find.text(en.deviceUploadsWaitingOnServer), findsNothing);
    expect(find.text(en.deviceUploadsWaitingOnServerSubtitle), findsNothing);
    expect(find.text(en.transcriptionUnavailable), findsNothing);
    await writeFrame(tester, '002-mobile-ios-device-settings-after');

    final offlineSync = find.byWidgetPredicate((widget) => widget is OmiSettingsRow && widget.title == en.offlineSync);
    await tester.scrollUntilVisible(offlineSync, 200);
    await Scrollable.ensureVisible(tester.element(offlineSync), alignment: 0.5);
    await tester.pump();
    expect(tester.widget<OmiSettingsRow>(offlineSync.hitTestable()).onTap, isNotNull);
  });

  testWidgets('Device Settings shows a dash until the first-charge check returns a reading', (tester) async {
    final device = await pumpDevice(tester, batteryLevel: 3, firstChargePending: true);
    final battery = find.byKey(const Key('device_stat_battery'));
    final dash = find.descendant(of: battery, matching: find.text('—'));
    final semantics = tester.ensureSemantics();
    try {
      expect(dash, findsOneWidget);
      expect(tester.getSemantics(battery).label, startsWith('Battery, Unknown'));
      expect(find.text('3%'), findsNothing);
      expect(find.text('Try Again'), findsNothing);
      await writeFrame(tester, '003-mobile-ios-battery-checking');
      device.publishBatteryLevel(0);
      await tester.pump();
      expect(dash, findsNothing);
      expect(find.text('0%'), findsOneWidget);
      expect(find.text('Try Again'), findsNothing);
    } finally {
      semantics.dispose();
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('Device Settings does not say Paused before the device confirms it', (tester) async {
    try {
      await pumpDevice(tester, pausePending: true);
      expect(tester.widget<Text>(find.byKey(const Key('device_status_label'))).data, 'Still recording · Connected');
      expect(find.textContaining('Paused'), findsNothing);
      await writeFrame(tester, '005-mobile-ios-device-pause-pending');
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('Device Settings says neither Paused nor recording before the device confirms a Resume', (tester) async {
    try {
      await pumpDevice(tester, pausePending: true, resumePending: true);
      expect(tester.widget<Text>(find.byKey(const Key('device_status_label'))).data, 'Waiting for device… · Connected');
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('Device Settings hides a stuck near-empty reading and suggests a restart', (tester) async {
    final device = await pumpDevice(tester, batteryLevel: 1);
    device
      ..batteryReadingStuck = true
      ..settingsBatteryLevel = -1;
    device.notifyListeners();
    await tester.pump();
    final en = lookupAppLocalizations(const Locale('en'));
    final battery = find.byKey(const Key('device_stat_battery'));
    try {
      expect(find.descendant(of: battery, matching: find.text('—')), findsOneWidget);
      expect(find.descendant(of: battery, matching: find.text(en.batteryRestartToRefresh)), findsOneWidget);
      expect(find.text('1%'), findsNothing);
      await writeFrame(tester, '004-mobile-ios-battery-stuck');
      device
        ..batteryReadingStuck = false
        ..publishBatteryLevel(96);
      await tester.pump();
      expect(find.text('96%'), findsOneWidget);
      expect(find.text(en.batteryRestartToRefresh), findsNothing);
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('Device Settings explains first-charge battery wait and opens timing sheet on tap', (tester) async {
    final device = await pumpDevice(tester, batteryLevel: 1, firstChargePending: true);
    device
      ..awaitingFirstBatteryReading = true
      ..settingsBatteryLevel = -1;
    device.notifyListeners();
    await tester.pump();
    final en = lookupAppLocalizations(const Locale('en'));
    final battery = find.byKey(const Key('device_stat_battery'));
    try {
      expect(find.descendant(of: battery, matching: find.text('—')), findsNothing);
      expect(find.descendant(of: battery, matching: find.text(en.batteryAfterFirstCharge)), findsOneWidget);
      expect(find.text(en.batteryRestartToRefresh), findsNothing);
      await writeFrame(tester, '006-mobile-ios-battery-first-charge');
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;

      // Charging state switches the inline caption to the charging estimate.
      device.isCharging = true;
      device.notifyListeners();
      await tester.pump();
      expect(find.descendant(of: battery, matching: find.text(en.batteryChargingFirstReading)), findsOneWidget);
      await writeFrame(tester, '007-mobile-ios-battery-first-charge-charging');
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;

      // Tapping opens the explanation sheet with reliable-reading and full-charge times.
      await tester.tap(battery);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text(en.batteryFirstChargeSheetTitle), findsOneWidget);
      expect(find.text(en.batteryFirstChargeReliableValue), findsOneWidget);
      expect(find.text(en.batteryFirstChargeFullValue), findsOneWidget);
      expect(find.byKey(const Key('first_charge_battery_unplug_tip')), findsNothing);
      await writeFrame(tester, '008-mobile-ios-battery-first-charge-sheet');
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;

      await tester.tap(find.text(en.gotIt));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text(en.batteryFirstChargeSheetTitle), findsNothing);

      // Returning user charging while low keeps plain Charging and no sheet tap.
      device.awaitingFirstBatteryReading = false;
      device.notifyListeners();
      await tester.pump();
      expect(find.descendant(of: battery, matching: find.text(en.charging)), findsOneWidget);
      expect(find.descendant(of: battery, matching: find.text(en.batteryChargingFirstReading)), findsNothing);
      await tester.tap(battery);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text(en.batteryFirstChargeSheetTitle), findsNothing);
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('First-charge sheet includes the unplug tip on freeze-on-dock firmware (3.0.26)', (tester) async {
    final device = await pumpDevice(tester, batteryLevel: 1, firstChargePending: true, firmwareRevision: '3.0.26');
    device
      ..awaitingFirstBatteryReading = true
      ..isCharging = true
      ..settingsBatteryLevel = -1;
    device.notifyListeners();
    await tester.pump();
    final en = lookupAppLocalizations(const Locale('en'));
    try {
      await tester.tap(find.byKey(const Key('device_stat_battery')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(const Key('first_charge_battery_unplug_tip')), findsOneWidget);
      expect(find.text(en.batteryFirstChargeUnplugTip), findsOneWidget);
      await writeFrame(tester, '009-mobile-ios-battery-first-charge-sheet-3026');
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('Forget Device also removes the pendant from the saved devices list', (tester) async {
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final unmanaged = <Object?>[];
    for (final method in ['configureSavedReconnect', 'unmanageDevice']) {
      final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
      messenger.setMockMessageHandler(channel, (message) async {
        final args = BleHostApi.pigeonChannelCodec.decodeMessage(message) as List<Object?>;
        if (method == 'unmanageDevice') unmanaged.add(args.first);
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]);
      });
      addTearDown(() => messenger.setMockMessageHandler(channel, null));
    }
    ConnectivityPlatform.instance = _TestConnectivityPlatform();
    try {
      await ServiceManager.init();
    } catch (_) {}
    final other = BtDevice(id: 'omi-other', name: 'Omi', type: DeviceType.omi, rssi: -50);
    await SharedPreferencesUtil().btDeviceSet(other);
    await SharedPreferencesUtil()
        .btDeviceSet(BtDevice(id: 'omi-evidence', name: 'Omi', type: DeviceType.omi, rssi: -40));

    await pumpDevice(tester);
    final en = lookupAppLocalizations(const Locale('en'));
    try {
      final forget = find.byKey(const Key('forget_device_button'));
      await tester.scrollUntilVisible(forget, 200);
      await Scrollable.ensureVisible(tester.element(forget), alignment: 0.5);
      await tester.pump();
      await tester.tap(forget);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.tap(
        find.descendant(of: find.byType(OmiAlertDialog), matching: find.text(en.forgetDevice)),
      );
      for (var i = 0; i < 10; i++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 10)));
        await tester.pump(const Duration(milliseconds: 100));
      }

      expect(SharedPreferencesUtil().btDevice.id, isEmpty);
      expect(SharedPreferencesUtil().btDevices.map((d) => d.id), ['omi-other'],
          reason: 'the pairing screen lists every saved device, so a forgotten one must leave the list');
      expect(unmanaged, contains('omi-evidence'));
      // Let the confirmation toast finish.
      await tester.pump(const Duration(seconds: 6));
    } finally {
      // Stops the connectivity service's periodic reachability probe before the pending-timer check.
      ConnectivityService().dispose();
      debugDefaultTargetPlatformOverride = null;
    }
  });
}
