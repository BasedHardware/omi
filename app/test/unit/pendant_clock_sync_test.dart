import 'dart:async';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';

/// Stored audio: dated for good, or known only by its boot and the uptime then.
typedef _Audio = ({int? date, int boot, int uptime});

/// A pendant whose clock is only as good as the last time write on this boot.
/// After 3.0.26 (rtc.c and date_records_for_read in sd_card.c) audio recorded
/// before the first write of a boot is dated when it is read, from the latest
/// write; a clock restored at boot is behind and dates nothing.
class _Pendant extends DeviceTransport {
  _Pendant(this.firmware);

  int uptime = 100, boot = 0;
  int? _clockStart, _savedClock;
  final stored = <_Audio>[];

  int get _clock => _clockStart != null ? _clockStart! + uptime : 0;

  void record() => stored.add((date: clockSet ? _clock : null, boot: boot, uptime: uptime));

  int? dateOf(_Audio audio) =>
      audio.date ?? (clockSet && audio.boot == boot && firmware == '3.0.27' ? _clockStart! + audio.uptime : null);

  void restart() {
    boot++;
    uptime = 3;
    clockSet = false;
    _clockStart = _savedClock;
  }

  final String firmware;
  int failTimeWrites = 0;
  bool clockSet = false;
  Completer<void>? holdTimeWrite;
  final ops = <String>[];
  final _notify = StreamController<List<int>>.broadcast();
  final _state = StreamController<DeviceTransportState>.broadcast();

  int get timeWrites => ops.where((op) => op.startsWith('time')).length;

  /// The operating system restored the link on its own: no Dart connect() ran.
  void linkReturns({bool restarted = true}) {
    if (restarted) restart();
    _state.add(DeviceTransportState.connected);
  }

  void linkDrops() => _state.add(DeviceTransportState.disconnected);

  @override
  String get deviceId => 'pendant-1';
  @override
  Future<void> connect() async {
    _state.add(DeviceTransportState.connected);
    await Future<void>.delayed(Duration.zero);
  }

  @override
  Future<void> disconnect() async => linkDrops();
  @override
  Future<bool> isConnected() async => true;
  @override
  Future<bool> ping() async => true;
  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => _notify.stream;
  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (characteristicUuid == firmwareRevisionCharacteristicUuid) return firmware.codeUnits;
    if (characteristicUuid == timeSyncReadCharacteristicUuid) {
      return (ByteData(4)..setUint32(0, _clock, Endian.little)).buffer.asUint8List();
    }
    if (characteristicUuid == diagnosticsCharacteristicUuid) {
      return (ByteData(38)..setUint32(5, uptime, Endian.little)).buffer.asUint8List();
    }
    if (characteristicUuid != storageReadControlCharacteristicUuid) return const [];
    ops.add('status');
    final status = ByteData(16)..setUint32(12, clockSet ? 1 : 0, Endian.little);
    return status.buffer.asUint8List();
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (characteristicUuid == timeSyncWriteCharacteristicUuid) {
      await holdTimeWrite?.future;
      if (failTimeWrites > 0) {
        failTimeWrites--;
        ops.add('time failed');
        throw Exception('write failed');
      }
      ops.add('time');
      clockSet = true;
      _savedClock = ByteData.sublistView(Uint8List.fromList(data)).getUint32(0, Endian.little);
      _clockStart = _savedClock! - uptime;
    } else if (characteristicUuid == storageDataStreamCharacteristicUuid && data.first == RingProtocol.cmdInfo) {
      final info = ByteData(41)
        ..setUint8(0, RingProtocol.notifyInfo)
        ..setUint64(9, stored.length, Endian.big)
        ..setUint32(17, 1024, Endian.big)
        ..setUint16(29, 444, Endian.big)
        ..setUint8(32, RingProtocol.custodyContractVersion)
        ..setUint64(33, 7, Endian.big);
      _notify.add(info.buffer.asUint8List());
    }
  }

  @override
  Future<void> dispose() async {
    await _notify.close();
    await _state.close();
  }
}

Future<void> _settle([int ms = 50]) => Future<void>.delayed(Duration(milliseconds: ms));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _Pendant pendant;
  late OmiDeviceConnection connection;
  var phoneClock = DateTime.now;

  setUp(() => phoneClock = DateTime.now);

  Future<void> start(String firmware, {int failTimeWrites = 0}) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    pendant = _Pendant(firmware)..failTimeWrites = failTimeWrites;
    connection = OmiDeviceConnection(
      BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -45, firmwareRevision: 'Unknown'),
      pendant,
      clockRetryDelay: const Duration(milliseconds: 5),
      phoneClock: () => phoneClock(),
    );
    addTearDown(() async {
      await connection.disconnect();
      await PendantRingCustody.shared.flush();
    });
    await connection.connect();
    await _settle();
  }

  for (final firmware in ['3.0.15', '3.0.18', '3.0.26']) {
    test('$firmware gets the time again when the link returns by itself', () async {
      await start(firmware);
      expect(pendant.timeWrites, 1, reason: 'connect() sends the time once');

      pendant.linkDrops();
      await _settle();
      pendant.linkReturns();
      await _settle();

      expect(pendant.timeWrites, 2);
      expect(pendant.clockSet, isTrue);
    });
  }

  test('the restarted clock is noted before the phone sets it', () async {
    await start('3.0.26');
    pendant.linkDrops();
    await _settle();
    pendant.ops.clear();
    pendant.linkReturns();
    await _settle();

    expect(pendant.ops, ['status', 'time']);
    expect(connection.rtcValidAtConnect, isFalse);
  });

  test('a stored-audio read waits for the time', () async {
    await start('3.0.26');
    pendant.linkDrops();
    await _settle();
    pendant.holdTimeWrite = Completer<void>();
    pendant.linkReturns();
    await _settle();

    var ready = false;
    unawaited(connection.ringCustodyReady.then((_) => ready = true));
    await _settle();
    expect(ready, isFalse);
    pendant.holdTimeWrite!.complete();
    await _settle();
    expect(ready, isTrue);
    expect(pendant.clockSet, isTrue);
  });

  test('a failed time write is tried again', () async {
    await start('3.0.26', failTimeWrites: 1);
    expect(pendant.ops.where((op) => op.startsWith('time')), ['time failed', 'time']);
  });

  test('a pendant that keeps refusing the time is not asked forever', () async {
    await start('3.0.26', failTimeWrites: 100);
    await _settle();
    expect(pendant.timeWrites, 3);
    await connection.ringCustodyReady;
  });

  test('retries stop when the link drops', () async {
    await start('3.0.26');
    pendant.linkDrops();
    await _settle();
    pendant.holdTimeWrite = Completer<void>();
    pendant.failTimeWrites = 1;
    pendant.linkReturns();
    await _settle();
    pendant.linkDrops();
    await _settle();
    pendant.holdTimeWrite!.complete();
    await _settle();
    expect(pendant.ops.where((op) => op.startsWith('time')), ['time', 'time failed']);
  });

  Future<void> relink({bool restarted = false}) async {
    pendant.linkDrops();
    await _settle(5);
    pendant.linkReturns(restarted: restarted);
    await _settle(20);
  }

  for (final hours in [-3, 3]) {
    test('3.0.27: a phone clock that moved $hours h does not move audio the pendant already dated', () async {
      final now = DateTime.now();
      phoneClock = () => now;
      SharedPreferences.setMockInitialValues({});
      await start('3.0.27');
      pendant.restart();
      pendant.record(); // Before this boot has a date.
      await relink();
      final date = pendant.dateOf(pendant.stored.single);
      expect(date, isNotNull, reason: 'the first write of a boot dates it');

      phoneClock = () => now.add(Duration(hours: hours));
      await relink();
      expect(pendant.dateOf(pendant.stored.single), date);

      // Once that audio is on the phone, the clock follows the phone again.
      pendant.stored.clear();
      await relink();
      pendant.record();
      expect(pendant.dateOf(pendant.stored.single), closeTo(phoneClock().millisecondsSinceEpoch ~/ 1000, 5));
    });
  }

  for (final firmware in ['3.0.23', '3.0.26']) {
    test('$firmware never changes a stored date, so it always gets the time', () async {
      final now = DateTime.now();
      phoneClock = () => now;
      await start(firmware);
      pendant.record();
      final date = pendant.dateOf(pendant.stored.single);
      phoneClock = () => now.add(const Duration(hours: 3));
      await relink();
      expect(pendant.timeWrites, 2);
      expect(pendant.dateOf(pendant.stored.single), date);
    });
  }

  test('3.0.27: in any order of links, restarts, recordings and clock changes no date moves', () async {
    for (var seed = 0; seed < 15; seed++) {
      final random = Random(seed);
      final began = DateTime.now();
      var elapsed = 0, wrongBy = 0;
      phoneClock = () => began.add(Duration(seconds: elapsed + wrongBy));
      await start('3.0.27', failTimeWrites: random.nextInt(2));
      final dates = <_Audio, int>{};
      for (var step = 0; step < 40; step++) {
        final passed = 10 + random.nextInt(2000);
        elapsed += passed;
        pendant.uptime += passed;
        switch (random.nextInt(6)) {
          case 0 || 1:
            pendant.record();
          case 2:
            await relink();
          case 3:
            await relink(restarted: true);
          case 4:
            wrongBy = (random.nextInt(9) - 4) * 3600;
          case 5:
            pendant.restart();
        }
        for (final audio in pendant.stored) {
          final date = pendant.dateOf(audio);
          final before = dates[audio];
          if (date == null) continue;
          if (before != null) expect(date, closeTo(before, 5), reason: 'seed $seed, step $step');
          dates[audio] = date;
        }
      }
      await connection.disconnect();
    }
  });
}
