import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_stall_episode.dart';
import 'package:omi/services/capture/capture_stall_ledger.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/experiments/capture_stall_nudge.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

// SCA-6567: the capture-stall episode events, each condition's entry and clear, each sent at most
// once per local day. Nothing is shown (ruling 15, 2026-12-04); tests read what the monitor handed
// its sink and the marks the day record keeps.

const entered = CaptureStallEpisodeTransition.entered;
const cleared = CaptureStallEpisodeTransition.cleared;
const phoneQueue = CaptureStallEpisodeCondition.phoneQueue;
const deviceAudio = CaptureStallEpisodeCondition.deviceAudio;

CaptureStallTransition episode(
  CaptureStallEpisodeTransition transition,
  CaptureStallEpisodeCondition condition, {
  int pendingSeconds = 0,
  int stalledHours = 0,
  bool networkUp = true,
  bool deviceConnected = false,
}) =>
    CaptureStallTransition(
      transition: transition,
      condition: condition,
      pendingSeconds: pendingSeconds,
      stalledHours: stalledHours,
      networkUp: networkUp,
      deviceConnected: deviceConnected,
    );

/// A ledger whose day record cannot be written.
class _UnwritableLedger implements CaptureStallLedger {
  @override
  Future<void> markDay(DateTime day, CaptureStallDay mark) async => throw StateError('disk full');

  @override
  Future<CaptureStallClocks?> loadClocks() async => null;

  @override
  Future<void> saveClocks(CaptureStallClocks clocks) async {}

  @override
  Future<CaptureStallDay?> dayRecord(DateTime day) async => null;

  @override
  Future<void> clear() async {}
}

void main() {
  late DateTime now;
  late String? variant;
  late CaptureStallLedger ledger;
  late List<CaptureStallTransition> sent;

  CaptureWedgeMonitor makeMonitor({CaptureStallLedger? withLedger, bool withSink = true}) => CaptureWedgeMonitor(
        now: () => now,
        featureGate: () async => true,
        track: (_, __) {},
        bleRetry: (_) async {},
        appBuild: () => '1',
        platform: () => 'ios',
        stallNudgePolicy: CaptureStallNudgePolicy(readVariant: (_) async => variant),
        stallLedger: withLedger ?? ledger,
        onCaptureStallTransition: withSink ? sent.add : null,
      );

  // 20 min waiting on the phone across two WALs.
  CaptureStallSnapshot phoneStuck({int seconds = 1200, bool network = true, Map<String, String>? states}) =>
      CaptureStallSnapshot(
        phonePendingSeconds: seconds,
        phoneWalStates: states ?? const {'w1': 'miss:0', 'w2': 'miss:0'},
        hasNetwork: network,
        connectedDeviceId: null,
        devicePendingSeconds: 0,
        deviceOffsets: const {},
      );

  // 40 min on a connected device across two on-device WALs.
  CaptureStallSnapshot deviceStuck({String? deviceId = 'omi-1', Map<String, int>? offsets}) => CaptureStallSnapshot(
        phonePendingSeconds: 0,
        phoneWalStates: const {},
        hasNetwork: true,
        connectedDeviceId: deviceId,
        devicePendingSeconds: 2400,
        deviceOffsets: offsets ?? const {'d1': 100, 'd2': 0},
      );

  /// Lets [duration] pass with the transfer watchdog's 10 min refresh, as a running process does
  /// while work is pending.
  Future<void> keepObserving(CaptureWedgeMonitor monitor, Duration duration, CaptureStallSnapshot snapshot) async {
    final end = now.add(duration);
    while (now.isBefore(end)) {
      final step =
          end.difference(now) < const Duration(minutes: 10) ? end.difference(now) : const Duration(minutes: 10);
      now = now.add(step);
      await monitor.observeCaptureStall(snapshot);
    }
  }

  Future<void> pass(Duration duration) async {
    now = now.add(duration);
  }

  /// A condition A episode: the queue stops moving at 09:00 and the condition fires at 15:00.
  Future<CaptureWedgeMonitor> phoneEpisode({CaptureWedgeMonitor? monitor}) async {
    final stalled = monitor ?? makeMonitor();
    await stalled.observeCaptureStall(phoneStuck());
    await keepObserving(stalled, const Duration(hours: 6), phoneStuck());
    return stalled;
  }

  setUp(() {
    now = DateTime(2026, 12, 4, 9);
    variant = 'shadow';
    ledger = CaptureStallLedger.memory();
    sent = [];
  });

  group('entry and clear', () {
    test('an entry is sent once, when the condition first fires', () async {
      final monitor = await phoneEpisode();
      expect(sent, [episode(entered, phoneQueue, pendingSeconds: 1200, stalledHours: 6)]);

      await keepObserving(monitor, const Duration(hours: 2), phoneStuck());
      expect(sent, hasLength(1), reason: 'a stall that keeps holding is not a new entry');
    });

    test('the entry carries the queue as it was when the condition fired', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      // New recordings joining the queue are not progress.
      await keepObserving(
        monitor,
        const Duration(hours: 6),
        phoneStuck(
          seconds: 3000,
          states: const {'w1': 'miss:0', 'w2': 'miss:0', 'w3': 'miss:0'},
        ),
      );
      expect(sent.single.pendingSeconds, 3000);
    });

    test('a lapse and a refire inside one episode is not a second entry', () async {
      final monitor = await phoneEpisode();
      await pass(const Duration(minutes: 10));
      await monitor.observeCaptureStall(phoneStuck(network: false));
      await pass(const Duration(minutes: 10));
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      expect(monitor.debugLastCaptureStallVerdict?.phoneFired, isTrue, reason: 'fired again');
      expect(sent, hasLength(1));
    });

    test('condition A clears once when an upload succeeds, with the hours since its entry', () async {
      final monitor = await phoneEpisode();
      await keepObserving(monitor, const Duration(hours: 2), phoneStuck());
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, [
        episode(entered, phoneQueue, pendingSeconds: 1200, stalledHours: 6),
        episode(cleared, phoneQueue, pendingSeconds: 1200, stalledHours: 2),
      ]);

      await keepObserving(monitor, const Duration(minutes: 30), phoneStuck());
      expect(sent, hasLength(2), reason: 'a queue that went back to waiting is not a new episode yet');
    });

    test('a clear carries the network path at its evaluation', () async {
      final monitor = await phoneEpisode();
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck(network: false));
      expect(sent.last, episode(cleared, phoneQueue, pendingSeconds: 1200, stalledHours: 0, networkUp: false));
    });

    test('condition B enters with the device connected and clears when it drains', () async {
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      await pass(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      expect(sent, [
        episode(entered, deviceAudio, pendingSeconds: 2400, stalledHours: 6, deviceConnected: true),
      ]);

      await monitor.observeCaptureStall(deviceStuck(deviceId: null));
      expect(sent, hasLength(1), reason: 'a disconnect is not a clearance');

      await pass(const Duration(hours: 1));
      await monitor.observeCaptureStall(deviceStuck());
      await monitor.observeCaptureStall(deviceStuck(offsets: const {'d1': 4196, 'd2': 0}));
      expect(sent.last, episode(cleared, deviceAudio, pendingSeconds: 2400, stalledHours: 1, deviceConnected: true));
    });

    test('A and B held together send two entries', () async {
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
      expect(sent, [
        episode(entered, phoneQueue, pendingSeconds: 1200, stalledHours: 6, deviceConnected: true),
        episode(entered, deviceAudio, pendingSeconds: 2400, stalledHours: 6, deviceConnected: true),
      ]);
    });

    test('a throwing sink does not stop the next transition', () async {
      var calls = 0;
      final monitor = CaptureWedgeMonitor(
        now: () => now,
        featureGate: () async => true,
        track: (_, __) {},
        bleRetry: (_) async {},
        appBuild: () => '1',
        platform: () => 'ios',
        stallNudgePolicy: CaptureStallNudgePolicy(readVariant: (_) async => variant),
        stallLedger: ledger,
        onCaptureStallTransition: (transition) {
          if (++calls == 1) throw StateError('sink down');
          sent.add(transition);
        },
      );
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
      expect(monitor.debugCaptureStallTransitions, hasLength(2));
      expect(sent.single.condition, deviceAudio);
    });
  });

  group('at most once per local day and condition', () {
    test('a second episode the same day sends nothing more', () async {
      final monitor = await phoneEpisode();
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, hasLength(2));

      // The queue stops moving again: a new episode fires six hours later.
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, hasLength(2), reason: 'entry and clear are each capped at one a day');
      final day = await ledger.dayRecord(DateTime(2026, 12, 4));
      expect(day?.phoneFired, isTrue);
    });

    test('the next day sends its own entry and clear', () async {
      now = DateTime(2026, 12, 4, 20);
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck()); // enters 02:00 on Dec 5
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck()); // clears 02:05

      await keepObserving(monitor, const Duration(hours: 6), phoneStuck()); // second episode, capped
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck()); // its clear, capped

      // A third episode opens at 14:10 and outlasts the day, then clears after 24 h. Its entry was
      // capped, so it sends nothing.
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      await keepObserving(monitor, const Duration(hours: 24, minutes: 55), phoneStuck());
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, hasLength(2));

      await keepObserving(monitor, const Duration(hours: 6), phoneStuck()); // fourth episode at 21:05
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());

      expect(sent, [
        episode(entered, phoneQueue, pendingSeconds: 1200, stalledHours: 6),
        episode(cleared, phoneQueue, pendingSeconds: 1200, stalledHours: 0),
        episode(entered, phoneQueue, pendingSeconds: 1200, stalledHours: 6),
        episode(cleared, phoneQueue, pendingSeconds: 1200, stalledHours: 0),
      ]);
      final dec6 = (await ledger.dayRecord(DateTime(2026, 12, 6)))!;
      expect(dec6.phoneEntrySent, isTrue, reason: "Dec 6's own entry");
      expect(dec6.phoneClearSent, isTrue, reason: "Dec 6's own clear");
    });

    test('an episode that outlasts its day clears on the next day', () async {
      now = DateTime(2026, 12, 4, 17, 50);
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck()); // enters 23:50 on Dec 4
      await pass(const Duration(minutes: 20));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck()); // clears 00:10 on Dec 5
      expect(sent, [
        episode(entered, phoneQueue, pendingSeconds: 1200, stalledHours: 6),
        episode(cleared, phoneQueue, pendingSeconds: 1200, stalledHours: 0),
      ]);
    });

    test('the sent marks survive a restart through the ledger', () async {
      final first = await phoneEpisode();
      await pass(const Duration(minutes: 5));
      first.onUploadCompleted();
      await first.observeCaptureStall(phoneStuck());
      expect(first.debugCaptureStallTransitions, hasLength(2));

      await pass(const Duration(minutes: 20));
      final restarted = makeMonitor();
      await restarted.observeCaptureStall(phoneStuck());
      await keepObserving(restarted, const Duration(hours: 5, minutes: 40), phoneStuck());
      expect(restarted.debugLastCaptureStallVerdict?.phoneFired, isTrue, reason: 'a new episode fired');
      expect(restarted.debugCaptureStallTransitions, isEmpty);
    });

    test('a monitor composed without a sink still marks the day', () async {
      await phoneEpisode(monitor: makeMonitor(withSink: false));
      expect(sent, isEmpty);
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.phoneEntrySent, isTrue);
    });

    test('an unwritable day record sends nothing', () async {
      final monitor = makeMonitor(withLedger: _UnwritableLedger());
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      expect(monitor.debugLastCaptureStallVerdict?.phoneFired, isTrue, reason: 'the stall is detected');
      expect(sent, isEmpty, reason: 'nothing is sent before the day record holds the mark');
    });
  });

  group('capture-stall-nudge-v1', () {
    test('an unresolved flag detects but sends nothing', () async {
      variant = null;
      final monitor = await phoneEpisode();
      expect(monitor.debugLastCaptureStallVerdict?.phoneFired, isTrue);
      expect(sent, isEmpty);
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.variant, CaptureStallDayVariant.unresolved);
    });

    test('live is read as shadow and sends (SCA-6567 ruling 15)', () async {
      variant = 'live';
      await phoneEpisode();
      expect(sent, hasLength(1));
    });

    test('off sends nothing', () async {
      variant = 'off';
      await phoneEpisode();
      expect(sent, isEmpty);
    });

    test('reset forgets what this account sent', () async {
      final monitor = await phoneEpisode();
      expect(monitor.debugCaptureStallTransitions, hasLength(1));
      monitor.reset();
      expect(monitor.debugCaptureStallTransitions, isEmpty);
    });
  });

  // Review F1 on #27455: the detector opens an episode at an evaluation that sends nothing, and
  // the next evaluation does not enter an episode that is already open. So an episode can reach its
  // clear with no entry row; its clear is then held back, and every clear row has an entry row.
  group('a clear needs the entry of the same episode', () {
    test('an episode entered while the flag was unresolved never clears', () async {
      variant = null;
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6, minutes: 10), phoneStuck()); // fires 15:00
      expect(monitor.debugLastCaptureStallVerdict?.phoneFired, isTrue);
      expect(sent, isEmpty);

      // The flag resolves while the condition still holds: the episode is open, so there is no entry.
      variant = 'shadow';
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, isEmpty);

      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, isEmpty, reason: 'a clear without its entry would count a user no entry counted');
      expect(monitor.debugLastCaptureStallVerdict?.phoneClearedFiredAt, DateTime(2026, 12, 4, 15));
      expect((await ledger.dayRecord(DateTime(2026, 12, 4)))?.phoneClearSent, isFalse);
    });

    test('nor after a restart', () async {
      variant = null;
      final first = makeMonitor();
      await first.observeCaptureStall(phoneStuck());
      await keepObserving(first, const Duration(hours: 6, minutes: 10), phoneStuck()); // 15:10

      // Restarted 20 min later with the flag resolved: the restored episode is open and unsent.
      variant = 'shadow';
      await pass(const Duration(minutes: 20));
      final restarted = makeMonitor();
      await restarted.observeCaptureStall(phoneStuck());
      expect(restarted.debugLastCaptureStallVerdict?.phoneFired, isTrue);

      await pass(const Duration(minutes: 5));
      restarted.onUploadCompleted();
      await restarted.observeCaptureStall(phoneStuck());
      expect(restarted.debugLastCaptureStallVerdict?.phoneClearedFiredAt, isNotNull);
      expect(restarted.debugCaptureStallTransitions, isEmpty);
    });

    test('condition B entered while the flag was unresolved never clears either', () async {
      variant = null;
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(deviceStuck());
      await pass(const Duration(hours: 6));
      await monitor.observeCaptureStall(deviceStuck());
      expect(monitor.debugLastCaptureStallVerdict?.deviceFired, isTrue);

      variant = 'shadow';
      await monitor.observeCaptureStall(deviceStuck());
      await monitor.observeCaptureStall(deviceStuck(offsets: const {'d1': 4196, 'd2': 0})); // the device drains
      expect(sent, isEmpty);
    });

    test('an episode past the day\'s entry cap does not clear the next day', () async {
      now = DateTime(2026, 12, 4, 20);
      final monitor = makeMonitor();
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck()); // enters 02:00 on Dec 5
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck()); // clears 02:05

      // A second episode opens at 08:05 with the day's entry already sent, outlasts the day and
      // clears at 09:00 on Dec 6.
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      await keepObserving(monitor, const Duration(hours: 24, minutes: 55), phoneStuck());
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, hasLength(2), reason: 'no clear for an episode whose entry was never sent');
      expect((await ledger.dayRecord(DateTime(2026, 12, 6)))?.phoneClearSent, isFalse);
    });

    test('a sent entry keeps its clear across a lapse and a restart', () async {
      final first = await phoneEpisode(); // entry sent 15:00
      await pass(const Duration(minutes: 10));
      await first.observeCaptureStall(phoneStuck(network: false)); // lapsed offline, the episode stays open
      expect(first.debugCaptureStallTransitions, hasLength(1));

      await pass(const Duration(minutes: 20));
      final restarted = makeMonitor();
      restarted.onUploadCompleted();
      await restarted.observeCaptureStall(phoneStuck());
      expect(restarted.debugCaptureStallTransitions, [
        episode(cleared, phoneQueue, pendingSeconds: 1200, stalledHours: 0),
      ]);
    });

    test('an entry the sink refused is not cleared', () async {
      final monitor = CaptureWedgeMonitor(
        now: () => now,
        featureGate: () async => true,
        track: (_, __) {},
        bleRetry: (_) async {},
        appBuild: () => '1',
        platform: () => 'ios',
        stallNudgePolicy: CaptureStallNudgePolicy(readVariant: (_) async => variant),
        stallLedger: ledger,
        onCaptureStallTransition: (transition) {
          if (transition.transition == entered) throw StateError('sink down');
          sent.add(transition);
        },
      );
      await monitor.observeCaptureStall(phoneStuck());
      await keepObserving(monitor, const Duration(hours: 6), phoneStuck());
      await pass(const Duration(minutes: 5));
      monitor.onUploadCompleted();
      await monitor.observeCaptureStall(phoneStuck());
      expect(sent, isEmpty);
      expect(monitor.debugCaptureStallTransitions, hasLength(1), reason: 'the refused entry is not retried');
    });

    test('the episode marks round-trip with the clocks and read false in a row written before them', () {
      final clocks = CaptureStallClocks(
        phoneProgressAt: now,
        deviceProgressAt: now,
        phoneFiredAt: now,
        phoneEpisodeEntrySent: true,
        deviceEpisodeEntrySent: true,
      );
      expect(CaptureStallClocks.fromJson(clocks.toJson()), clocks);

      final before = CaptureStallClocks.fromJson({
        'phone_progress_at': now.millisecondsSinceEpoch,
        'device_progress_at': now.millisecondsSinceEpoch,
        'phone_fired_at': now.millisecondsSinceEpoch,
      });
      expect(before?.phoneEpisodeEntrySent, isFalse);
      expect(before?.deviceEpisodeEntrySent, isFalse);
    });
  });

  group('day record and wire shape', () {
    test('the day record marks only what was sent and keeps it off the daily event', () async {
      await phoneEpisode();
      final day = (await ledger.dayRecord(DateTime(2026, 12, 4)))!;
      expect(day.toJson(), {
        'variant': 'shadow',
        'phone': true,
        'device': false,
        'phone_cleared_24h': false,
        'device_cleared_24h': false,
        'phone_entry_sent': true,
        'device_entry_sent': false,
        'phone_clear_sent': false,
        'device_clear_sent': false,
      });
      expect(CaptureStallDay.fromJson(day.toJson()), day);
      expect(day.toDailyProperties().keys, [
        'capture_stall_variant',
        'capture_stall_phone_fired',
        'capture_stall_device_fired',
        'capture_stall_phone_cleared_24h',
        'capture_stall_device_cleared_24h',
      ]);
    });

    test('a row written before the sent marks existed still loads', () {
      final day = CaptureStallDay.fromJson({
        'variant': 'shadow',
        'phone': true,
        'device': false,
        'phone_cleared_24h': false,
        'device_cleared_24h': false,
      });
      expect(day?.phoneFired, isTrue);
      expect(day?.alreadySent(episode(entered, phoneQueue)), isFalse);
    });

    test('the event is aggregate-safe: a closed bucket and counts, no identifiers', () {
      final event = episode(entered, phoneQueue, pendingSeconds: 1200, stalledHours: 6).toEvent();
      expect(event.wireName, 'Capture Stall Episode');
      expect(event.properties, {
        'transition': 'entered',
        'condition': 'phone_queue',
        'pending_seconds_bucket': 'to_30_min',
        'stalled_hours': 6,
        'network_up': true,
        'device_connected': false,
      });
      expect(
        episode(cleared, deviceAudio, pendingSeconds: 2400, stalledHours: 9, deviceConnected: true)
            .toEvent()
            .properties,
        {
          'transition': 'cleared',
          'condition': 'device_audio',
          'pending_seconds_bucket': 'to_60_min',
          'stalled_hours': 9,
          'network_up': true,
          'device_connected': true,
        },
      );
    });

    test('pending buckets are upper-bound exclusive', () {
      const cases = {
        0: 'to_15_min',
        899: 'to_15_min',
        900: 'to_30_min',
        1799: 'to_30_min',
        1800: 'to_60_min',
        3599: 'to_60_min',
        3600: 'to_120_min',
        7199: 'to_120_min',
        7200: 'to_240_min',
        14399: 'to_240_min',
        14400: 'to_480_min',
        28799: 'to_480_min',
        28800: 'over_480_min',
      };
      for (final entry in cases.entries) {
        expect(captureStallPendingBucket(entry.key).wireName, entry.value, reason: '${entry.key} s');
      }
    });
  });
}
