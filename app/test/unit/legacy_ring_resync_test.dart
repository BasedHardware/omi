// CV1 3.0.20/3.0.21 legacy ring reads after one lost or repeated DATA notification.
//
// Fixture: test/fixtures/cv1_ring_resync (make_fixture.py): 450 records of real
// libopus output with the firmware's encoder settings and write_to_storage
// packing, from synthetic audio. truth.json pins the frames a clean read must
// return. Every persisted frame must meet the encoder's TOC/length invariant and,
// when a libopus is present on the host, decode with the app's Opus decoder.
import 'dart:async';
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opus_dart/opus_dart.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/legacy_ring_resync_gate.dart';
import 'package:omi/services/wals/legacy_ring_read_guard.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_custody_diagnostics.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

const _fixtureDir = 'test/fixtures/cv1_ring_resync';

final Uint8List _records = File('$_fixtureDir/records.bin').readAsBytesSync();
final Map<String, dynamic> _truthMeta =
    jsonDecode(File('$_fixtureDir/truth.json').readAsStringSync()) as Map<String, dynamic>;
final int _t0 = _truthMeta['first_timestamp'] as int;
final int _phoneNow = _t0 + 3600;

/// Frames a clean, record-aligned parse returns: what the firmware stored.
final List<List<int>> _truth = [
  for (var o = 0; o < _records.length; o += RingProtocol.recordSize)
    ...RingProtocol.parseAudioPayload(_records.sublist(o + RingProtocol.timestampBytes, o + RingProtocol.recordSize)),
];

/// Firmware storage.c sd_ring_read: 36-record batches, each sent as
/// [bleChunk]-byte DATA payloads.
List<Uint8List> _notifications(int bleChunk) {
  const batch = 36 * RingProtocol.recordSize;
  final out = <Uint8List>[];
  for (var b = 0; b < _records.length; b += batch) {
    final end = math.min(b + batch, _records.length);
    for (var o = b; o < end; o += bleChunk) {
      out.add(Uint8List.sublistView(_records, o, math.min(o + bleChunk, end)));
    }
  }
  return out;
}

List<Uint8List> _mutate(List<Uint8List> notes, String mode, int k) => switch (mode) {
      'drop' => [...notes.sublist(0, k), ...notes.sublist(k + 1)],
      'dup' => [...notes.sublist(0, k + 1), notes[k], ...notes.sublist(k + 1)],
      _ => notes,
    };

bool _frameInvariant(List<int> f) => f.isNotEmpty && LegacyRingFrames.frameValid(f.length, f[0]);

final Set<String> _truthRecords = {
  for (var o = 0; o < _records.length; o += RingProtocol.recordSize)
    base64.encode(_records.sublist(o, o + RingProtocol.recordSize)),
};
final Set<String> _truthFrames = {for (final f in _truth) base64.encode(f)};

/// Record-level outcome of a read against the fixture: stored records never
/// delivered, delivered records that are not byte-identical to any stored one
/// (a window spliced across the gap that still passed validation), and stored
/// records delivered twice.
({int lost, int altered, int repeated}) _compareRecords(Iterable<Uint8List> delivered) {
  final seen = <String>{};
  var altered = 0, repeated = 0;
  for (final r in delivered) {
    final key = base64.encode(r);
    if (!_truthRecords.contains(key)) {
      altered++;
    } else if (!seen.add(key)) {
      repeated++;
    }
  }
  return (lost: _truthRecords.length - seen.length, altered: altered, repeated: repeated);
}

SimpleOpusDecoder? _decoder() {
  final candidates = [
    Platform.environment['OMI_TEST_LIBOPUS'],
    '/opt/homebrew/lib/libopus.dylib',
    '/usr/local/lib/libopus.dylib',
    '/usr/lib/x86_64-linux-gnu/libopus.so.0',
    '/usr/lib/aarch64-linux-gnu/libopus.so.0',
  ];
  for (final path in candidates) {
    if (path == null || !File(path).existsSync()) continue;
    try {
      // opus_flutter.load() hands the app a dart:ffi library the same way.
      initOpus(DynamicLibrary.open(path) as dynamic);
      return SimpleOpusDecoder(sampleRate: 16000, channels: 1);
    } catch (_) {}
  }
  return null;
}

void _expectDecodes(SimpleOpusDecoder? decoder, Iterable<List<int>> frames) {
  for (final f in frames) {
    expect(_frameInvariant(f), isTrue, reason: 'frame fails the encoder TOC/length invariant');
    if (decoder != null) {
      expect(decoder.decode(input: Uint8List.fromList(f)).length, 320);
    }
  }
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _FakeLocalSync implements LocalWalSync {
  final added = <Wal>[];

  @override
  int get sessionGeneration => 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async => added.add(wal);

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => true;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A caps-0 legacy pendant with no ring id and no custody support.
class _LegacyCard implements DeviceConnection {
  _LegacyCard(this.ringInfo);

  RingInfo ringInfo;
  void Function(List<int>)? onBytes;
  final controller = StreamController<List<int>>.broadcast();
  final advances = <int>[];
  final _readReady = Completer<void>();

  void emit(List<int> bytes) => onBytes?.call(bytes);
  Future<void> get readReady => _readReady.future;

  @override
  Future<RingInfo?> getRingInfo() async => ringInfo;

  @override
  Future<RingStatus?> getRingStatus() async =>
      RingStatus(usedBytes: 0, unreadPackets: ringInfo.unreadPackets, freeBytes: 0, rtcValid: 1);

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (!_readReady.isCompleted) _readReady.complete();
    return true;
  }

  @override
  Future<bool> stopStorageSync() async => true;

  @override
  Future<RingCommandAck?> advanceRingCustody(int newReadSeq,
      {required int expectedEpoch, required int? expectedRingId}) async {
    advances.add(newReadSeq);
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  Future<StreamSubscription?> getBleStorageBytesListener(
      {required void Function(List<int>) onStorageBytesReceived}) async {
    onBytes = onStorageBytesReceived;
    return controller.stream.listen((_) {});
  }

  @override
  int get ringCustodyEpoch => 7;

  @override
  Future<void> get ringCustodyReady => Future.value();

  @override
  int get ringEffectiveCaps => 0;

  @override
  RingInfo? get lastRingInfo => ringInfo;

  @override
  bool get ringLivePersistEnabled => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

List<int> _readBegin(int startSeq, int packetCount) {
  final bd = ByteData(13)
    ..setUint8(0, RingProtocol.notifyReadBegin)
    ..setUint64(1, startSeq, Endian.big)
    ..setUint32(9, packetCount, Endian.big);
  return bd.buffer.asUint8List();
}

List<int> _done(int nextSeq) {
  final bd = ByteData(10)
    ..setUint8(0, RingProtocol.notifyDone)
    ..setUint8(1, 0)
    ..setUint64(2, nextSeq, Endian.big);
  return bd.buffer.asUint8List();
}

const _readStart = 5;

/// Runs one legacy read through RingStorageSyncImpl and captures the frames
/// of each persisted WAL in order, completion, and ADVANCE commands.
Future<({List<List<List<int>>> files, bool completed, List<int> advances})> _syncRead(
  List<Uint8List> notes, {
  String firmware = '3.0.21',
}) async {
  final n = _records.length ~/ RingProtocol.recordSize;
  final card = _LegacyCard(RingInfo(
      readSeq: _readStart,
      writeSeq: _readStart + n,
      capacityPackets: 4096,
      droppedPackets: 0,
      packetSize: RingProtocol.recordSize,
      advertisedCaps: 0,
      contractVersion: 0,
      ringId: null,
      infoBytes: 31));
  final local = _FakeLocalSync();
  final wal = Wal(
      timerStart: _t0,
      codec: BleAudioCodec.opusFS320,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'cv1-test',
      storageTotalBytes: n * RingProtocol.recordSize);
  final custody = PendantRingCustody(walValidator: (_) async => true);
  final sync = RingStorageSyncImpl(_Listener(), clock: () => DateTime.fromMillisecondsSinceEpoch(_phoneNow * 1000))
    ..testConnection = card
    ..testCustody = custody;
  sync.setLocalSync(local);
  sync.setDevice(BtDevice(id: 'cv1-test', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: firmware));
  sync.testWals = [wal];
  bool completed;
  try {
    final pending = sync.syncWal(wal: wal);
    await card.readReady;
    card.emit(_readBegin(_readStart, n));
    for (final note in notes) {
      card.emit([RingProtocol.notifyData, ...note]);
    }
    card.emit(_done(_readStart + n));
    try {
      await pending;
      completed = true;
    } on Exception {
      completed = false;
    }
  } finally {
    await sync.stop();
    await card.controller.close();
    await custody.flush();
  }
  final files = <List<List<int>>>[];
  for (final w in local.added) {
    final bytes = await File((await Wal.getFilePath(w.filePath))!).readAsBytes();
    final frames = <List<int>>[];
    final bd = ByteData.sublistView(bytes);
    for (var o = 0; o < bytes.length;) {
      final len = bd.getUint32(o, Endian.little);
      frames.add(bytes.sublist(o + 4, o + 4 + len));
      o += 4 + len;
    }
    expect(frames.length, w.totalFrames);
    files.add(frames);
  }
  return (files: files, completed: completed, advances: card.advances);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final decoder = _decoder();

  test('fixture: a clean aligned parse is exactly the encoder output pinned in truth.json', () {
    expect(_records.length, (_truthMeta['records'] as int) * RingProtocol.recordSize);
    expect(_truth.length, _truthMeta['frames']);
    expect(sha256.convert(encodeWalFrames(_truth)).toString(), _truthMeta['wal_sha256']);
    _expectDecodes(decoder, _truth);
    // ignore: avoid_print
    print('frame check: ${decoder != null ? 'libopus decode + TOC/length invariant' : 'TOC/length invariant only'}');
  });

  group('LegacyRingFrames', () {
    test('accepts the fielded 20 ms CELT TOC and refuses other shapes', () {
      expect(LegacyRingFrames.frameValid(80, 0xb8), isTrue);
      expect(LegacyRingFrames.frameValid(80, 0xf8), isTrue); // CELT fullband 20 ms
      expect(LegacyRingFrames.frameValid(1, 0xb8), isFalse);
      expect(LegacyRingFrames.frameValid(161, 0xb8), isFalse);
      expect(LegacyRingFrames.frameValid(80, 0xb0), isFalse); // 10 ms
      expect(LegacyRingFrames.frameValid(80, 0xbc), isFalse); // stereo
      expect(LegacyRingFrames.frameValid(80, 0xb9), isFalse); // two frames
      expect(LegacyRingFrames.frameValid(80, 0x78), isFalse); // hybrid/SILK
      expect(
          LegacyRingFrames.validPrefixLength([
            [0xb8, 1],
            [0xb8, 2],
            [0x00, 3],
            [0xb8, 4],
          ]),
          2);
    });
  });

  group('LegacyRingReadGuard', () {
    tearDown(() => LegacyRingResyncGate.readFlag = null);

    LegacyRingReadGuard? guardFor({String firmwareFraming = 'legacy', BleAudioCodec codec = BleAudioCodec.opusFS320}) =>
        LegacyRingReadGuard.forRead(
            legacyFraming: firmwareFraming == 'legacy',
            codec: codec,
            phoneNowSeconds: _phoneNow,
            diagnosticsDevice: 'guard-test');

    test('applies only to legacy framing with the CV1 codec and the kill switch off', () {
      LegacyRingResyncGate.readFlag = (_) => false;
      expect(guardFor(), isNotNull);
      expect(guardFor(firmwareFraming: 'custody'), isNull);
      expect(guardFor(codec: BleAudioCodec.opus), isNull);
      LegacyRingResyncGate.readFlag = (key) => key == LegacyRingResyncGate.killSwitchFlag;
      expect(guardFor(), isNull);
    });

    test('refuses frames from the first non-encoder frame and ends the chunk after that record', () {
      LegacyRingResyncGate.readFlag = (_) => false;
      final guard = guardFor()!;
      final record = LegacyRingRecord(Uint8List(RingProtocol.recordSize), 0);
      final good = [0xb8, 1, 2];
      expect(guard.admit(record, [good, good]), [good, good]);
      expect(guard.takeChunkBreak(), isFalse);
      expect(
          guard.admit(record, [
            good,
            [0x00, 1],
            good
          ]),
          [good]);
      expect(guard.takeChunkBreak(), isFalse); // The truncated record stays in the current chunk...
      expect(guard.admit(record, [good]), [good]);
      expect(guard.takeChunkBreak(), isTrue); // ...and the next one starts a new chunk.
      expect(
          guard.admit(record, [
            [0x00, 1]
          ]),
          isNull);
      expect(guard.admit(LegacyRingRecord(record.record, 12), [good]), [good]);
      expect(guard.takeChunkBreak(), isTrue);
      expect(guard.admit(record, [good]), [good]);
      expect(guard.takeChunkBreak(), isFalse);
    });
  });

  group('LegacyRingRecordResync', () {
    List<LegacyRingRecord> drain(LegacyRingRecordResync r, List<Uint8List> notes) => [
          for (final n in notes) ...(r..append(n)).drainRecords(),
        ];

    for (final bleChunk in [181, 243, 494]) {
      test('clean read at $bleChunk-byte notifications is byte-identical to the plain reassembler', () {
        final notes = _notifications(bleChunk);
        final plain = RingRecordReassembler();
        final expected = [for (final n in notes) ...(plain..append(n)).drainRecords()];
        final r = LegacyRingRecordResync(phoneNowSeconds: _phoneNow);
        final got = drain(r, notes);
        expect(got.map((e) => e.record).toList(), expected);
        expect(got.every((e) => e.skippedBefore == 0), isTrue);
        expect(r.resyncs, 0);
        expect(r.pendingBytes, 0);
      });
    }

    test('a pendant clock ahead of the phone anchors on the first record of the read', () {
      final shifted = Uint8List.fromList(_records);
      final bd = ByteData.sublistView(shifted);
      for (var o = 0; o < shifted.length; o += RingProtocol.recordSize) {
        bd.setUint32(o, bd.getUint32(o) + 30 * 86400);
      }
      final r = LegacyRingRecordResync(phoneNowSeconds: _phoneNow)..append(shifted);
      expect(r.drainRecords().length, shifted.length ~/ RingProtocol.recordSize);
      expect(r.resyncs, 0);
    });

    Uint8List shiftedClock(int fromRecord, int seconds) {
      final shifted = Uint8List.fromList(_records);
      final bd = ByteData.sublistView(shifted);
      for (var o = fromRecord * RingProtocol.recordSize; o < shifted.length; o += RingProtocol.recordSize) {
        bd.setUint32(o, bd.getUint32(o) + seconds);
      }
      return shifted;
    }

    test('a pendant clock ahead of the phone still reads after the first notification is lost', () {
      final shifted = shiftedClock(0, 30 * 86400);
      final r = LegacyRingRecordResync(phoneNowSeconds: _phoneNow)..append(shifted.sublist(243));
      final got = r.drainRecords();
      expect(r.resyncs, 1);
      // The record the lost notification cut into, plus the few skipped before the
      // clock bound relaxes; every record delivered is one the pendant stored.
      expect(got.length, greaterThanOrEqualTo(shifted.length ~/ RingProtocol.recordSize - 6));
      final stored = {
        for (var o = 0; o < shifted.length; o += RingProtocol.recordSize)
          base64.encode(shifted.sublist(o, o + RingProtocol.recordSize)),
      };
      expect(got.every((e) => stored.contains(base64.encode(e.record))), isTrue);
    });

    test('records with unusable timestamps read clean and still realign after a drop', () {
      final zeroed = Uint8List.fromList(_records);
      for (var o = 0; o < zeroed.length; o += RingProtocol.recordSize) {
        zeroed.fillRange(o, o + RingProtocol.timestampBytes, 0);
      }
      final n = zeroed.length ~/ RingProtocol.recordSize;
      final clean = LegacyRingRecordResync(phoneNowSeconds: _phoneNow)..append(zeroed);
      expect(clean.drainRecords().length, n);
      final dropped = LegacyRingRecordResync(phoneNowSeconds: _phoneNow);
      const cut = 100 * RingProtocol.recordSize + 100;
      final got = [
        ...(dropped..append(zeroed.sublist(0, cut))).drainRecords(),
        ...(dropped..append(zeroed.sublist(cut + 243))).drainRecords(),
      ];
      expect(dropped.resyncs, greaterThanOrEqualTo(1));
      expect(got.length, greaterThanOrEqualTo(n - 4));
      final frames = [
        for (final rec in got) ...RingProtocol.parseAudioPayload(rec.record.sublist(RingProtocol.timestampBytes)),
      ];
      expect(frames.every(_frameInvariant), isTrue);
      // The read's first notification lost as well: the read still anchors after a
      // bounded skip instead of refusing every record.
      final firstLost = LegacyRingRecordResync(phoneNowSeconds: _phoneNow)..append(zeroed.sublist(243));
      final anchored = firstLost.drainRecords();
      expect(anchored.length, greaterThanOrEqualTo(n - 16));
      expect(
          [
            for (final rec in anchored)
              ...RingProtocol.parseAudioPayload(rec.record.sublist(RingProtocol.timestampBytes)),
          ].every(_frameInvariant),
          isTrue);
    });

    test('short 4-record read with clock ahead recovers all 3 trailing records after first 243-byte drop', () {
      final four = shiftedClock(0, 30 * 86400).sublist(0, 4 * RingProtocol.recordSize);
      final trailing = four.sublist(243);
      expect(trailing.length, 1533);
      // Streamed in 243-byte BLE notifications and in one chunk.
      final chunks = <Uint8List>[
        for (var o = 0; o < trailing.length; o += 243)
          Uint8List.sublistView(trailing, o, math.min(o + 243, trailing.length)),
      ];
      for (final notes in [
        chunks,
        [trailing]
      ]) {
        final r = LegacyRingRecordResync(phoneNowSeconds: _phoneNow);
        final got = drain(r, notes);
        expect(r.resyncs, 1);
        expect(got.length, 3);
        for (var i = 0; i < 3; i++) {
          final expected = four.sublist((i + 1) * RingProtocol.recordSize, (i + 2) * RingProtocol.recordSize);
          expect(got[i].record, expected);
        }
        final frames = [
          for (final rec in got) ...RingProtocol.parseAudioPayload(rec.record.sublist(RingProtocol.timestampBytes)),
        ];
        _expectDecodes(decoder, frames);
      }
    });

    test('short 4-record read with unusable timestamps recovers all 3 trailing records after first 243-byte drop', () {
      for (final badTs in [0, RingProtocol.recordTimestampUptimeFlag | 12345]) {
        final four = Uint8List.fromList(_records.sublist(0, 4 * RingProtocol.recordSize));
        final bd = ByteData.sublistView(four);
        for (var o = 0; o < four.length; o += RingProtocol.recordSize) {
          bd.setUint32(o, badTs);
        }
        final trailing = four.sublist(243);
        expect(trailing.length, 1533);
        final chunks = <Uint8List>[
          for (var o = 0; o < trailing.length; o += 243)
            Uint8List.sublistView(trailing, o, math.min(o + 243, trailing.length)),
        ];
        for (final notes in [
          chunks,
          [trailing]
        ]) {
          final r = LegacyRingRecordResync(phoneNowSeconds: _phoneNow);
          final got = drain(r, notes);
          expect(r.resyncs, 1);
          expect(got.length, 3);
          for (var i = 0; i < 3; i++) {
            final expected = four.sublist((i + 1) * RingProtocol.recordSize, (i + 2) * RingProtocol.recordSize);
            expect(got[i].record, expected);
          }
          final frames = [
            for (final rec in got) ...RingProtocol.parseAudioPayload(rec.record.sublist(RingProtocol.timestampBytes)),
          ];
          _expectDecodes(decoder, frames);
        }
      }
    });

    test('a pendant clock that jumps a month forward mid-read costs no record', () {
      final shifted = shiftedClock(200, 30 * 86400);
      final r = LegacyRingRecordResync(phoneNowSeconds: _phoneNow)..append(shifted);
      expect(r.drainRecords().length, shifted.length ~/ RingProtocol.recordSize);
      expect(r.resyncs, 0);
    });

    test('a wrong phone clock does not refuse a clean read', () {
      final r = LegacyRingRecordResync(phoneNowSeconds: 0)..append(_records);
      expect(r.drainRecords().length, _records.length ~/ RingProtocol.recordSize);
    });

    for (final mode in ['drop', 'dup']) {
      test('one $mode: realigns, and every delivered frame is an encoder frame', () {
        final rng = math.Random(6838);
        var totalLost = 0, totalAltered = 0, incidents = 0;
        for (final bleChunk in [181, 243, 494]) {
          final notes = _notifications(bleChunk);
          for (var p = 0; p < 20; p++) {
            final k = notes.length ~/ 10 + rng.nextInt(notes.length * 8 ~/ 10);
            final r = LegacyRingRecordResync(phoneNowSeconds: _phoneNow);
            final got = drain(r, _mutate(notes, mode, k));
            final frames = [
              for (final rec in got) ...RingProtocol.parseAudioPayload(rec.record.sublist(RingProtocol.timestampBytes)),
            ];
            _expectDecodes(decoder, frames);
            final c = _compareRecords(got.map((e) => e.record));
            expect(r.resyncs, 1);
            expect(c.altered, lessThanOrEqualTo(1));
            expect(c.repeated, lessThanOrEqualTo(1));
            expect(c.lost, lessThanOrEqualTo(mode == 'drop' ? 3 : 1));
            totalLost += c.lost;
            totalAltered += c.altered;
            incidents++;
          }
        }
        // Without resync one incident turns the rest of the read into garbage. With it, a
        // drop costs under two records (about 100 ms each) on average and a duplicate under one.
        expect(totalLost, lessThan(incidents * (mode == 'drop' ? 2 : 1)));
        printOnFailure('$mode: $incidents incidents, lost $totalLost of ${incidents * _truthRecords.length} records, '
            'altered $totalAltered');
      });
    }
  });

  group('RingStorageSyncImpl legacy reads', () {
    late Directory tempDir;

    setUp(() async {
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      tempDir = await Directory.systemTemp.createTemp('legacy_ring_resync_test_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      LegacyRingResyncGate.readFlag = (_) => false;
    });

    tearDown(() {
      LegacyRingResyncGate.readFlag = null;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
      if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    });

    test('clean read persists exactly the stored frames in one WAL', () async {
      final (:files, :completed, advances: _) = await _syncRead(_notifications(243));
      expect(files.length, 1);
      expect(completed, isTrue);
      expect(sha256.convert(encodeWalFrames(files.single)).toString(), _truthMeta['wal_sha256']);
    });

    for (final mode in ['drop', 'dup']) {
      test('one $mode ends the chunk at the resync, logs skipped bytes and persists only encoder frames', () async {
        final notes = _notifications(243);
        final k = notes.length ~/ 2;
        final (:files, :completed, advances: _) = await _syncRead(_mutate(notes, mode, k));
        final all = [for (final f in files) ...f];
        _expectDecodes(decoder, all);
        // At most one spliced record (a few frames) differs from what the pendant stored,
        // and at most three records of frames are missing or repeated.
        expect(all.where((f) => !_truthFrames.contains(base64.encode(f))).length, lessThanOrEqualTo(8));
        expect(all.length, inInclusiveRange(_truth.length - 24, _truth.length + 8));
        // Two stretches, not one WAL with a seam and not hundreds of tiny ones.
        expect(files.length, 2);
        // A drop leaves the read one record short, so it still ends incomplete (3.0.21 reclaims by itself).
        expect(completed, mode == 'dup');
        final export = jsonEncode(RingCustodyDiagnostics.shared.build('cv1-test', device: const {}));
        final resync = (jsonDecode(export)['events'] as List)
            .cast<Map<String, dynamic>>()
            .lastWhere((e) => e['event'] == 'readResync');
        expect(resync['skipped_bytes'], greaterThan(0));
        // Counts only: no ring, epoch, sequence or device identifier in the event.
        expect(resync.keys.toSet(), {'at_ms', 'event', 'reason', 'skipped_bytes'});
      });
    }

    test('kill switch on: the read falls back to the unvalidated parser', () async {
      LegacyRingResyncGate.readFlag = (key) => key == LegacyRingResyncGate.killSwitchFlag;
      final notes = _notifications(243);
      final result = await _syncRead(_mutate(notes, 'drop', notes.length ~/ 2));
      final files = result.files;
      final all = [for (final f in files) ...f];
      // The old behaviour this change exists to stop: non-encoder bytes stored as frames.
      expect(all.where((f) => !_frameInvariant(f)), isNotEmpty);
    });

    // A suffixed build has its base version's framing and reclaim quirks.
    for (final firmware in ['3.0.20', '3.0.20-name.22', '3.0.20+tap7']) {
      test('$firmware clean read preserves all frames and advances to the reported end', () async {
        final (:files, :completed, :advances) = await _syncRead(_notifications(243), firmware: firmware);
        expect(sha256.convert(encodeWalFrames([for (final f in files) ...f])).toString(), _truthMeta['wal_sha256']);
        expect(completed, isTrue);
        expect(advances, [_readStart + _truthRecords.length]);
      });

      test('$firmware persists recovered audio without advancing after duplicating notification 4', () async {
        final result = await _syncRead(_mutate(_notifications(243), 'dup', 4), firmware: firmware);
        expect(result.files, hasLength(2));
        // This duplicate can replace a real record with a plausible splice and
        // still satisfy the advertised record count and leave no pending bytes.
        expect(result.advances, isEmpty);
      });
    }
  });
}
