// Activity's recordings row opens Offline Sync for the signed-in owner's retryable phone file even
// while an unrelated recording waits on a disconnected wearable. Device-only work keeps the gate.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/pages/home/home_deep_links.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/notifications/full_phone_notice.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';

import '../helpers/home_fixture_env.dart';

final _cv1 = BtDevice(id: 'omi', name: 'Omi CV1', type: DeviceType.omi, rssi: -40);
const _row = Key('activity_attention_recordings');

class _Device extends ChangeNotifier implements DeviceProvider {
  _Device({this.connected = false});
  final bool connected;

  @override
  bool get havingNewFirmware => false;
  @override
  BtDevice? get connectedDevice => connected ? _cv1 : null;
  @override
  BtDevice? get pairedDevice => _cv1;
  @override
  bool get isConnected => connected;
  @override
  bool get supportsMultiFileSync => true;
  @override
  bool get supportsInteractiveTutorial => false;
  @override
  bool get isSyncStalled => false;
  @override
  Future<void> getDeviceInfo({bool forceRefresh = false}) async {}
  @override
  String get currentFirmwareVersion => '3.0.21';
  @override
  RingStatus? get ringStatus => null;
  @override
  OfflineStorageCapability get offlineStorageCapability => OfflineStorageCapability.supported;
  @override
  Future<void> refreshOfflineStorageCapability() async {}
  @override
  Future<void> refreshRingStorageStatus() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.allWals);

  @override
  List<Wal> allWals;

  void replace(List<Wal> wals) {
    allWals = wals;
    notifyListeners();
  }

  @override
  SyncState get syncState => const SyncState();
  @override
  int get missingWalsInSeconds => derivedWals.missing.fold(0, (sum, w) => sum + w.seconds);
  @override
  bool get canReviewPhoneRecordings => derivedWals.hasReviewCandidates;
  @override
  Future<void> refreshWals() async {}
  @override
  String? get syncError => null;
  @override
  Wal? get failedWal => null;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  bool get isRateLimited => false;
  @override
  bool get isSyncing => false;
  @override
  bool get isRingDownloading => false;
  @override
  int get readyRingSeconds => 0;
  @override
  bool get isLoadingWals => false;
  @override
  bool get syncCompleted => false;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(const []);
  @override
  List<Wal> get displaySortedWals => allWals;
  @override
  List<Wal> get retryableAttentionWals => derivedWals.retryable;
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User extends ChangeNotifier implements UserProvider {
  @override
  bool get privateCloudSyncEnabled => false;
  @override
  bool get privateCloudSyncKnown => true;
  @override
  bool get privateCloudSyncSaving => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Auth implements AuthTokenGateway {
  @override
  AuthUserSnapshot? currentUser;
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async => currentUser = null;
}

final _auth = _Auth();
var _start = 1766000000;

/// A phone file automatic upload gave up on: the failure Try Again resets.
Wal _phone({
  String owner = 'owner-a',
  bool phoneOnly = false,
  bool playback = false,
  bool hold = false,
}) =>
    Wal(
      timerStart: _start += 600,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'audio_$_start.bin',
      ownerUid: owner,
      retryCount: walMaxAutoRetries,
      holdForUser: hold,
      onDeviceOnly: phoneOnly,
      playbackCopy: playback,
    );

/// A recording still on the pendant, waiting for it to connect.
Wal _pendant({bool failed = false}) => Wal(
      timerStart: _start += 600,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'omi',
      retryCount: failed ? walMaxAutoRetries : 0,
    );

PendingWorkStore _store() => PendingWorkStore.instance = PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage(enabled: true, unseenCount: 0, items: [])),
    );

Future<void> _openActivity(WidgetTester tester, _Sync sync,
    {bool multi = true, bool connected = false, PendingWorkStore? store}) async {
  SharedPreferencesUtil().deviceSupportsMultiFileSync = multi;
  final pending = store ?? _store();
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<SyncProvider>.value(value: sync),
      ChangeNotifierProvider<DeviceProvider>.value(value: _Device(connected: connected)),
      ChangeNotifierProvider<UserProvider>.value(value: _User()),
    ],
    child: MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: ActivityLogPage(
        pendingWork: pending,
        probeDreamReport: () async => false,
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
      ),
    ),
  ));
  await tester.pumpAndSettle();
  expect(find.byKey(_row), findsOneWidget);
}

Future<void> _tapRow(WidgetTester tester) async {
  await tester.tap(find.byKey(_row));
  await tester.pumpAndSettle();
}

final _l = lookupAppLocalizations(const Locale('en'));

void _expectOpened(bool multi) {
  expect(find.byType(multi ? AutoSyncPage : SyncPage), findsOneWidget);
  expect(find.text(_l.connectDeviceForOfflineSync), findsNothing);
}

void _expectGated() {
  expect(find.byType(AutoSyncPage), findsNothing);
  expect(find.byType(SyncPage), findsNothing);
  expect(find.text(_l.connectDeviceForOfflineSync), findsOneWidget);
}

void main() {
  setUpAll(() {
    Env.init(HomeFixtureEnv());
    AuthService.installLocalHarnessTokenGateway(_auth);
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    _auth.currentUser = const AuthUserSnapshot(uid: 'owner-a');
    AuthService.instance.markAuthenticatedUser('owner-a');
  });

  for (final (count, title) in [(1, '1 recording needs attention'), (2, '2 recordings need attention')]) {
    testWidgets('Activity wraps $title at accessibility sizes', (tester) async {
      tester.view.physicalSize = const Size(393, 852);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      tester.platformDispatcher.textScaleFactorTestValue = 3.1;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await _openActivity(tester, _Sync(List.generate(count, (_) => _phone())));
      final text = tester.widget<Text>(find.descendant(of: find.byKey(_row), matching: find.text(title)));
      expect(text.maxLines, isNull);
      expect(text.overflow, isNot(TextOverflow.ellipsis));
      expect(tester.takeException(), isNull);
    });
  }

  for (final multi in [true, false]) {
    final layout = multi ? 'multi-file' : 'single-file';
    for (final phoneFirst in [true, false]) {
      testWidgets('$layout: a failed phone file opens Sync past a waiting pendant (phone first: $phoneFirst)',
          (tester) async {
        final phone = _phone();
        final pendant = _pendant();
        await _openActivity(tester, _Sync(phoneFirst ? [phone, pendant] : [pendant, phone]), multi: multi);
        await _tapRow(tester);
        _expectOpened(multi);
        expect(find.text(_l.tryAgain), findsWidgets);
      });
    }

    testWidgets('$layout: a failed phone file alone opens Sync', (tester) async {
      await _openActivity(tester, _Sync([_phone()]), multi: multi);
      await _tapRow(tester);
      _expectOpened(multi);
    });

    testWidgets('$layout: a connected pendant opens Sync with mixed work', (tester) async {
      await _openActivity(tester, _Sync([_pendant(), _phone()]), multi: multi, connected: true);
      await _tapRow(tester);
      _expectOpened(multi);
    });
  }

  for (final multi in [true, false]) {
    testWidgets('a full phone notice opens the recordings waiting on the phone (multi-file: $multi)', (tester) async {
      await _openActivity(tester, _Sync([_phone(), _pendant()]), multi: multi);
      final opened = await openHomeDeepLink(
        tester.element(find.byKey(_row)),
        HomeDeepLink.parse(FullPhoneNotice.payload['navigate_to']!)!,
        openSettings: () async {},
      );
      await tester.pumpAndSettle();
      expect(opened, isTrue);
      _expectOpened(multi);
    });
  }

  testWidgets('a failed pendant file alone keeps the connect gate', (tester) async {
    await _openActivity(tester, _Sync([_pendant(failed: true)]));
    await _tapRow(tester);
    _expectGated();
  });

  for (final (name, wal) in [
    ('another account\'s', () => _phone(owner: 'owner-b')),
    ('a held', () => _phone(hold: true)),
    ('a local-only', () => _phone(phoneOnly: true)),
    ('a playback copy', () => _phone(playback: true)),
  ]) {
    testWidgets('$name phone file does not skip the gate for a waiting pendant', (tester) async {
      await _openActivity(tester, _Sync([wal(), _pendant(failed: true)]));
      await _tapRow(tester);
      _expectGated();
    });
  }

  testWidgets('the owner is read at tap time: after a sign-out the row keeps the gate', (tester) async {
    await _openActivity(tester, _Sync([_phone(), _pendant()]));
    _auth.currentUser = null;
    AuthService.instance.handleAuthUserChanged(null);
    await tester.pump();
    await _tapRow(tester);
    _expectGated();
  });

  testWidgets('the file is read at tap time: a retry that cleared it keeps the gate', (tester) async {
    final phone = _phone();
    final sync = _Sync([phone, _pendant()]);
    await _openActivity(tester, sync);
    sync.replace([_pendant(failed: true)]);
    await tester.pump();
    await _tapRow(tester);
    _expectGated();
  });

  testWidgets('a double tap opens Sync once', (tester) async {
    await _openActivity(tester, _Sync([_phone(), _pendant()]));
    await tester.tap(find.byKey(_row));
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(find.byKey(_row), warnIfMissed: false);
    await tester.pumpAndSettle();
    expect(find.byType(AutoSyncPage), findsOneWidget);
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.byKey(_row), findsOneWidget);
  });
}
