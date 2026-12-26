import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/experiments/orphan_audio_recovery.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/wait_for_condition.dart';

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

class _BrokenFlags extends _Flags {
  _BrokenFlags(super.fetch);

  @override
  bool currentAnswerAllows(String allow, {required String veto}) => throw StateError('unreadable');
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

  const on = OrphanAudioRecoveryPolicy.enabledFlag;
  const off = OrphanAudioRecoveryPolicy.killSwitchFlag;

  Map<String, OmiFlag> answer(Map<String, bool> flags) =>
      flags.map((key, enabled) => MapEntry(key, (enabled: enabled, variant: null, payloadJson: null)));

  late _Flags adapter;
  Future<void> signIn(Future<Map<String, OmiFlag>?> Function() fetch) async {
    AnalyticsManager.configure(adapter = _Flags(fetch));
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity('owner-a');
    await pumpEventQueue();
  }

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  test('off without an analytics adapter', () async {
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
  });

  test('off while the flags are not loaded', () async {
    await signIn(() async => answer({on: true}));
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
  });

  test('off when the flag request fails', () async {
    await signIn(() async => null);
    expect(await AnalyticsManager().reloadFeatureFlags(), isFalse);
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);

    AnalyticsManager.resetForTesting();
    await signIn(() async => throw const SocketException('offline'));
    expect(await AnalyticsManager().reloadFeatureFlags(), isFalse);
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
  });

  for (final (flags, isOff) in [
    (<String, bool>{}, true),
    ({off: false}, true),
    ({on: false}, true),
    ({on: true, off: true}, true),
    ({off: true}, true),
    ({on: true}, false),
    ({on: true, off: false}, false),
  ]) {
    test('loaded flags $flags read as ${isOff ? 'off' : 'on'}', () async {
      await signIn(() async => answer(flags));
      expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
      expect(await OrphanAudioRecoveryPolicy.isOff(), isOff);
    });
  }

  for (final (name, failure) in <(String, Future<Map<String, OmiFlag>?> Function())>[
    ('gives no answer', () async => null),
    ('throws', () async => throw const SocketException('offline')),
  ]) {
    test('a refresh that $name after a yes reads as off until the server allows it again', () async {
      var fetch = () async => answer({on: true}) as Map<String, OmiFlag>?;
      await signIn(() => fetch());
      final yes = fetch;
      await AnalyticsManager().reloadFeatureFlags();
      expect(await OrphanAudioRecoveryPolicy.isOff(), isFalse);
      fetch = failure;
      expect(await AnalyticsManager().reloadFeatureFlags(), isFalse);
      expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
      // Other flags keep their last answer.
      expect(await AnalyticsManager().isFeatureEnabled(on), isTrue);
      fetch = yes;
      expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
      expect(await OrphanAudioRecoveryPolicy.isOff(), isFalse);

      // The next launch, with the preferences of this one and no network.
      AnalyticsManager.resetForTesting();
      await signIn(() async => null);
      expect(await AnalyticsManager().reloadFeatureFlags(), isFalse);
      expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
    });
  }

  group('while a refresh is open', () {
    late List<Completer<Map<String, OmiFlag>?>> fetches;
    setUp(() async {
      fetches = [];
      var first = true;
      await signIn(() {
        if (first) {
          first = false;
          return Future.value(answer({on: true}));
        }
        return (fetches..add(Completer())).last.future;
      });
      await AnalyticsManager().reloadFeatureFlags();
      expect(await OrphanAudioRecoveryPolicy.isOff(), isFalse);
    });

    test('its answer in time counts', () async {
      final reload = AnalyticsManager().reloadFeatureFlags();
      final off = OrphanAudioRecoveryPolicy.isOff();
      fetches.single.complete(answer({on: true}));
      expect(await off, isFalse);
      expect(await reload, isTrue);
    });

    test('no answer in time is a no, and so is a yes after that', () async {
      final reload = AnalyticsManager().reloadFeatureFlags();
      expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
      expect(await reload, isFalse);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      fetches.single.complete(answer({on: true}));
      await pumpEventQueue();
      expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
    });

    for (final (name, newest) in <(String, Map<String, OmiFlag>?)>[
      ('a veto', answer({on: true, off: true})),
      ('no answer', null),
    ]) {
      test('$name to the newest one stands, whatever an older one says later', () async {
        final older = AnalyticsManager().reloadFeatureFlags(), newer = AnalyticsManager().reloadFeatureFlags();
        fetches.last.complete(newest);
        await newer;
        expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
        fetches.first.complete(answer({on: true}));
        await older;
        expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
      });
    }

    test('the newest answer stays when an older one comes later', () async {
      final older = AnalyticsManager().reloadFeatureFlags(), newer = AnalyticsManager().reloadFeatureFlags();
      fetches.last.complete(answer({on: true}));
      await newer;
      fetches.first.complete(answer({}));
      await older;
      expect(await AnalyticsManager().isFeatureEnabled(on), isTrue);
      expect(await OrphanAudioRecoveryPolicy.isOff(), isFalse);
    });

    test('an older yes does not count before the newest one has answered', () async {
      final older = AnalyticsManager().reloadFeatureFlags(), newer = AnalyticsManager().reloadFeatureFlags();
      fetches.first.complete(answer({on: true}));
      expect(await older, isTrue);
      final off = OrphanAudioRecoveryPolicy.isOff();
      fetches.last.complete(answer({}));
      expect(await newer, isTrue);
      expect(await off, isTrue);
    });

    for (final (name, change) in [
      ('another account', () => AnalyticsManager().bindIdentity('owner-b')),
      ('analytics switched off', () => adapter.disable()),
    ]) {
      test('$name ends its say', () async {
        final reload = AnalyticsManager().reloadFeatureFlags();
        change();
        await pumpEventQueue();
        fetches.single.complete(answer({on: true}));
        await reload;
        expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
      });
    }
  });

  test('switching analytics off ends a yes', () async {
    await signIn(() async => answer({on: true}));
    await AnalyticsManager().reloadFeatureFlags();
    adapter.disable();
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
  });

  test('an error while the switches are read is off', () async {
    AnalyticsManager.configure(_BrokenFlags(() async => answer({on: true})));
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity('owner-a');
    await pumpEventQueue();
    expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
  });

  test('an answer of the previous account does not carry over', () async {
    await signIn(() async => answer({on: true}));
    await AnalyticsManager().reloadFeatureFlags();
    expect(await OrphanAudioRecoveryPolicy.isOff(), isFalse);
    AnalyticsManager().bindIdentity('owner-b');
    await pumpEventQueue();
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
  });

  test('a value the analytics SDK kept is never asked for', () async {
    const channel = MethodChannel('posthog_flutter');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final calls = <String>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      return call.method.toLowerCase().contains('feature') ? true : null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    SharedPreferences.setMockInitialValues({'uid': 'owner-a', on: true, 'flutter.$on': true});
    await SharedPreferencesUtil.init();
    await signIn(() async => null);
    await AnalyticsManager().reloadFeatureFlags();
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
    expect(calls.where((method) => method.toLowerCase().contains('feature')), isEmpty);
  });

  test('a later answer without the key turns it off again', () async {
    var flags = {on: true};
    await signIn(() async => answer(flags));
    await AnalyticsManager().reloadFeatureFlags();
    expect(await OrphanAudioRecoveryPolicy.isOff(), isFalse);
    flags = {};
    await AnalyticsManager().reloadFeatureFlags();
    expect(await OrphanAudioRecoveryPolicy.isOff(), isTrue);
  });

  group('the real recovery pass', () {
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

    test('without flags leaves every recording as it is and writes no row', () async {
      final before = audio();
      final l = await ledger();
      final rows = l.sync.testWals.map((w) => w.filePath).toList();
      expect(await l.sync.recoverOrphanAudio(), isNull);
      await l.sync.reclaimOrphanAudio();

      expect(l.passes.single['result'], 'kill_switch');
      expect(l.reclaims.single['result'], 'kill_switch');
      expect(l.scans(), 0);
      expect(audio(), before);
      expect(l.sync.testWals.map((w) => w.filePath), rows);
      expect([...l.sync.testWals, ...l.sync.testForeignWals].where((w) => w.recoveredOrphan), isEmpty);
      expect(File('${dir.path}/orphan_audio_recovery_budget.json').existsSync(), isFalse);
      expect(Directory('${dir.path}/orphan_audio_reclaim').existsSync(), isFalse);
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
      await waitForCondition(() => l.reclaims.isNotEmpty, 'foreground recovery and reclaim to report');
      expect(await l.sync.recoverOrphanAudio(), isNull);

      expect(l.passes, isNotEmpty);
      expect(l.passes.map((pass) => pass['result']).toSet(), {'kill_switch'});
      expect(l.reclaims.map((pass) => pass['result']).toSet(), {'kill_switch'});
      expect(l.scans(), 0);
      expect(audio(), before);
      expect(File('${dir.path}/$returned').existsSync(), isTrue);
      expect(budget.readAsStringSync(), budgetBefore);
      expect(l.sync.testForeignWals.map((w) => w.filePath), [returned], reason: 'it waits for a proven owner');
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

    test('sound that waited while it was off is returned once the server allows it', () async {
      Map<String, OmiFlag>? flags;
      await signIn(() async => flags);
      final l = await ledger();
      expect(await l.sync.recoverOrphanAudio(), isNull);
      flags = answer({on: true});
      await AnalyticsManager().reloadFeatureFlags();
      expect(await l.sync.recoverOrphanAudio(), isNotNull);
      expect(l.passes.map((pass) => pass['result']), ['kill_switch', 'completed']);
      expect(l.sync.testForeignWals.where((w) => w.recoveredOrphan).map((w) => w.filePath), [lost]);
      expect(l.sync.testWals.where((w) => w.recoveredOrphan), isEmpty);
    });

    test('a failed refresh after a yes starts nothing', () async {
      Map<String, OmiFlag>? flags = answer({on: true});
      await signIn(() async => flags);
      await AnalyticsManager().reloadFeatureFlags();
      flags = null;
      await AnalyticsManager().reloadFeatureFlags();
      final l = await ledger();
      expect(await l.sync.recoverOrphanAudio(), isNull);
      expect(l.passes.single['result'], 'kill_switch');
      expect(l.scans(), 0);
      expect([...l.sync.testWals, ...l.sync.testForeignWals].where((w) => w.recoveredOrphan), isEmpty);
    });

    test('with the server allowing it returns the recording and still deletes nothing', () async {
      final before = audio();
      await signIn(() async => answer({on: true}));
      await AnalyticsManager().reloadFeatureFlags();
      final l = await ledger();
      final census = await l.sync.recoverOrphanAudio();
      await l.sync.reclaimOrphanAudio(reuseCensus: census);

      expect(l.passes.single['result'], 'completed');
      expect(l.reclaims.single['result'], 'kill_switch');
      expect(l.sync.testForeignWals.where((w) => w.recoveredOrphan).map((w) => w.filePath), [lost]);
      expect(l.sync.testWals.where((w) => w.recoveredOrphan), isEmpty);
      expect(audio(), before);
      final budget = File('${dir.path}/orphan_audio_recovery_budget.json').readAsStringSync();
      expect((jsonDecode(budget) as Map).values.single, [
        {'at': now, 'count': 1}
      ]);
    });
  });
}
