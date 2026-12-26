// One yes sends exactly the recordings the question was about. Real SyncProvider and upload ledger.
import 'dart:convert';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/sync_confirmation.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

const _own = CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'k');
// The app's clock: in a widget test it stands still, so the real time would run ahead of it.
int _now() => clock.now().millisecondsSinceEpoch ~/ 1000;

class _Syncs {
  _Syncs(this.phone);
  final LocalWalSyncImpl phone;
  bool busy = false;
  Future<List<Wal>> getAllWals() => phone.getAllWals();
  Future<void> refreshWalsFromDevice({String? firmwareVersion}) async {}
  bool get isStorageSyncing => busy;
  bool get isSdCardSyncing => false;
  SyncLocalFilesResponse? get accumulatedResponse => null;
  void cancelSync() {}
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress}) => phone.syncAll();
  Future<SyncLocalFilesResponse?> syncWal({required Wal wal, IWalSyncProgressListener? progress}) =>
      phone.syncWal(wal: wal);
}

class _Service implements IWalService {
  _Service(this.syncs);
  final _Syncs syncs;
  @override
  void start() {}
  @override
  Future stop() async {}
  @override
  void subscribe(IWalServiceListener subscription, Object context) {}
  @override
  void unsubscribe(Object context) {}
  @override
  dynamic getSyncs() => syncs;
}

void main() {
  late Directory dir;
  late List<String> uploads;
  late LocalWalSyncImpl ledger;

  setUp(() async {
    dir = await custodyDirectory();
    await WalFileManager.init();
    uploads = [];
    ledger = LocalWalSyncImpl(CustodyListener(),
        freeDiskBytes: () async => 1 << 40,
        uploadGate: SyncUploadGate(
          limiter: SyncRateLimiter.instance,
          uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async {
            uploads.addAll(files.map((f) => f.uri.pathSegments.last));
            return UploadFilesResult.queued('job-${uploads.length}');
          },
          fairUseStatusLoader: () async => {'stage': 'none'},
        ));
  });
  tearDown(() => dir.delete(recursive: true));

  Future<Wal> rec(String name,
      {required int at, String device = 'omi', WalStorage? from, bool phoneOnly = false}) async {
    await File('${dir.path}/$name').writeAsBytes(List<int>.filled(64, 1));
    return Wal(
        timerStart: at,
        codec: BleAudioCodec.opus,
        seconds: 60,
        totalFrames: 3000,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        originalStorage: from,
        onDeviceOnly: phoneOnly,
        capturedOnDeviceOnly: phoneOnly,
        device: device,
        filePath: name,
        ownerUid: 'owner');
  }

  /// Starts the question; [runAsync] must not wait for its answer.
  Future<Future<bool> Function()> ask(WidgetTester tester, BuildContext context) async {
    late Future<bool> asked;
    await tester.runAsync(() async {
      asked = confirmSyncForCustomStt(context);
    });
    await tester.pumpAndSettle();
    return () async => (await tester.runAsync(() async => await asked))!;
  }

  /// The question a Sync asks, answered with [answer], then what the button does with it.
  Future<void> tapSync(WidgetTester tester, SyncProvider p, String? answer) async {
    late BuildContext context;
    await tester.pumpWidget(ChangeNotifierProvider<SyncProvider>.value(
        value: p,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Builder(builder: (c) {
              context = c;
              return const SizedBox();
            }))));
    final asked = await ask(tester, context);
    expect(find.text('Cancel'), answer == null ? findsNothing : findsOneWidget);
    if (answer != null) await tester.tap(find.text(answer));
    await tester.pumpAndSettle();
    if (await asked()) await tester.runAsync(p.syncWalsAfterConfirmation);
  }

  SyncProvider provider(_Syncs syncs, {bool background = false}) => SyncProvider(
      walService: _Service(syncs),
      startBackgroundSync: background,
      waitForWalReady: (_) async {},
      startRecovery: () async {},
      wakeTransfer: (_) async {});

  Future<SyncProvider> loaded(List<Wal> rows) async {
    ledger.testWals = rows;
    final p = provider(_Syncs(ledger));
    await p.initialized;
    await p.refreshWals();
    return p;
  }

  for (final (answer, sent) in [
    ('Cancel', ['omi.bin']),
    ('Sync', ['omi.bin', 'own.bin', 'phone.bin']),
  ]) {
    testWidgets('Omi selected, own-provider and phone-only sound waiting: $answer', (tester) async {
      late SyncProvider p;
      await tester.runAsync(() async {
        await SharedPreferencesUtil().saveCustomSttConfig(_own);
        final own = await rec('own.bin', at: _now());
        await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
        final phone = await rec('phone.bin', at: _now() - 7200, from: WalStorage.sdcard, phoneOnly: true);
        expect(phone.processing, WalProcessing.phoneDrain);
        p = await loaded([own, phone, await rec('omi.bin', at: _now() - 3600)]);
      });
      await tapSync(tester, p, answer);
      expect(uploads.toSet(), sent.toSet());
      final approved = (await tester.runAsync(ledger.getAllWals))!.where(OwnProviderHold.approved);
      expect(approved.map((w) => w.filePath), answer == 'Cancel' ? isEmpty : unorderedEquals(['own.bin', 'phone.bin']),
          reason: 'only what the question named');
    });
  }

  testWidgets('Omi selected, only phone-only pendant sound waiting: Sync asks, without naming a provider',
      (tester) async {
    late SyncProvider p;
    late Wal phone;
    await tester.runAsync(() async {
      phone = await rec('phone.bin', at: _now() - 7200, from: WalStorage.sdcard, phoneOnly: true);
      p = await loaded([phone]);
    });
    await tapSync(tester, p, 'Cancel');
    expect(uploads, isEmpty);
    expect(phone.onDeviceOnly, isTrue);

    final asked = await ask(tester, tester.element(find.byType(SizedBox).first));
    expect(find.textContaining('of recordings from this phone to Omi'), findsOneWidget);
    expect(find.textContaining('transcription provider'), findsNothing);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(await asked(), isFalse);

    await tapSync(tester, p, 'Sync');
    expect(uploads, ['phone.bin']);
  });

  testWidgets('"This phone" selected: the question does not speak of an own provider', (tester) async {
    late SyncProvider p;
    await tester.runAsync(() async {
      await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.onDeviceWhisper));
      p = await loaded([await rec('phone.bin', at: _now() - 60, from: WalStorage.sdcard, phoneOnly: true)]);
    });
    await tapSync(tester, p, 'Cancel');
    expect(uploads, isEmpty);
    final asked = await ask(tester, tester.element(find.byType(SizedBox).first));
    expect(find.textContaining('transcription provider'), findsNothing);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(await asked(), isFalse);
  });

  testWidgets('someone who always used Omi: Sync asks nothing and sends', (tester) async {
    late SyncProvider p;
    await tester.runAsync(() async => p = await loaded([await rec('omi.bin', at: _now() - 60)]));
    await tapSync(tester, p, null);
    expect(uploads, ['omi.bin']);
  });

  test('a yes for ONE recording while a sync runs does not send the others, also after a restart on Omi', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final tapped = await rec('tapped.bin', at: _now()), other = await rec('other.bin', at: _now(), device: 'other');
    ledger.testWals = [tapped, other];
    final syncs = _Syncs(ledger);
    final p = provider(syncs, background: true);
    await p.initialized;
    syncs.busy = true;
    OwnProviderHold.approve([tapped]);
    await p.syncWal(tapped);
    syncs.busy = false;
    await ledger.syncAll();
    expect(uploads, ['tapped.bin']);
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await SharedPreferencesUtil.init();
    await ledger.syncAll();
    expect(uploads, ['tapped.bin']);
    expect(OwnProviderHold.holds(other), isTrue);
  });

  test('a retry of one recording without a yes sends nothing; of one made with Omi, that one', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await rec('own.bin', at: _now());
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    final omi = await rec('omi.bin', at: _now() - 3600, device: 'other');
    final p = await loaded([own, omi]);
    await p.syncWal(own);
    expect(uploads, isEmpty);
    await p.syncWal(omi);
    expect(uploads, ['omi.bin']);
  });

  for (final saved in [true, false]) {
    test('recordings picked for the cloud are sent, and only those (saved: $saved)', () async {
      addTearDown(TranscriptionAllowanceCache.clear);
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      final at = _now();
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      TranscriptionAllowanceCache.replace(
          const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'support_credit', remainingSeconds: 3600),
          now: DateTime.now());
      Future<Wal> phone(String name) async =>
          await rec(name, at: at, device: name, from: WalStorage.sdcard, phoneOnly: true)
            ..ownProviderAt = at;
      final picked = await phone('picked.bin'), other = await phone('other.bin');
      var fails = !saved;
      if (fails) {
        ledger = LocalWalSyncImpl(CustodyListener(),
            freeDiskBytes: () async => 1 << 40,
            persistWals: (_) async {
              if (fails) throw const FileSystemException('full');
            });
      }
      ledger.testWals = [picked, other];
      final review = ledger.reviewPhoneRecordings([picked])!;
      expect(await ledger.confirmPhoneRecordings(review), saved);
      fails = false;
      expect((picked.onDeviceOnly, OwnProviderHold.holds(picked)), (!saved, !saved));
      expect((other.onDeviceOnly, OwnProviderHold.holds(other)), (true, true));
      await ledger.syncAll();
      expect(uploads, saved ? ['picked.bin'] : isEmpty);
    });
  }

  test('own provider selected: a yes for one recording does not send an older Omi recording either', () async {
    final omi = await rec('omi.bin', at: _now() - 3600);
    await ledger.addExternalWal(omi, admittedGeneration: ledger.sessionGeneration);
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final tapped = await rec('tapped.bin', at: _now());
    await ledger.addExternalWal(tapped, admittedGeneration: ledger.sessionGeneration);
    OwnProviderHold.approve([tapped]);
    await ledger.syncAll();
    expect(uploads, ['tapped.bin']);
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await ledger.syncAll();
    expect(uploads, ['tapped.bin', 'omi.bin'], reason: 'made with Omi, and Omi is selected again');
  });

  test('"This phone" selected: a yes for one recording does not send the others', () async {
    final omi = await rec('omi.bin', at: _now() - 3600);
    final tapped = await rec('tapped.bin', at: _now() - 7200);
    for (final wal in [omi, tapped]) {
      await ledger.addExternalWal(wal, admittedGeneration: ledger.sessionGeneration);
    }
    await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.onDeviceWhisper));
    OwnProviderHold.approve([tapped]);
    await ledger.syncAll();
    expect(uploads, ['tapped.bin']);
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await ledger.syncAll();
    expect(uploads, ['tapped.bin', 'omi.bin'], reason: 'made with Omi, and Omi is selected again');
  });

  test('"Use This Month\'s Minutes" sends only what it named', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    Future<Wal> kept(String name) async => await rec(name, at: _now(), device: name)
      ..onDeviceOnly = true
      ..keptForAllowance = true;
    final named = await kept('kept.bin'), later = await kept('later.bin');
    final other = await rec('other.bin', at: _now(), device: 'other');
    final p = await loaded([named, later, other]);
    OwnProviderHold.approve([named]);
    expect(await p.uploadPhoneKeptAudio(), 1);
    expect(uploads, ['kept.bin']);
    expect(later.onDeviceOnly, isTrue);
    expect(OwnProviderHold.holds(other), isTrue);
  });

  test('the approval is saved with the recording', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final yes = await rec('yes.bin', at: _now()), no = await rec('no.bin', at: _now(), device: 'other');
    for (final wal in [yes, no]) {
      await ledger.addExternalWal(wal, admittedGeneration: ledger.sessionGeneration);
    }
    final p = provider(_Syncs(ledger));
    await p.initialized;
    OwnProviderHold.approve([yes]);
    await p.saveSyncApprovals();
    final restarted = LocalWalSyncImpl(CustodyListener(), freeDiskBytes: () async => 1 << 40);
    await restarted.loadForOnDeviceWorker();
    final rows = {for (final w in await restarted.getAllWals()) w.filePath: w};
    expect(OwnProviderHold.holds(rows['yes.bin']!), isFalse);
    expect(OwnProviderHold.holds(rows['no.bin']!), isTrue);
  });

  test('the phone clock was ahead when the provider was chosen, then corrected', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'owner',
      'batchAudioDir': dir.path,
      'customSttConfig': jsonEncode({'provider': 'deepgramLive', 'api_key': 'k'}),
      OwnProviderPeriods.key: jsonEncode([
        [_now() + 86400, null]
      ]),
    });
    await SharedPreferencesUtil.init();
    final own = await rec('own.bin', at: _now());
    await ledger.addExternalWal(own, admittedGeneration: ledger.sessionGeneration);
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = 'owner';
    await ledger.syncAll();
    expect(uploads, isEmpty);
  });

  test('the phone clock was ahead when Omi was chosen again, then corrected: Omi sound must upload', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'owner',
      'batchAudioDir': dir.path,
      OwnProviderPeriods.key: jsonEncode([
        [_now() - 86400, _now() + 30 * 86400]
      ]),
    });
    await SharedPreferencesUtil.init();
    final omi = await rec('omi.bin', at: _now());
    await ledger.addExternalWal(omi, admittedGeneration: ledger.sessionGeneration);
    await ledger.syncAll();
    expect(uploads, ['omi.bin']);
  });

  test('account B neither sees, approves nor uploads what A recorded', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final a = await rec('a.bin', at: _now());
    await ledger.addExternalWal(a, admittedGeneration: ledger.sessionGeneration);
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = 'B';
    final b = LocalWalSyncImpl(CustodyListener(), freeDiskBytes: () async => 1 << 40);
    await b.loadForOnDeviceWorker();
    OwnProviderHold.approve(await b.getAllWals(), pendant: true);
    expect((await b.getAllWals()).where((w) => w.filePath == 'a.bin'), isEmpty);
    await SharedPreferencesUtil().clear(keep: kPreferencesKeptOnSignOut);
    SharedPreferencesUtil().uid = 'owner';
    expect(OwnProviderHold.holds(a), isTrue, reason: "B's approval is not A's");
  });

  test('the phone clock was ahead when the provider was chosen: the period is not lost when it ends', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'owner',
      'customSttConfig': jsonEncode({'provider': 'deepgramLive', 'api_key': 'k'}),
      OwnProviderPeriods.key: jsonEncode([
        [_now() + 86400, null]
      ]),
    });
    await SharedPreferencesUtil.init();
    final at = _now();
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    expect(OwnProviderPeriods.stamp(at, 60), greaterThan(0));
    await Future<void>.delayed(const Duration(seconds: 2));
    expect(OwnProviderPeriods.stamp(_now(), 60), 0);
  });
}
