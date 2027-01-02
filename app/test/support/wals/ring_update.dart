import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/models.dart' show timeSyncReadCharacteristicUuid, timeSyncServiceUuid;
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/undecodable_ring_records.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../cv1_ring_writers.dart';

const firstSeq = 8755485;
const ringStart = 1796000000.0; // Nov 2026.

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _LocalSync implements LocalWalSync {
  bool full = false, dieBeforeIndex = false, indexLost = false;

  @override
  int get sessionGeneration => 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    if (dieBeforeIndex && wal.totalFrames == 0) throw StateError('process gone');
    wal.ownerUid = 'owner';
    if (indexLost) return;
    await WalFileManager.saveWals([...await WalFileManager.loadIndexedWals(), wal]);
  }

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => !full;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => !indexLost;

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class RingClockTransport implements DeviceTransport {
  RingClockTransport(this.utcSeconds);
  final int? utcSeconds;

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (serviceUuid != timeSyncServiceUuid || characteristicUuid != timeSyncReadCharacteristicUuid) {
      throw UnsupportedError(characteristicUuid);
    }
    final seconds = utcSeconds;
    if (seconds == null) return []; // Native BLE returns no bytes when the read fails.
    return (ByteData(4)..setUint32(0, seconds, Endian.little)).buffer.asUint8List();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A pendant holding [records] from [firstSeq] on. Reads are streamed as
/// storage.c does: batches of 36 records cut into notifications that do not
/// line up with records.
class RingPendant implements DeviceConnection {
  RingPendant(this.records, {this.firmware = '3.0.26', this.rtcValid = 1});

  final List<Uint8List> records;
  final String firmware;
  final int rtcValid;
  @override
  late DeviceTransport transport;
  int readSeq = firstSeq;
  int epoch = 7;
  int notifyBytes = 241;
  final reads = <(int, int?)>[];

  /// The records released so far must be on the phone already.
  Future<void> Function(int seq)? onAdvance;

  /// The app dies when it asks for a release: the pendant never hears of it.
  bool deafToAdvance = false;

  /// Runs when the last DATA of a read is out, before its DONE.
  void Function()? onLastData;

  /// Over the next read only: lose, repeat or break the link at this DATA notification.
  int? loseAt, repeatAt, dropAt;

  void Function(List<int>)? _onBytes;
  StreamController<List<int>> _controller = StreamController<List<int>>.broadcast();

  int get writeSeq => firstSeq + records.length;
  bool get custody => firmware != '3.0.21';

  RingInfo get info => RingInfo(
      readSeq: readSeq,
      writeSeq: writeSeq,
      capacityPackets: 1 << 20,
      droppedPackets: 0,
      packetSize: 444,
      advertisedCaps: custody ? RingProtocol.capMaskV1 : 0,
      contractVersion: custody ? 1 : 0,
      ringId: custody ? 42 : null,
      infoBytes: custody ? 41 : 31);

  @override
  Future<RingInfo?> getRingInfo() async => info;

  @override
  Future<RingStatus?> getRingStatus() async =>
      RingStatus(usedBytes: 0, unreadPackets: writeSeq - readSeq, freeBytes: 0, rtcValid: rtcValid);

  @override
  Future<bool> supportsCaptureMute() async => custody;

  static List<int> _message(int opcode, int seq, {int? status, int? count}) {
    final data = ByteData(13)..setUint8(0, opcode);
    if (status != null) data.setUint8(1, status);
    data.setUint64(status == null ? 1 : 2, seq, Endian.big);
    if (count != null) data.setUint32(9, count, Endian.big);
    return data.buffer.asUint8List(0, count != null ? 13 : 10);
  }

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (canStart?.call() == false) return false;
    reads.add((startSeq, packetCount));
    expect(startSeq, greaterThanOrEqualTo(readSeq), reason: 'storage.c refuses a READ below read_seq');
    final count = math.min(packetCount ?? writeSeq - startSeq, writeSeq - startSeq);
    final lose = loseAt, repeat = repeatAt, drop = dropAt;
    loseAt = repeatAt = dropAt = null;
    scheduleMicrotask(() async {
      _onBytes?.call(_message(RingProtocol.notifyReadBegin, startSeq, count: count));
      var sent = 0;
      for (var batch = 0; batch < count; batch += 36) {
        final bytes = [
          for (var i = batch; i < math.min(batch + 36, count); i++) ...records[startSeq - firstSeq + i],
        ];
        for (var at = 0; at < bytes.length; at += notifyBytes, sent++) {
          if (sent == drop) {
            epoch++;
            await _controller.close();
            _controller = StreamController<List<int>>.broadcast();
            return;
          }
          final data = [RingProtocol.notifyData, ...bytes.sublist(at, math.min(at + notifyBytes, bytes.length))];
          if (sent != lose) _onBytes?.call(data);
          if (sent == repeat) _onBytes?.call(data);
        }
        await Future<void>.delayed(Duration.zero);
      }
      onLastData?.call();
      _onBytes?.call(_message(RingProtocol.notifyDone, startSeq + count, status: 0));
    });
    return true;
  }

  @override
  Future<bool> stopStorageSync() async => true;

  @override
  Future<RingCommandAck?> advanceRingCustody(int newReadSeq,
      {required int expectedEpoch, required int? expectedRingId}) async {
    if (expectedEpoch != epoch) return const RingCommandAck(status: RingProtocol.ackRingIdMismatch);
    if (deafToAdvance) return null;
    if (newReadSeq > writeSeq) return const RingCommandAck(status: RingProtocol.ackSeqOutOfRange);
    await onAdvance?.call(newReadSeq);
    readSeq = math.max(readSeq, newReadSeq);
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  Future<StreamSubscription?> getBleStorageBytesListener(
      {required void Function(List<int>) onStorageBytesReceived}) async {
    _onBytes = onStorageBytesReceived;
    return _controller.stream.listen((_) {});
  }

  @override
  int get ringCustodyEpoch => epoch;

  @override
  Future<void> get ringCustodyReady => Future.value();

  @override
  int get ringEffectiveCaps => custody ? RingProtocol.capMaskV1 : 0;

  @override
  RingInfo? get lastRingInfo => info;

  @override
  bool get ringLivePersistEnabled => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// The waits `RingBulkPacing.finish` asks for between two reads: 100 or 200 ms, doubled up to four times.
const _pacingWaits = {100, 200, 400, 800, 1600, 3200};

/// Takes those pauses without really waiting. They give a radio time to recover; this pendant has none and the
/// app's clock stands still, so the next read is the same. Every other timer of the reader keeps its real time.
final _noPacingWait = ZoneSpecification(
  createTimer: (self, parent, zone, delay, callback) =>
      parent.createTimer(zone, _pacingWaits.contains(delay.inMilliseconds) ? Duration.zero : delay, callback),
);

/// One app process: the real reader and the real release checks.
class RingApp {
  RingApp(this.pendant, {this.window = 120, DateTime Function()? clock, int clockSkewSeconds = 0}) {
    final phoneClock = clock ?? () => DateTime.fromMillisecondsSinceEpoch(1796100000000);
    pendant.transport = RingClockTransport(phoneClock().millisecondsSinceEpoch ~/ 1000 + clockSkewSeconds);
    sync = RingStorageSyncImpl(
      _Listener(),
      clock: phoneClock,
      // When ADVANCE goes unheard, no acknowledgement can arrive. Run all
      // eight confirmation polls without spending a real second per poll.
      transferTimer: (delay, callback) =>
          Timer(pendant.deafToAdvance && delay == const Duration(seconds: 1) ? Duration.zero : delay, callback),
    )
      ..testConnection = pendant
      ..testCustody = custody
      ..testWindowRecords = window
      ..testLiveMarkSettle = Duration.zero;
    sync.setLocalSync(local);
    sync.setDevice(
        BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: pendant.firmware));
  }

  final RingPendant pendant;
  final int window;
  final custody = PendantRingCustody();
  final local = _LocalSync();
  late final RingStorageSyncImpl sync;

  Future<bool> pass() async {
    final unread = pendant.writeSeq - pendant.readSeq;
    final wal = Wal(
        timerStart: 1000,
        codec: BleAudioCodec.opusFS320,
        seconds: 60,
        totalFrames: unread * 5,
        status: WalStatus.miss,
        storage: WalStorage.sdcard,
        device: 'pendant-1',
        storageTotalBytes: unread * 444);
    sync.testWals = [wal];
    await runZoned(sync.syncAll, zoneSpecification: _noPacingWait);
    return wal.status == WalStatus.synced;
  }

  Future<void> quit() async {
    await sync.stop();
    await custody.flush();
  }
}

Future<List<List<int>>> framesOf(Wal wal) async {
  final bytes = await File((await Wal.getFilePath(wal.filePath))!).readAsBytes();
  final view = ByteData.sublistView(bytes);
  final frames = <List<int>>[];
  for (var at = 0; at < bytes.length;) {
    final length = view.getUint32(at, Endian.little);
    frames.add(bytes.sublist(at + 4, at + 4 + length));
    at += 4 + length;
  }
  return frames;
}

String frameHash(List<List<int>> frames) => frames.map(base64Encode).join('\n');

/// One fresh phone store per test, shared by the update, fault and pause suites.
class RingFixture {
  late Directory documents;
  final reports = <Map<String, dynamic>>[];
  List<File> markers() =>
      [...documents.listSync().whereType<File>().where((file) => file.path.endsWith('.ring-empty'))];

  RingFixture() {
    TestWidgetsFlutterBinding.ensureInitialized();
    setUp(() async {
      SharedPreferencesUtil.capturePolicyBridgeForTesting = (method, args) async => method == 'getRevision' ? 0 : true;
      LegacyPauseRingDropGate.readFlag = (_) => false;
      UndecodableRingRecords.reporter = (reports..clear()).add;
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      documents = await Directory.systemTemp.createTemp('ring_after_update_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
          const MethodChannel('plugins.flutter.io/path_provider'),
          (call) async => call.method == 'getApplicationDocumentsDirectory' ? documents.path : null);
      await WalFileManager.init();
      await WalFileManager.saveWals([]);
    });

    tearDown(() async {
      SharedPreferencesUtil.capturePolicyBridgeForTesting = null;
      LegacyPauseRingDropGate.readFlag = null;
      UndecodableRingRecords.readFlag = null;
      UndecodableRingRecords.reporter = null;
      LegacyPauseWindowStore.clock = DateTime.now;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
      if (documents.existsSync()) documents.deleteSync(recursive: true);
    });
  }
}

Future<List<Wal>> saved() async => (await WalFileManager.loadIndexedWals())
  ..sort((a, b) => (a.downloadSeqStart ?? 0).compareTo(b.downloadSeqStart ?? 0));

/// The phone holds exactly the audio of [records]: every frame once, in
/// order, from gapless record ranges, each file dated by its first record.
Future<void> expectSaved(RingPendant pendant, [int? count]) async {
  final records = pendant.records.sublist(0, count ?? pendant.records.length);
  var next = firstSeq;
  final frames = <List<int>>[];
  for (final wal in await saved()) {
    expect(wal.downloadSeqStart, next, reason: 'no record is missing or stored twice');
    expect(wal.timerStart, RingProtocol.readRecordTimestamp(records[next - firstSeq]));
    expect(wal.clockRun, isNull);
    next = wal.downloadSeqEnd!;
    frames.addAll(await framesOf(wal));
  }
  expect(next, firstSeq + records.length);
  expect(frameHash(frames), frameHash(storedFrames(records)));
}

/// The pendant may free a record only when its audio is already on the phone.
void guardRelease(RingPendant pendant) => pendant.onAdvance = (seq) async {
      final covered = <int>{
        for (final wal in await saved())
          for (var s = wal.downloadSeqStart!; s < wal.downloadSeqEnd!; s++) s
      };
      for (var s = pendant.readSeq; s < seq; s++) {
        expect(covered.contains(s), isTrue, reason: 'record $s released before it was saved');
      }
    };

/// [old] records of the old firmware, then [fresh] of the new one. The last
/// old one can be proven unless [lastProvable] is false.
List<Uint8List> updatedRing(int old, int fresh, {int offset = 0, double gap = 90, bool lastProvable = true}) {
  var before = legacyRecords(old, seconds: ringStart, offset: offset);
  while (old > 1 && (lastIsProvable(before) != lastProvable || leftoverAt(before.last) == 443)) {
    before = legacyRecords(old, seconds: ringStart, offset: ++offset);
  }
  return [
    ...before,
    if (fresh > 0) ...custodyRecords(fresh, seconds: ringStart + old * 0.12 + gap, offset: offset + old * 6),
  ];
}

/// The whole ring is on the phone and released: gapless, every frame once,
/// and the records that do not decode byte for byte. Returns where those are.
Future<List<int>> expectSavedOrKeptRaw(RingPendant pendant, RingApp app) async {
  expect(pendant.readSeq, pendant.writeSeq);
  final raw = <int>[];
  final frames = <List<int>>[];
  var next = firstSeq;
  for (final wal in await saved()) {
    expect(wal.downloadSeqStart, next);
    next = wal.downloadSeqEnd!;
    if (wal.totalFrames > 0) {
      frames.addAll(await framesOf(wal));
      continue;
    }
    expect(LocalAudioRetention.deletable(wal), isFalse, reason: 'no automatic cleanup may take the only copy');
    expect(walSafeForFreeUpSpace(wal), isFalse);
    final marker = jsonDecode(await File((await Wal.getFilePath(wal.filePath))!).readAsString()) as Map;
    expect((marker['raw'] as Map).keys, [for (var s = wal.downloadSeqStart!; s < next; s++) '$s']);
    (marker['raw'] as Map).forEach((seq, bytes) {
      raw.add(int.parse(seq) - firstSeq);
      expect(base64Decode(bytes), pendant.records[raw.last]);
    });
  }
  expect(next, pendant.writeSeq);
  expect(
      frameHash(frames),
      frameHash(storedFrames([
        for (var i = 0; i < pendant.records.length; i++)
          if (!raw.contains(i)) pendant.records[i]
      ])),
      reason: 'all audio around them');
  return raw;
}
