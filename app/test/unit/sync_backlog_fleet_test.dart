import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/telemetry/ring_fleet_observations.dart';
import 'package:omi/services/telemetry/sync_backlog_fleet.dart';
import 'package:omi/services/wals/wal.dart';

void main() {
  final now = DateTime.utc(2026, 11, 28, 18);
  final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;

  test('known-empty phone and settlement queues contribute zero', () {
    expect(phoneBacklogSnapshot([], now), {
      'on_phone_audio_seconds': 0,
      'awaiting_server_audio_seconds': 0,
      'oldest_on_phone_age_seconds': 0,
      'oldest_awaiting_server_age_seconds': 0,
    });
  });

  test('phone age starts at seal, settlement age at upload, and estimated ages are absent', () {
    final phone = Wal(
      timerStart: nowSeconds - 3615,
      seconds: 15,
      codec: BleAudioCodec.opus,
      storage: WalStorage.disk,
      status: WalStatus.miss,
    );
    final settlement = Wal(
      timerStart: nowSeconds - 3600,
      uploadedAt: nowSeconds - 120,
      seconds: 30,
      codec: BleAudioCodec.opus,
      storage: WalStorage.disk,
      status: WalStatus.uploaded,
    );
    expect(phoneBacklogSnapshot([phone, settlement], now), {
      'on_phone_audio_seconds': 15,
      'awaiting_server_audio_seconds': 30,
      'oldest_on_phone_age_seconds': 3600,
      'oldest_awaiting_server_age_seconds': 120,
    });
    phone.clockRun = 'estimated';
    expect(phoneBacklogSnapshot([phone, settlement], now), {
      'on_phone_audio_seconds': 15,
      'awaiting_server_audio_seconds': 30,
      'oldest_awaiting_server_age_seconds': 120,
    });
  });

  test('unknown durations omit stage totals without hiding a known upload age', () {
    Wal pending(WalStatus status, int duration) => Wal(
          timerStart: nowSeconds - 300,
          uploadedAt: nowSeconds - 120,
          seconds: duration,
          codec: BleAudioCodec.opus,
          storage: WalStorage.disk,
          status: status,
        );

    expect(phoneBacklogSnapshot([pending(WalStatus.uploaded, -1), pending(WalStatus.uploaded, 30)], now), {
      'on_phone_audio_seconds': 0,
      'oldest_on_phone_age_seconds': 0,
      'oldest_awaiting_server_age_seconds': 120,
    });
    expect(phoneBacklogSnapshot([pending(WalStatus.miss, -1), pending(WalStatus.miss, 30)], now), {
      'awaiting_server_audio_seconds': 0,
      'oldest_awaiting_server_age_seconds': 0,
    });
  });

  test('an installation reserves once through concurrent ticks, restart, and clock rollback', () async {
    final support = await Directory.systemTemp.createTemp('fleet_hour_test');
    addTearDown(() async => support.delete(recursive: true));
    final first = FleetInstallationHour(support);
    final attempts = await Future.wait([first.reserve(100), first.reserve(100)]);
    expect(attempts.where((accepted) => accepted), hasLength(1));

    // The process can die after writing its reservation without ever reading
    // a response. The next process still consumes no more slots for the hour.
    final restarted = FleetInstallationHour(support);
    expect(await restarted.reserve(99), isFalse);
    expect(await restarted.reserve(100), isFalse);
    expect(await restarted.reserve(101), isTrue);
    expect(await restarted.reserve(101), isFalse);
  });

  test('fresh same-ring pairs preserve time, overwrites, and eligibility', () {
    var micros = 0;
    final tracker = RingFleetObservations(monotonicMicros: () => micros);
    RingInfo info(int read, int write, int dropped, {int? id = 1}) => RingInfo(
          readSeq: read,
          writeSeq: write,
          capacityPackets: 100,
          droppedPackets: dropped,
          packetSize: 444,
          ringId: id,
        );
    tracker.foregroundBacklogChanged(true);
    tracker.observe(info(0, 100, 0));
    tracker.readerChanged(true);
    micros = 1000000;
    tracker.readerChanged(false);
    micros = 2000000;
    tracker.observe(info(70, 106, 4));
    expect(tracker.take()!.values, {
      'fill_ratio': 0.36,
      'full_observed': 1,
      'dropped_increased': 1,
      'read_share_ratio': 0.5,
      'net_drain_packets_per_second': 30.0,
      'fg_backlog_drain_packets_per_second': 30.0,
    });
    micros = 3000000;
    tracker.observe(info(10, 25, 0, id: 2));
    expect(tracker.take()!.values, {'fill_ratio': 0.15, 'full_observed': 0});
    micros += 3 * Duration.microsecondsPerMinute;
    expect(tracker.take(), isNull);
  });
}
