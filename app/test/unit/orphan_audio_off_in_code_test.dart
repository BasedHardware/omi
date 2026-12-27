import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/experiments/orphan_audio_reclaim.dart';
import 'package:omi/services/experiments/orphan_audio_recovery.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// The shipped flag cache and reload, without the PostHog SDK behind them.
class _Flags extends PostHogAnalyticsAdapter {
  _Flags(Future<Map<String, OmiFlag>?> Function() fetch) : super(apiKey: 'test', omiFlags: fetch);

  bool _ready = false;

  @override
  bool get isInitialized => _ready;

  @override
  Future<void> init() async => _ready = true;

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async {
    // The shipped account change, which drops the answers of the one before.
    if (identity != null) identify(userId: identity);
    return identity ?? 'anonymous';
  }

  @override
  void registerSuperProperties(Map<String, Object> properties) {}
}

typedef _Ledger = ({
  LocalWalSyncImpl sync,
  List<Map<String, Object?>> passes,
  List<Map<String, Object?>> reclaims,
  int Function() scans,
});

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const recovery = 'orphan_audio_recovery_off', reclaim = 'orphan_audio_reclaim_off';

  Map<String, OmiFlag> answer(Map<String, bool> flags) =>
      flags.map((key, enabled) => MapEntry(key, (enabled: enabled, variant: null, payloadJson: null)));

  Future<void> signIn(Future<Map<String, OmiFlag>?> Function() fetch) async {
    AnalyticsManager.configure(_Flags(fetch));
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity('owner-a');
    await pumpEventQueue();
    await AnalyticsManager().reloadFeatureFlags();
  }

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  for (final (name, fetch) in <(String, Future<Map<String, OmiFlag>?> Function())>[
    ('no answer', () async => null),
    ('no network', () async => throw const SocketException('offline')),
    ('no flags', () async => answer({})),
    ('both false', () async => answer({recovery: false, reclaim: false, 'orphan_audio_recovery_on': true})),
    ('both true', () async => answer({recovery: true, reclaim: true})),
  ]) {
    test('both are off whatever the server says: $name', () async {
      await signIn(fetch);
      expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
      expect(await OrphanAudioReclaimPolicy.isOff(), isTrue);
    });
  }

  test('both are off without an analytics adapter', () async {
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
    expect(await OrphanAudioReclaimPolicy.isOff(), isTrue);
  });

  group('the real passes, with a server that allows both', () {
    const now = 1794873600;
    const lost = 'audio_pendant_opus_fs320_16000_1_fs320_${now - 60}.bin';
    // Older than the reclaim age, so only the reclaim switch keeps it.
    const aged = 'audio_pendant_opus_fs320_16000_1_fs320_${now - 90 * 86400}.bin';
    late Directory dir;

    setUp(() async {
      dir = await Directory.systemTemp.createTemp('orphan-recovery-policy-');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (_) async => dir.path,
      );
      await WalFileManager.init();
      await signIn(() async => answer({recovery: false, reclaim: false}));
      // One indexed row of this account: recovery returns nothing on a phone whose owner it cannot tell.
      await File('${dir.path}/wals.json').writeAsString(jsonEncode({
        'wals': [
          {
            'file_path': 'existing.bin',
            'timer_start': now,
            'codec': 'opus_fs320',
            'storage': 'disk',
            'status': 'synced',
            'owner_uid': 'owner-a',
            'seconds': 1,
            'total_frames': 50,
          }
        ],
      }));
      final bytes = List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((v) => v).toList();
      for (final name in [lost, aged]) {
        final file = await File('${dir.path}/$name').writeAsBytes(bytes);
        final age = name == aged ? 90 * 86400 : 60;
        await file.setLastModified(DateTime.fromMillisecondsSinceEpoch((now - age) * 1000));
      }
    });

    tearDown(() async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        null,
      );
      await dir.delete(recursive: true);
    });

    /// No override of either switch: both are read as the app reads them.
    Future<_Ledger> ledger({int? freeBytes}) async {
      final passes = <Map<String, Object?>>[], reclaims = <Map<String, Object?>>[];
      var scans = 0;
      final sync = LocalWalSyncImpl(
        _Listener(),
        now: () => DateTime.fromMillisecondsSinceEpoch(now * 1000),
        orphanCensus: () {
          scans++;
          return captureRecordingCensus(
              documents: dir.path, memoryBuckets: {'active': []}, phoneSeconds: now, currentOwner: 'owner-a');
        },
        orphanForeground: () => true,
        freeDiskBytes: freeBytes == null ? null : () async => freeBytes,
        orphanTelemetry: passes.add,
        orphanReclaimTelemetry: reclaims.add,
      );
      sync.start();
      await sync.walReady;
      addTearDown(() async {
        await sync.stop();
        (await sync.indexWorkerForTesting)?.close();
      });
      return (sync: sync, passes: passes, reclaims: reclaims, scans: () => scans);
    }

    Map<String, List<int>> audio() => {
          for (final name in [lost, aged]) name: File('${dir.path}/$name').readAsBytesSync(),
        };

    test('leave every recording as it is and write no row', () async {
      final before = audio();
      final l = await ledger();
      final rows = l.sync.testWals.map((w) => w.filePath).toList();
      expect(await l.sync.recoverOrphanAudio(), isNull);
      await l.sync.reclaimOrphanAudio();

      expect(File('${dir.path}/$aged').existsSync(), isTrue, reason: 'erased by age');
      expect(l.passes.single['result'], 'kill_switch');
      expect(l.reclaims.single['result'], 'kill_switch');
      expect(l.scans(), 0);
      expect(audio(), before);
      expect(l.sync.testWals.map((w) => w.filePath), rows);
      expect(l.sync.testWals.where((w) => w.recoveredOrphan), isEmpty);
      expect(File('${dir.path}/orphan_audio_recovery_budget.json').existsSync(), isFalse);
      expect(Directory('${dir.path}/orphan_audio_reclaim').existsSync(), isFalse);
    });

    test('a recording older than the clean-up age stays when only the clean-up runs', () async {
      final before = audio();
      final l = await ledger();
      await l.sync.reclaimOrphanAudio();
      expect(File('${dir.path}/$aged').existsSync(), isTrue, reason: 'erased by age');
      expect(audio(), before);
      expect(l.reclaims.single['result'], 'kill_switch');
    });

    test('state left by the previous version starts nothing and stays as it was', () async {
      // Its budget with a reservation a killed pass never settled, and its wake long due.
      final budget = File('${dir.path}/orphan_audio_recovery_budget.json');
      await budget.writeAsString(jsonEncode({
        sha256.convert(utf8.encode('owner-a')).toString(): [
          {'at': now - 3600, 'count': 200}
        ],
      }));
      // A row that version already returned, beside its sound.
      const returned = 'audio_pendant_opus_fs320_16000_1_fs320_${now - 7200}.bin';
      await File('${dir.path}/$returned').writeAsBytes(File('${dir.path}/$lost').readAsBytesSync());
      final index = jsonDecode(File('${dir.path}/wals.json').readAsStringSync()) as Map;
      (index['wals'] as List).add({
        ...(index['wals'] as List).first as Map,
        'file_path': returned,
        'timer_start': now - 7200,
        'status': 'miss',
        'recovered_orphan': true,
      });
      await File('${dir.path}/wals.json').writeAsString(jsonEncode(index));
      SharedPreferences.setMockInitialValues({
        'uid': 'owner-a',
        'lastOrphanRecoveryWakeMs': (now - 7200) * 1000,
      });
      await SharedPreferencesUtil.init();
      final before = audio(), budgetBefore = budget.readAsStringSync();

      final l = await ledger();
      // The wake the app makes itself when it comes to the front.
      l.sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
      await pumpEventQueue(times: 200);
      expect(await l.sync.recoverOrphanAudio(), isNull);

      expect(l.passes, isNotEmpty);
      expect(l.passes.map((pass) => pass['result']).toSet(), {'kill_switch'});
      expect(l.reclaims.map((pass) => pass['result']).toSet(), {'kill_switch'});
      expect(l.scans(), 0);
      expect(audio(), before);
      expect(File('${dir.path}/$returned').existsSync(), isTrue);
      expect(budget.readAsStringSync(), budgetBefore);
      expect(l.sync.testWals.where((w) => w.recoveredOrphan).map((w) => w.filePath), [returned]);
      expect(l.sync.testWals.map((w) => w.filePath), isNot(contains(lost)));
    });

    test('clearing storage, low storage and leaving the account keep sound no row lists', () async {
      const listed = 'audio_pendant_opus_fs320_16000_1_fs320_${now - 7200}.bin';
      final listedFile = await File('${dir.path}/$listed').writeAsBytes(File('${dir.path}/$lost').readAsBytesSync());
      final index = jsonDecode(File('${dir.path}/wals.json').readAsStringSync()) as Map;
      (index['wals'] as List).add({
        ...(index['wals'] as List).first as Map,
        'file_path': listed,
        'timer_start': now - 7200,
        'status': 'miss',
      });
      await File('${dir.path}/wals.json').writeAsString(jsonEncode(index));
      SharedPreferences.setMockInitialValues({
        'uid': 'owner-a',
        'localAudioRetention': SharedPreferencesUtil.localAudioRecent,
      });
      await SharedPreferencesUtil.init();
      final before = audio();
      final l = await ledger(freeBytes: 1 << 20);

      await l.sync.applySyncedCopyRetention();
      expect(audio(), before, reason: 'age and low storage');
      // Everything Manage Storage can clear on the phone.
      await l.sync.deleteAllSyncedWals(includeUnconfirmed: true);
      await l.sync.deleteAllPendingWals();
      await l.sync.deleteAllCorruptedWals();
      expect(listedFile.existsSync(), isFalse, reason: 'the clear itself works');
      expect(audio(), before, reason: 'Manage Storage');

      l.sync.clearUserData();
      SharedPreferencesUtil().uid = 'owner-b';
      await l.sync.rehydrateForCurrentUser();
      await l.sync.applySyncedCopyRetention();
      expect(audio(), before, reason: 'sign-out and account switch');
      await l.sync.purgeAccountWals('owner-a');
      expect(audio(), before, reason: 'account deletion, for sound nothing ties to the account');
    });
  });
}
