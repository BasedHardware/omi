import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/pendant_journal/store.dart';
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
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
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
  _Device(this.batteryLevel, {required bool firstChargePending})
      : settingsBatteryLevel = firstChargePending ? -1 : batteryLevel;

  final device = BtDevice(id: 'omi-evidence', name: 'Omi', type: DeviceType.omi, rssi: -40);
  @override
  BtDevice? get connectedDevice => device;
  @override
  BtDevice? pairedDevice;

  void pair() {
    pairedDevice = device;
    notifyListeners();
  }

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
  int settingsBatteryLevel;

  void publishBatteryLevel(int level) {
    batteryLevel = level;
    settingsBatteryLevel = level;
    notifyListeners();
  }

  @override
  bool get isCharging => false;
  @override
  bool get havingNewFirmware => false;
  @override
  String get latestStableFirmwareVersion => '';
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
  @override
  String? get liveCaptureSource => null;
  @override
  bool get isPaused => false;
  @override
  bool get havingRecordingDevice => false;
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

class _Sync extends ChangeNotifier implements SyncProvider {
  _Sync(this.wals);

  final List<Wal> wals;

  late final _views = WalDerivedViews(wals);
  @override
  WalDerivedViews get derivedWals {
    _views.refresh();
    return _views;
  }

  @override
  void dispose() {
    _views.dispose();
    super.dispose();
  }

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  bool get isPendantTransferActive => false;
  @override
  bool get uploadsFailing => false;
  @override
  int get readyRingSeconds => 0;
  @override
  bool get isRateLimited => false;
  @override
  int get missingWalsInSeconds => 0;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get uploadedWals => derivedWals.uploaded;
  @override
  List<Wal> get pendingSyncWals => derivedWals.syncing;
  @override
  List<Wal> get attentionWals => derivedWals.attention;
  @override
  List<Wal> get refusedWals => derivedWals.refused;
  @override
  List<Wal> get pendingWorkWals => derivedWals.pendingWork;
  @override
  int get needsAttentionWalsCount => attentionWals.length;
  @override
  int get terminallyFailedWalsCount => refusedWals.length;
  @override
  WalRefusalSummary get refusalSummary => derivedWals.refusalSummary();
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

class _SignOutAuth extends Fake implements AuthService {
  var uid = 'alpha';
  var cleared = false;
  @override
  String? get localSignOutOwner => uid;
  @override
  AuthSessionSnapshot? captureSessionSnapshot({String? expectedUid}) => null;
  @override
  bool Function() captureSignOutFence() {
    final captured = uid;
    return () => uid == captured;
  }

  @override
  Future<bool> signOutIfCurrent(bool Function() current, Future<void> Function() clear) async {
    if (!current()) return false;
    await clear();
    cleared = true;
    return true;
  }
}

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

  Future<_Device> pumpDevice(WidgetTester tester, {int batteryLevel = 72, bool firstChargePending = false}) async {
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
    final device = _Device(batteryLevel, firstChargePending: firstChargePending);
    final capture = _Capture();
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

  test('Upload first waits through bounded batches and keeps the account on a stalled or stale receipt', () async {
    var frames = 10;
    expect(
        await uploadBeforeSignOut(
            current: () => true,
            pending: () async => frames,
            upload: () async {
              frames -= 2;
            }),
        isTrue);
    frames = 4;
    expect(await uploadBeforeSignOut(current: () => true, pending: () async => frames, upload: () async {}), isFalse);
    var signedIn = true;
    expect(
        await uploadBeforeSignOut(
            current: () => signedIn,
            pending: () async => frames,
            upload: () async {
              frames = 0;
              signedIn = false;
            }),
        isFalse);
  });

  testWidgets('an expired owner can delete a partial recording only while the same owner remains', (tester) async {
    await pumpDevice(tester);
    final root = tester.element(find.byType(DeviceSettings));
    final locale = lookupAppLocalizations(const Locale('en'));
    final store = PendantJournalStore.open(':memory:');
    addTearDown(store.dispose);
    for (final owner in ['alpha', 'beta']) {
      final source = store.start((owner: owner, device: 'ab' * 32, epoch: 'cd' * 16, generation: 1));
      store.append(source, 9, 0, [0xf8, ...List.filled(20, 0)]);
      store.closeSource(source);
    }
    final auth = _SignOutAuth();
    final journal = PendantJournal.withStore(store);
    for (final switchOwners in [true, false]) {
      auth.uid = 'alpha';
      final done = confirmAndSignOut(root, authService: auth, pendantJournal: journal);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text(locale.signOutPartialAudio), findsOneWidget);
      expect(find.text(locale.signOutUploadFirst), findsNothing);
      if (!switchOwners) await writeFrame(tester, '003-mobile-ios-sign-out-partial');
      if (switchOwners) auth.uid = 'beta';
      await tester.tap(find.text(locale.delete).last);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      await done;
      expect(store.pendingFrames('alpha'), switchOwners ? 1 : 0);
      expect(store.pendingFrames('beta'), 1);
      expect(auth.cleared, !switchOwners);
    }
  });

  testWidgets('journal settings and pending sign-out actions', (tester) async {
    final device = await pumpDevice(tester);
    device.pair();
    await tester.pump();
    final locale = lookupAppLocalizations(const Locale('en'));
    final alerts = find.byKey(const Key('sync_health_alerts_toggle'));
    await tester.scrollUntilVisible(alerts, 200);
    await Scrollable.ensureVisible(tester.element(alerts), alignment: 0.6);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text(locale.autoSync), findsNothing);
    expect(alerts.hitTestable(), findsOneWidget);
    await writeFrame(tester, '001-mobile-ios-device-sync-settings');
    final root = tester.element(find.byType(DeviceSettings));
    for (final option in [
      (locale.signOutUploadFirst, JournalSignOutChoice.upload),
      (locale.signOutKeepAudio, JournalSignOutChoice.keep),
      (locale.delete, JournalSignOutChoice.delete),
      (locale.cancel, null),
    ]) {
      final result = showJournalSignOutPrompt(root, 8);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text(locale.signOutJournalPending(8)), findsOneWidget);
      if (option.$2 == JournalSignOutChoice.upload) await writeFrame(tester, '002-mobile-ios-sign-out-pending');
      await tester.tap(find.text(option.$1).last);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(await result, option.$2);
    }
  });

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
