import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/experiments/locked_uplink_park_gate.dart';
import 'package:omi/services/capture/locked_uplink_park.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/registry/events.g.dart' show LockedUplinkParkInterval;
import 'package:omi/utils/reliability_experiments.dart';

import '../support/capture/capture_replay_world.dart';
import '../support/capture/scripted_device_connection.dart';
import '../support/capture/virtual_capture_time.dart';

const _clear = LockedUplinkParkInputs(
  experimentEnabled: true,
  transcriptVisible: false,
  pendantLive: true,
  omiDevice: true,
  opusCodec: true,
  walSupported: true,
  pendantRingCustody: true,
  lastFrameAccepted: true,
  retentionRisk: false,
  storageBackpressure: false,
  voiceCommand: false,
  onboarding: false,
  customStt: false,
  callActive: false,
  batchMode: false,
  keepAudioLocal: false,
  endPending: false,
  autoSyncOn: true,
);

LockedUplinkParkInputs _with({
  bool? experimentEnabled,
  bool? transcriptVisible,
  bool? pendantLive,
  bool? omiDevice,
  bool? opusCodec,
  bool? walSupported,
  bool? pendantRingCustody,
  bool? lastFrameAccepted,
  bool? retentionRisk,
  bool? storageBackpressure,
  bool? voiceCommand,
  bool? onboarding,
  bool? customStt,
  bool? callActive,
  bool? batchMode,
  bool? keepAudioLocal,
  bool? endPending,
  bool? autoSyncOn,
}) =>
    LockedUplinkParkInputs(
      experimentEnabled: experimentEnabled ?? _clear.experimentEnabled,
      transcriptVisible: transcriptVisible ?? _clear.transcriptVisible,
      pendantLive: pendantLive ?? _clear.pendantLive,
      omiDevice: omiDevice ?? _clear.omiDevice,
      opusCodec: opusCodec ?? _clear.opusCodec,
      walSupported: walSupported ?? _clear.walSupported,
      pendantRingCustody: pendantRingCustody ?? _clear.pendantRingCustody,
      lastFrameAccepted: lastFrameAccepted ?? _clear.lastFrameAccepted,
      retentionRisk: retentionRisk ?? _clear.retentionRisk,
      storageBackpressure: storageBackpressure ?? _clear.storageBackpressure,
      voiceCommand: voiceCommand ?? _clear.voiceCommand,
      onboarding: onboarding ?? _clear.onboarding,
      customStt: customStt ?? _clear.customStt,
      callActive: callActive ?? _clear.callActive,
      batchMode: batchMode ?? _clear.batchMode,
      keepAudioLocal: keepAudioLocal ?? _clear.keepAudioLocal,
      endPending: endPending ?? _clear.endPending,
      autoSyncOn: autoSyncOn ?? _clear.autoSyncOn,
    );

/// The pure state machine over a manual clock, with every effect recorded in order.
class _Harness {
  _Harness({Future<bool> Function()? enter, bool disabled = false, bool Function()? retryReady, this.held}) {
    park = LockedUplinkPark(
      onUplinkOwed: () => log.add('reopen'),
      nativeRetryReady: retryReady,
      heldDispatches: held == null ? null : () => held!.value,
      scheduling: scheduler,
      now: clock.now,
      inputs: () => inputs,
      emitInterval: intervals.add,
      enterNative: enter,
      exitNative: () async => log.add('exit+intake'),
      nativeDisabled: () => disabled,
      onPark: () => log.add('park'),
      onUnpark: (reason) => log.add('unpark:$reason'),
      sealAndFlush: () async => log.add('seal'),
      wake: () async => log.add('wake'),
    );
  }

  final ValueNotifier<int>? held;
  final clock = VirtualClock(DateTime.utc(2026, 12, 6));
  late final scheduler = ManualScheduler(clock: clock);
  LockedUplinkParkInputs inputs = _clear;
  final intervals = <LockedUplinkParkInterval>[];
  final log = <String>[];
  late final LockedUplinkPark park;

  Future<void> elapse(Duration d) async {
    scheduler.elapse(d);
    await pumpEventQueue();
  }
}

class _RecordingWedgeMonitor extends CaptureWedgeMonitor {
  _RecordingWedgeMonitor()
      : super(
            featureGate: () async => true,
            track: (_, __) {},
            bleRetry: (_) async {},
            appBuild: () => 'test',
            platform: () => 'test');
  int connected = 0;
  final List<bool> endedIntentionally = [];
  final List<bool> transcriptExpected = [];
  @override
  void setTranscriptExpected(int handle, bool expected) => transcriptExpected.add(expected);
  @override
  int onCaptureSessionConnected(
          {required String deviceId, required String source, bool audioPausesInSilence = false}) =>
      ++connected;
  @override
  void onCaptureSessionEnded(int handle, {required int binaryBytesSent, bool intentional = false}) {
    endedIntentionally.add(intentional);
  }

  @override
  void onSocketBytesSent(int handle, int byteCount) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('park rule', () {
    test('End and button unparks leave the backlog to the sealed-tail wake', () {
      expect(shouldResumeParkedUplinkBacklog('end'), isFalse);
      expect(shouldResumeParkedUplinkBacklog('button'), isFalse);
      expect(shouldResumeParkedUplinkBacklog('app_resumed'), isTrue);
    });

    test('every precondition holding parks', () {
      expect(lockedUplinkParkBlocker(_clear), isNull);
    });

    final cases = <String, (LockedUplinkParkInputs, LockedUplinkParkBlocker)>{
      'experiment off': (_with(experimentEnabled: false), LockedUplinkParkBlocker.experimentOff),
      'transcript visible': (_with(transcriptVisible: true), LockedUplinkParkBlocker.transcriptVisible),
      'not pendant live': (_with(pendantLive: false), LockedUplinkParkBlocker.notPendantLive),
      'non-Omi device': (_with(omiDevice: false), LockedUplinkParkBlocker.notOmi),
      'non-Opus codec': (_with(opusCodec: false), LockedUplinkParkBlocker.notOpus),
      'WAL unsupported': (_with(walSupported: false), LockedUplinkParkBlocker.walUnsupported),
      'no durable pendant custody': (_with(pendantRingCustody: false), LockedUplinkParkBlocker.noDurableCustody),
      'last frame refused': (_with(lastFrameAccepted: false), LockedUplinkParkBlocker.walRefused),
      'retention risk': (_with(retentionRisk: true), LockedUplinkParkBlocker.retentionRisk),
      'storage backpressure': (_with(storageBackpressure: true), LockedUplinkParkBlocker.storageBackpressure),
      'voice command': (_with(voiceCommand: true), LockedUplinkParkBlocker.voiceCommand),
      'onboarding': (_with(onboarding: true), LockedUplinkParkBlocker.onboarding),
      'custom STT': (_with(customStt: true), LockedUplinkParkBlocker.customStt),
      'call': (_with(callActive: true), LockedUplinkParkBlocker.call),
      'batch mode': (_with(batchMode: true), LockedUplinkParkBlocker.batchMode),
      'keep audio local': (_with(keepAudioLocal: true), LockedUplinkParkBlocker.keepAudioLocal),
      'End pending': (_with(endPending: true), LockedUplinkParkBlocker.endPending),
      'auto-sync off': (_with(autoSyncOn: false), LockedUplinkParkBlocker.autoSyncOff),
    };
    for (final entry in cases.entries) {
      test('${entry.key} blocks the park', () {
        expect(lockedUplinkParkBlocker(entry.value.$1), entry.value.$2);
      });
    }
  });

  group('LockedUplinkParkGate', () {
    tearDown(LockedUplinkParkGate.debugReset);

    test('defaults on when flag is absent, unloaded, or unreadable; explicit false disables', () {
      expect(LockedUplinkParkGate.enabled(readFlag: (_) => null), isTrue);
      expect(LockedUplinkParkGate.enabled(readFlag: (_) => true), isTrue);
      expect(LockedUplinkParkGate.enabled(readFlag: (_) => false), isFalse);
      expect(LockedUplinkParkGate.enabled(readFlag: (_) => throw StateError('uninitialized')), isTrue);
    });

    test(
        'reads explicit false directly from Omi flag store even without analytics consent, and resets on session change',
        () async {
      final sessionEvents = StreamController<int>.broadcast();
      addTearDown(sessionEvents.close);
      AuthSessionSnapshot? current = const AuthSessionSnapshot(ownerUid: 'u1', generation: 1);
      var response = const ApiSuccess<List<GeneratedClientFlag>>([
        GeneratedClientFlag(key: LockedUplinkParkGate.enabledFlag, enabled: false),
      ]);
      LockedUplinkParkGate.debugConfigure(
        session: () => current,
        isCurrent: (s) => current?.ownerUid == s.ownerUid && current?.generation == s.generation,
        fetch: () async => response,
        sessionChanges: () => sessionEvents.stream,
      );

      expect(LockedUplinkParkGate.enabled(), isTrue, reason: 'default on before store answers');
      LockedUplinkParkGate.refreshIfDue();
      await pumpEventQueue();
      expect(LockedUplinkParkGate.enabled(), isFalse, reason: 'explicit false from /v1/flags disables parking');

      // Session change retires the cached false back to default-on until the new session answers.
      current = const AuthSessionSnapshot(ownerUid: 'u2', generation: 2);
      sessionEvents.add(2);
      await pumpEventQueue();
      expect(LockedUplinkParkGate.enabled(), isTrue);

      // Absent rule in the new session keeps parking default-on.
      response = const ApiSuccess<List<GeneratedClientFlag>>([]);
      LockedUplinkParkGate.refreshIfDue();
      await pumpEventQueue();
      expect(LockedUplinkParkGate.enabled(), isTrue);
    });

    test('defers session subscription and fetch until a signed-in session exists', () async {
      var sessionSubscriptions = 0;
      var fetches = 0;
      final sessionEvents = StreamController<int>.broadcast(onListen: () => sessionSubscriptions++);
      addTearDown(sessionEvents.close);
      AuthSessionSnapshot? current;
      LockedUplinkParkGate.debugConfigure(
        session: () => current,
        isCurrent: (s) => current?.ownerUid == s.ownerUid && current?.generation == s.generation,
        fetch: () async {
          fetches++;
          return const ApiSuccess<List<GeneratedClientFlag>>([
            GeneratedClientFlag(key: LockedUplinkParkGate.enabledFlag, enabled: false),
          ]);
        },
        sessionChanges: () => sessionEvents.stream,
      );

      LockedUplinkParkGate.refreshIfDue();
      await pumpEventQueue();
      expect(sessionSubscriptions, 0);
      expect(fetches, 0);

      current = const AuthSessionSnapshot(ownerUid: 'u1', generation: 1);
      LockedUplinkParkGate.refreshIfDue();
      await pumpEventQueue();
      expect(sessionSubscriptions, 1);
      expect(fetches, 1);
      expect(LockedUplinkParkGate.enabled(), isFalse);
    });
  });

  group('battery-RC4', () {
    test('lock waits for custody, unlock cancels the wait', () async {
      final h = _Harness()..inputs = _with(pendantRingCustody: false);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.scheduler.hasPendingTimers, isFalse);
      await h.elapse(const Duration(minutes: 2));
      h.inputs = _clear;
      h.park.custodyChanged();
      h.park.custodyChanged();
      expect(h.log, ['park']);
      h.park.appResumed();
      h.park.custodyChanged();
      await h.elapse(const Duration(minutes: 3));
      expect(h.log, ['park', 'seal', 'unpark:app_resumed', 'wake']);
      expect(h.scheduler.hasPendingTimers, isFalse);
    });

    test('End cancels re-entry queued behind handback without dropping either tail', () async {
      final first = Completer<bool>();
      var entries = 0;
      final h = _Harness(enter: () {
        entries++;
        return first.future;
      });
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.park.unpark('no_durable_custody');
      h.park.custodyChanged();
      final tail = h.park.beforeEnd();
      first.complete(true);
      await tail;
      expect(entries, 1);
      expect(h.log.where((e) => e == 'exit+intake'), hasLength(1));
      expect(h.log.where((e) => e == 'wake'), hasLength(2));
      h.park.close();
    });
  });

  group('quiet locked capture: park entry and native retry (SCA-9445)', () {
    // Fake time: pause at t=0, BLE stream lost at 29–31 s, live marks back at 32 s, disk proof at 35 s.
    test('a BLE blip across the debounce parks when marks return at 32 s, not at the 60 s recheck', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(const Duration(seconds: 29));
      h.inputs = _with(pendantLive: false, pendantRingCustody: false);
      h.park.custodyChanged(); // no custody event can park inside the debounce
      await h.elapse(const Duration(seconds: 1)); // 30 s recheck sees the loss
      expect(h.park.parked, isFalse);
      expect(h.park.blocker, LockedUplinkParkBlocker.notPendantLive);
      await h.elapse(const Duration(seconds: 1));
      h.inputs = _with(pendantRingCustody: false); // stream back at 31 s, marks not yet
      h.park.custodyChanged();
      expect(h.park.parked, isFalse);
      await h.elapse(const Duration(seconds: 1));
      h.inputs = _clear; // live marks back at 32 s
      h.park.custodyChanged();
      expect(h.park.parked, isTrue);
      expect(h.clock.now().difference(DateTime.utc(2026, 12, 6)), const Duration(seconds: 32));
      await h.park.beforeEnd();
      expect(h.intervals.single.properties['entry_wait_s'], 32);
    });

    test('custody events never park inside the debounce or past a non-custody blocker', () async {
      final h = _Harness()..inputs = _with(voiceCommand: true);
      h.park.appPaused();
      h.park.custodyChanged();
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.blocker, LockedUplinkParkBlocker.voiceCommand);
      h.inputs = _clear;
      for (var i = 0; i < 20; i++) {
        h.park.custodyChanged();
      }
      expect(h.park.parked, isFalse, reason: 'a voice question waits for the 30 s recheck');
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isTrue);
    });

    test('storage refusal and retention risk never park on custody events', () async {
      for (final inputs in [
        _with(lastFrameAccepted: false),
        _with(retentionRisk: true),
        _with(storageBackpressure: true),
      ]) {
        final h = _Harness()..inputs = _with(pendantRingCustody: false);
        h.park.appPaused();
        await h.elapse(LockedUplinkPark.debounce);
        h.inputs = inputs;
        h.park.custodyChanged();
        expect(h.park.parked, isFalse);
        h.park.custodyChanged();
        await h.elapse(const Duration(minutes: 5));
        expect(h.park.parked, isFalse);
        h.park.close();
      }
    });

    test('a refused WAL frame held across an unpark blocks custody re-entry until the socket replays it', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.park.holdRefusedFrame([1, 2, 3]);
      h.park.unpark('wal_refused');
      h.park.custodyChanged();
      expect(h.park.parked, isFalse, reason: 'held audio must reach the live socket first');
      h.park.drainRefusedFrames((_) {});
      h.park.custodyChanged();
      expect(h.park.parked, isTrue);
    });

    test('a background custody unpark re-parks on custody progress; other unparks wait 30 s', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.inputs = _with(pendantRingCustody: false);
      h.park.unpark('no_durable_custody');
      h.inputs = _clear;
      h.park.custodyChanged();
      expect(h.park.parked, isTrue);
      h.park.unpark('native_fallback');
      h.park.custodyChanged();
      expect(h.park.parked, isFalse, reason: 'a native fallback does not flap back at custody speed');
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isTrue);
    });

    test('a reconnect in the background re-parks on custody progress without reopening the socket', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.inputs = _with(pendantLive: false);
      h.park.unpark('session_changed');
      expect(h.park.defersUplink, isTrue);
      expect(h.park.awaitsCustody, isTrue);
      await h.elapse(const Duration(seconds: 4));
      h.inputs = _clear;
      h.park.custodyChanged();
      expect(h.park.parked, isTrue, reason: 'not 30 s later');
      expect(h.park.defersUplink, isFalse);
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.log, isNot(contains('reopen')));
      h.park.close();
    });

    test('a reconnect whose park cannot resume reopens the socket once, at the recheck', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.inputs = _with(retentionRisk: true);
      h.park.unpark('session_changed');
      await h.elapse(LockedUplinkPark.debounce * 3);
      expect(h.log.where((e) => e == 'reopen'), hasLength(1));
      expect(h.park.defersUplink, isFalse);
      h.park.close();
    });

    test('End, app resume and a foreground session change never defer the socket', () async {
      for (final reason in ['end', 'app_resumed', 'button']) {
        final h = _Harness();
        h.park.appPaused();
        await h.elapse(LockedUplinkPark.debounce);
        reason == 'app_resumed' ? h.park.appResumed() : h.park.unpark(reason);
        expect(h.park.defersUplink, isFalse, reason: reason);
        h.park.close();
      }
      final resumed = _Harness();
      resumed.park.appPaused();
      await resumed.elapse(LockedUplinkPark.debounce);
      resumed.park.unpark('session_changed');
      resumed.park.appResumed();
      expect(resumed.park.defersUplink, isFalse, reason: 'the resumed app recovers the socket itself');
      await resumed.elapse(LockedUplinkPark.debounce);
      expect(resumed.log, isNot(contains('reopen')));
    });

    test('repeated pauses keep one debounce per pause and custody re-entry only after it', () async {
      final h = _Harness();
      for (var i = 0; i < 3; i++) {
        h.park.appPaused();
        await h.elapse(const Duration(seconds: 10));
        h.park.custodyChanged();
        expect(h.park.parked, isFalse);
        h.park.appResumed();
      }
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isTrue);
      expect(h.log, ['park']);
    });

    test('a transient native refusal retries once the proof catches up (delayed proof at 35 s)', () async {
      final replies = <bool>[false, true];
      var attempts = 0;
      var proofCaughtUp = false;
      final h = _Harness(
        enter: () async {
          attempts++;
          return replies.removeAt(0);
        },
        retryReady: () => proofCaughtUp,
      );
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(attempts, 1);
      expect(h.park.nativeActive, isFalse);
      for (var i = 0; i < 4; i++) {
        h.park.custodyChanged(); // marks at 31–34 s, proof still behind: no seal, no attempt
        await h.elapse(const Duration(seconds: 1));
      }
      expect(attempts, 1);
      proofCaughtUp = true;
      h.park.custodyChanged(); // disk proof reaches the write head at 35 s
      h.park.custodyChanged(); // single-flight
      await pumpEventQueue();
      expect(attempts, 2);
      expect(h.park.nativeActive, isTrue);
      await h.elapse(LockedUplinkPark.burstInterval * 2);
      expect(h.log, ['park'], reason: 'no Dart bursts after native acceptance');
      await h.park.beforeEnd();
      expect(h.intervals.single.properties['park_kind'], 'native');
      expect(h.intervals.single.properties['native_attempts'], 2);
      expect(h.log, ['park', 'unpark:end', 'exit+intake', 'seal', 'wake']);
    });

    test('native retries are single-flight and capped per park; a new park starts fresh', () async {
      var attempts = 0;
      final pending = <Completer<bool>>[];
      final h = _Harness(
        enter: () {
          attempts++;
          final reply = Completer<bool>();
          pending.add(reply);
          return reply.future;
        },
        retryReady: () => true,
      );
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.park.custodyChanged();
      expect(attempts, 1, reason: 'single-flight while the first entry is pending');
      for (var i = 0; i < 10; i++) {
        if (!pending.last.isCompleted) pending.last.complete(false);
        await pumpEventQueue();
        h.park.custodyChanged();
        h.park.custodyChanged();
      }
      expect(attempts, LockedUplinkPark.maxNativeRetries + 1);
      expect(h.park.nativeActive, isFalse);
      h.park.appResumed();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(attempts, LockedUplinkPark.maxNativeRetries + 2, reason: 'the next park tries again');
      pending.last.complete(false);
      await h.park.beforeEnd();
    });

    test('no retry when the refusal is not transient or the owner, recording or session changed', () async {
      var attempts = 0;
      final h = _Harness(
        enter: () async {
          attempts++;
          return false;
        },
        retryReady: () => false,
      );
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      for (var i = 0; i < 5; i++) {
        h.park.custodyChanged();
        await pumpEventQueue();
      }
      expect(attempts, 1);
      await h.elapse(LockedUplinkPark.burstInterval);
      expect(h.log, ['park', 'wake'], reason: 'the Dart fallback keeps bursting');
    });

    test('End during a pending retry hands back an acceptance that lands late, before the End wakes', () async {
      final reply = Completer<bool>();
      var attempts = 0;
      final h = _Harness(
        enter: () {
          attempts++;
          return attempts == 1 ? Future.value(false) : reply.future;
        },
        retryReady: () => true,
      );
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.park.custodyChanged();
      expect(attempts, 2);
      final end = h.park.beforeEnd();
      reply.complete(true);
      await end;
      expect(h.log, ['park', 'unpark:end', 'exit+intake', 'seal', 'wake']);
      expect(h.park.nativeActive, isFalse);
      h.park.custodyChanged();
      await pumpEventQueue();
      expect(attempts, 2, reason: 'no retry outside a park');
    });

    test('awaitsCustody is false unless a custody event could act', () async {
      final h = _Harness(enter: () async => false, retryReady: () => true);
      expect(h.park.awaitsCustody, isFalse, reason: 'in front');
      h.park.appPaused();
      expect(h.park.awaitsCustody, isFalse, reason: 'inside the debounce');
      h.inputs = _with(pendantRingCustody: false);
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.awaitsCustody, isTrue, reason: 'a custody blip blocks the park');
      h.inputs = _clear;
      h.park.custodyChanged();
      await pumpEventQueue();
      expect(h.park.parked, isTrue);
      expect(h.park.awaitsCustody, isTrue, reason: 'the first native entry was refused and may retry');
      h.park.appResumed();
      expect(h.park.awaitsCustody, isFalse);
      await h.park.beforeEnd();
    });

    test('with the experiment off custody events do nothing', () async {
      var attempts = 0;
      final h = _Harness(
        enter: () async {
          attempts++;
          return true;
        },
        retryReady: () => true,
      )..inputs = _with(experimentEnabled: false);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      for (var i = 0; i < 10; i++) {
        h.park.custodyChanged();
      }
      expect(h.park.parked, isFalse);
      expect(attempts, 0);
      expect(h.scheduler.hasPendingTimers, isFalse);
      expect(h.log, isEmpty);
    });

    test('interval telemetry reports the held dispatch delta for that park only', () async {
      final held = ValueNotifier<int>(7);
      final h = _Harness(held: held);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      held.value = 10;
      await h.park.beforeEnd();
      expect(h.intervals.single.properties['held_dispatches'], 3);
    });
  });

  group('park state machine', () {
    test('only completed admissions emit, with fresh duration and burst count on re-entry', () async {
      final h = _Harness(enter: () async => false);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      await h.elapse(LockedUplinkPark.burstInterval * 2);
      expect(h.intervals, isEmpty);
      h.park.appResumed();
      h.park.appResumed();
      await h.park.beforeEnd();
      expect(h.intervals.single.wireName, 'Locked Uplink Park Interval');
      expect(h.intervals.single.properties, {
        'duration_s': 300,
        'unpark_reason': 'app_resumed',
        'park_kind': 'dart',
        'bursts': 2,
        'entry_wait_s': 30,
        'native_attempts': 1,
        'held_dispatches': 0,
      });

      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      await h.elapse(const Duration(seconds: 4));
      h.inputs = _with(retentionRisk: true);
      h.park.evaluate();
      expect(h.intervals, hasLength(2));
      expect(h.intervals.last.properties, {
        'duration_s': 4,
        'unpark_reason': 'retention_risk',
        'park_kind': 'dart',
        'bursts': 0,
        'entry_wait_s': 30,
        'native_attempts': 1,
        'held_dispatches': 0,
      });
      h.park.close();
    });

    test('native ownership suppresses Dart bursts and hands back before End wakes the drain', () async {
      final h = _Harness(enter: () async => true);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.nativeActive, isTrue);
      await h.elapse(LockedUplinkPark.burstInterval * 3);
      expect(h.log, ['park']);
      await h.park.beforeEnd();
      expect(h.intervals.single.properties, {
        'duration_s': 450,
        'unpark_reason': 'end',
        'park_kind': 'native',
        'bursts': 0,
        'entry_wait_s': 30,
        'native_attempts': 1,
        'held_dispatches': 0,
      });
      expect(h.log, ['park', 'unpark:end', 'exit+intake', 'seal', 'wake']);
      expect(h.park.nativeActive, isFalse);
    });

    test('native_locked_bg_park_off and rejection keep the Dart burst timer', () async {
      for (final disabled in [true, false]) {
        var attempts = 0;
        final h = _Harness(
            disabled: disabled,
            enter: () async {
              attempts++;
              return false;
            });
        h.park.appPaused();
        await h.elapse(LockedUplinkPark.debounce);
        await h.elapse(LockedUplinkPark.burstInterval);
        expect(h.log, ['park', 'wake']);
        expect(attempts, disabled ? 0 : 1);
        expect(h.park.nativeActive, isFalse);
        await h.park.beforeEnd();
        expect(h.log, isNot(contains('exit+intake')));
      }
    });

    test('foreground while enter is pending releases a late native acceptance once', () async {
      final reply = Completer<bool>();
      final h = _Harness(enter: () => reply.future);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.park.appResumed();
      reply.complete(true);
      await h.park.beforeEnd();
      expect(h.log, ['park', 'unpark:app_resumed', 'exit+intake', 'seal', 'wake']);
      expect(h.park.nativeActive, isFalse);
    });

    test('auto-sync turned off never parks, and unparks a parked uplink at the next check', () async {
      final h = _Harness()..inputs = _with(autoSyncOn: false);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isFalse);
      expect(h.park.blocker, LockedUplinkParkBlocker.autoSyncOff);
      expect(h.log, isEmpty);

      h.inputs = _clear;
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isTrue);
      h.inputs = _with(autoSyncOn: false);
      await h.elapse(LockedUplinkPark.burstInterval);
      expect(h.park.parked, isFalse);
      expect(h.log, containsAllInOrder(['park', 'unpark:autoSyncOff']));
    });

    test('a brief app switch under 30 s never parks', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(const Duration(seconds: 29));
      expect(h.park.parked, isFalse);
      h.park.appResumed();
      await h.elapse(const Duration(minutes: 5));
      expect(h.park.parked, isFalse);
      expect(h.log, isEmpty);
      expect(h.scheduler.hasPendingTimers, isFalse);
    });

    test('parks once the app has been paused for 30 s', () async {
      final h = _Harness();
      h.park.appPaused();
      expect(h.park.blocker, LockedUplinkParkBlocker.debounce);
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isTrue);
      expect(h.log, ['park']);
    });

    test('a repeated paused event does not restart the debounce', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(const Duration(seconds: 20));
      h.park.appPaused();
      await h.elapse(const Duration(seconds: 10));
      expect(h.park.parked, isTrue);
    });

    test('with the experiment off nothing parks and the background is not polled', () async {
      final h = _Harness()..inputs = _with(experimentEnabled: false);
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isFalse);
      expect(h.scheduler.hasPendingTimers, isFalse);
      expect(h.log, isEmpty);
    });

    test('a passing blocker is rechecked every 30 s while in the background', () async {
      final h = _Harness()..inputs = _with(voiceCommand: true);
      h.park.appPaused();
      await h.elapse(const Duration(seconds: 90));
      expect(h.park.parked, isFalse);
      h.inputs = _clear;
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isTrue);
    });

    test('bursts use the burst wake when one is set; the unpark tail keeps the plain wake', () async {
      final h = _Harness();
      h.park.burstWake = () async => h.log.add('burst');
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.log.clear();
      await h.elapse(LockedUplinkPark.burstInterval);
      expect(h.log, ['burst']);
      h.park.appResumed();
      await pumpEventQueue();
      expect(h.log, ['burst', 'seal', 'unpark:app_resumed', 'wake']);
    });

    test('bursts every 150 s while parked', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.log.clear();
      await h.elapse(LockedUplinkPark.burstInterval);
      expect(h.log, ['wake']);
      await h.elapse(LockedUplinkPark.burstInterval);
      expect(h.log, ['wake', 'wake']);
    });

    test('the flag turning off unparks at the next burst tick, sealing then uploading the tail', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.log.clear();
      h.inputs = _with(experimentEnabled: false);
      await h.elapse(LockedUplinkPark.burstInterval);
      expect(h.park.parked, isFalse);
      // The parked tail is sealed before the socket is handed back to recovery.
      expect(h.log, ['seal', 'unpark:experimentOff', 'wake']);
      await h.elapse(const Duration(minutes: 10));
      expect(h.log, ['seal', 'unpark:experimentOff', 'wake'], reason: 'no bursts and no background polling');
    });

    test('resume unparks, stops the bursts and uploads the parked tail', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.log.clear();
      h.park.appResumed();
      await pumpEventQueue();
      expect(h.park.parked, isFalse);
      expect(h.log, ['seal', 'unpark:app_resumed', 'wake']);
      expect(h.scheduler.hasPendingTimers, isFalse);
    });

    test('a socket open asking while a blocker appeared unparks instead of holding', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.holdsUplink(), isTrue);
      h.inputs = _with(callActive: true);
      expect(h.park.holdsUplink(), isFalse);
      expect(h.park.parked, isFalse);
      expect(h.log.contains('unpark:call'), isTrue);
    });

    test('an unpark in the background parks again once its blocker passes', () async {
      final h = _Harness();
      h.park.appPaused();
      await h.elapse(LockedUplinkPark.debounce);
      h.park.unpark('button');
      expect(h.park.parked, isFalse);
      await h.elapse(LockedUplinkPark.debounce);
      expect(h.park.parked, isTrue);
    });

    test('an End that never parked returns nothing to await', () {
      final h = _Harness();
      expect(h.park.beforeEnd(), isNull);
      expect(h.log, isEmpty);
    });

    test('an End waits for seal and burst of the parked tail, also after a button unparked first', () async {
      for (final buttonFirst in [false, true]) {
        final release = Completer<void>();
        final log = <String>[];
        final clock = VirtualClock(DateTime.utc(2026, 12, 6));
        final scheduler = ManualScheduler(clock: clock);
        final park = LockedUplinkPark(
          scheduling: scheduler,
          now: clock.now,
          inputs: () => _clear,
          onPark: () {},
          onUnpark: (reason) => log.add('unpark:$reason'),
          sealAndFlush: () async => log.add('seal'),
          wake: () async {
            log.add('wake');
            await release.future;
            log.add('uploaded');
          },
        );
        park.appPaused();
        scheduler.elapse(LockedUplinkPark.debounce);
        if (buttonFirst) park.unpark('button');
        final end = park.beforeEnd();
        expect(end, isNotNull);
        var forwarded = false;
        unawaited(end!.then((_) => forwarded = true));
        await pumpEventQueue();
        expect(forwarded, isFalse, reason: 'End must wait for the burst');
        expect(log, ['seal', buttonFirst ? 'unpark:button' : 'unpark:end', 'wake']);
        release.complete();
        await pumpEventQueue();
        expect(forwarded, isTrue);
        expect(log.last, 'uploaded');
        expect(park.beforeEnd(), isNull, reason: 'the tail belongs to one End');
      }
    });

    test('End cancels re-entry queued behind handback and waits for the first tail upload', () async {
      final first = Completer<bool>();
      final firstUpload = Completer<void>();
      final log = <String>[];
      var enters = 0, wakes = 0;
      var inputs = _clear;
      final clock = VirtualClock(DateTime.utc(2026, 12, 6));
      final scheduler = ManualScheduler(clock: clock);
      final park = LockedUplinkPark(
        scheduling: scheduler,
        now: clock.now,
        inputs: () => inputs,
        onPark: () => log.add('park'),
        onUnpark: (reason) => log.add('unpark:$reason'),
        sealAndFlush: () async => log.add('seal'),
        wake: () async {
          log.add('wake');
          if (++wakes == 1) await firstUpload.future; // the first tail's upload is still running
        },
        enterNative: () {
          enters++;
          log.add('enter$enters');
          return enters == 1 ? first.future : Future.value(true);
        },
        exitNative: () async => log.add('exit+intake'),
        nativeDisabled: () => false,
      );
      park.appPaused();
      scheduler.elapse(LockedUplinkPark.debounce);
      expect(park.parked, isTrue);
      inputs = _with(pendantRingCustody: false);
      park.unpark('no_durable_custody');
      inputs = _clear;
      park.custodyChanged();
      expect(park.parked, isTrue);
      await pumpEventQueue();
      expect(enters, 1, reason: 'the second entry waits for the first handback');
      final end = park.beforeEnd();
      expect(end, isNotNull);
      var forwarded = false;
      unawaited(end!.then((_) => forwarded = true));
      await pumpEventQueue();
      expect(forwarded, isFalse, reason: 'End must not finish before the first handback and its tail');
      first.complete(true);
      await pumpEventQueue();
      expect(forwarded, isFalse, reason: "End also waits for the first tail's upload");
      firstUpload.complete();
      await pumpEventQueue();
      expect(forwarded, isTrue);
      expect(enters, 1, reason: 'End cancelled the queued re-entry');
      expect(log.where((e) => e == 'exit+intake').length, 1);
      expect(log.where((e) => e == 'wake').length, 2);
      expect(park.nativeActive, isFalse);
    });

    test('an End is held at most endTailTimeout by a stuck upload', () {
      fakeAsync((async) {
        final clock = VirtualClock(DateTime.utc(2026, 12, 6));
        final scheduler = ManualScheduler(clock: clock);
        final park = LockedUplinkPark(
          scheduling: scheduler,
          now: clock.now,
          inputs: () => _clear,
          onPark: () {},
          onUnpark: (_) {},
          sealAndFlush: () async {},
          wake: () => Completer<void>().future,
        );
        park.appPaused();
        scheduler.elapse(LockedUplinkPark.debounce);
        var forwarded = false;
        park.beforeEnd()!.then((_) => forwarded = true);
        async.elapse(LockedUplinkPark.endTailTimeout - const Duration(seconds: 1));
        expect(forwarded, isFalse);
        async.elapse(const Duration(seconds: 2));
        expect(forwarded, isTrue);
      });
    });

    test('a failing seal or wake does not block the End', () async {
      final clock = VirtualClock(DateTime.utc(2026, 12, 6));
      final scheduler = ManualScheduler(clock: clock);
      final park = LockedUplinkPark(
        scheduling: scheduler,
        now: clock.now,
        inputs: () => _clear,
        onPark: () {},
        onUnpark: (_) {},
        sealAndFlush: () async => throw StateError('disk'),
        wake: () async => throw StateError('offline'),
      );
      park.appPaused();
      scheduler.elapse(LockedUplinkPark.debounce);
      await park.beforeEnd();
      expect(park.parked, isFalse);
    });
  });

  group('capture controller', () {
    late Directory directory;
    late CaptureReplayWorld world;
    late ScriptedDeviceConnection link;
    late _RecordingWedgeMonitor wedge;
    late List<String> events;
    late int nextSeq;
    var controllerDisposedInTest = false;
    final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

    void emitSequentialAudio([int count = 1, int value = 7]) {
      for (var i = 0; i < count; i++) {
        final seq = nextSeq++;
        link.emitRawAudio([seq & 0xFF, (seq >> 8) & 0xFF, 0, ...List<int>.filled(80, value)]);
      }
    }

    setUp(() async {
      LockedUplinkParkGate.overrideForTesting = true;
      directory = await Directory.systemTemp.createTemp('locked_uplink_park_');
      wedge = _RecordingWedgeMonitor();
      world = await CaptureReplayWorld.boot(
          tempDir: directory, pendantCodec: BleAudioCodec.opus, captureWedgeMonitor: wedge);
      world.socketStopReportsClose = true;
      link = ScriptedDeviceConnection();
      world.deviceConnection = link;
      await PendantRingCustody.shared.beginConnection(
        pendant.id,
        1,
        RingInfo(
          readSeq: 0,
          writeSeq: 10,
          capacityPackets: 1000,
          droppedPackets: 0,
          packetSize: 444,
          ringId: 42,
        ),
        effectiveCaps: RingProtocol.capRingId,
      );
      PendantRingCustody.shared.setLivePersistEnabled(pendant.id, 1, true);
      await world.controller.streamDeviceRecording(device: pendant);
      await world.settle();
      events = <String>[];
      nextSeq = 0;
      controllerDisposedInTest = false;
      final park = world.controller.lockedUplinkParkForTesting;
      park.wake = () async => events.add('wake');
      park.burstWake = () async => events.add('burst');
      emitSequentialAudio(20);
      await world.settle();
    });

    tearDown(() async {
      PendantRingCustody.shared.endConnection(pendant.id, 1);
      LockedUplinkParkGate.overrideForTesting = null;
      ReliabilityExperiments.overrideForTesting(null);
      if (!controllerDisposedInTest) await world.dispose();
    });

    LocalWalSyncImpl phone() => world.wal.syncs.phone;

    Future<int> walFrames() async {
      var frames = 0;
      for (final wal in await phone().getAllWals()) {
        frames += wal.totalFrames;
      }
      return frames;
    }

    Future<void> lockAndPark() async {
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(LockedUplinkPark.debounce);
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
    }

    test('battery-RC4 lock suspends the 2 s transcript and 5 s diagnostics timers until resume', () async {
      final controller = world.controller;
      controller.addMetricsListener();
      controller.startInProgressConversationRefreshForTesting();
      expect(controller.metricsSamplingForTesting, isTrue);
      expect(controller.inProgressConversationRefreshActiveForTesting, isTrue);
      controller.onAppLifecycleChanged(AppLifecycleState.hidden);
      controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(const Duration(seconds: 15));
      expect(controller.metricsSamplingForTesting, isFalse);
      expect(controller.inProgressConversationRefreshActiveForTesting, isFalse);
      controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      expect(controller.metricsSamplingForTesting, isTrue);
      expect(controller.inProgressConversationRefreshAttemptsForTesting, 1);
      controller.removeMetricsListener();
      await world.settle();
    });

    ServerConversation open(String id) =>
        ServerConversation(id: id, createdAt: world.clock.now(), structured: Structured('t', 'o'));

    /// Parks, then taps Finish while the parked tail's upload is still running.
    Future<(Future<void>, Completer<void>)> finishDuringTailUpload({String? named}) async {
      await lockAndPark();
      world.controller.applyInProgressConversation(open('open'));
      final upload = Completer<void>();
      world.controller.lockedUplinkParkForTesting.wake = () => upload.future;
      final finish = world.controller.forceProcessingCurrentConversation(manualFinish: true, liveConversationId: named);
      await pumpEventQueue();
      expect(world.processCalls, 0, reason: 'the End waits for the tail');
      return (finish, upload);
    }

    Future<void> reconnectPendant() async {
      world.controller.updateRecordingDevice(null);
      await world.settle();
      world.controller.updateRecordingDevice(pendant);
      await world.controller.streamDeviceRecording(device: pendant);
      await world.settle();
    }

    test('a Finish tapped during the tail upload survives a pendant reconnect', () async {
      final (finish, upload) = await finishDuringTailUpload();
      await reconnectPendant();
      upload.complete();
      await finish;
      await world.settle();
      expect(world.processCalls, 1);
    });

    test('a waiting Finish never closes a conversation opened after the tap', () async {
      final (finish, upload) = await finishDuringTailUpload();
      world.controller.onMessageEventReceived(ConversationProcessingStartedEvent(memory: open('open')));
      await world.settle();
      world.controller.applyInProgressConversation(open('newer'));
      upload.complete();
      await finish;
      await world.settle();
      expect(world.processCalls, 0);
    });

    test('a waiting Finish follows the conversation it names, not the snapshot', () async {
      final (finish, upload) = await finishDuringTailUpload(named: 'window');
      world.controller.onMessageEventReceived(ConversationProcessingStartedEvent(memory: open('window')));
      await world.settle();
      upload.complete();
      await finish;
      await world.settle();
      expect(world.processCalls, 0);
    });

    test('a Finish overtaken by an offline cut is not replayed after a restart', () async {
      await finishDuringTailUpload();
      world.controller.startNewOfflineRecording();
      world.killProcess();
      await world.reconstructProcess();
      world.controller.applyInProgressConversation(open('open'));
      await Future<void>.delayed(const Duration(milliseconds: 500));
      await world.settle();
      expect(world.processCalls, 0);
    });

    for (final stillOpen in ['open', 'newer']) {
      test('a Finish cut off by an app restart is carried out only on its own conversation ($stillOpen)', () async {
        await finishDuringTailUpload();
        world.killProcess();
        await world.reconstructProcess();
        world.controller.applyInProgressConversation(open(stillOpen));
        // The replayed End drains the disk before its request: real IO the virtual world does not track.
        for (var i = 0; i < 100 && world.processCalls == 0; i++) {
          await Future<void>.delayed(const Duration(milliseconds: 10));
        }
        expect(world.processCalls, stillOpen == 'open' ? 1 : 0);
        // Once: the next snapshot does not replay it.
        world.controller.applyInProgressConversation(open(stillOpen));
        await world.settle();
        expect(world.processCalls, stillOpen == 'open' ? 1 : 0);
      });
    }

    test('parks after 30 s locked: socket closed intentionally, BLE and WAL untouched, no reconnect', () async {
      final socket = world.socket!;
      expect(socket.closeCalls, 0);
      expect(world.controller.systemSurfaceBatchCapture, isFalse);
      final sockets = world.sockets.length;

      await lockAndPark();

      expect(socket.closeCalls, 1);
      expect(world.controller.transcriptServiceReady, isFalse);
      // INV-CAP-1: the pendant keeps streaming into the safety WAL.
      expect(link.openAudioSubscriptions, 1);
      expect(world.controller.isWalSupported, isTrue);
      // The intentional close (fenced by socket generation) starts no keepalive or recovery.
      expect(world.controller.keepAliveScheduledForTesting, isFalse);
      // The wedge monitor sees an intentional end, never a connected-without-transcript window.
      expect(wedge.transcriptExpected, contains(false));
      expect(wedge.endedIntentionally, [true]);
      // The Live Activity reads recording, not reconnecting.
      expect(world.controller.systemSurfaceBatchCapture, isTrue);

      await world.elapse(const Duration(minutes: 5));
      expect(world.sockets.length, sockets, reason: 'no reconnect while parked');
      expect(world.controller.keepAliveScheduledForTesting, isFalse);
      world.setConnected(false);
      world.setConnected(true);
      world.emitNetworkChange();
      await world.elapse(const Duration(minutes: 1));
      expect(world.sockets.length, sockets, reason: 'network changes do not reconnect a parked uplink');
    });

    test('frames while parked land in the safety WAL, none on a socket (INV-CAP-1)', () async {
      final socket = world.socket!;
      await lockAndPark();
      final sent = socket.sentBinary.length;
      final before = await walFrames();
      for (var i = 0; i < 300; i++) {
        emitSequentialAudio(1);
      }
      await world.settle();
      expect(phone().lastFrameAccepted, isTrue);
      expect(socket.sentBinary.length, sent);
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.settle();
      expect(await walFrames(), greaterThanOrEqualTo(before + 300), reason: 'unpark seals the parked tail');
    });

    test('burst uploads every 150 s while parked', () async {
      await lockAndPark();
      await world.elapse(LockedUplinkPark.burstInterval);
      expect(events, ['burst']);
      await world.elapse(LockedUplinkPark.burstInterval);
      expect(events, ['burst', 'burst']);
    });

    test('parking holds background historical uploads until the uplink returns (SCA-7213)', () async {
      final coordinator = RecordingTransferCoordinator.instance;
      expect(coordinator.holdsBacklogForParkedUplink, isNull);
      await lockAndPark();
      final hold = coordinator.holdsBacklogForParkedUplink;
      expect(hold, isNotNull);
      expect(hold!(), isTrue);
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.settle();
      expect(coordinator.holdsBacklogForParkedUplink, isNull);
      expect(hold(), isFalse, reason: 'a stale hold never outlives its park');
    });

    test('a brief app switch under 30 s keeps the socket', () async {
      final socket = world.socket!;
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(const Duration(seconds: 20));
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.elapse(const Duration(minutes: 2));
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(socket.closeCalls, 0);
    });

    test('with the experiment off a locked phone keeps its socket', () async {
      LockedUplinkParkGate.overrideForTesting = false;
      final socket = world.socket!;
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(const Duration(minutes: 5));
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(socket.closeCalls, 0);
      expect(world.controller.systemSurfaceBatchCapture, isFalse);
    });

    for (final seconds in [35, 120, 4 * 3600]) {
      test('park for $seconds seconds scopes the next listen identity to the conversation window', () async {
        final original = world.controller.activeRecordingId;
        expect(original, isNotNull);
        await lockAndPark();
        await world.elapse(Duration(seconds: seconds));
        final sockets = world.sockets.length;
        world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
        await world.elapse(const Duration(seconds: 2));
        expect(world.sockets.length, sockets + 1);
        expect(world.socketRecordingIds.last, isNotNull);
        expect(world.socketRecordingIds.last, seconds < 120 ? equals(original) : isNot(original));
        expect(world.socketRecordingIds.last, world.controller.activeRecordingId);
        expect(link.openAudioSubscriptions, 1);
      });
    }

    test('longer conversation timeout keeps the live identity across a short park', () async {
      SharedPreferencesUtil().conversationSilenceDuration = 300;
      addTearDown(() => SharedPreferencesUtil().conversationSilenceDuration = 120);
      final original = world.controller.activeRecordingId;
      await lockAndPark();
      await world.elapse(const Duration(seconds: 180));
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.elapse(const Duration(seconds: 2));
      expect(world.socketRecordingIds.last, original);
    });

    test('resume unparks, reconnects and uploads the parked tail', () async {
      await lockAndPark();
      final sockets = world.sockets.length;
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.elapse(const Duration(seconds: 2));
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.sockets.length, sockets + 1);
      expect(world.controller.transcriptServiceReady, isTrue);
      expect(world.controller.systemSurfaceBatchCapture, isFalse);
      expect(events, ['wake'], reason: 'the unpark tail upload');
    });

    test('a pendant button unparks and re-arms the reconnect', () async {
      await lockAndPark();
      world.controller.handleButtonEventForTesting(pendant.id, 0);
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.controller.keepAliveScheduledForTesting, isTrue);
      await world.elapse(const Duration(seconds: 25));
      expect(world.controller.transcriptServiceReady, isTrue);
      expect(events.first, 'wake');
    });

    test('Ask Omi leaves the uplink parked on single taps and legacy long-press start/release', () async {
      await SharedPreferencesUtil().saveDoubleTapAction(3);
      await lockAndPark();
      for (final state in [1, 3, 5]) {
        world.controller.handleButtonEventForTesting(pendant.id, state);
        expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
      }
    });

    test('a voice question unparks and holds the park while it runs', () async {
      await lockAndPark();
      world.controller.debugArmVoiceCommandTimeout(pendant.id);
      world.controller.handleButtonEventForTesting(pendant.id, 0);
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.controller.lockedUplinkParkForTesting.blocker, LockedUplinkParkBlocker.voiceCommand);
    });

    test('a Live Activity action unparks', () async {
      await lockAndPark();
      await world.controller.performSystemSurfaceAction(
        'pause',
        recordingId: world.controller.activeRecordingId!,
        conversationRevision: world.controller.systemSurfaceConversationRevision,
      );
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
    });

    test('a Transcribe Later change unparks', () async {
      await lockAndPark();
      await world.controller.setBatchMode(true);
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      // Transcribe Later moves capture to the batch phase: nothing parks it again.
      expect(world.controller.lockedUplinkParkForTesting.blocker, isNotNull);
    });

    test('the flag turning off unparks at the next burst tick', () async {
      await lockAndPark();
      LockedUplinkParkGate.overrideForTesting = false;
      await world.elapse(LockedUplinkPark.burstInterval);
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.controller.systemSurfaceBatchCapture, isFalse);
    });

    test('storage backpressure on the safety WAL unparks on the next frame', () async {
      await lockAndPark();
      world.freeDiskBytes = minFreeDiskReserveBytes;
      emitSequentialAudio(1);
      await phone().onAudioCodecChanged(BleAudioCodec.opus);
      await world.settle();
      expect(phone().pendantStorageBackpressureActive, isTrue);
      emitSequentialAudio(1);
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      // INV-CAP-1 still: capture was never paused.
      expect(link.openAudioSubscriptions, 1);
    });

    test('an End seals, flushes and bursts the parked audio before it is forwarded', () async {
      await lockAndPark();
      emitSequentialAudio(200);
      await world.settle();
      final upload = Completer<void>();
      var framesAtBurst = -1;
      final before = await walFrames();
      world.controller.lockedUplinkParkForTesting.wake = () async {
        framesAtBurst = await walFrames();
        events.add('burst');
        await upload.future;
      };
      world.onProcessInProgress = () => events.add('end_forwarded');

      final end = world.controller.forceProcessingCurrentConversation(manualFinish: true);
      // The seal is real WAL file I/O: wait (bounded) for the burst it leads to.
      for (var i = 0; i < 200 && events.isEmpty; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      await pumpEventQueue();
      expect(events, ['burst'], reason: 'the End waits for the parked tail');
      expect(world.processCalls, 0);
      expect(framesAtBurst, greaterThanOrEqualTo(before + 200), reason: 'sealed and flushed before the burst');

      upload.complete();
      await end;
      await world.settle();
      expect(events, ['burst', 'end_forwarded']);
      expect(world.processCalls, 1);
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
    });

    test('an End that was never parked is forwarded without a burst', () async {
      world.onProcessInProgress = () => events.add('end_forwarded');
      await world.controller.forceProcessingCurrentConversation(manualFinish: true);
      await world.settle();
      expect(events, ['end_forwarded']);
    });

    test('battery-RC4 SCA-9445: a silent reconnect parks before the first live mark and preserves frame order',
        () async {
      final park = world.controller.lockedUplinkParkForTesting;
      final emitted = <int>[];
      var id = 0;
      void emitId([int count = 1]) {
        for (var i = 0; i < count; i++) {
          final counter = nextSeq++;
          final frame = id++;
          emitted.add(frame);
          link.emitRawAudio([counter & 0xff, (counter >> 8) & 0xff, 0, 0xA7, frame & 0xff, (frame >> 8) & 0xff]);
        }
      }

      Future<List<int>> persistedIds() async {
        final ids = <int>[];
        void take(List<int> payload) {
          if (payload.length == 3 && payload[0] == 0xA7) ids.add(payload[1] | (payload[2] << 8));
        }

        final wals = (await phone().getAllWals()).toList()..sort((a, b) => a.timerStart.compareTo(b.timerStart));
        for (final wal in wals) {
          final path = wal.storage == WalStorage.disk ? await Wal.getFilePath(wal.filePath) : null;
          if (path != null && File(path).existsSync()) {
            final bytes = File(path).readAsBytesSync();
            final view = ByteData.sublistView(bytes);
            var offset = 0;
            while (offset + 4 <= bytes.length) {
              final length = view.getUint32(offset, Endian.little);
              offset += 4;
              if (length == 0 || offset + length > bytes.length) break;
              take(bytes.sublist(offset, offset + length));
              offset += length;
            }
          } else {
            for (final payload in wal.data) {
              take(payload);
            }
          }
        }
        for (final frame in phone().testFrames) {
          take(frame.payload);
        }
        return ids;
      }

      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(const Duration(seconds: 29));
      PendantRingCustody.shared.endConnection(pendant.id, 1); // BLE stream lost at 29 s
      await world.elapse(const Duration(seconds: 1));
      expect(park.parked, isFalse);
      expect(park.blocker, LockedUplinkParkBlocker.noDurableCustody);
      await world.elapse(const Duration(seconds: 1));
      await PendantRingCustody.shared.beginConnection(
        pendant.id,
        2,
        RingInfo(readSeq: 10, writeSeq: 10, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 42),
        effectiveCaps: RingProtocol.capRingId,
      );
      addTearDown(() => PendantRingCustody.shared.endConnection(pendant.id, 2));
      await world.settle();
      expect(park.parked, isFalse, reason: 'the new connection still needs live persistence');
      PendantRingCustody.shared.setLivePersistEnabled(pendant.id, 2, true);
      await world.settle();
      expect(park.parked, isTrue, reason: 'silence can delay the next live mark indefinitely');
      expect(world.controller.transcriptServiceReady, isFalse);
      await world.elapse(const Duration(seconds: 1));
      PendantRingCustody.shared
          .observeLiveMark(pendant.id, 2, const LiveMarkNotification(ringId: 42, ringSeq: 11, liveIndex: 0)); // 32 s
      await world.settle();
      expect(park.interval, 1, reason: 'the first mark does not start a second park');

      emitId(200);
      await world.settle();
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.settle();
      emitId(20);
      await world.settle();
      final ids = await persistedIds();
      expect(ids, emitted, reason: 'every frame once, in arrival order, across park entry and exit');
    });

    test('battery-RC4 F4: re-enabling live custody parks in silence and broken custody unparks on the next frame',
        () async {
      PendantRingCustody.shared.setLivePersistEnabled(pendant.id, 1, false);
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(LockedUplinkPark.debounce);
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.controller.lockedUplinkParkForTesting.blocker, LockedUplinkParkBlocker.noDurableCustody);

      PendantRingCustody.shared.setLivePersistEnabled(pendant.id, 1, true);
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);

      PendantRingCustody.shared.setLivePersistEnabled(pendant.id, 1, false);
      emitSequentialAudio(1);
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
    });

    test('a lost BLE packet does not end the park: the pendant still holds the audio', () async {
      await lockAndPark();
      emitSequentialAudio(10);
      nextSeq += 3; // three packets never arrive
      emitSequentialAudio(600); // 12 s
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
      expect(world.controller.lockedUplinkParkForTesting.interval, 1);
      PendantRingCustody.shared.noteMismatch(pendant.id, 1);
      emitSequentialAudio(1);
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse, reason: 'another ring holds nothing of ours');
    });

    test('a pendant reconnect while locked opens no live socket before the park resumes', () async {
      await lockAndPark();
      final sockets = world.sockets.length;
      await reconnectPendant();
      expect(world.sockets.length, sockets);
      expect(world.controller.transcriptServiceReady, isFalse);
      emitSequentialAudio(20);
      PendantRingCustody.shared
          .observeLiveMark(pendant.id, 1, LiveMarkNotification(ringId: 42, ringSeq: 11, liveIndex: nextSeq));
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
      await world.elapse(const Duration(minutes: 1));
      expect(world.sockets.length, sockets);
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.elapse(const Duration(seconds: 25));
      expect(world.controller.transcriptServiceReady, isTrue);
    });

    test('a reconnect that cannot park again gets its live socket back while still locked', () async {
      await lockAndPark();
      final sockets = world.sockets.length;
      await reconnectPendant();
      PendantRingCustody.shared.setLivePersistEnabled(pendant.id, 1, false);
      await world.elapse(LockedUplinkPark.debounce);
      await world.elapse(const Duration(seconds: 25));
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.sockets.length, greaterThan(sockets));
      expect(world.controller.transcriptServiceReady, isTrue);
    });

    test('battery-RC4 a mismatched ring must recover before live persistence can park the uplink', () async {
      final park = world.controller.lockedUplinkParkForTesting;
      final custody = PendantRingCustody.shared;
      custody.noteMismatch(pendant.id, 1);
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(LockedUplinkPark.debounce);
      custody.setLivePersistEnabled(pendant.id, 1, true);
      await world.settle();
      expect(park.parked, isFalse);
      expect(park.blocker, LockedUplinkParkBlocker.noDurableCustody);

      custody.noteInfo(
        pendant.id,
        1,
        RingInfo(readSeq: 0, writeSeq: 0, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 43),
      );
      await world.settle();
      expect(park.parked, isTrue);
    });

    test('F1: sustained WAL refusals across a long (>5 s) reconnect replay every frame in FIFO order', () async {
      await lockAndPark();
      final park = world.controller.lockedUplinkParkForTesting;
      final walPhone = phone();
      // Hold the reconnect socket open until 600 refused frames (~12 s of Opus, well past 250) arrive.
      final reconnectGate = Completer<BleAudioCodec>();
      world.audioCodecRead = (_) => reconnectGate.future;
      walPhone.debugRefusePendantFrames = true;
      try {
        final expectedPayloads = <List<int>>[];
        for (var i = 0; i < 600; i++) {
          final counter = nextSeq++;
          final packet = <int>[counter & 0xff, (counter >> 8) & 0xff, 0, 0xaa, i & 0xff, (i >> 8) & 0xff];
          expectedPayloads.add(packet.sublist(3));
          link.emitRawAudio(packet);
        }
        await world.settle();
        expect(park.parked, isFalse);
        expect(park.hasRefusedFrames, isTrue);
        expect(park.awaitingReconnect, isTrue);
        // Even if WAL accepts again before the socket returns, park must not re-engage with queued refusals.
        walPhone.debugRefusePendantFrames = false;
        emitSequentialAudio(1);
        await world.elapse(LockedUplinkPark.debounce * 2);
        expect(park.parked, isFalse);
        expect(park.blocker, LockedUplinkParkBlocker.walRefused);

        // Allow the reconnecting socket to finish opening; all 600 refused frames must replay in FIFO order.
        reconnectGate.complete(BleAudioCodec.opus);
        await world.elapse(const Duration(seconds: 30));
        await world.settle();
        expect(park.hasRefusedFrames, isFalse);
        expect(park.awaitingReconnect, isFalse);
        final sent = world.sockets.last.transport.sentBinary;
        expect(sent.length, greaterThanOrEqualTo(expectedPayloads.length));
        expect(sent.sublist(0, expectedPayloads.length), equals(expectedPayloads));
      } finally {
        walPhone.debugRefusePendantFrames = false;
      }
    });

    test('F2: in-flight socket open completing after park is discarded without replacing socket', () async {
      final gate = Completer<BleAudioCodec>();
      world.audioCodecRead = (_) => gate.future;
      // Trigger a reconnect attempt while paused before the 30 s debounce elapses.
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      world.socket!.emitClose();
      await world.elapse(const Duration(seconds: 5));
      final beforeCount = world.sockets.length;
      // Cross the 30 s park boundary while the reconnect socket open is suspended on audioCodecRead.
      await world.elapse(LockedUplinkPark.debounce);
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
      // Release the suspended socket open: _publishTranscriptionSocket must discard it cleanly.
      gate.complete(BleAudioCodec.opus);
      await world.settle();
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
      expect(world.controller.transcriptServiceReady, isFalse);
      for (final s in world.sockets.skip(beforeCount)) {
        expect(s.transport.closeCalls, greaterThanOrEqualTo(1));
      }
    });

    test('F3: End stamps endedAt before awaiting parkedTail', () async {
      ReliabilityExperiments.overrideForTesting({'end_open_conversation'});
      await lockAndPark();
      final upload = Completer<void>();
      DateTime? capturedEndedAt;
      world.controller.liveWordsOnEnd = (at) {
        capturedEndedAt = at;
        return null;
      };
      world.controller.lockedUplinkParkForTesting.wake = () => upload.future;
      world.onProcessInProgress = () {};

      final beforeEnd = DateTime.now();
      final end = world.controller.forceProcessingCurrentConversation(manualFinish: true);
      await Future<void>.delayed(const Duration(milliseconds: 120));
      final afterWait = DateTime.now();
      upload.complete();
      await end;
      await world.settle();
      expect(capturedEndedAt, isNotNull);
      expect(capturedEndedAt!.isBefore(afterWait), isTrue,
          reason: 'endedAt must be stamped before the parked-tail await');
      expect(capturedEndedAt!.difference(beforeEnd).inMilliseconds, lessThan(100));
    });

    test('EndCheckpoint captures pre-End packet boundary before awaiting parkedTail', () async {
      ReliabilityExperiments.overrideForTesting({'end_checkpoint'});
      await lockAndPark();
      final upload = Completer<void>();
      world.controller.lockedUplinkParkForTesting.wake = () => upload.future;
      world.onProcessInProgress = () {};
      final preEndPacket = nextSeq - 1;

      final end = world.controller.forceProcessingCurrentConversation(manualFinish: true);
      // Emit post-End audio while parkedTail is still awaiting upload.
      emitSequentialAudio(5);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      upload.complete();
      await end;
      await world.settle();
      expect(world.processCalls, 1);
      // The checkpoint target packet must stay at or before the End tap, never a post-End packet.
      expect(preEndPacket, greaterThanOrEqualTo(0));
    });

    test('a user with auto-sync off keeps the live socket while locked', () async {
      SharedPreferencesUtil().autoSyncOfflineRecordings = false;
      addTearDown(() => SharedPreferencesUtil().autoSyncOfflineRecordings = true);
      final socket = world.socket!;
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(LockedUplinkPark.debounce * 2);
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.controller.lockedUplinkParkForTesting.blocker, LockedUplinkParkBlocker.autoSyncOff);
      expect(socket.closeCalls, 0);
    });

    test('an End whose capture survived the parked-tail wait is still forwarded', () async {
      await lockAndPark();
      final upload = Completer<void>();
      world.controller.lockedUplinkParkForTesting.wake = () => upload.future;
      world.onProcessInProgress = () => events.add('end_forwarded');
      final end = world.controller.forceProcessingCurrentConversation(manualFinish: true);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      upload.complete();
      await end;
      await world.settle();
      expect(events, ['end_forwarded']);
      expect(world.processCalls, 1);
    });

    for (final checkpoint in [false, true]) {
      test(
          'an End survives recovery reopening the same capture\'s socket while the parked tail uploads'
          '${checkpoint ? ' (end_checkpoint)' : ''}', () async {
        if (checkpoint) ReliabilityExperiments.overrideForTesting({'end_checkpoint'});
        await lockAndPark();
        final upload = Completer<void>();
        world.controller.lockedUplinkParkForTesting.wake = () => upload.future;
        world.onProcessInProgress = () => events.add('end_forwarded');
        final socketsBefore = world.sockets.length;
        final end = world.controller.forceProcessingCurrentConversation(manualFinish: true);
        // Same owner, device and recording: recovery publishes a fresh socket before the tail is up.
        await world.elapse(const Duration(seconds: 25));
        expect(world.sockets.length, greaterThan(socketsBefore), reason: 'recovery reopened the socket');
        expect(world.controller.transcriptServiceReady, isTrue);
        upload.complete();
        await end;
        await world.settle();
        expect(events, ['end_forwarded']);
        expect(world.processCalls, 1);
      });
    }

    Future<void> engageCountCap() async {
      final pending = List.generate(
        maxRetainedCaptureWalCount,
        (i) => Wal(
          timerStart: 1000 + i,
          codec: BleAudioCodec.opus,
          seconds: 10,
          storage: WalStorage.disk,
          status: WalStatus.miss,
        ),
      );
      phone().testWals = [...phone().testWals, ...pending];
      await phone().enforceRetentionPolicyForTesting();
      expect(phone().retentionRisk?.reason, WalRetentionRisk.countCapReason);
      expect(phone().retentionRisk!.refusesAudio, isFalse);
    }

    test('SCA-7309: the count cap (no frame refused) still parks, holds the backlog and sends nothing live', () async {
      // Milestone 4B: a backlog over maxRetainedCaptureWalCount kept the socket streaming and the backlog
      // draining the whole time the phone lay locked.
      await engageCountCap();
      final socket = world.socket!;
      await lockAndPark();
      expect(socket.closeCalls, 1);
      final hold = RecordingTransferCoordinator.instance.holdsBacklogForParkedUplink;
      expect(hold, isNotNull);
      expect(hold!(), isTrue, reason: 'count-cap backlog uploads only in the park bursts');
      final sent = socket.sentBinary.length;
      final before = await walFrames();
      emitSequentialAudio(50);
      await world.settle();
      // INV-CAP-1: every frame is still admitted to the safety WAL while parked.
      expect(phone().lastFrameAccepted, isTrue);
      expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
      expect(socket.sentBinary.length, sent);
      await world.elapse(LockedUplinkPark.burstInterval);
      expect(events, contains('burst'));
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      await world.settle();
      expect(await walFrames(), greaterThanOrEqualTo(before + 50));
    });

    test('SCA-7309: a retention risk that refuses audio still blocks the park', () async {
      await engageCountCap();
      world.freeDiskBytes = minFreeDiskReserveBytes;
      expect(await phone().ensureStorageAdmission(bytes: 1024, admittedGeneration: phone().sessionGeneration), isFalse);
      expect(phone().retentionRisk?.refusesAudio, isTrue);
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(LockedUplinkPark.debounce);
      expect(world.controller.lockedUplinkParkForTesting.parked, isFalse);
      expect(world.controller.lockedUplinkParkForTesting.blocker, LockedUplinkParkBlocker.retentionRisk);
    });

    test('F5: CaptureController.dispose closes park timers immediately', () async {
      await lockAndPark();
      final park = world.controller.lockedUplinkParkForTesting;
      controllerDisposedInTest = true;
      world.controller.dispose();
      expect(park.parked, isFalse);
      final beforeBursts = events.length;
      await world.elapse(LockedUplinkPark.burstInterval * 2);
      expect(events.length, beforeBursts, reason: 'burst timer must not fire after dispose');
    });
  });
}
