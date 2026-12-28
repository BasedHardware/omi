import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/pages/conversations/widgets/offline_sync_storage_sheet.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';

import '../../integration_test/visual_audit/fakes.dart';
import '../helpers/render_shells.dart';

class _User extends ChangeNotifier implements UserProvider {
  _User(this.cloud);
  final bool? cloud;
  @override
  bool get privateCloudSyncKnown => cloud != null;
  @override
  bool get privateCloudSyncEnabled => cloud ?? false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Sync extends InertSyncProvider {
  _Sync({bool cache = false}) {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    allWals.add(Wal(
      timerStart: now - 7200,
      codec: BleAudioCodec.opus,
      seconds: 3600,
      storage: WalStorage.disk,
      status: WalStatus.synced,
      filePath: 'original.bin',
      ownerUid: 'owner',
      audioEvidence: WalAudioEvidence.serverAudio,
      syncedAt: now - 300,
      device: 'phone',
    ));
    if (cache) {
      allWals.add(Wal(
        timerStart: now - 300,
        codec: BleAudioCodec.opus,
        seconds: 120,
        storage: WalStorage.disk,
        status: WalStatus.synced,
        filePath: 'omi_playback/extra.bin',
        ownerUid: 'owner',
        playbackCopy: true,
        device: 'omi',
      ));
    }
  }

  final cleared = <StorageClearScope>[];
  @override
  final allWals = <Wal>[];
  @override
  List<Wal> get displaySortedWals => allWals;
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => filter == WalDisplayFilter.pending ? [] : allWals;
  @override
  Future<void> refreshWals() async {}
  @override
  bool get isLoadingWals => false;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  bool get isRingDownloading => false;
  @override
  int get readyRingSeconds => 0;
  @override
  String? get syncError => null;
  @override
  Wal? get failedWal => null;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(allWals, ownerUid: SharedPreferencesUtil().uid);
  @override
  Future<void> applySyncedCopyRetention() async => fail('a manual clear never changes automatic retention');
  @override
  Future<StorageClearOutcome> clearStorage(
    StorageClearScope scope, {
    String? firmwareVersion,
    void Function(StorageClearProgress progress)? onProgress,
    Duration settleTimeout = const Duration(seconds: 20),
  }) async {
    cleared.add(scope);
    final targets = storageClearTargets(allWals, scope, ownerUid: SharedPreferencesUtil().uid);
    allWals.removeWhere(targets.contains);
    notifyListeners();
    return verifyStorageClear(targets: targets, current: allWals, elapsed: Duration.zero, failed: false);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  const manage = Key('manage_storage');

  Future<_Sync> pump(WidgetTester tester, Map<String, Object> prefs,
      {bool classic = false, bool cache = false, String language = 'en', bool? cloud = false}) async {
    SharedPreferences.setMockInitialValues({'uid': 'owner', ...prefs});
    await SharedPreferencesUtil.init();
    tester.platformDispatcher.localesTestValue = [Locale(language)];
    addTearDown(tester.platformDispatcher.clearLocalesTestValue);
    final sync = _Sync(cache: cache);
    addTearDown(sync.dispose);
    await pumpRenderApp(
      tester,
      classic ? const SyncPage() : const AutoSyncPage(),
      platform: TargetPlatform.android,
      viewport: const Size(360, 800),
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<DeviceProvider>(create: (_) => AuditDeviceProvider()),
        ChangeNotifierProvider<UserProvider>(create: (_) => _User(cloud)),
      ],
    );
    await tester.ensureVisible(find.byKey(manage));
    await tester.pumpAndSettle();
    return sync;
  }

  Future<void> open(WidgetTester tester) async {
    await tester.tap(find.byKey(manage));
    await tester.pumpAndSettle();
    expect(find.byType(OfflineSyncStorageSheet), findsOneWidget);
    expect(find.byType(OmiAlertDialog), findsNothing);
  }

  void checkLabels(AppLocalizations l) {
    for (final label in [
      l.storeAudioOnPhone,
      l.localAudioKeepRecent,
      l.localAudioKeepAlways,
      l.localAudioKeepUntilDeleted,
      l.localAudioKeepDays(30),
      l.localAudioKeepRecentConfirmAction,
      l.autoRemoveSyncedCopiesTitle,
      l.storageUploadedSubtitle,
      l.storageFreeUpMessage,
    ]) {
      expect(find.text(label), findsNothing, reason: label);
    }
    for (final key in ['keep_audio_recent', 'keep_audio_current', 'keep_audio_always']) {
      expect(find.byKey(Key(key)), findsNothing);
    }
  }

  for (final (name, prefs) in <(String, Map<String, Object>)>[
    ('recent', {'localAudioRetention': 'recent'}),
    ('unlimited', {'unlimitedLocalStorageEnabled': true}),
    ('legacy on', {'autoRemoveSyncedCopies': true, 'autoRemoveSyncedCopiesDays': 30}),
    ('legacy off', {'autoRemoveSyncedCopies': false}),
  ]) {
    for (final classic in [false, true]) {
      testWidgets('Android $name, classic=$classic: real settings offer manual deletion without retention claims',
          (tester) async {
        final sync = await pump(tester, prefs, classic: classic);
        final l = AppLocalizations.of(tester.element(find.byKey(manage)));
        checkLabels(l);
        expect(find.text(l.manageStorage), findsOneWidget);
        await open(tester);
        checkLabels(l);
        expect(find.text(l.storageFreeUpSpace), findsNothing);
        expect(sync.cleared, isEmpty);
        await tester.tap(find.text(l.storageDeleteEverything));
        await tester.pumpAndSettle();
        expect(find.text(l.storageDeleteAllTitle(OmiDuration.compact(3600, l))), findsOneWidget);
        expect(find.text(l.thisCannotBeUndone), findsOneWidget);
        expect(find.text(l.storageNotUploadedWarning), findsNothing);
        await tester.tap(find.text(l.cancel));
        await tester.pumpAndSettle();
        expect(sync.cleared, isEmpty);
        expect(sync.allWals.single.filePath, 'original.bin');
        final stored = await SharedPreferences.getInstance();
        for (final entry in prefs.entries) {
          expect(stored.get(entry.key), entry.value);
        }
      });
    }
  }

  for (final language in ['en', 'ru', 'de']) {
    testWidgets('Android $language: only the confirmed playback copy is removed', (tester) async {
      final sync = await pump(tester, {'autoRemoveSyncedCopies': true}, cache: true, language: language);
      final l = AppLocalizations.of(tester.element(find.byKey(manage)));
      expect(l.localeName, language);
      checkLabels(l);
      await captureRenderFrame(tester, 'android-$language-1-settings', pixelRatio: 2);
      await open(tester);
      checkLabels(l);
      expect(find.text(OmiDuration.compact(120, l)), findsOneWidget);
      await captureRenderFrame(tester, 'android-$language-2-manage', pixelRatio: 2);
      await tester.tap(find.text(l.storageFreeUpSpace));
      await tester.pumpAndSettle();
      expect(sync.cleared, isEmpty);
      expect(find.text(l.storageFreeUpTitle(OmiDuration.compact(120, l))), findsOneWidget);
      expect(find.text(l.thisCannotBeUndone), findsOneWidget);
      await captureRenderFrame(tester, 'android-$language-3-confirm', pixelRatio: 2);
      await tester.tap(find.text(l.storageFreeUpSpace).last);
      await tester.pumpAndSettle();
      expect(sync.cleared, [StorageClearScope.uploaded]);
      expect(sync.allWals.single.filePath, 'original.bin');
      await open(tester);
      expect(find.text(l.storageFreeUpSpace), findsNothing);
      expect(find.text(l.storageDeleteEverything), findsOneWidget);
      await captureRenderFrame(tester, 'android-$language-4-original', pixelRatio: 2);
      await tester.tap(find.text(l.storageDeleteEverything));
      await tester.pumpAndSettle();
      await tester.tap(find.text(l.storageDeleteEverything).last);
      await tester.pumpAndSettle();
      expect(sync.cleared, [StorageClearScope.uploaded, StorageClearScope.all]);
      expect(sync.allWals, isEmpty);
    });
  }

  for (final language in ['en', 'ru']) {
    for (final cloud in <bool?>[true, false, null]) {
      testWidgets('Android $language cloud=$cloud: deletion warns about the action without claiming cloud loss',
          (tester) async {
        final sync = await pump(tester, {}, language: language, cloud: cloud);
        final l = AppLocalizations.of(tester.element(find.byKey(manage)));
        final original = sync.allWals.single;
        if (cloud == null) original.audioEvidence = null;
        Future<void> check(String key, String title, String warning) async {
          await open(tester);
          await tester.tap(find.text(key));
          await tester.pumpAndSettle();
          expect(find.text(title), findsOneWidget);
          expect(find.text(warning), findsOneWidget);
          expect(find.textContaining(l.storageNotUploadedWarning), findsNothing);
          expect(find.text(l.storageUploadedSubtitle), findsNothing);
          await tester.tap(find.text(l.cancel).hitTestable());
          await tester.pumpAndSettle();
          expect(sync.cleared, isEmpty);
          expect(sync.allWals, contains(original));
        }

        String duration(int s) => OmiDuration.compact(s, l);
        await check(l.storageDeleteEverything, l.storageDeleteAllTitle(duration(3600)), l.thisCannotBeUndone);
        sync.allWals.add(Wal(
          timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - 3600,
          codec: BleAudioCodec.opus,
          seconds: 300,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          filePath: 'waiting.bin',
          ownerUid: 'owner',
          device: 'phone',
        ));
        await check(l.storageDeleteFromPhone, l.storageDeletePhoneTitle(duration(300)), l.storageDeletePendingMessage);
        await check(l.storageDeleteEverything, l.storageDeleteAllTitle(duration(3900)),
            [l.thisCannotBeUndone, l.storageDeleteAllMessage(duration(300))].join('\n\n'));
        expect(sync.allWals.map((w) => w.filePath), ['original.bin', 'waiting.bin']);
      });
    }
  }

  testWidgets('a confirmation from the previous account cannot clear the next account', (tester) async {
    final sync = await pump(tester, {});
    final l = AppLocalizations.of(tester.element(find.byKey(manage)));
    await open(tester);
    await tester.tap(find.text(l.storageDeleteEverything));
    await tester.pumpAndSettle();
    SharedPreferencesUtil().uid = 'other';
    await tester.tap(find.text(l.storageDeleteEverything).last);
    await tester.pumpAndSettle();
    expect(sync.cleared, isEmpty);
    expect(sync.allWals.single.filePath, 'original.bin');
  });
}
