// A pendant updated from 3.0.21 still holds records the old firmware wrote
// (#27949). These tests read such a ring through the real reader, storage and
// release checks, with records the firmware's own code wrote
// (test/fixtures/cv1_ring_update) and records from faithful copies of it.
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
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_custody_diagnostics.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/undecodable_ring_records.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/cv1_ring_writers.dart';

const _first = 8755485;
const _t0 = 1796000000.0; // Nov 2026.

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

/// A pendant holding [records] from [_first] on. Reads are streamed as
/// storage.c does: batches of 36 records cut into notifications that do not
/// line up with records.
class _Pendant implements DeviceConnection {
  _Pendant(this.records, {this.firmware = '3.0.26', this.rtcValid = 1});

  final List<Uint8List> records;
  final String firmware;
  final int rtcValid;
  int readSeq = _first;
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

  int get writeSeq => _first + records.length;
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
          for (var i = batch; i < math.min(batch + 36, count); i++) ...records[startSeq - _first + i],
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

/// One app process: the real reader and the real release checks.
class _App {
  _App(this.pendant, {this.window = 120, DateTime Function()? clock}) {
    sync = RingStorageSyncImpl(_Listener(), clock: clock ?? () => DateTime.fromMillisecondsSinceEpoch(1796100000000))
      ..testConnection = pendant
      ..testCustody = custody
      ..testWindowRecords = window
      ..testLiveMarkSettle = Duration.zero;
    sync.setLocalSync(local);
    sync.setDevice(
        BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: pendant.firmware));
  }

  final _Pendant pendant;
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
    await sync.syncAll();
    return wal.status == WalStatus.synced;
  }

  Future<void> quit() async {
    await sync.stop();
    await custody.flush();
  }
}

/// The phone's disk fails for raw records only.
final class _BadDisk extends IOOverrides {
  _BadDisk({required this.corrupts});
  final bool corrupts;

  @override
  File createFile(String path) {
    final file = super.createFile(path);
    return path.endsWith('.ring-empty') ? _BadFile(file, corrupts) : file;
  }
}

class _BadFile implements File {
  _BadFile(this._file, this._corrupts);
  final File _file;
  final bool _corrupts;

  @override
  Future<File> writeAsBytes(List<int> bytes, {FileMode mode = FileMode.write, bool flush = false}) {
    expect(flush, isTrue);
    if (!_corrupts) throw const FileSystemException('no space left on device');
    return _file.writeAsBytes([...bytes]..[bytes.length ~/ 2] ^= 1, flush: flush);
  }

  @override
  Future<Uint8List> readAsBytes() => _file.readAsBytes();

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<List<List<int>>> _framesOf(Wal wal) async {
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

String _hash(List<List<int>> frames) => frames.map(base64Encode).join('\n');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory documents;
  final reports = <Map<String, dynamic>>[];
  List<File> markers() =>
      [...documents.listSync().whereType<File>().where((file) => file.path.endsWith('.ring-empty'))];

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

  Future<List<Wal>> saved() async => (await WalFileManager.loadIndexedWals())
    ..sort((a, b) => (a.downloadSeqStart ?? 0).compareTo(b.downloadSeqStart ?? 0));

  /// The phone holds exactly the audio of [records]: every frame once, in
  /// order, from gapless record ranges, each file dated by its first record.
  Future<void> expectSaved(_Pendant pendant, [int? count]) async {
    final records = pendant.records.sublist(0, count ?? pendant.records.length);
    var next = _first;
    final frames = <List<int>>[];
    for (final wal in await saved()) {
      expect(wal.downloadSeqStart, next, reason: 'no record is missing or stored twice');
      expect(wal.timerStart, RingProtocol.readRecordTimestamp(records[next - _first]));
      expect(wal.clockRun, isNull);
      next = wal.downloadSeqEnd!;
      frames.addAll(await _framesOf(wal));
    }
    expect(next, _first + records.length);
    expect(_hash(frames), _hash(storedFrames(records)));
  }

  /// The pendant may free a record only when its audio is already on the phone.
  void guardRelease(_Pendant pendant) => pendant.onAdvance = (seq) async {
        final covered = <int>{
          for (final wal in await saved())
            for (var s = wal.downloadSeqStart!; s < wal.downloadSeqEnd!; s++) s
        };
        for (var s = pendant.readSeq; s < seq; s++) {
          expect(covered, contains(s), reason: 'released before it was saved');
        }
      };

  /// [old] records of the old firmware, then [fresh] of the new one. The last
  /// old one can be proven unless [lastProvable] is false.
  List<Uint8List> updatedRing(int old, int fresh, {int offset = 0, double gap = 90, bool lastProvable = true}) {
    var before = legacyRecords(old, seconds: _t0, offset: offset);
    while (old > 1 && (lastIsProvable(before) != lastProvable || leftoverAt(before.last) == 443)) {
      before = legacyRecords(old, seconds: _t0, offset: ++offset);
    }
    return [
      ...before,
      if (fresh > 0) ...custodyRecords(fresh, seconds: _t0 + old * 0.12 + gap, offset: offset + old * 6),
    ];
  }

  Map<String, dynamic> diagnostics() => RingCustodyDiagnostics.shared.build('pendant-1', device: {});
  int refused() => (diagnostics()['legacy_framed_records'] as Map?)?['refused'] as int? ?? 0;

  /// The whole ring is on the phone and released: gapless, every frame once,
  /// and the records that do not decode byte for byte. Returns where those are.
  Future<List<int>> expectSavedOrKeptRaw(_Pendant pendant, _App app) async {
    expect(pendant.readSeq, pendant.writeSeq);
    final raw = <int>[];
    final frames = <List<int>>[];
    var next = _first;
    for (final wal in await saved()) {
      expect(wal.downloadSeqStart, next);
      next = wal.downloadSeqEnd!;
      if (wal.totalFrames > 0) {
        frames.addAll(await _framesOf(wal));
        continue;
      }
      expect(LocalAudioRetention.deletable(wal), isFalse, reason: 'no automatic cleanup may take the only copy');
      expect(walSafeForFreeUpSpace(wal), isFalse);
      final marker = jsonDecode(await File((await Wal.getFilePath(wal.filePath))!).readAsString()) as Map;
      expect((marker['raw'] as Map).keys, [for (var s = wal.downloadSeqStart!; s < next; s++) '$s']);
      (marker['raw'] as Map).forEach((seq, bytes) {
        raw.add(int.parse(seq) - _first);
        expect(base64Decode(bytes), pendant.records[raw.last]);
      });
    }
    expect(next, pendant.writeSeq);
    expect(
        _hash(frames),
        _hash(storedFrames([
          for (var i = 0; i < pendant.records.length; i++)
            if (!raw.contains(i)) pendant.records[i]
        ])),
        reason: 'all audio around them');
    return raw;
  }

  /// The first read of the undecodable record [at] stops in front of it: it may
  /// have come in wrong. The same bytes again are what the pendant holds: the
  /// phone keeps them as they are and reads on (VP-03).
  Future<void> expectKeptRaw(_Pendant pendant, _App app, int at) async {
    final before = refused();
    expect(await app.pass(), isFalse);
    expect(pendant.readSeq, _first + at);
    expect(refused(), before + 1);
    final abort = (diagnostics()['events'] as List).lastWhere((e) => e['event'] == 'readAbort') as Map;
    expect((abort['reason'], abort['start_seq']), ('malformed', _first + at));
    await expectSaved(pendant, at);

    expect(await app.pass(), isTrue);
    expect(await expectSavedOrKeptRaw(pendant, app), [at]);
  }

  Uint8List madeFrame(int size, [int fill = 1]) =>
      Uint8List.fromList([0xb8, ...List.generate(size - 1, (i) => (i * 37 + size + fill * 13) % 255 + 1)]);

  group('records written by the firmware itself', () {
    final bytes = File('test/fixtures/cv1_ring_update/records.bin').readAsBytesSync();
    final ring = [for (var at = 0; at < bytes.length; at += 444) Uint8List.sublistView(bytes, at, at + 444)];
    final boots = (jsonDecode(File('test/fixtures/cv1_ring_update/ring.json').readAsStringSync())['boots'] as List)
        .cast<Map<String, dynamic>>();
    Iterable<(int?, Uint8List)> fed(Map<String, dynamic> boot) sync* {
      for (final step in (boot['steps'] as List).cast<List>()) {
        for (var i = 0; i < step[2]; i++) {
          yield (i == 0 ? step[0] as int : null, cv1EncoderFrames[step[1] + i]);
        }
      }
    }

    test('the writer copies of these tests make the same bytes', () {
      var at = 0;
      for (final boot in boots) {
        final legacy = Cv1LegacyWriter(seconds: 0), custody = Cv1CustodyWriter(seconds: 0)..clockValid = false;
        final old = boot['firmware'] != '3.0.26';
        for (final (clock, frame) in fed(boot)) {
          if (clock != null && clock != 0) {
            legacy.seconds = custody.seconds = clock + 0.001;
            custody.clockValid = true;
          }
          old ? legacy.write(frame) : custody.write(frame);
        }
        if (!old) custody.flush();
        final made = old ? legacy.records : custody.records;
        expect(made, hasLength(boot['records']));
        for (var i = 0; i < made.length; i++) {
          expect(made[i], ring[at + i], reason: '${boot['firmware']} record $i');
        }
        at += made.length;
      }
      expect(at, ring.length);
    });

    test('3.0.20, 3.0.21, then 3.0.26: every frame fed to the pendant is saved once, in order',
        timeout: const Timeout(Duration(minutes: 4)), () async {
      final frames = <List<int>>[];
      var at = 0;
      for (final boot in boots) {
        // All but the block that was being filled when the old firmware went down.
        final stored = storedFrames(ring.sublist(at, at += boot['records'] as int)).length;
        frames.addAll(fed(boot).take(stored).map((f) => f.$2));
      }
      for (final window in [1, 7, 2700]) {
        for (final notifyBytes in [20, 241]) {
          await WalFileManager.saveWals([]);
          final pendant = _Pendant(ring)..notifyBytes = notifyBytes;
          guardRelease(pendant);
          final app = _App(pendant, window: window);
          expect(await app.pass(), isTrue, reason: 'window $window');
          expect(pendant.readSeq, pendant.writeSeq);
          expect(_hash([for (final wal in await saved()) ...await _framesOf(wal)]), _hash(frames));
          await app.quit();
        }
      }
    });
  });

  test('the old writer copy makes the stored fixture byte for byte', () {
    final fixture = File('test/fixtures/cv1_ring_resync/records.bin').readAsBytesSync();
    final made = legacyRecords(449, seconds: _t0, before: 0);
    for (var i = 0; i < made.length; i++) {
      expect(made[i].sublist(4), fixture.sublist(i * 444 + 4, (i + 1) * 444));
    }
  });

  test('a ring of old then new records is read to the end: every frame once, in order, at its time', () async {
    final pendant = _Pendant(updatedRing(700, 500));
    guardRelease(pendant);
    final app = _App(pendant);
    final before = (RingCustodyDiagnostics.shared.build('pendant-1', device: {})['legacy_framed_records'] as Map?) ??
        const {'accepted': 0, 'refused': 0};
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, pendant.writeSeq);
    await expectSaved(pendant);
    final after = RingCustodyDiagnostics.shared.build('pendant-1', device: {})['legacy_framed_records'] as Map;
    final exactFit = pendant.records.take(700).where((r) {
      try {
        return RingProtocol.parseAudioPayload(r.sublist(4)).fold(0, (n, f) => n + f.length + 1) == 439;
      } catch (_) {
        return false;
      }
    }).length;
    expect(after['accepted'] - before['accepted'], 700 - exactFit);
    expect(after['refused'] - before['refused'], 0);
    await app.quit();
  });

  test('the border may fall anywhere in a read window', () async {
    for (var old = 2; old <= 12; old++) {
      for (var fresh = 1; fresh <= 6; fresh++) {
        await WalFileManager.saveWals([]);
        final pendant = _Pendant(updatedRing(old, fresh, offset: old * 97 + fresh * 31));
        guardRelease(pendant);
        final app = _App(pendant, window: 5);
        expect(await app.pass(), isTrue, reason: 'old=$old new=$fresh');
        expect(pendant.readSeq, pendant.writeSeq, reason: 'old=$old new=$fresh');
        await expectSaved(pendant);
        await app.quit();
      }
    }
  });

  test('the last old record is read before any new one exists', timeout: const Timeout(Duration(minutes: 2)), () async {
    for (var old = 2; old < 80; old++) {
      await WalFileManager.saveWals([]);
      final pendant = _Pendant(updatedRing(old, 0, offset: old * 31));
      guardRelease(pendant);
      final app = _App(pendant, window: 5);
      expect(await app.pass(), isTrue);
      expect(pendant.readSeq, pendant.writeSeq, reason: 'old=$old');
      await expectSaved(pendant);
      await app.quit();
    }
  });

  test('records that cannot be settled alone are read again together with the ones behind them', () async {
    final pendant = _Pendant(updatedRing(5, 5));
    guardRelease(pendant);
    final app = _App(pendant, window: 1);
    expect(await app.pass(), isTrue);
    expect(pendant.reads.take(2), [(_first, 1), (_first, 2)]);
    await expectSaved(pendant);
    await app.quit();
  });

  test('a last old record that cannot be proven is kept as it is, and what comes behind it is read', () async {
    for (final old in [1, 2, 12]) {
      await WalFileManager.saveWals([]);
      final pendant = _Pendant(updatedRing(old, 0, offset: 500, lastProvable: false));
      guardRelease(pendant);
      pendant.records.addAll(custodyRecords(30, seconds: _t0 + 90, offset: 700));
      final app = _App(pendant);
      await expectKeptRaw(pendant, app, old - 1);
      await app.quit();
    }
  });

  test('the last old record is read although live marks begin right behind it', () async {
    final pendant = _Pendant(updatedRing(12, 8));
    guardRelease(pendant);
    final app = _App(pendant, window: 5);
    await app.custody.beginConnection('pendant-1', pendant.epoch, pendant.info, effectiveCaps: RingProtocol.capMaskV1);
    app.custody.setLivePersistEnabled('pendant-1', pendant.epoch, true);
    for (final (index, seq) in [_first + 12, _first + 20].indexed) {
      app.custody.observeLiveMark(
          'pendant-1', pendant.epoch, LiveMarkNotification(ringId: 42, ringSeq: seq, liveIndex: index * 48));
      for (var n = 0; n < 48; n++) {
        app.custody.observeLiveFrame('pendant-1', pendant.epoch, index * 48 + n, 0);
      }
    }
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, _first + 12, reason: 'the live proof releases the rest');
    await expectSaved(pendant, 12);
    await app.quit();
  });

  test('a pass logs one line with two counts', () async {
    SharedPreferencesUtil().devLogsToFileEnabled = true;
    final pendant = _Pendant(updatedRing(40, 10));
    final app = _App(pendant);
    await app.pass();
    await app.pass(); // Nothing old left: no line.
    await app.quit();
    await DebugLogManager.logEvent('test_barrier', {});
    final rows = [
      for (final line in await (await DebugLogManager.listLogFiles()).first.readAsLines())
        jsonDecode(line) as Map<String, dynamic>
    ].where((row) => row['type'] == 'legacy_framed_records').toList();
    expect(rows, hasLength(1));
    expect(rows.single.keys.toSet().difference({'timestamp', 'level', 'type', 'accepted', 'refused'}), isEmpty);
    expect((rows.single['accepted'], rows.single['refused']), (39, 0));
  });

  test('blocks filled exactly, and a size in the last byte a frame can start on', () async {
    Uint8List frame(int size) => Uint8List.fromList([0xb8, ...List.generate(size - 1, (i) => (i * 37 + size) & 0xFF)]);
    for (final lastBlock in [
      [80, 80, 80, 80, 80, 33], // 439 bytes: the `== MAX_WRITE_SIZE - 1` branch
      [80, 80, 80, 80, 80, 32, 90], // the size of the 90-byte frame lands on byte 438
      [80, 80, 80, 80, 80, 31, 90],
    ]) {
      await WalFileManager.saveWals([]);
      final writer = Cv1LegacyWriter(seconds: _t0);
      for (var round = 0; round < 3; round++) {
        for (var i = 0; i < 20; i++) {
          writer.write(frame(70 + i));
        }
        writer
          ..restart()
          ..seconds += 8;
        for (final size in lastBlock) {
          writer.write(frame(size));
        }
      }
      for (var i = 0; i < 20; i++) {
        writer.write(frame(70 + i));
      }
      final pendant = _Pendant([...writer.records, ...custodyRecords(6, seconds: _t0 + 200)]);
      guardRelease(pendant);
      final app = _App(pendant, window: 5);
      expect(await app.pass(), isTrue, reason: '$lastBlock');
      expect(pendant.readSeq, pendant.writeSeq);
      await expectSaved(pendant);
      await app.quit();
    }
  });

  test('old records from several restarts before the update are all read', () async {
    final writer = Cv1LegacyWriter(seconds: _t0);
    var offset = 0;
    for (final blocks in [40, 3, 25, 2, 30]) {
      final target = writer.records.length + blocks;
      while (writer.records.length < target) {
        writer.write(cv1EncoderFrames[offset++ % cv1EncoderFrames.length]);
      }
      writer.restart();
      writer.seconds += 8;
    }
    final pendant = _Pendant([...writer.records, ...custodyRecords(20, seconds: writer.seconds + 60)]);
    guardRelease(pendant);
    final app = _App(pendant, window: 7);
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, pendant.writeSeq);
    await expectSaved(pendant);
    await app.quit();
  });

  for (final fault in [
    'lost notification',
    'repeated notification',
    'repeated record',
    'dropped link',
    'app restart'
  ]) {
    test('$fault at any point: nothing damaged is saved, the next reads finish it once', () async {
      // 30 records are 56 notifications; the border is after record 16.
      // A new record sent twice is read twice, as on main: the strict reader cannot tell.
      for (var at = 0; at < (fault == 'repeated record' ? 16 : 56); at++) {
        await WalFileManager.saveWals([]);
        final ring = updatedRing(16, 14, offset: 600 + at);
        final pendant = _Pendant(ring);
        guardRelease(pendant);
        var app = _App(pendant, window: 30);
        switch (fault) {
          case 'lost notification':
            pendant.loseAt = at;
          case 'repeated notification':
            pendant.repeatAt = at;
          case 'repeated record':
            // A notification exactly one record long, sent twice.
            pendant
              ..notifyBytes = 444
              ..repeatAt = at;
          default:
            pendant.dropAt = at;
        }
        for (var pass = 0; pass < 4 && pendant.readSeq < pendant.writeSeq; pass++) {
          await app.pass();
          if (fault == 'app restart') {
            await app.quit();
            app = _App(pendant, window: 30);
          }
        }
        expect(pendant.readSeq, pendant.writeSeq, reason: '$fault at $at');
        await expectSaved(pendant);
        await app.quit();
      }
    });
  }

  test('a pendant that was already stuck drains by itself on the first automatic read', () async {
    final pendant = _Pendant(updatedRing(60, 60));
    final app = _App(pendant)..sync.independentDiscovery = true;
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, pendant.writeSeq);
    await expectSaved(pendant);
    await app.quit();
  });

  test('a damaged new record does not hold up what is behind it', () async {
    final ring = updatedRing(20, 20);
    // The size of the last frame now points past the record end.
    final damaged = ring[25];
    var at = 4;
    while (at + 1 + 160 <= 443) {
      at += 1 + damaged[at];
    }
    damaged[at] = 160;
    final pendant = _Pendant(ring);
    guardRelease(pendant);
    final app = _App(pendant);
    await expectKeptRaw(pendant, app, 25);
    await app.quit();
  });

  group('a damaged new record is refused first and kept as it is when read again', () {
    // One bit of the last frame's size (24 -> 88): the frame would cross the end.
    Uint8List damagedNew({double seconds = _t0, bool clockValid = true}) {
      final writer = Cv1CustodyWriter(seconds: seconds)..clockValid = clockValid;
      for (final size in [80, 80, 80, 80, 80, 24]) {
        writer.write(madeFrame(size));
      }
      return (writer..flush()).records.single..[409] ^= 0x40;
    }

    // Filled to the reserved byte, and it opens with the size the damage made.
    Uint8List filledNew({double seconds = _t0, bool clockValid = true}) {
      final writer = Cv1CustodyWriter(seconds: seconds)..clockValid = clockValid;
      for (final size in [88, 80, 80, 80, 80, 25]) {
        writer.write(madeFrame(size, 2));
      }
      return writer.records.single;
    }

    List<Uint8List> ordinary(int count, [double seconds = _t0 + 1]) =>
        custodyRecords(count, seconds: seconds, offset: 900);

    final rings = <String, (List<Uint8List>, int)>{
      'it is the only record': ([damagedNew()], 0),
      'it is the last one, behind ordinary ones': ([...ordinary(4, _t0 - 1), damagedNew()], 4),
      'it is the last one, behind a filled one': ([filledNew(), damagedNew()], 1),
      'a filled one follows': ([damagedNew(), filledNew(), ...ordinary(4)], 0),
      'two filled ones follow': ([damagedNew(), filledNew(), filledNew(), ...ordinary(4)], 0),
      'filled ones stand on both sides': ([filledNew(), damagedNew(), filledNew(), ...ordinary(4)], 1),
      'a filled one without a clock follows': ([damagedNew(), filledNew(seconds: 60, clockValid: false)], 0),
      'it has no clock': ([damagedNew(seconds: 60, clockValid: false), filledNew(), ...ordinary(4)], 0),
    };
    test('the filled record is filled', () => expect(leftoverAt(filledNew()), 443));
    rings.forEach((where, ring) {
      for (final window in [1, 3, 100]) {
        test('$where, read by $window', () async {
          final pendant = _Pendant(ring.$1);
          guardRelease(pendant);
          final app = _App(pendant, window: window);
          if (ring.$1.any((record) => record[0] & 0x80 != 0)) {
            expect(await app.pass(), isFalse);
            expect(pendant.readSeq, _first + ring.$2);
            expect(await saved(), hasLength(ring.$2));
          } else {
            await expectKeptRaw(pendant, app, ring.$2);
          }
          await app.quit();
        });
      }
    });

    test('a flipped padding byte behind an old record that ends in zeros', () async {
      // The buffer was cleared by a restart: zeros behind both sizes prove nothing.
      final old = Cv1LegacyWriter(seconds: _t0);
      for (final size in [90, 90, 90, 90, 90, 95, 95, 95, 80]) {
        old.write(madeFrame(size));
      }
      final fresh = Cv1CustodyWriter(seconds: _t0 + 864000);
      for (final size in [80, 80, 80, 80, 60]) {
        fresh.write(madeFrame(size, 3));
      }
      final damaged = (fresh..flush()).records.single..[389] = 64;
      final pendant = _Pendant([...old.records, damaged]);
      final app = _App(pendant);
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, _first);
      await app.quit();

      // Even opening with the size the last old block announced, at its time.
      final warm = updatedRing(30, 0);
      final next = Cv1CustodyWriter(seconds: _t0 + 4);
      for (final size in [warm.last[leftoverAt(warm.last)], 80, 80, 80]) {
        next.write(madeFrame(size, 3));
      }
      final flipped = (next..flush()).records.single;
      flipped[leftoverAt(flipped)] = 160;
      final second = _Pendant([...warm, flipped]);
      final secondApp = _App(second);
      await expectKeptRaw(second, secondApp, 30);
      await secondApp.quit();
    });
  });

  test('bytes that differ between two reads prove nothing: the pendant keeps the record', () async {
    final pendant = _Pendant(updatedRing(20, 20));
    guardRelease(pendant);
    final app = _App(pendant);
    final good = Uint8List.fromList(pendant.records[25]);
    for (var size = 200; size < 206; size++) {
      pendant.records[25] = Uint8List.fromList(good)
        ..[4] = 255
        ..[5] = size;
      pendant.records[25][260] = 255;
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, _first + 25);
    }
    pendant.records[25] = good;
    expect(await app.pass(), isTrue);
    await expectSaved(pendant);
    await app.quit();
  });

  test('switched off, an undecodable record stays on the pendant with everything behind it', () async {
    UndecodableRingRecords.readFlag = (flag) => flag == UndecodableRingRecords.killSwitchFlag;
    final ring = updatedRing(0, 20);
    ring[5][4] = 255;
    ring[5][260] = 255;
    final pendant = _Pendant(ring);
    final app = _App(pendant);
    for (var pass = 0; pass < 3; pass++) {
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, _first + 5);
    }
    await expectSaved(pendant, 5);
    expect(markers(), isEmpty);
    expect(reports, isEmpty);
    await app.quit();
  });

  group('a record is released only once its raw bytes are safe on the phone (VP-03)', () {
    _Pendant damagedAt(List<int> at) {
      final ring = updatedRing(0, 30);
      for (final i in at) {
        ring[i][4] = 255;
        ring[i][260] = 255;
      }
      return _Pendant(ring);
    }

    for (final (name, fail, heal) in <(String, void Function(_App), void Function(_App))>[
      ('the phone is full', (app) => app.local.full = true, (app) => app.local.full = false),
      ('the write fails', (_) => IOOverrides.global = _BadDisk(corrupts: false), (_) => IOOverrides.global = null),
      ('it reads back changed', (_) => IOOverrides.global = _BadDisk(corrupts: true), (_) => IOOverrides.global = null),
      ('the index is not durable', (app) => app.local.indexLost = true, (app) => app.local.indexLost = false),
    ]) {
      test('$name: nothing is released and the next read tries again', () async {
        addTearDown(() => IOOverrides.global = null);
        final pendant = damagedAt([5]);
        guardRelease(pendant);
        final app = _App(pendant);
        expect(await app.pass(), isFalse);
        fail(app);
        for (var i = 0; i < 3; i++) {
          expect(await app.pass(), isFalse);
          expect(pendant.readSeq, _first + 5);
        }
        expect(reports, isEmpty);
        heal(app);
        expect(await app.pass(), isTrue);
        expect(await expectSavedOrKeptRaw(pendant, app), [5]);
        expect(markers(), hasLength(1));
        await app.quit();
      });
    }

    test('the app dies between save and release: the next one releases it without another read', () async {
      final pendant = damagedAt([5]);
      guardRelease(pendant);
      final app = _App(pendant);
      expect(await app.pass(), isFalse);
      pendant.deafToAdvance = true;
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, _first + 5);
      expect(markers(), hasLength(1));
      await app.quit();

      pendant
        ..deafToAdvance = false
        ..epoch += 1
        ..reads.clear();
      final next = _App(pendant);
      expect(await next.pass(), isTrue);
      expect(pendant.reads.every((read) => read.$1 > _first + 5), isTrue);
      expect(await expectSavedOrKeptRaw(pendant, next), [5]);
      expect(markers(), hasLength(1));
      await next.quit();
    });

    test('the app dies between the file and its index: read twice more, stored once', () async {
      final pendant = damagedAt([5]);
      guardRelease(pendant);
      final app = _App(pendant)..local.dieBeforeIndex = true;
      expect(await app.pass(), isFalse);
      expect(await app.pass(), isFalse);
      expect(markers(), hasLength(1));
      expect(pendant.readSeq, _first + 5);
      await app.quit();

      pendant.epoch += 1;
      final next = _App(pendant);
      await expectKeptRaw(pendant, next, 5);
      expect(markers(), hasLength(1));
      await next.quit();
    });

    test('the two matching reads are two READ commands of the pendant', () async {
      final pendant = damagedAt([5]);
      final app = _App(pendant);
      expect(await app.pass(), isFalse);
      expect(pendant.reads, hasLength(1));
      expect(await app.pass(), isTrue);
      expect(pendant.reads.where((read) => read.$1 <= _first + 5), hasLength(2));
      await app.quit();

      final records = UndecodableRingRecords();
      final first = Object(), connection = (Object(), 1);
      bool confirms(Object read) => records.confirms(
          read: read, connection: connection, device: 'd', ringId: 1, seq: 5, record: Uint8List.fromList([1, 2]));
      expect(confirms(first), isFalse);
      expect(confirms(first), isFalse, reason: 'the same read proves nothing twice');
      expect(confirms(Object()), isTrue);
    });

    test('one connection keeps three, then the pendant holds the rest until the next', () async {
      final pendant = damagedAt([3, 6, 9, 12, 15]);
      guardRelease(pendant);
      final app = _App(pendant);
      for (var i = 0; i < 12; i++) {
        expect(await app.pass(), isFalse);
      }
      expect(pendant.readSeq, _first + 12);
      expect(markers(), hasLength(3));
      expect(reports, [
        for (final (outcome, kept) in [('kept', 1), ('kept', 2), ('kept', 3), ('session_cap', 3)])
          {'outcome': outcome, 'kept_this_connection': kept, 'firmware': '3.0.26'}
      ]);
      pendant.epoch += 1;
      for (var i = 0; i < 4 && pendant.readSeq < pendant.writeSeq; i++) {
        await app.pass();
      }
      expect(await expectSavedOrKeptRaw(pendant, app), [3, 6, 9, 12, 15]);
      await app.quit();
    });
  });

  test('a record that came in wrong refuses nothing after its read ended inconsistent', () async {
    // One byte of record k changed on the way where no check sees it, and next
    // to it record k + 1 looks damaged: that read stops in front of it.
    final ring = updatedRing(30, 10);
    final k = [for (var i = 2; i < 25; i++) i]
        .firstWhere((i) => lastIsProvable(ring.sublist(0, i + 1)) && leftoverAt(ring[i + 1]) + 4 < leftoverAt(ring[i]));
    final changed = Uint8List.fromList(ring[k])..[leftoverAt(ring[k]) - 1] ^= 1;
    final pendant = _Pendant([...ring]..[k] = changed);
    final app = _App(pendant);
    expect(await app.pass(), isFalse);
    expect(pendant.readSeq, _first + k + 1);
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, pendant.writeSeq);
    await app.quit();
  });

  test('a record garbled on the way does not block the old records behind it', () async {
    // It reads as a new record with room left; nothing remembers that.
    final ring = updatedRing(30, 10);
    ring[7].fillRange(leftoverAt(ring[7]), 444, 0);
    for (final window in [1, 8, 12]) {
      await WalFileManager.saveWals([]);
      final pendant = _Pendant(ring);
      guardRelease(pendant);
      final app = _App(pendant, window: window);
      expect(await app.pass(), isTrue);
      await expectSaved(pendant);
      await app.quit();
    }
  });

  test('a filled new record behind a new one is not read twice', () async {
    final pendant = _Pendant(custodyRecords(200, seconds: _t0));
    expect(pendant.records.where((record) => leftoverAt(record) == 443), isNotEmpty);
    final app = _App(pendant, window: 1);
    expect(await app.pass(), isTrue);
    expect(pendant.reads, hasLength(200));
    await app.quit();
  });

  test('a read cancelled at its end neither finishes the pass nor settles the record', () async {
    final pendant = _Pendant(updatedRing(1, 0));
    final app = _App(pendant);
    pendant.onLastData = app.sync.cancelSync;
    expect(await app.pass(), isFalse);
    expect(pendant.readSeq, _first);
    expect(await saved(), isEmpty);
    await app.quit();
  });

  test('random rings: no wrong, doubled or early released audio, and only the end of the old part may stay',
      timeout: const Timeout(Duration(minutes: 4)), () async {
    for (var seed = 1; seed <= 40; seed++) {
      UndecodableRingRecords.readFlag = (_) => true;
      await WalFileManager.saveWals([]);
      final random = math.Random(seed * 104729);
      final writer = Cv1LegacyWriter(seconds: _t0);
      for (var run = 1 + random.nextInt(4); run > 0; run--) {
        final target = writer.records.length + 1 + random.nextInt(20);
        while (writer.records.length < target) {
          writer.write(cv1EncoderFrames[random.nextInt(cv1EncoderFrames.length)]);
        }
        if (random.nextBool()) writer.restart();
        writer.seconds += 3 + random.nextInt(30);
      }
      final fresh = Cv1CustodyWriter(seconds: writer.seconds + 60);
      for (final count = random.nextInt(25); fresh.records.length < count;) {
        fresh.write(cv1EncoderFrames[random.nextInt(cv1EncoderFrames.length)]);
        if (random.nextInt(15) == 0) fresh.flush();
      }
      final old = writer.records.length;
      final pendant = _Pendant([...writer.records, ...fresh.records])..notifyBytes = [60, 120, 241][random.nextInt(3)];
      guardRelease(pendant);
      final window = [1, 2, 5, 10, 60][random.nextInt(5)];
      var app = _App(pendant, window: window);
      final fault = random.nextInt(3);
      if (fault == 1) pendant.dropAt = random.nextInt(40);
      for (var pass = 0; pass < 4 && pendant.readSeq < pendant.writeSeq; pass++) {
        await app.pass();
        if (fault == 1 && random.nextBool()) {
          await app.quit();
          app = _App(pendant, window: window);
        }
      }
      final read = pendant.readSeq - _first;
      if (read < pendant.records.length) {
        expect(read, lessThan(old), reason: 'seed $seed: no new record is ever refused');
        // Behind it, nothing up to the first new record proves the old writer.
        for (var i = math.max(read, 1); i < old; i++) {
          expect(lastIsProvable(writer.records.sublist(0, i + 1)), isFalse,
              reason:
                  'seed $seed, $read of $old, $i lo=${writer.records.map(leftoverAt).toList()} tail=${writer.records[i].sublist(leftoverAt(writer.records[i]))}');
        }
      }
      await expectSaved(pendant, read);

      // With raw records kept, the same ring always empties.
      UndecodableRingRecords.readFlag = null;
      for (var pass = 0; pass < 2 * old && pendant.readSeq < pendant.writeSeq; pass++) {
        if (pass.isEven) pendant.epoch++; // A new connection: no cap on what it may keep.
        await app.pass();
      }
      final raw = await expectSavedOrKeptRaw(pendant, app);
      expect(raw, read == pendant.records.length ? isEmpty : contains(read), reason: 'seed $seed');
      expect(raw.every((i) => i < old), isTrue, reason: 'seed $seed: only the end of the old part');
      await app.quit();
    }
  });

  test('a pendant still on 3.0.21 hands over the same ring as before', () async {
    final pendant = _Pendant(legacyRecords(60, seconds: _t0), firmware: '3.0.21');
    final app = _App(pendant);
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, pendant.writeSeq);
    final frames = <List<int>>[];
    for (final wal in await WalFileManager.loadIndexedWals()) {
      expect(wal.downloadRingId, isNull);
      frames.addAll(await _framesOf(wal));
    }
    expect(_hash(frames), _hash(storedFrames(pendant.records)));
    expect(pendant.reads, [(_first, 36), (_first + 36, 24)]);
    await app.quit();
  });

  group('a pause made on the old firmware holds after the update', () {
    const pausedAt = 10, resumedAt = 25;

    void phoneClock(num second) => LegacyPauseWindowStore.clock =
        () => DateTime.fromMillisecondsSinceEpoch(((_t0 + second) * 1000).round(), isUtc: true);

    Future<void> tapPause(num second) async {
      phoneClock(second);
      await SharedPreferencesUtil().setCaptureMuted(true);
    }

    Future<void> tapResume(num second) async {
      phoneClock(second);
      await SharedPreferencesUtil().setCaptureMuted(false);
    }

    /// The phone's own storage, as a killed and reopened app finds it.
    Future<void> reopenApp(num second) async {
      phoneClock(second);
      await SharedPreferencesUtil.init();
    }

    bool isMarker(Wal wal) => wal.filePath!.endsWith('.ring-empty');

    Future<List<List<int>>> savedFrames() async => [
          for (final wal in await saved())
            if (!isMarker(wal)) ...await _framesOf(wal)
        ];

    /// What 3.0.21 keeps: a record goes by its one timestamp, whole. The second
    /// of the tap stays, the second of the resume stays.
    bool dropped(Uint8List record, {int from = pausedAt, int? to = resumedAt}) {
      final at = RingProtocol.readRecordTimestamp(record) - _t0.toInt();
      return at >= from + 1 && (to == null || at < to);
    }

    test('paused records are not saved, the ones before and after are, as on 3.0.21', () async {
      await tapPause(pausedAt + 0.4);
      await tapResume(resumedAt + 0.7);
      await reopenApp(60);
      final old = legacyRecords(400, seconds: _t0, offset: 1800);
      final fresh = custodyRecords(80, seconds: _t0 + 90, offset: 2400);
      final expected = storedFrames(old.where((r) => !dropped(r)));
      expect(old.where(dropped).length, greaterThan(100));
      // Blocks filled exactly pass the strict reader; they are old and paused all the same.
      expect(old.where((r) => dropped(r) && storedFrames([r]).fold(0, (n, f) => n + f.length + 1) == 439), isNotEmpty);

      final updated = _Pendant([...old, ...fresh]);
      guardRelease(updated);
      var app = _App(updated, window: 70);
      expect(await app.pass(), isTrue);
      expect(updated.readSeq, updated.writeSeq, reason: 'released with the rest');
      expect(_hash(await savedFrames()), _hash([...expected, ...storedFrames(fresh)]));
      for (final wal in await saved()) {
        final range = updated.records.sublist(wal.downloadSeqStart! - _first, wal.downloadSeqEnd! - _first);
        expect(range.map(dropped).toSet(), {isMarker(wal)}, reason: 'a saved file claims no paused record');
        if (isMarker(wal)) {
          expect((wal.status, wal.totalFrames), (WalStatus.synced, 0), reason: 'nothing to upload');
          expect(await File((await Wal.getFilePath(wal.filePath))!).length(), lessThan(300));
        } else {
          expect(wal.timerStart, RingProtocol.readRecordTimestamp(range.first));
        }
      }
      await app.quit();

      await WalFileManager.saveWals([]);
      final stayed = _Pendant(old, firmware: '3.0.21');
      app = _App(stayed);
      expect(await app.pass(), isTrue);
      expect(stayed.readSeq, stayed.writeSeq);
      expect(_hash(await savedFrames()), _hash(expected));
      await app.quit();
    });

    test('without the filter the same paused records would be saved', () async {
      LegacyPauseRingDropGate.readFlag = (_) => true;
      await tapPause(pausedAt);
      await tapResume(resumedAt);
      final pendant = _Pendant(updatedRing(400, 10));
      final app = _App(pendant);
      expect(await app.pass(), isTrue);
      await expectSaved(pendant);
      await app.quit();
    });

    test('updated while paused and still paused: old records go, new ones are as before', () async {
      await tapPause(pausedAt);
      await reopenApp(70);
      final old = legacyRecords(300, seconds: _t0);
      final fresh = custodyRecords(40, seconds: _t0 + 90, offset: 1800);
      final pendant = _Pendant([...old, ...fresh]);
      guardRelease(pendant);
      final app = _App(pendant, window: 70);
      expect(await app.pass(), isTrue);
      expect(pendant.readSeq, pendant.writeSeq);
      expect(_hash(await savedFrames()),
          _hash([...storedFrames(old.where((r) => !dropped(r, to: null))), ...storedFrames(fresh)]));
      await app.quit();
    });

    test('a pendant without a valid clock goes by the stored position, as on 3.0.21', () async {
      await tapPause(pausedAt);
      await SharedPreferencesUtil.enqueueLegacyPauseUpdate((prefs, muted) =>
          LegacyPauseWindowStore.recordPausedStartSeq(prefs, 'pendant-1', _first + 30, currentlyMuted: muted));
      await tapResume(resumedAt); // On the new firmware, which stores no end position.
      await reopenApp(60);
      final old = legacyRecords(60, seconds: _t0);
      final fresh = custodyRecords(20, seconds: _t0 + 90, offset: 360);
      for (final firmware in ['3.0.26', '3.0.21']) {
        await WalFileManager.saveWals([]);
        final pendant = _Pendant([...old, if (firmware == '3.0.26') ...fresh], firmware: firmware, rtcValid: 0);
        final app = _App(pendant, window: 25);
        expect(await app.pass(), isTrue);
        expect(pendant.readSeq, pendant.writeSeq);
        expect(_hash(await savedFrames()), _hash(storedFrames([...old.take(30), if (firmware == '3.0.26') ...fresh])),
            reason: firmware);
        await app.quit();
      }
    });

    test('no stored pause, or one that does not cover the record: nothing is dropped', () async {
      for (final pause in [false, true]) {
        await WalFileManager.saveWals([]);
        if (pause) {
          await tapPause(200);
          await tapResume(300);
        }
        final pendant = _Pendant(updatedRing(120, 30));
        final app = _App(pendant);
        expect(await app.pass(), isTrue);
        await expectSaved(pendant);
        await app.quit();
      }
    });

    for (final fault in ['lost notification', 'dropped link', 'app restart']) {
      test('$fault at any point: no paused record is saved, every other one is, once', () async {
        // 30 records before the pause, 40 in it, 21 after it, then 10 new ones.
        final old = [
          ...legacyRecords(30, seconds: _t0),
          ...legacyRecords(40, seconds: _t0 + 12, offset: 180),
          ...legacyRecords(21, seconds: _t0 + 30, offset: 420),
        ];
        final ring = [...old, ...custodyRecords(10, seconds: _t0 + 90, offset: 600)];
        await tapPause(pausedAt);
        await tapResume(resumedAt);
        for (var at = 0; at < 180; at += 4) {
          await WalFileManager.saveWals([]);
          final pendant = _Pendant(List.of(ring));
          guardRelease(pendant);
          var app = _App(pendant, window: 100);
          fault == 'lost notification' ? pendant.loseAt = at : pendant.dropAt = at;
          for (var pass = 0; pass < 5 && pendant.readSeq < pendant.writeSeq; pass++) {
            await app.pass();
            if (fault == 'app restart') {
              await app.quit();
              await reopenApp(60);
              app = _App(pendant, window: 100);
            }
          }
          expect(pendant.readSeq, pendant.writeSeq, reason: 'at $at');
          expect(_hash(await savedFrames()), _hash(storedFrames([...old.where((r) => !dropped(r)), ...ring.skip(91)])),
              reason: 'at $at');
          await app.quit();
        }
      });
    }
  });
}
