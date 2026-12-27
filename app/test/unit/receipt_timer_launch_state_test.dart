import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/http/api/conversations.dart' show SyncReceiptBatch;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_reconciler.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  final coordinator = RecordingTransferCoordinator.instance;
  final reconciler = SyncReconciler.instance;
  late Directory dir;
  late List<String> work;
  late LocalWalSyncImpl phone;
  late DateTime now;
  late List<String> waits;
  late List<String> sent;
  var drainNewFile = false;

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    ReliabilityExperiments.overrideForTesting({});
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    now = DateTime(2026, 12, 25);
    SyncRateLimiter.instance.clockForTesting = () => now;
    dir = await Directory.systemTemp.createTemp('receipt_timer_launch_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
    await WalFileManager.init();
    work = [];
    waits = [];
    sent = [];
    drainNewFile = false;
    phone = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      persistWals: (_) async {},
      receiptWaitFetcher: (jobs, abort) async {
        waits.addAll(jobs);
        await abort;
        waits.add('cancelled');
        return const SyncReceiptBatch({}, {});
      },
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
          sent.addAll(files.map((file) => file.uri.pathSegments.last));
          return UploadFilesResult.queued('fresh-job');
        },
        fairUseStatusLoader: () async => {'stage': 'none'},
      ),
      jobStatusFetcher: (id) async {
        work.add('receipt');
        return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing'));
      },
    );
    phone.testWals = [
      Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.opus,
        seconds: 31,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: 'waiting.bin',
      )..jobId = 'waiting',
    ];
    coordinator.configure(
      reconcile: reconciler.poke,
      discover: () async => work.add('discover'),
      refreshPending: () async {},
      drain: () async {
        work.add('upload backlog');
        return const RecordingTransferDrainResult.skipped();
      },
      drainLiveCapture: () async {
        work.add('upload live');
        if (drainNewFile) await phone.syncLiveCaptureOnly();
        return const RecordingTransferDrainResult.skipped();
      },
      autoUploadEnabled: () => true,
      connectivityChanges: const Stream.empty(),
      initiallyConnected: true,
    );
  });

  tearDown(() async {
    reconciler.onBackground();
    reconciler.onForeground();
    await coordinator.waitUntilIdle();
    reconciler.dispose();
    coordinator.setForeground(true);
    coordinator.dispose();
    SyncRateLimiter.instance.clockForTesting = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    ReliabilityExperiments.overrideForTesting(null);
    debugDefaultTargetPlatformOverride = null;
    await dir.delete(recursive: true);
  });

  void launch(AppLifecycleState? state) {
    reconciler.onLaunch(state);
    reconciler.attach(phone, (_) async {});
  }

  /// Far enough on that every status read is due and the app admits another pass.
  void later() => now = now.add(const Duration(hours: 1));

  Future<List<String>> passFor(WakeTrigger trigger) async {
    later();
    work.clear();
    await coordinator.wake(trigger);
    return [...work];
  }

  test('iOS sends a new live file before opening, without a receipt timer or held request', () async {
    ReliabilityExperiments.overrideForTesting({'receipt_long_poll'});
    launch(null);
    await coordinator.wake(WakeTrigger.startup);
    expect(waits, isEmpty);
    expect(reconciler.timerArmed, isFalse);

    const path = 'fresh.bin';
    await File('${dir.path}/$path').writeAsBytes(List.filled(64, 1));
    final fresh = Wal(
      timerStart: now.millisecondsSinceEpoch ~/ 1000 - 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: path,
    );
    phone.testWals = [fresh];
    drainNewFile = true;
    await coordinator.wake(WakeTrigger.liveTailDurable);
    expect(sent, [path]);
    expect(fresh.jobId, 'fresh-job');
    expect(waits, isEmpty);
    expect(reconciler.timerArmed, isFalse);

    reconciler.onResumed();
    expect(reconciler.onAccountChecked(AppLifecycleState.inactive), isTrue);
    await coordinator.waitUntilIdle();
    expect(waits, ['fresh-job']);
    expect(reconciler.timerArmed, isTrue);
    reconciler.onBackground();
    await pumpEventQueue();
    expect(waits, ['fresh-job', 'cancelled']);
    expect(reconciler.onAccountChecked(AppLifecycleState.paused), isFalse);
    expect(reconciler.timerArmed, isFalse);
    expect(waits, ['fresh-job', 'cancelled']);
  });

  test('a pause during the first resume cannot rearm the timer', () async {
    launch(null);
    reconciler.onResumed();
    reconciler.onBackground();
    await pumpEventQueue();
    expect(reconciler.timerArmed, isFalse);
  });

  test('Android keeps the startup timer and receipt request with no lifecycle state', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    ReliabilityExperiments.overrideForTesting({'receipt_long_poll'});
    launch(null);
    await coordinator.wake(WakeTrigger.startup);
    expect(waits, ['waiting']);
    expect(reconciler.timerArmed, isTrue);
    reconciler.onBackground();
    await pumpEventQueue();
    expect(reconciler.timerArmed, isFalse);
    expect(waits, ['waiting', 'cancelled']);
  });

  // A background launch has no lifecycle state; one woken mid-transition can report the others.
  for (final state in [
    null,
    AppLifecycleState.inactive,
    AppLifecycleState.paused,
    AppLifecycleState.hidden,
    AppLifecycleState.detached
  ]) {
    test('a launch in the background (${state?.name}) keeps every transfer pass and leaves the timer off', () async {
      launch(AppLifecycleState.resumed);
      final open = {for (final trigger in WakeTrigger.values) trigger: await passFor(trigger)};

      launch(state);
      for (final trigger in WakeTrigger.values) {
        expect(await passFor(trigger), open[trigger], reason: trigger.name);
        expect(reconciler.timerArmed, isFalse, reason: trigger.name);
      }
      expect(coordinator.foregroundState.value, isTrue, reason: 'background upload limits do not start to apply');
      expect(open[WakeTrigger.deviceConnected], containsAll(['receipt', 'discover', 'upload backlog']));
      expect(open[WakeTrigger.liveTailDurable], containsAll(['receipt', 'upload live']));
    });
  }

  test('opening the app after a background launch checks at once and starts the timer', () async {
    launch(null);
    await coordinator.wake(WakeTrigger.startup);
    expect(reconciler.timerArmed, isFalse);

    later();
    work.clear();
    reconciler.onResumed();
    reconciler.onForeground();
    await coordinator.waitUntilIdle();
    expect(work, contains('receipt'));
    expect(reconciler.timerArmed, isTrue);
  });

  test('an open that never reaches the account check still starts the timer', () async {
    launch(null);
    await coordinator.wake(WakeTrigger.startup);
    reconciler.onResumed();
    await pumpEventQueue();
    expect(reconciler.timerArmed, isTrue);
  });

  test('a normal start runs the timer whether `resumed` came before or after launch', () async {
    launch(AppLifecycleState.resumed);
    await coordinator.wake(WakeTrigger.startup);
    expect(reconciler.timerArmed, isTrue);

    launch(AppLifecycleState.inactive);
    reconciler.onResumed();
    await coordinator.wake(WakeTrigger.startup);
    expect(reconciler.timerArmed, isTrue);
  });

  test('closing the app stops the timer until the account check of the next open', () async {
    launch(AppLifecycleState.resumed);
    await coordinator.wake(WakeTrigger.startup);
    reconciler.onBackground();
    expect(reconciler.timerArmed, isFalse);
    expect(coordinator.foregroundState.value, isFalse);
    await coordinator.wake(WakeTrigger.liveTailDurable);
    expect(reconciler.timerArmed, isFalse);

    reconciler.onResumed();
    await pumpEventQueue();
    expect(reconciler.timerArmed, isFalse);
    reconciler.onForeground();
    await coordinator.waitUntilIdle();
    expect(reconciler.timerArmed, isTrue);
  });

  for (final state in [AppLifecycleState.paused, AppLifecycleState.hidden, AppLifecycleState.detached]) {
    test('an account check that answers after the app was closed (${state.name}) does not count as an open', () async {
      launch(null);
      await coordinator.wake(WakeTrigger.startup);
      reconciler.onResumed();
      await pumpEventQueue();
      reconciler.onBackground();

      later();
      work.clear();
      expect(reconciler.onAccountChecked(state), isFalse);
      await pumpEventQueue();
      expect(work, isEmpty);
      expect(reconciler.timerArmed, isFalse);
      expect(coordinator.foregroundState.value, isFalse);

      // The next open checks the account again, and that answer counts.
      reconciler.onResumed();
      expect(reconciler.onAccountChecked(AppLifecycleState.resumed), isTrue);
      await coordinator.waitUntilIdle();
      expect(work, contains('receipt'));
      expect(reconciler.timerArmed, isTrue);
      expect(coordinator.foregroundState.value, isTrue);
    });
  }

  test('an account check that answers behind a system alert still counts as an open', () async {
    launch(null);
    await coordinator.wake(WakeTrigger.startup);
    reconciler.onResumed();
    later();
    expect(reconciler.onAccountChecked(AppLifecycleState.inactive), isTrue);
    await coordinator.waitUntilIdle();
    expect(reconciler.timerArmed, isTrue);
  });
}
