// SCA-6839: repair of WALs written by a misaligned CV1 3.0.20/3.0.21 legacy
// ring read and refused by the server as undecodable.
//
// Fixture: test/fixtures/cv1_wal_repair/records.bin is the first 1080 records
// (108 s) of a ring image made by porting the Omi_CV1_v3.0.21 storage packer
// (transport.c write_to_storage, sd_card.c timestamp prefix) over real libopus
// frames encoded with the firmware's encoder settings (config.h, codec.c).
// Each scenario drops or duplicates one NOTIFY_DATA in the middle 80% of the
// read, at three BLE chunk sizes, and models the server as refusing any WAL
// that holds a non-CV1-Opus frame.
//
// Without libopus every candidate is treated as decoding to 320 samples. Real
// frames always do, so recall is unchanged and the precision measured here is
// a lower bound. Set OMI_TEST_OPUS_LIBRARY to the host libopus to run the
// libopus check as the phone does.
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opus_dart/opus_dart.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/experiments/cv1_wal_repair_gate.dart';
import 'package:omi/services/wals/cv1_wal_repair.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';

import '../../support/custody_test_helpers.dart';
import '../../support/cv1_legacy_ring_read.dart';

const _fixture = 'test/fixtures/cv1_wal_repair/records.bin';

Cv1FrameDecoder _decoder() {
  final library = Platform.environment['OMI_TEST_OPUS_LIBRARY'];
  if (library == null) return (_) => cv1FrameSamples;
  final dynamic lib = DynamicLibrary.open(library);
  initOpus(lib);
  final decoder = SimpleOpusDecoder(sampleRate: 16000, channels: 1);
  return (frame) {
    try {
      return decoder.decode(input: frame).length;
    } catch (_) {
      return -1;
    }
  };
}

String _key(List<int> frame) => base64.encode(frame);

bool _refused(List<List<int>> file, Cv1FrameDecoder decode) =>
    file.any((f) => cv1FrameIsForeign(f) || decode(Uint8List.fromList(f)) != cv1FrameSamples);

class _Scenario {
  _Scenario(this.name, this.files);
  final String name;
  final List<List<List<int>>> files;
}

List<_Scenario> _scenarios(Uint8List records, int phoneNow, int positions) {
  final rng = math.Random(7);
  final out = <_Scenario>[];
  for (final bleChunk in [181, 243, 494]) {
    final notes = legacyNotifications(records, bleChunk);
    for (final mode in ['drop', 'dup']) {
      for (var p = 0; p < positions; p++) {
        final k = notes.length ~/ 10 + rng.nextInt(notes.length * 8 ~/ 10);
        final mutated = mode == 'drop'
            ? [...notes.sublist(0, k), ...notes.sublist(k + 1)]
            : [...notes.sublist(0, k + 1), notes[k], ...notes.sublist(k + 1)];
        out.add(_Scenario('mtu${bleChunk}_${mode}_$p', legacyRead(mutated, phoneNow: phoneNow)));
      }
    }
  }
  return out;
}

void main() {
  final records = File(_fixture).readAsBytesSync();
  final t0 = legacyRecordTimestamp(records);
  final phoneNow = t0 + 3600;
  final decode = _decoder();

  test('fixture is the firmware-packer ring image this test was measured on', () {
    expect(records.length, 1080 * legacyRecordSize);
    expect(sha256.convert(records).toString(), '656e6c99dd5f9e0b03411e5ad74928a06c9b071af9b2ead9b41c3ad61aa8bff9');
    final clean = legacyRead(legacyNotifications(records, 243), phoneNow: phoneNow);
    expect(clean.expand((f) => f).every((f) => !cv1FrameIsForeign(f)), isTrue);
  });

  test('recovers most lost frames at high precision across dropped and duplicated notifications', () async {
    final truth = <String, int>{};
    for (final f in legacyRead(legacyNotifications(records, 243), phoneNow: phoneNow).expand((f) => f)) {
      truth.update(_key(f), (v) => v + 1, ifAbsent: () => 1);
    }
    final truthCount = truth.values.fold<int>(0, (a, b) => a + b);
    var scenarios = 0, refusedFiles = 0, files = 0;
    var truthTotal = 0, acceptedReal = 0, afterReal = 0, recovered = 0, recoveredReal = 0;
    final outOfWindow = <String>[];
    final positions = int.tryParse(Platform.environment['CV1_REPAIR_POSITIONS'] ?? '') ?? 6;
    for (final s in _scenarios(records, phoneNow, positions)) {
      final refused = s.files.where((f) => _refused(f, decode)).toList();
      final accepted = s.files.where((f) => !_refused(f, decode)).toList();
      if (refused.isEmpty) continue;
      scenarios++;
      files += s.files.length;
      refusedFiles += refused.length;
      final scan = (await cv1RepairScan(refused, nowSeconds: phoneNow, decode: decode))!;
      final kept = <String, int>{};
      for (final f in accepted.expand((f) => f)) {
        kept.update(_key(f), (v) => v + 1, ifAbsent: () => 1);
      }
      int real(Map<String, int> bag) => bag.entries.fold<int>(0, (a, e) => a + math.min(e.value, truth[e.key] ?? 0));
      final before = real(kept);
      for (final f in scan.frames) {
        kept.update(_key(f.bytes), (v) => v + 1, ifAbsent: () => 1);
        recovered++;
        if (truth.containsKey(_key(f.bytes))) recoveredReal++;
      }
      truthTotal += truthCount;
      acceptedReal += before;
      afterReal += real(kept);
      for (final chunk in cv1RepairChunks(scan.frames)) {
        expect(chunk.frames.length, lessThanOrEqualTo(cv1RepairChunkFrames));
        expect(chunk.frames.every((f) => f[0] == cv1LegacyOpusToc), isTrue);
        if (chunk.timerStart < t0 || chunk.timerStart > t0 + 108) {
          outOfWindow.add('${s.name}:${chunk.timerStart - t0}:${chunk.frames.length}');
        }
      }
    }
    final recall = afterReal / truthTotal;
    final lostRecovered = (afterReal - acceptedReal) / (truthTotal - acceptedReal);
    final precision = recoveredReal / recovered;
    // ignore: avoid_print
    print('cv1 repair: scenarios=$scenarios files=$files refused=$refusedFiles '
        'accepted=${(100 * acceptedReal / truthTotal).toStringAsFixed(1)}% '
        'after=${(100 * recall).toStringAsFixed(1)}% '
        'lost_recovered=${(100 * lostRecovered).toStringAsFixed(1)}% '
        'precision=${(100 * precision).toStringAsFixed(2)}% recovered=$recovered '
        'libopus=${Platform.environment['OMI_TEST_OPUS_LIBRARY'] != null}');
    expect(scenarios, greaterThanOrEqualTo(30));
    expect(recall, greaterThanOrEqualTo(0.6));
    expect(lostRecovered, greaterThanOrEqualTo(0.3));
    expect(precision, greaterThanOrEqualTo(0.95));
    expect(outOfWindow, isEmpty, reason: 'repaired WALs keep the record clock of the read');
  });

  test('on a clean stream the scan returns the real frames and few others', () {
    final clean = legacyRead(legacyNotifications(records, 494), phoneNow: phoneNow);
    final scan = cv1ScanRebuiltStream(cv1RebuildConsumedBytes(clean)!, decode: decode, nowSeconds: phoneNow);
    final truth = {for (final f in clean.expand((f) => f)) _key(f)};
    // A [n][TOC] pair inside a real frame that happens to link is the residual
    // error (about 0.5% here); real frames all link except the last.
    final real = scan.frames.where((f) => truth.contains(_key(f.bytes))).length;
    expect(real / scan.frames.length, greaterThanOrEqualTo(0.99));
    expect(real, greaterThan(truth.length * 0.99));
    // A clean read never hands record headers to the parser, so none are found.
    expect(scan.anchors, 0);
  });

  test('a frame longer than one size byte means the WAL was not written by the legacy parser', () {
    expect(
        cv1RebuildConsumedBytes([
          [List.filled(256, cv1LegacyOpusToc)]
        ]),
        isNull);
  });

  group('cv1RepairChunks', () {
    const t = 1764800000;
    List<Cv1RecoveredFrame> run(int count, int Function(int i) time) => [
          for (var i = 0; i < count; i++)
            Cv1RecoveredFrame(i, Uint8List.fromList([cv1LegacyOpusToc, i & 0xff]), time(i))
        ];

    test('dates each chunk by its first frame and caps it at 60 s', () {
      final chunks = cv1RepairChunks(run(7000, (i) => t + i ~/ 50));
      expect([for (final c in chunks) c.frames.length], [3000, 3000, 1000]);
      expect([for (final c in chunks) c.timerStart], [t, t + 60, t + 120]);
    });

    test('splits where the record clock jumps forward past the slack or goes back', () {
      final forward = cv1RepairChunks(run(400, (i) => i < 200 ? t + i ~/ 50 : t + 3600 + i ~/ 50));
      expect([for (final c in forward) c.timerStart], [t, t + 3604]);
      final back = cv1RepairChunks(run(400, (i) => i < 200 ? t + 100 + i ~/ 50 : t + i ~/ 50));
      expect([for (final c in back) c.timerStart], [t + 100, t + 4]);
    });

    test('back-dates frames before the first anchor and drops chunks under one second', () {
      final chunks = cv1RepairChunks(run(300, (i) => i < 100 ? 0 : t + 60 + i ~/ 50));
      expect(chunks.single.timerStart, t + 60);
      expect(chunks.single.frames, hasLength(300));
      expect(cv1RepairChunks(run(cv1RepairMinFrames - 1, (_) => t)), isEmpty);
    });

    test('with no anchor at all the start is unknown (0)', () {
      expect(cv1RepairChunks(run(100, (_) => 0)).single.timerStart, 0);
    });
  });

  group('ledger pass', () {
    late Directory dir;
    late _Scenario scenario;
    var free = 4 * 1024 * 1024 * 1024;

    setUp(() async {
      dir = await custodyDirectory();
      free = 4 * 1024 * 1024 * 1024;
      Cv1WalRepairGate.readFlag = (_) => false;
      scenario = _scenarios(records, phoneNow, 6).firstWhere(
          (s) => s.files.where((f) => _refused(f, decode)).length >= 3 && s.files.any((f) => !_refused(f, decode)));
    });
    tearDown(() async {
      Cv1WalRepairGate.readFlag = null;
      await dir.delete(recursive: true);
    });

    Future<LocalWalSyncImpl> ledger() async {
      final l = LocalWalSyncImpl(CustodyListener(), freeDiskBytes: () async => free);
      await l.loadForOnDeviceWorker();
      return l;
    }

    // The read's WALs as the shipped ring path persisted them, then the
    // server's verdicts: refused files are uploadRejected, the rest synced.
    Future<List<Wal>> persistRead(LocalWalSyncImpl l) async {
      final source = Wal(
          timerStart: t0, codec: BleAudioCodec.opusFS320, seconds: 0, device: 'cv1pendant', deviceModel: 'Omi CV 1');
      final out = <Wal>[];
      var seq = 0;
      for (var i = 0; i < scenario.files.length; i++) {
        final wal = await l.persistDeviceChunk(
            source: source,
            frames: scenario.files[i],
            timerStart: t0 + i,
            admittedGeneration: l.sessionGeneration,
            nextCollisionSequence: () => seq++);
        if (_refused(scenario.files[i], decode)) {
          wal.markUploadRejected(reasonCode: 'audio_decode_failed', statusCode: 400);
        } else {
          wal.status = WalStatus.synced;
        }
        out.add(wal);
      }
      return out;
    }

    Future<Map<String, String>> digests(Iterable<Wal> wals) async => {
          for (final w in wals)
            w.filePath!: sha256.convert(await File('${dir.path}/${w.filePath}').readAsBytes()).toString()
        };

    test('writes repaired WALs beside untouched originals, once', () async {
      final l = await ledger();
      final originals = await persistRead(l);
      final before = await digests(originals);
      final statuses = [for (final w in originals) w.status];

      final report = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      expect(report.groups, 1);
      expect(report.outputs, greaterThan(0));
      final repaired = l.testWals.where((w) => !originals.contains(w)).toList();
      expect(repaired, hasLength(report.outputs));
      var frames = 0;
      for (final w in repaired) {
        expect(w.status, WalStatus.miss);
        expect(w.codec, BleAudioCodec.opusFS320);
        expect(w.originalStorage, WalStorage.sdcard);
        expect(w.device, 'cv1pendant');
        expect(w.timerStart, inInclusiveRange(t0 - 1, t0 + 120));
        final bytes = await File('${dir.path}/${w.filePath}').readAsBytes();
        var off = 0;
        while (off < bytes.length) {
          final n = ByteData.sublistView(bytes).getUint32(off, Endian.little);
          expect(bytes[off + 4], cv1LegacyOpusToc);
          off += 4 + n;
          frames++;
        }
      }
      expect(frames, report.outputFrames);
      expect(await digests(originals), before, reason: 'originals are never rewritten');
      expect([for (final w in originals) w.status], statuses);
      expect(originals.every((w) => l.testWals.contains(w)), isTrue);
      final marker = jsonDecode(await File('${dir.path}/$cv1WalRepairMarkerFile').readAsString()) as Map;
      expect((marker['groups'] as List).single['state'], 'done');

      final files = dir.listSync().length;
      final again = await l.repairRefusedLegacyRingWals(decode: decode);
      expect(again!.outputs, 0);
      expect(again.groups, 0);
      expect(l.testWals.where((w) => !originals.contains(w)), hasLength(repaired.length));
      expect(dir.listSync().length, files);

      // A restart reads the same marker.
      final restarted = await ledger();
      expect((await restarted.repairRefusedLegacyRingWals(decode: decode))!.outputs, 0);
    });

    test('kill switch writes nothing', () async {
      Cv1WalRepairGate.readFlag = (flag) => flag == Cv1WalRepairGate.killSwitchFlag;
      final l = await ledger();
      final originals = await persistRead(l);
      expect(await l.repairRefusedLegacyRingWals(decode: decode), isNull);
      expect(l.testWals, hasLength(originals.length));
      expect(File('${dir.path}/$cv1WalRepairMarkerFile').existsSync(), isFalse);
    });

    test('a refusal held for the user is not repaired', () async {
      final l = await ledger();
      final originals = await persistRead(l);
      for (final w in originals) {
        w.holdForUser = true;
      }
      expect(await l.repairRefusedLegacyRingWals(decode: decode), isNull);
      expect(l.testWals, hasLength(originals.length));
    });

    test('waits while a WAL of the same read has no verdict yet', () async {
      final l = await ledger();
      await persistRead(l);
      final pending = await l.persistDeviceChunk(
          source: Wal(timerStart: t0, codec: BleAudioCodec.opusFS320, seconds: 0, device: 'cv1pendant'),
          frames: legacyRead(legacyNotifications(records, 243), phoneNow: phoneNow).first,
          timerStart: t0 + 1000,
          admittedGeneration: l.sessionGeneration,
          nextCollisionSequence: () => 0);
      expect(pending.status, WalStatus.miss);
      final report = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      expect(report.deferred, 1);
      expect(report.outputs, 0);
      pending.status = WalStatus.synced;
      expect((await l.repairRefusedLegacyRingWals(decode: decode))!.outputs, greaterThan(0));
    });

    test('a refused storage admission hands the chunk back and the next pass finishes it', () async {
      final l = await ledger();
      final originals = await persistRead(l);
      final refusedFiles = scenario.files.where((f) => _refused(f, decode)).toList();
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final expected = cv1RepairChunks((await cv1RepairScan(refusedFiles, nowSeconds: now, decode: decode))!.frames);
      expect(expected, isNotEmpty);
      free = 0;
      final refused = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      expect(refused.outputs, 0);
      expect(refused.failed, 1);
      expect(l.testWals, hasLength(originals.length));
      final marker = jsonDecode(await File('${dir.path}/$cv1WalRepairMarkerFile').readAsString()) as Map;
      expect((marker['groups'] as List).single, containsPair('next', 0));
      free = 4 * 1024 * 1024 * 1024;
      final resumed = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      expect(resumed.resumed, 1);
      expect(resumed.outputs, expected.length);
      expect((await l.repairRefusedLegacyRingWals(decode: decode))!.outputs, 0);
    });

    test('a started group waits while one of its originals is not tracked', () async {
      final l = await ledger();
      final originals = await persistRead(l);
      free = 0;
      expect((await l.repairRefusedLegacyRingWals(decode: decode))!.outputs, 0);
      free = 4 * 1024 * 1024 * 1024;
      final away = originals.firstWhere((w) => w.status == WalStatus.uploadRejected);
      l.testWals.remove(away);
      final waiting = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      expect(waiting.resumed, 0);
      expect(waiting.outputs, 0);
      final marker = jsonDecode(await File('${dir.path}/$cv1WalRepairMarkerFile').readAsString()) as Map;
      expect((marker['groups'] as List).single['state'], 'started');
      l.testWals.add(away);
      final resumed = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      expect(resumed.resumed, 1);
      expect(resumed.outputs, greaterThan(0));
    });

    test('a kill between naming a chunk and writing it rewrites that chunk once', () async {
      final l = await ledger();
      final originals = await persistRead(l);
      final first = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      final repaired = l.testWals.where((w) => !originals.contains(w)).toList();
      expect(repaired, hasLength(first.outputs));
      final markerFile = File('${dir.path}/$cv1WalRepairMarkerFile');
      Future<void> rewind(String pending) async {
        final marker = jsonDecode(await markerFile.readAsString()) as Map<String, dynamic>;
        final group = (marker['groups'] as List).single as Map<String, dynamic>;
        group
          ..['state'] = 'started'
          ..['next'] = first.outputs - 1
          ..['pending'] = pending;
        await markerFile.writeAsString(jsonEncode(marker));
      }

      // Killed after the file was written: the chunk counts as written.
      await rewind(repaired.last.filePath!);
      expect((await l.repairRefusedLegacyRingWals(decode: decode))!.outputs, 0);
      expect(l.testWals.where((w) => !originals.contains(w)), hasLength(first.outputs));

      // Killed before the file existed: the chunk is written again, once.
      l.testWals.remove(repaired.last);
      await File('${dir.path}/${repaired.last.filePath}').delete();
      await rewind(repaired.last.filePath!);
      expect((await l.repairRefusedLegacyRingWals(decode: decode))!.outputs, 1);
      expect(l.testWals.where((w) => !originals.contains(w)), hasLength(first.outputs));
      expect((await l.repairRefusedLegacyRingWals(decode: decode))!.outputs, 0);
    });

    test('deleting the account during a repair leaves no repaired audio behind', () async {
      final l = await ledger();
      await persistRead(l);
      final repair = l.repairRefusedLegacyRingWals(decode: decode);
      final purged = await l.purgeAccountWals('owner');
      await repair;
      expect(purged, greaterThan(0));
      expect(l.testWals, isEmpty);
      final audio = dir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin'));
      expect(audio, isEmpty, reason: 'no unindexed repaired file is left for orphan recovery to adopt');
    });

    test('a refused WAL whose frames are all CV1 Opus is left alone', () async {
      final l = await ledger();
      final source = Wal(timerStart: t0, codec: BleAudioCodec.opusFS320, seconds: 0, device: 'cv1pendant');
      final clean = legacyRead(legacyNotifications(records, 243), phoneNow: phoneNow).first;
      final wal = await l.persistDeviceChunk(
          source: source,
          frames: clean,
          timerStart: t0,
          admittedGeneration: l.sessionGeneration,
          nextCollisionSequence: () => 0);
      wal.markUploadRejected(reasonCode: 'audio_decode_failed', statusCode: 400);
      final report = (await l.repairRefusedLegacyRingWals(decode: decode))!;
      expect(report.skipped, 1);
      expect(report.outputs, 0);
      expect((await l.repairRefusedLegacyRingWals(decode: decode))!.skipped, 0);
    });
  });
}
