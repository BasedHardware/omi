import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/telemetry/fleet_backlog_telemetry.dart';
import 'package:omi/services/telemetry/pendant_ring_observer.dart';
import 'package:omi/services/wals/wal.dart';

const now = 1795900000; // 2026-11-28T…Z, unix seconds

Wal phone(int start, int seconds, {String? conversationId}) => Wal(
      timerStart: start,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      conversationId: conversationId,
    );

Wal uploaded(int start, int seconds, int at) =>
    Wal(timerStart: start, codec: BleAudioCodec.opus, seconds: seconds, status: WalStatus.uploaded, uploadedAt: at);

RingInfo info(int read, int write, {int dropped = 0, int capacity = 1000, int ringId = 7}) => RingInfo(
    readSeq: read,
    writeSeq: write,
    capacityPackets: capacity,
    droppedPackets: dropped,
    packetSize: 444,
    ringId: ringId);

int bucketsAt(Map<String, Object> histogram, Object le) =>
    ((histogram['buckets'] as List).cast<Map>().firstWhere((b) => b['le'] == le))['count'] as int;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('bucket edges and families match the backend fleet registry', () {
    final registry = jsonDecode(File('../backend/telemetry/fleet_registry.json').readAsStringSync()) as Map;
    final histograms = registry['histograms'] as Map;
    List<Object> edges(String name) => (histograms[name]['buckets'] as List).cast<Object>();
    for (final name in [
      'sync_backlog_on_device_audio_seconds',
      'sync_backlog_on_phone_audio_seconds',
      'sync_backlog_awaiting_server_audio_seconds',
      'sync_backlog_oldest_on_phone_age_seconds',
      'sync_backlog_oldest_awaiting_server_age_seconds',
    ]) {
      expect(edges(name), [...fleetBacklogSecondsEdges, '+Inf'], reason: name);
    }
    expect(edges('pendant_ring_fill_ratio'), [...fleetRingFillEdges, '+Inf']);
    expect(edges('pendant_ring_read_share_ratio'), [...fleetRingReadShareEdges, '+Inf']);
    expect(edges('pendant_ring_net_drain_packets_per_second'), [...fleetRingDrainEdges, '+Inf']);
    expect(edges('pendant_ring_fg_backlog_drain_packets_per_second'), [...fleetRingDrainEdges, '+Inf']);
    final cohorts = (registry['label_sets'] as Map)['cohort'] as List;
    expect({
      for (final c in ['on', 'holdout', null]) fleetRingCohort(c)
    }, cohorts.toSet());
  });

  group('FleetBacklogSample', () {
    test('matches the sheet and ages the oldest audio from its estimated end', () {
      final sample = FleetBacklogSample.fromPending(
        [
          phone(now - 8 * 3600, 600),
          phone(now - 3600, 300),
          phone(now - 20 * 3600, 900, conversationId: 'already-created'),
          uploaded(now - 9 * 3600, 1200, now - 2 * 3600),
          uploaded(now - 7 * 3600, 60, now - 600),
        ],
        nowSeconds: now,
        pendantInventoryKnown: false,
      );
      expect(sample.onDeviceAudioSeconds, isNull);
      expect(sample.onPhoneAudioSeconds, 900);
      expect(sample.awaitingServerAudioSeconds, 1260);
      // A conversation copy is "being checked" on the sheet, not waiting.
      expect(sample.oldestOnPhoneAgeSeconds, 8 * 3600 - 600);
      expect(sample.oldestAwaitingServerAgeSeconds, 2 * 3600);
    });

    test('empty queues are zero and audio without a plausible time is unknown', () {
      final empty = FleetBacklogSample.fromPending(const [], nowSeconds: now, pendantInventoryKnown: true);
      expect(empty.onDeviceAudioSeconds, 0);
      expect(empty.oldestOnPhoneAgeSeconds, 0);
      expect(empty.oldestAwaitingServerAgeSeconds, 0);
      final unknown = FleetBacklogSample.fromPending([phone(0, 60), uploaded(5, 60, 0)],
          nowSeconds: now, pendantInventoryKnown: true, ringOnDeviceSeconds: 42);
      expect(unknown.oldestOnPhoneAgeSeconds, isNull);
      expect(unknown.oldestAwaitingServerAgeSeconds, isNull);
      expect(unknown.onDeviceAudioSeconds, 42);
    });
  });

  group('PendantRingObserver', () {
    test('measures read share, drain, drops and fullness from same-ring readings', () {
      var at = DateTime.utc(2026, 11, 28, 12);
      var reading = false;
      var foreground = false;
      final ring = PendantRingObserver(clock: () => at)
        ..isReading = (() => reading)
        ..foregroundWithPhoneBacklog = (() => foreground);
      ring.noteInfo('d', info(0, 600));
      at = at.add(const Duration(seconds: 60)); // 60 s unread, not reading
      reading = true;
      foreground = true;
      ring.noteInfo('d', info(0, 660));
      at = at.add(const Duration(seconds: 60)); // 60 s reading, foreground backlog
      ring.noteInfo('d', info(600, 700, dropped: 3));
      at = at.add(const Duration(seconds: 2000)); // a gap is not an interval
      ring.noteInfo('d', info(600, 1600, dropped: 3));
      final hour = ring.takeHour();
      expect(hour.readShare, 0.5);
      // Unread went 600 → 660 → 100 over 120 s.
      expect(hour.netDrainPacketsPerSecond, closeTo(500 / 120, 1e-9));
      expect(hour.foregroundBacklogDrainPacketsPerSecond, closeTo(560 / 60, 1e-9));
      expect(hour.droppedIncreased, isTrue);
      expect(hour.fullObserved, isTrue);
      expect(hour.fillRatio, 1.0);
      final next = ring.takeHour();
      expect(next.readShare, isNull);
      expect(next.droppedIncreased, isFalse);
    });

    test('a reset ring, another ring or a disconnect starts no interval', () {
      var at = DateTime.utc(2026, 11, 28, 12);
      final ring = PendantRingObserver(clock: () => at);
      ring.noteInfo('d', info(100, 900));
      at = at.add(const Duration(seconds: 120));
      ring.noteInfo('d', info(0, 50)); // pointers moved backwards
      at = at.add(const Duration(seconds: 120));
      ring.noteInfo('d', info(0, 60, ringId: 8, dropped: 9));
      ring.noteDisconnected('d');
      at = at.add(const Duration(seconds: 120));
      ring.noteInfo('d', info(0, 70, ringId: 8, dropped: 20));
      final hour = ring.takeHour();
      expect(hour.readShare, isNull);
      expect(hour.droppedIncreased, isFalse);
      expect(hour.fillRatio, closeTo(0.07, 1e-9));
    });
  });

  group('buildFleetBacklogSummary', () {
    test('one installation-hour: cumulative buckets, closed labels, no identifiers', () {
      final body = buildFleetBacklogSummary(
        backlog: const FleetBacklogSample(
          onDeviceAudioSeconds: 0,
          onPhoneAudioSeconds: 11 * 3600,
          awaitingServerAudioSeconds: 6 * 3600 + 45 * 60,
          oldestOnPhoneAgeSeconds: 30 * 3600,
          oldestAwaitingServerAgeSeconds: null,
        ),
        ring:
            const PendantRingHour(fillRatio: 0.4, freshUnreadPackets: 500, transfersStarted: 2, transfersCompleted: 1),
        cohort: 'holdout_ge_3_0_20',
        shownOnDeviceSeconds: 0,
        platform: 'ios',
        channel: 'beta',
        appVersion: '1.0.580+1650',
        windowStart: DateTime.utc(2026, 11, 28, 12),
        windowEnd: DateTime.utc(2026, 11, 28, 12, 20),
      );
      final histograms = (body['histograms'] as List).cast<Map<String, Object>>();
      final byName = {for (final h in histograms) h['name']: h};
      expect(byName.containsKey('sync_backlog_oldest_awaiting_server_age_seconds'), isFalse);
      final oldest = byName['sync_backlog_oldest_on_phone_age_seconds']!;
      expect(bucketsAt(oldest, 86400), 0);
      expect(bucketsAt(oldest, 259200), 1);
      expect(bucketsAt(oldest, '+Inf'), 1);
      expect(byName['pendant_ring_fill_ratio']!['labels'], {'cohort': 'holdout_ge_3_0_20'});
      expect(byName['sync_backlog_on_phone_audio_seconds']!.containsKey('labels'), isFalse);
      final counters = {for (final c in (body['counters'] as List).cast<Map>()) c['event']: c};
      expect(counters.keys, {
        'Sync Backlog Snapshot',
        'Pendant Ring Snapshot',
        'Pendant Ring Transfer Started',
        'Pendant Ring Transfer Completed',
        'Pendant Ring Unread Hidden',
      });
      expect(counters['Pendant Ring Transfer Started']!['count'], 2);
      expect(counters['Sync Backlog Snapshot']!.containsKey('labels'), isFalse);
      final encoded = jsonEncode(body);
      expect(encoded, isNot(contains('uid')));
      expect(encoded, isNot(contains('ring_id')));
    });
  });

  group('FleetBacklogTelemetry', () {
    late List<Map<String, Object>> sent;
    late DateTime clock;
    bool? flagValue;

    setUp(() {
      SharedPreferences.setMockInitialValues({});
      sent = [];
      clock = DateTime.utc(2026, 11, 28, 12, 10);
      flagValue = null;
    });

    FleetBacklogTelemetry telemetry({String channel = 'beta', bool tracking = true}) => FleetBacklogTelemetry(
          clock: () => clock,
          readFlag: (_) async => flagValue,
          send: (body) async {
            sent.add(body);
            return 503;
          },
          ring: PendantRingObserver(clock: () => clock),
          platform: () => 'ios',
          trackingEnabled: () => tracking,
          channel: () => channel,
        )..attach(() => FleetBacklogInputs(pending: [phone(now - 7200, 60)], pendantInventoryKnown: false));

    test('one snapshot per UTC hour, consumed before the request and never replayed', () async {
      final t = telemetry();
      await t.maybeSend();
      clock = clock.add(const Duration(minutes: 40));
      await t.maybeSend();
      expect(sent, hasLength(1));
      expect(sent.single['window_start'], '2026-11-28T12:00:00.000Z');
      clock = clock.add(const Duration(minutes: 20));
      await t.maybeSend();
      expect(sent, hasLength(2));
      // A restarted app reads the consumed hour back.
      final restarted = telemetry();
      await restarted.maybeSend();
      expect(sent, hasLength(2));
      t.detach();
      restarted.detach();
    });

    test('opt-out, the remote stop and the beta-only pilot gate the send', () async {
      final optedOut = telemetry(tracking: false);
      await optedOut.maybeSend();
      flagValue = false;
      final stopped = telemetry();
      await stopped.maybeSend();
      flagValue = null;
      final stable = telemetry(channel: 'stable');
      await stable.maybeSend();
      expect(sent, isEmpty);
      flagValue = true;
      await stable.maybeSend();
      expect(sent.single['build_channel'], 'stable');
      for (final t in [optedOut, stopped, stable]) {
        t.detach();
      }
    });
  });
}
