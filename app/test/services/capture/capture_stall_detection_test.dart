import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_stall_ledger.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/experiments/capture_stall_nudge.dart';

// SCA-6567: capture-stall detection on the existing monitor seams (injectable now, flag). Nothing
// is shown (ruling 15, 2026-12-04); tests read the monitor's last verdict and the day record.

/// The stall the monitor last judged, B before A, or null.
({bool onDevice, Duration pending, Duration stalledFor})? stall(CaptureWedgeMonitor monitor) {
  final v = monitor.debugLastCaptureStallVerdict;
  if (v == null) return null;
  if (v.deviceFired) return (onDevice: true, pending: v.devicePending, stalledFor: v.deviceStalledFor);
  if (v.phoneFired) return (onDevice: false, pending: v.phonePending, stalledFor: v.phoneStalledFor);
  return null;
}

void main() {
  late DateTime now;
  late String? variant;
  late int flagReads;
  late CaptureStallLedger ledger;

  CaptureWedgeMonitor makeMonitor({
    CaptureStallNudgePolicy? policy,
    bool withPolicy = true,
  }) =>
      CaptureWedgeMonitor(
        now: () => now,
        featureGate: () async => true,
        track: (_, __) {},
        bleRetry: (_) async {},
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

  /// Lets [duration] pass with the transfer watchdog's 10 min refresh, as a running process does
  /// while work is pending, then observes [snapshot] once more at the end.
  Future<void> keepObserving(CaptureWedgeMonitor monitor, Duration duration, CaptureStallSnapshot snapshot) async {
    final end = now.add(duration);
    while (now.isBefore(end)) {
      final step =
          end.difference(now) < const Duration(minutes: 10) ? end.difference(now) : const Duration(minutes: 10);
      now = now.add(step);
      await monitor.observeCaptureStall(snapshot);
    }
  }

  setUp(() {
    now = DateTime(2026, 12, 4, 9);
    variant = 'shadow';
    flagReads = 0;
    ledger = CaptureStallLedger.memory();
  });

  group('condition A: phone queue not uploading', () {
    test('fires after 6 h with no progress, and clears when an upload succeeds', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 5, minutes: 59), phoneStuck());
      expect(stall(monitor), isNull, reason: 'under the 6 h window');

      await keepObserving(monitor, const Duration(minutes: 1), phoneStuck());
      expect(
        stall(monitor),
        (onDevice: false, pending: const Duration(minutes: 20), stalledFor: const Duration(hours: 6)),
      );

      now = now.add(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(stall(monitor), isNull, reason: 'a successful upload is progress');
    });

    test('clears when a WAL leaves the queue', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 7), phoneStuck());
      expect(stall(monitor)?.onDevice, isFalse);

      await monitor.observeCaptureStall(phoneStuck(states: const {'w2': 'miss:0'}, seconds: 900));
      expect(stall(monitor), isNull);
    });

    test('a queue that keeps retrying is catching up and never fires', () async {
      final monitor = makeMonitor();
      for (var hour = 0; hour <= 12; hour++) {
        await monitor.observeCaptureStall(phoneStuck(states: {'w1': 'miss:${hour % 3}', 'w2': 'miss:0'}));
        expect(stall(monitor), isNull, reason: 'hour $hour');
        now = now.add(const Duration(hours: 1));
      }
    });

    test('new recordings joining a stuck queue are not progress', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6),
          phoneStuck(states: const {'w1': 'miss:0', 'w2': 'miss:0', 'w3': 'miss:0'}, seconds: 1800));
      expect(stall(monitor)?.onDevice, isFalse);
      expect(stall(monitor)?.pending, const Duration(minutes: 30));
    });

    test('a queue that was empty starts its window when audio first becomes eligible', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(states: const {}, seconds: 0));
      now = now.add(const Duration(minutes: 20));
      await monitor.observeCaptureStall(phoneStuck());
      expect(stall(monitor), isNull, reason: 'the released audio has not waited yet');
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      expect(stall(monitor)?.stalledFor, const Duration(hours: 6));
    });

    test('under 10 min pending never fires', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(seconds: 599));
      await keepObserving(monitor, const Duration(hours: 12), phoneStuck(seconds: 599));
      expect(stall(monitor), isNull);
    });

    test('no network is waiting, not a stall, and restarts the window', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 7), phoneStuck(network: false));
      expect(stall(monitor), isNull);
      await keepObserving(monitor, const Duration(hours: 1), phoneStuck());
      expect(stall(monitor), isNull, reason: 'the 6 h accrues again from the offline observation');
    });

    test('an offline observation followed by a long quiet gap restarts the window when online', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(network: false));
      now = now.add(const Duration(minutes: 25));
      await monitor.observeCaptureStall(phoneStuck());
      expect(stall(monitor), isNull, reason: 'the offline hours never count');
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      expect(stall(monitor)?.stalledFor, const Duration(hours: 6));
    });

    test('a connectivity restore seen by no inventory refresh restarts the window', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 5, minutes: 40), phoneStuck());
      now = now.add(const Duration(minutes: 25)); // offline for this, never refreshed
      monitor.noteConnectivityRestored();
      await monitor.observeCaptureStall(phoneStuck());
      expect(stall(monitor), isNull, reason: 'the 6 h restarts at the reconnect');
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      expect(stall(monitor)?.stalledFor, const Duration(hours: 6));
    });

    test('the window survives a short restart through the ledger', () async {
      final first = makeMonitor();
      await first.observeCaptureStall(phoneStuck());
      await keepObserving(first, const Duration(hours: 6, minutes: 10), phoneStuck());
      now = now.add(const Duration(minutes: 20));
      final restarted = makeMonitor();
      await restarted.observeCaptureStall(phoneStuck());
      expect(stall(restarted)?.onDevice, isFalse);
      expect(stall(restarted)?.stalledFor, const Duration(hours: 6, minutes: 30));
    });

    test('an upload right after a restart, before any refresh, is still progress', () async {
      final first = makeMonitor();
      await first.observeCaptureStall(phoneStuck());
      await keepObserving(first, const Duration(hours: 5, minutes: 50), phoneStuck());
      now = now.add(const Duration(minutes: 10));
      final restarted = makeMonitor();
      restarted.onUploadCompleted();
      await restarted.observeCaptureStall(phoneStuck());
      expect(stall(restarted), isNull, reason: 'the upload restarted the window before the first evaluation');
      expect((await ledger.loadClocks())?.phoneUploadedAt, now);
    });

    test('a restart after a long unobserved gap starts the window again', () async {
      await makeMonitor().observeCaptureStall(phoneStuck());
      // Killed for 6.5 h: the phone may have been offline all that time, unseen.
      now = now.add(const Duration(hours: 6, minutes: 30));
      final restarted = makeMonitor();
      await restarted.observeCaptureStall(phoneStuck());
      expect(stall(restarted), isNull);
      await keepObserving(restarted, const Duration(hours: 6), phoneStuck());
      expect(stall(restarted)?.stalledFor, const Duration(hours: 6));
    });
  });

  group('condition A: suspension and clearance (F2, F6)', () {
    test('a gap in a running process longer than the watchdog allows restarts the window', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 5), phoneStuck());
      // Suspended for 40 min: no watchdog refresh ran, so the phone may have been offline unseen.
      now = now.add(const Duration(minutes: 40));
      await monitor.observeCaptureStall(phoneStuck());
      expect(stall(monitor), isNull, reason: 'the suspended time never counts');
      await keepObserving(monitor, const Duration(hours: 5, minutes: 50), phoneStuck());
      expect(stall(monitor), isNull, reason: 'the window restarted at the resume');
      await keepObserving(monitor, const Duration(minutes: 10), phoneStuck());
      expect(stall(monitor)?.stalledFor, const Duration(hours: 6));
    });

    test('going offline after a fire is not a clearance; a later upload within 24 h is', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      expect(stall(monitor)?.onDevice, isFalse);
      await keepObserving(monitor, const Duration(hours: 1), phoneStuck(network: false));
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.phoneCleared24h, isFalse);
      // Retries running out drop the audio below the floor: still not a clearance.
      await keepObserving(monitor, const Duration(hours: 1), phoneStuck(states: const {}, seconds: 0));
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.phoneCleared24h, isFalse);
      now = now.add(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck(states: const {}, seconds: 0));
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.phoneCleared24h, isTrue);
      expect(day?.deviceCleared24h, isFalse);
    });
  });

  group('condition B: audio stuck on a connected capture device', () {
    test('fires after 6 h with no drain progress, and clears when an offset advances', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      expect(
        stall(monitor),
        (onDevice: true, pending: const Duration(minutes: 40), stalledFor: const Duration(hours: 6)),
      );

      await monitor.observeCaptureStall(deviceStuck(offsets: const {'d1': 4196, 'd2': 0}));
      expect(stall(monitor), isNull, reason: 'a storage offset advanced');
    });

    test('clears when the seconds on the device fall', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 8));
      await monitor.observeCaptureStall(deviceStuck());
      expect(stall(monitor)?.onDevice, isTrue);
      await monitor.observeCaptureStall(deviceStuck(seconds: 2000));
      expect(stall(monitor), isNull);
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
        expect(stall(monitor), isNull, reason: 'hour $hour');
        now = now.add(const Duration(hours: 1));
      }
      await monitor.observeCaptureStall(downloading(12 / 20));
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(downloading(12 / 20));
      expect(stall(monitor)?.onDevice, isTrue, reason: 'a fraction that stops rising is a stall again');
    });

    test('a ring re-listed with a new WAL id keeps its storage slot key', () {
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
        expect(stall(monitor), isNull, reason: 'hour $hour');
        now = now.add(const Duration(hours: 1));
      }
    });

    test('a disconnected device with audio on it never fires', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      now = now.add(const Duration(hours: 24));
      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      expect(stall(monitor), isNull);
    });

    test('disconnecting clears a fired stall, and a reconnect starts the window again', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 7));
      await monitor.observeCaptureStall(deviceStuck());
      expect(stall(monitor)?.onDevice, isTrue);

      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      expect(stall(monitor), isNull);
      now = now.add(const Duration(minutes: 1));
      await monitor.observeCaptureStall(deviceStuck());
      expect(stall(monitor), isNull);
    });

    test('under 30 min on the device never fires', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck(seconds: 1799));
      now = now.add(const Duration(hours: 12));
      await monitor.observeCaptureStall(deviceStuck(seconds: 1799));
      expect(stall(monitor), isNull);
    });

    test('A and B are judged and recorded together', () async {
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
      await keepObserving(monitor, const Duration(hours: 6), both);
      expect(stall(monitor)?.onDevice, isTrue);
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.phoneFired, isTrue);
      expect(day?.deviceFired, isTrue);
    });
  });

  group('capture-stall-nudge-v1', () {
    Future<CaptureWedgeMonitor> stalled() async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      return monitor;
    }

    test('shadow detects and records the day', () async {
      final monitor = await stalled();
      expect(stall(monitor)?.onDevice, isFalse);
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.toDailyProperties(), {
        'capture_stall_variant': 'shadow',
        'capture_stall_phone_fired': true,
        'capture_stall_device_fired': false,
        'capture_stall_phone_cleared_24h': false,
        'capture_stall_device_cleared_24h': false,
      });
    });

    test('live is read as shadow: this build shows nothing (SCA-6567 ruling 15)', () async {
      variant = 'live';
      final monitor = await stalled();
      expect(stall(monitor)?.onDevice, isFalse);
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.variant, CaptureStallDayVariant.shadow);
      expect(day?.phoneFired, isTrue);
    });

    test('off detects nothing and writes nothing', () async {
      variant = 'off';
      final monitor = await stalled();
      expect(stall(monitor), isNull);
      expect(await ledger.dayRecord(DateTime(2026, 12, 4)), isNull);
      expect(await ledger.loadClocks(), isNull);
    });

    test('switching to off drops the verdict', () async {
      final monitor = await stalled();
      expect(stall(monitor), isNotNull);
      variant = 'off';
      await monitor.observeCaptureStall(phoneStuck());
      expect(stall(monitor), isNull);
    });

    test('an unset flag is shadow and recorded as unresolved', () async {
      variant = null;
      final monitor = await stalled();
      expect(stall(monitor)?.onDevice, isFalse, reason: 'an unresolved client still measures');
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

    test('off also stops the connectivity and upload hooks from writing', () async {
      variant = 'off';
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      monitor.noteConnectivityRestored();
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(await ledger.loadClocks(), isNull);
    });

    test('an account change forgets the resolved variant', () async {
      variant = 'off';
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      expect(await ledger.dayRecord(DateTime(2026, 12, 4)), isNull);
      monitor.reset();
      variant = null; // the next account's flag store has no answer yet
      await monitor.observeCaptureStall(phoneStuck());
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.variant, CaptureStallDayVariant.unresolved);
    });

    test('the policy refreshes the flag store at most once an hour', () async {
      var refreshes = 0;
      String? stored;
      final policy = CaptureStallNudgePolicy(
        readVariant: (_) async => stored,
        refresh: () async {
          refreshes++;
          stored = 'off';
          return true;
        },
        now: () => now,
      );
      expect(await policy.mode(), CaptureStallNudgeMode.off, reason: 'an empty store is filled before the read');
      expect(refreshes, 1);
      now = now.add(const Duration(minutes: 59));
      await policy.mode();
      expect(refreshes, 1);
      now = now.add(const Duration(minutes: 1));
      await policy.mode();
      expect(refreshes, 2);
      policy.reset();
      await policy.mode();
      expect(refreshes, 3, reason: 'a new account refreshes at once');
    });

    test('a failed refresh still reads the store', () async {
      final policy = CaptureStallNudgePolicy(
        readVariant: (_) async => 'shadow',
        refresh: () async => throw StateError('offline'),
        now: () => now,
      );
      expect(await policy.mode(), CaptureStallNudgeMode.shadow);
      expect(policy.resolved, isTrue);
    });

    test('a monitor composed without a policy is off', () async {
      final monitor = makeMonitor(withPolicy: false);
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 7), phoneStuck());
      expect(stall(monitor), isNull);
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
      expect(day?.deviceCleared24h, isTrue);
      expect(day?.phoneCleared24h, isFalse);
      expect(day?.variant, CaptureStallDayVariant.shadow);
    });

    test('a stall still holding after 24 h is not marked cleared', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 25));
      await monitor.observeCaptureStall(deviceStuck(seconds: 600));
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.deviceCleared24h, isFalse);
    });

    test('a disconnect after a fire is not a clearance; draining after the reconnect is', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      now = now.add(const Duration(hours: 1));
      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.deviceCleared24h, isFalse);
      now = now.add(const Duration(hours: 1));
      await monitor.observeCaptureStall(deviceStuck());
      await monitor.observeCaptureStall(deviceStuck(offsets: const {'d1': 4196, 'd2': 0}));
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.deviceCleared24h, isTrue);
    });

    test('clearance is recorded per condition', () async {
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
      await keepObserving(monitor, const Duration(hours: 6), both);
      await monitor.observeCaptureStall(const CaptureStallSnapshot(
        phonePendingSeconds: 1200,
        phoneWalStates: {'w1': 'miss:0'},
        hasNetwork: true,
        connectedDeviceId: 'omi-1',
        devicePendingSeconds: 2400,
        deviceOffsets: {'d1': 512},
      ));
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.toDailyProperties(), {
        'capture_stall_variant': 'shadow',
        'capture_stall_phone_fired': true,
        'capture_stall_device_fired': true,
        'capture_stall_phone_cleared_24h': false,
        'capture_stall_device_cleared_24h': true,
      });
    });

    test('a day evaluated with nothing stuck records false, not absent', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck(seconds: 0, states: const {}));
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.phoneFired, isFalse);
      expect(day?.deviceFired, isFalse);
    });

    test('reset drops the clocks, the day rows and the verdict', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      expect(stall(monitor), isNotNull);
      monitor.reset();
      expect(stall(monitor), isNull);
      await monitor.observeCaptureStall(phoneStuck());
      expect(stall(monitor), isNull, reason: 'the next account starts its own window');
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.phoneFired, isFalse);
    });
  });
}
