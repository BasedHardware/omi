import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_stall_ledger.dart';
import 'package:omi/services/capture/capture_stall_notice.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/experiments/capture_stall_nudge.dart';

// SCA-6567 lane A: capture-stall detection on the existing monitor seams (injectable now, flag).
void main() {
  late DateTime now;
  late String? variant;
  late int flagReads;
  late CaptureStallLedger ledger;

  CaptureWedgeMonitor makeMonitor({
    CaptureStallNudgePolicy? policy,
    bool withPolicy = true,
    Future<void> Function()? transferRetry,
    Future<void> Function(String deviceId)? bleRetry,
  }) =>
      CaptureWedgeMonitor(
        now: () => now,
        featureGate: () async => true,
        track: (_, __) {},
        bleRetry: bleRetry ?? (_) async {},
        transferRetry: transferRetry,
        appBuild: () => '1',
        platform: () => 'ios',
        stallNudgePolicy: withPolicy
            ? (policy ??
                CaptureStallNudgePolicy(readVariant: (key) async {
                  expect(key, 'capture-stall-nudge-v1');
                  flagReads++;
                  return variant;
                }))
            : null,
        stallLedger: ledger,
      );

  // 20 min waiting on the phone across two WALs.
  CaptureStallSnapshot phoneStuck({
    Map<String, String> states = const {'w1': 'miss:0', 'w2': 'miss:0'},
    int seconds = 1200,
    bool network = true,
  }) =>
      CaptureStallSnapshot(
        phonePendingSeconds: seconds,
        phoneWalStates: states,
        hasNetwork: network,
        connectedDeviceId: null,
        devicePendingSeconds: 0,
        deviceOffsets: const {},
      );

  // 40 min on a connected device across two on-device WALs.
  CaptureStallSnapshot deviceStuck({
    String? deviceId = 'omi-1',
    int seconds = 2400,
    Map<String, int> offsets = const {'d1': 100, 'd2': 0},
  }) =>
      CaptureStallSnapshot(
        phonePendingSeconds: 0,
        phoneWalStates: const {},
        hasNetwork: true,
        connectedDeviceId: deviceId,
        devicePendingSeconds: seconds,
        deviceOffsets: offsets,
      );

  setUp(() {
    now = DateTime(2026, 12, 4, 9);
    variant = 'live';
    flagReads = 0;
    ledger = CaptureStallLedger.memory();
  });

  group('condition A: phone queue not uploading', () {
    test('fires after 6 h with no progress, and clears when an upload succeeds', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 5, minutes: 59));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull, reason: 'under the 6 h window');

      now = now.add(const Duration(minutes: 1));
      await monitor.observeCaptureStall(phoneStuck());
      expect(
        monitor.captureStallNotice,
        const CaptureStallNotice(
          condition: CaptureStallCondition.phoneQueueNotUploading,
          pendingAudio: Duration(minutes: 20),
          stalledFor: Duration(hours: 6),
        ),
      );

      now = now.add(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull, reason: 'a successful upload is progress');
    });

    test('clears when a WAL leaves the queue', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 7));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.phoneQueueNotUploading);

      await monitor.observeCaptureStall(phoneStuck(states: const {'w2': 'miss:0'}, seconds: 900));
      expect(monitor.captureStallNotice, isNull);
    });

    test('a queue that keeps retrying is catching up and never fires', () async {
      final monitor = makeMonitor();
      for (var hour = 0; hour <= 12; hour++) {
        await monitor.observeCaptureStall(phoneStuck(states: {'w1': 'miss:${hour % 3}', 'w2': 'miss:0'}));
        expect(monitor.captureStallNotice, isNull, reason: 'hour $hour');
        now = now.add(const Duration(hours: 1));
      }
    });

    test('new recordings joining a stuck queue are not progress', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(
        phoneStuck(states: const {'w1': 'miss:0', 'w2': 'miss:0', 'w3': 'miss:0'}, seconds: 1800),
      );
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.phoneQueueNotUploading);
      expect(monitor.captureStallNotice?.pendingAudio, const Duration(minutes: 30));
    });

    test('a queue that was empty starts its window when audio first becomes eligible', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(states: const {}, seconds: 0));
      now = now.add(const Duration(hours: 7));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull, reason: 'the released audio has not waited yet');
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice?.stalledFor, const Duration(hours: 6));
    });

    test('under 10 min pending never fires', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(seconds: 599));
      now = now.add(const Duration(hours: 12));
      await monitor.observeCaptureStall(phoneStuck(seconds: 599));
      expect(monitor.captureStallNotice, isNull);
    });

    test('no network is waiting, not a stall, and restarts the window', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 7));
      await monitor.observeCaptureStall(phoneStuck(network: false));
      expect(monitor.captureStallNotice, isNull);
      now = now.add(const Duration(hours: 1));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull, reason: 'the 6 h accrues again from the offline observation');
    });

    test('an offline observation followed by a long quiet gap restarts the window when online', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(network: false));
      now = now.add(const Duration(hours: 7));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull, reason: 'the offline hours never count');
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice?.stalledFor, const Duration(hours: 6));
    });

    test('a connectivity restore seen by no inventory refresh restarts the window', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 6)); // offline most of this, never refreshed
      monitor.noteConnectivityRestored();
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull, reason: 'the 6 h restarts at the reconnect');
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice?.stalledFor, const Duration(hours: 6));
    });

    test('the window survives a short restart through the ledger', () async {
      final first = makeMonitor();
      await first.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 6, minutes: 10));
      await first.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(minutes: 20));
      final restarted = makeMonitor();
      await restarted.observeCaptureStall(phoneStuck());
      expect(restarted.captureStallNotice?.condition, CaptureStallCondition.phoneQueueNotUploading);
      expect(restarted.captureStallNotice?.stalledFor, const Duration(hours: 6, minutes: 30));
    });

    test('a restart after a long unobserved gap starts the window again', () async {
      await makeMonitor().observeCaptureStall(phoneStuck());
      // Killed for 6.5 h: the phone may have been offline all that time, unseen.
      now = now.add(const Duration(hours: 6, minutes: 30));
      final restarted = makeMonitor();
      await restarted.observeCaptureStall(phoneStuck());
      expect(restarted.captureStallNotice, isNull);
      now = now.add(const Duration(hours: 6));
      await restarted.observeCaptureStall(phoneStuck());
      expect(restarted.captureStallNotice?.stalledFor, const Duration(hours: 6));
    });
  });

  group('condition B: audio stuck on a connected capture device', () {
    test('fires after 6 h with no drain progress, and clears when an offset advances', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      expect(
        monitor.captureStallNotice,
        const CaptureStallNotice(
          condition: CaptureStallCondition.audioStuckOnDevice,
          pendingAudio: Duration(minutes: 40),
          stalledFor: Duration(hours: 6),
        ),
      );

      await monitor.observeCaptureStall(deviceStuck(offsets: const {'d1': 4196, 'd2': 0}));
      expect(monitor.captureStallNotice, isNull, reason: 'a storage offset advanced');
    });

    test('clears when the seconds on the device fall', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 8));
      await monitor.observeCaptureStall(deviceStuck());
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.audioStuckOnDevice);
      await monitor.observeCaptureStall(deviceStuck(seconds: 2000));
      expect(monitor.captureStallNotice, isNull);
    });

    test('a download whose fraction rises is progress even with seconds and offsets fixed', () async {
      final monitor = makeMonitor();
      CaptureStallSnapshot downloading(double fraction) => CaptureStallSnapshot(
            phonePendingSeconds: 0,
            phoneWalStates: const {},
            hasNetwork: true,
            connectedDeviceId: 'omi-1',
            devicePendingSeconds: 2400,
            deviceOffsets: const {'sdcard:1': 0},
            deviceDownloadFractions: {'sdcard:1': fraction},
          );
      for (var hour = 0; hour <= 12; hour++) {
        await monitor.observeCaptureStall(downloading(hour / 20));
        expect(monitor.captureStallNotice, isNull, reason: 'hour $hour');
        now = now.add(const Duration(hours: 1));
      }
      await monitor.observeCaptureStall(downloading(12 / 20));
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(downloading(12 / 20));
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.audioStuckOnDevice,
          reason: 'a fraction that stops rising is a stall again');
    });

    test('a ring re-listed with a new WAL id keeps its slot key, so a stuck ring still fires', () {
      Wal ring(int timerStart) => Wal(
            timerStart: timerStart,
            codec: BleAudioCodec.opus,
            seconds: 2400,
            storage: WalStorage.sdcard,
            fileNum: -1,
            device: 'omi-1',
          );
      final first = ring(1000);
      final relisted = ring(1015);
      expect(first.id, isNot(relisted.id));
      expect(SyncProvider.captureStallDeviceSlot(first), SyncProvider.captureStallDeviceSlot(relisted));
    });

    test('a draining device is catching up and never fires', () async {
      final monitor = makeMonitor();
      var offset = 0;
      for (var hour = 0; hour <= 12; hour++) {
        offset += 512;
        // Recording adds audio as fast as it drains, so pending seconds stay flat; offsets move.
        await monitor.observeCaptureStall(deviceStuck(offsets: {'d1': offset, 'd2': 0}));
        expect(monitor.captureStallNotice, isNull, reason: 'hour $hour');
        now = now.add(const Duration(hours: 1));
      }
    });

    test('a disconnected device with audio on it never fires', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      now = now.add(const Duration(hours: 24));
      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      expect(monitor.captureStallNotice, isNull);
    });

    test('disconnecting clears a fired stall, and a reconnect starts the window again', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 7));
      await monitor.observeCaptureStall(deviceStuck());
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.audioStuckOnDevice);

      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      expect(monitor.captureStallNotice, isNull);
      now = now.add(const Duration(minutes: 1));
      await monitor.observeCaptureStall(deviceStuck());
      expect(monitor.captureStallNotice, isNull);
    });

    test('under 30 min on the device never fires', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck(seconds: 1799));
      now = now.add(const Duration(hours: 12));
      await monitor.observeCaptureStall(deviceStuck(seconds: 1799));
      expect(monitor.captureStallNotice, isNull);
    });

    test('B outranks A in the single notice', () async {
      final monitor = makeMonitor();
      const both = CaptureStallSnapshot(
        phonePendingSeconds: 1200,
        phoneWalStates: {'w1': 'miss:0'},
        hasNetwork: true,
        connectedDeviceId: 'omi-1',
        devicePendingSeconds: 2400,
        deviceOffsets: {'d1': 0},
      );
      await monitor.observeCaptureStall(both);
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(both);
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.audioStuckOnDevice);
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.phoneFired, isTrue);
      expect(day?.deviceFired, isTrue);
    });
  });

  group('Home Retry (retryCaptureStall)', () {
    test('with condition B active it runs the injected transfer retry, once at a time', () async {
      var transfers = 0;
      final bleRetries = <String>[];
      final gate = Completer<void>();
      final monitor = makeMonitor(
        transferRetry: () {
          transfers++;
          return gate.future;
        },
        bleRetry: (id) async => bleRetries.add(id),
      );
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.audioStuckOnDevice);
      expect(monitor.visiblePrompt, isNull, reason: 'the stall never takes an episode slot');

      monitor.retryCaptureStall();
      monitor.retryCaptureStall();
      expect(transfers, 1, reason: 'a second tap while the first runs is ignored');
      gate.complete();
      await Future<void>.delayed(Duration.zero);
      monitor.retryCaptureStall();
      expect(transfers, 2);
      expect(bleRetries, isEmpty);
    });

    test('without a condition B notice it does nothing', () async {
      var transfers = 0;
      final monitor = makeMonitor(transferRetry: () async => transfers++);
      monitor.retryCaptureStall();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice?.condition, CaptureStallCondition.phoneQueueNotUploading);
      monitor.retryCaptureStall();
      expect(transfers, 0);
    });

    test('in shadow there is no notice, so Retry does nothing', () async {
      variant = 'shadow';
      var transfers = 0;
      final monitor = makeMonitor(transferRetry: () async => transfers++);
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      monitor.retryCaptureStall();
      expect(transfers, 0);
    });
  });

  group('capture-stall-nudge-v1', () {
    Future<CaptureWedgeMonitor> stalled() async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(phoneStuck());
      return monitor;
    }

    test('live sets the notice and records a shown day', () async {
      variant = 'live';
      final monitor = await stalled();
      expect(monitor.captureStallNotice, isNotNull);
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.toDailyProperties(), {
        'capture_stall_variant': 'live',
        'capture_stall_phone_fired': true,
        'capture_stall_device_fired': false,
        'capture_stall_shown': true,
        'capture_stall_cleared_24h': false,
      });
    });

    test('shadow detects and records the day but never sets the notice', () async {
      variant = 'shadow';
      final monitor = await stalled();
      expect(monitor.captureStallNotice, isNull);
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.variant, CaptureStallDayVariant.shadow);
      expect(day?.phoneFired, isTrue);
      expect(day?.shown, isFalse, reason: 'fired is never reported as shown');
    });

    test('off detects nothing and writes nothing', () async {
      variant = 'off';
      final monitor = await stalled();
      expect(monitor.captureStallNotice, isNull);
      expect(await ledger.dayRecord(DateTime(2026, 12, 4)), isNull);
      expect(await ledger.loadClocks(), isNull);
    });

    test('switching to off clears a live notice', () async {
      final monitor = await stalled();
      expect(monitor.captureStallNotice, isNotNull);
      variant = 'off';
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull);
    });

    test('an unset flag is shadow and recorded as unresolved', () async {
      variant = null;
      final monitor = await stalled();
      expect(monitor.captureStallNotice, isNull, reason: 'a client that cannot read the flag never shows the row');
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.variant, CaptureStallDayVariant.unresolved);
    });

    test('a failed read keeps the last resolved variant', () async {
      var fail = false;
      final policy = CaptureStallNudgePolicy(readVariant: (_) async {
        if (fail) throw StateError('store unavailable');
        return 'shadow';
      });
      expect(await policy.mode(), CaptureStallNudgeMode.shadow);
      fail = true;
      expect(await policy.mode(), CaptureStallNudgeMode.shadow);
      expect(policy.resolved, isTrue);
      expect(await CaptureStallNudgePolicy(readVariant: (_) async => throw StateError('x')).mode(),
          CaptureStallNudgeMode.shadow);
    });

    test('a monitor composed without a policy is off', () async {
      final monitor = makeMonitor(withPolicy: false);
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 7));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull);
      expect(flagReads, 0);
    });
  });

  group('day record', () {
    test('a stall that clears within 24 h marks its fire day cleared', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 3));
      await monitor.observeCaptureStall(deviceStuck(seconds: 600));
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.deviceFired, isTrue);
      expect(day?.cleared24h, isTrue);
      expect(day?.variant, CaptureStallDayVariant.live);
    });

    test('a stall still holding after 24 h is not marked cleared', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 25));
      await monitor.observeCaptureStall(deviceStuck(seconds: 600));
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.cleared24h, isFalse);
    });

    test('a day evaluated with nothing stuck records false, not absent', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(seconds: 0, states: const {}));
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.phoneFired, isFalse);
      expect(day?.deviceFired, isFalse);
    });

    test('reset drops the clocks, the day rows and the notice', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNotNull);
      monitor.reset();
      expect(monitor.captureStallNotice, isNull);
      await monitor.observeCaptureStall(phoneStuck());
      expect(monitor.captureStallNotice, isNull, reason: 'the next account starts its own window');
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.phoneFired, isFalse);
    });
  });
}
