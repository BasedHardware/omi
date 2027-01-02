// A pendant updated from 3.0.21 still holds records the old firmware wrote
// (#27949). These tests read such a ring through the real reader, storage and
// release checks, with records the firmware's own code wrote
// (test/fixtures/cv1_ring_update) and records from faithful copies of it.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/ring_custody_diagnostics.dart';
import 'package:omi/services/wals/undecodable_ring_records.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/cv1_ring_writers.dart';
import '../support/wals/ring_update.dart';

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

void main() {
  final fixture = RingFixture();

  Map<String, dynamic> diagnostics() => RingCustodyDiagnostics.shared.build('pendant-1', device: {});
  int refused() => (diagnostics()['legacy_framed_records'] as Map?)?['refused'] as int? ?? 0;

  /// The first read of the undecodable record [at] stops in front of it: it may
  /// have come in wrong. The same bytes again are what the pendant holds: the
  /// phone keeps them as they are and reads on (VP-03).
  Future<void> expectKeptRaw(RingPendant pendant, RingApp app, int at) async {
    final before = refused();
    expect(await app.pass(), isFalse);
    expect(pendant.readSeq, firstSeq + at);
    expect(refused(), before + 1);
    final abort = (diagnostics()['events'] as List).lastWhere((e) => e['event'] == 'readAbort') as Map;
    expect((abort['reason'], abort['start_seq']), ('malformed', firstSeq + at));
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
          final pendant = RingPendant(ring)..notifyBytes = notifyBytes;
          guardRelease(pendant);
          final app = RingApp(pendant, window: window);
          expect(await app.pass(), isTrue, reason: 'window $window');
          expect(pendant.readSeq, pendant.writeSeq);
          expect(frameHash([for (final wal in await saved()) ...await framesOf(wal)]), frameHash(frames));
          await app.quit();
        }
      }
    });
  });

  test('the old writer copy makes the stored fixture byte for byte', () {
    final fixture = File('test/fixtures/cv1_ring_resync/records.bin').readAsBytesSync();
    final made = legacyRecords(449, seconds: ringStart, before: 0);
    for (var i = 0; i < made.length; i++) {
      expect(made[i].sublist(4), fixture.sublist(i * 444 + 4, (i + 1) * 444));
    }
  });

  test('a ring of old then new records is read to the end: every frame once, in order, at its time', () async {
    final pendant = RingPendant(updatedRing(700, 500));
    guardRelease(pendant);
    final app = RingApp(pendant);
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
        final pendant = RingPendant(updatedRing(old, fresh, offset: old * 97 + fresh * 31));
        guardRelease(pendant);
        final app = RingApp(pendant, window: 5);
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
      final pendant = RingPendant(updatedRing(old, 0, offset: old * 31));
      guardRelease(pendant);
      final app = RingApp(pendant, window: 5);
      expect(await app.pass(), isTrue);
      expect(pendant.readSeq, pendant.writeSeq, reason: 'old=$old');
      await expectSaved(pendant);
      await app.quit();
    }
  });

  test('records that cannot be settled alone are read again together with the ones behind them', () async {
    final pendant = RingPendant(updatedRing(5, 5));
    guardRelease(pendant);
    final app = RingApp(pendant, window: 1);
    expect(await app.pass(), isTrue);
    expect(pendant.reads.take(2), [(firstSeq, 1), (firstSeq, 2)]);
    await expectSaved(pendant);
    await app.quit();
  });

  test('a last old record that cannot be proven is kept as it is, and what comes behind it is read', () async {
    for (final old in [1, 2, 12]) {
      await WalFileManager.saveWals([]);
      final pendant = RingPendant(updatedRing(old, 0, offset: 500, lastProvable: false));
      guardRelease(pendant);
      pendant.records.addAll(custodyRecords(30, seconds: ringStart + 90, offset: 700));
      final app = RingApp(pendant);
      await expectKeptRaw(pendant, app, old - 1);
      await app.quit();
    }
  });

  test('the last old record is read although live marks begin right behind it', () async {
    final pendant = RingPendant(updatedRing(12, 8));
    guardRelease(pendant);
    final app = RingApp(pendant, window: 5);
    await app.custody.beginConnection('pendant-1', pendant.epoch, pendant.info, effectiveCaps: RingProtocol.capMaskV1);
    app.custody.setLivePersistEnabled('pendant-1', pendant.epoch, true);
    for (final (index, seq) in [firstSeq + 12, firstSeq + 20].indexed) {
      app.custody.observeLiveMark(
          'pendant-1', pendant.epoch, LiveMarkNotification(ringId: 42, ringSeq: seq, liveIndex: index * 48));
      for (var n = 0; n < 48; n++) {
        app.custody.observeLiveFrame('pendant-1', pendant.epoch, index * 48 + n, 0);
      }
    }
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, firstSeq + 12, reason: 'the live proof releases the rest');
    await expectSaved(pendant, 12);
    await app.quit();
  });

  test('a pass logs one line with two counts', () async {
    SharedPreferencesUtil().devLogsToFileEnabled = true;
    final pendant = RingPendant(updatedRing(40, 10));
    final app = RingApp(pendant);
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
      final writer = Cv1LegacyWriter(seconds: ringStart);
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
      final pendant = RingPendant([...writer.records, ...custodyRecords(6, seconds: ringStart + 200)]);
      guardRelease(pendant);
      final app = RingApp(pendant, window: 5);
      expect(await app.pass(), isTrue, reason: '$lastBlock');
      expect(pendant.readSeq, pendant.writeSeq);
      await expectSaved(pendant);
      await app.quit();
    }
  });

  test('old records from several restarts before the update are all read', () async {
    final writer = Cv1LegacyWriter(seconds: ringStart);
    var offset = 0;
    for (final blocks in [40, 3, 25, 2, 30]) {
      final target = writer.records.length + blocks;
      while (writer.records.length < target) {
        writer.write(cv1EncoderFrames[offset++ % cv1EncoderFrames.length]);
      }
      writer.restart();
      writer.seconds += 8;
    }
    final pendant = RingPendant([...writer.records, ...custodyRecords(20, seconds: writer.seconds + 60)]);
    guardRelease(pendant);
    final app = RingApp(pendant, window: 7);
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, pendant.writeSeq);
    await expectSaved(pendant);
    await app.quit();
  });

  test('a pendant that was already stuck drains by itself on the first automatic read', () async {
    final pendant = RingPendant(updatedRing(60, 60));
    final app = RingApp(pendant)..sync.independentDiscovery = true;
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
    final pendant = RingPendant(ring);
    guardRelease(pendant);
    final app = RingApp(pendant);
    await expectKeptRaw(pendant, app, 25);
    await app.quit();
  });

  group('a damaged new record is refused first and kept as it is when read again', () {
    // One bit of the last frame's size (24 -> 88): the frame would cross the end.
    Uint8List damagedNew({double seconds = ringStart, bool clockValid = true}) {
      final writer = Cv1CustodyWriter(seconds: seconds)..clockValid = clockValid;
      for (final size in [80, 80, 80, 80, 80, 24]) {
        writer.write(madeFrame(size));
      }
      return (writer..flush()).records.single..[409] ^= 0x40;
    }

    // Filled to the reserved byte, and it opens with the size the damage made.
    Uint8List filledNew({double seconds = ringStart, bool clockValid = true}) {
      final writer = Cv1CustodyWriter(seconds: seconds)..clockValid = clockValid;
      for (final size in [88, 80, 80, 80, 80, 25]) {
        writer.write(madeFrame(size, 2));
      }
      return writer.records.single;
    }

    List<Uint8List> ordinary(int count, [double seconds = ringStart + 1]) =>
        custodyRecords(count, seconds: seconds, offset: 900);

    final rings = <String, (List<Uint8List>, int)>{
      'it is the only record': ([damagedNew()], 0),
      'it is the last one, behind ordinary ones': ([...ordinary(4, ringStart - 1), damagedNew()], 4),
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
          final pendant = RingPendant(ring.$1);
          guardRelease(pendant);
          final app = RingApp(pendant, window: window);
          if (ring.$1.any((record) => record[0] & 0x80 != 0)) {
            expect(await app.pass(), isFalse);
            expect(pendant.readSeq, firstSeq + ring.$2);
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
      final old = Cv1LegacyWriter(seconds: ringStart);
      for (final size in [90, 90, 90, 90, 90, 95, 95, 95, 80]) {
        old.write(madeFrame(size));
      }
      final fresh = Cv1CustodyWriter(seconds: ringStart + 864000);
      for (final size in [80, 80, 80, 80, 60]) {
        fresh.write(madeFrame(size, 3));
      }
      final damaged = (fresh..flush()).records.single..[389] = 64;
      final pendant = RingPendant([...old.records, damaged]);
      final app = RingApp(pendant);
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, firstSeq);
      await app.quit();

      // Even opening with the size the last old block announced, at its time.
      final warm = updatedRing(30, 0);
      final next = Cv1CustodyWriter(seconds: ringStart + 4);
      for (final size in [warm.last[leftoverAt(warm.last)], 80, 80, 80]) {
        next.write(madeFrame(size, 3));
      }
      final flipped = (next..flush()).records.single;
      flipped[leftoverAt(flipped)] = 160;
      final second = RingPendant([...warm, flipped]);
      final secondApp = RingApp(second);
      await expectKeptRaw(second, secondApp, 30);
      await secondApp.quit();
    });
  });

  test('bytes that differ between two reads prove nothing: the pendant keeps the record', () async {
    final pendant = RingPendant(updatedRing(20, 20));
    guardRelease(pendant);
    final app = RingApp(pendant);
    final good = Uint8List.fromList(pendant.records[25]);
    for (var size = 200; size < 206; size++) {
      pendant.records[25] = Uint8List.fromList(good)
        ..[4] = 255
        ..[5] = size;
      pendant.records[25][260] = 255;
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, firstSeq + 25);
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
    final pendant = RingPendant(ring);
    final app = RingApp(pendant);
    for (var pass = 0; pass < 3; pass++) {
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, firstSeq + 5);
    }
    await expectSaved(pendant, 5);
    expect(fixture.markers(), isEmpty);
    expect(fixture.reports, isEmpty);
    await app.quit();
  });

  group('a record is released only once its raw bytes are safe on the phone (VP-03)', () {
    RingPendant damagedAt(List<int> at) {
      final ring = updatedRing(0, 30);
      for (final i in at) {
        ring[i][4] = 255;
        ring[i][260] = 255;
      }
      return RingPendant(ring);
    }

    for (final (name, fail, heal) in <(String, void Function(RingApp), void Function(RingApp))>[
      ('the phone is full', (app) => app.local.full = true, (app) => app.local.full = false),
      ('the write fails', (_) => IOOverrides.global = _BadDisk(corrupts: false), (_) => IOOverrides.global = null),
      ('it reads back changed', (_) => IOOverrides.global = _BadDisk(corrupts: true), (_) => IOOverrides.global = null),
      ('the index is not durable', (app) => app.local.indexLost = true, (app) => app.local.indexLost = false),
    ]) {
      test('$name: nothing is released and the next read tries again', () async {
        addTearDown(() => IOOverrides.global = null);
        final pendant = damagedAt([5]);
        guardRelease(pendant);
        final app = RingApp(pendant);
        expect(await app.pass(), isFalse);
        fail(app);
        for (var i = 0; i < 3; i++) {
          expect(await app.pass(), isFalse);
          expect(pendant.readSeq, firstSeq + 5);
        }
        expect(fixture.reports, isEmpty);
        heal(app);
        expect(await app.pass(), isTrue);
        expect(await expectSavedOrKeptRaw(pendant, app), [5]);
        expect(fixture.markers(), hasLength(1));
        await app.quit();
      });
    }

    test('the app dies between save and release: the next one releases it without another read', () async {
      final pendant = damagedAt([5]);
      guardRelease(pendant);
      final app = RingApp(pendant);
      expect(await app.pass(), isFalse);
      pendant.deafToAdvance = true;
      expect(await app.pass(), isFalse);
      expect(pendant.readSeq, firstSeq + 5);
      expect(fixture.markers(), hasLength(1));
      await app.quit();

      pendant
        ..deafToAdvance = false
        ..epoch += 1
        ..reads.clear();
      final next = RingApp(pendant);
      expect(await next.pass(), isTrue);
      expect(pendant.reads.every((read) => read.$1 > firstSeq + 5), isTrue);
      expect(await expectSavedOrKeptRaw(pendant, next), [5]);
      expect(fixture.markers(), hasLength(1));
      await next.quit();
    });

    test('the app dies between the file and its index: read twice more, stored once', () async {
      final pendant = damagedAt([5]);
      guardRelease(pendant);
      final app = RingApp(pendant)..local.dieBeforeIndex = true;
      expect(await app.pass(), isFalse);
      expect(await app.pass(), isFalse);
      expect(fixture.markers(), hasLength(1));
      expect(pendant.readSeq, firstSeq + 5);
      await app.quit();

      pendant.epoch += 1;
      final next = RingApp(pendant);
      await expectKeptRaw(pendant, next, 5);
      expect(fixture.markers(), hasLength(1));
      await next.quit();
    });

    test('the two matching reads are two READ commands of the pendant', () async {
      final pendant = damagedAt([5]);
      final app = RingApp(pendant);
      expect(await app.pass(), isFalse);
      expect(pendant.reads, hasLength(1));
      expect(await app.pass(), isTrue);
      expect(pendant.reads.where((read) => read.$1 <= firstSeq + 5), hasLength(2));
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
      final app = RingApp(pendant);
      for (var i = 0; i < 12; i++) {
        expect(await app.pass(), isFalse);
      }
      expect(pendant.readSeq, firstSeq + 12);
      expect(fixture.markers(), hasLength(3));
      expect(fixture.reports, [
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
    final pendant = RingPendant([...ring]..[k] = changed);
    final app = RingApp(pendant);
    expect(await app.pass(), isFalse);
    expect(pendant.readSeq, firstSeq + k + 1);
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
      final pendant = RingPendant(ring);
      guardRelease(pendant);
      final app = RingApp(pendant, window: window);
      expect(await app.pass(), isTrue);
      await expectSaved(pendant);
      await app.quit();
    }
  });

  test('a filled new record behind a new one is not read twice', () async {
    final pendant = RingPendant(custodyRecords(200, seconds: ringStart));
    expect(pendant.records.where((record) => leftoverAt(record) == 443), isNotEmpty);
    final app = RingApp(pendant, window: 1);
    expect(await app.pass(), isTrue);
    expect(pendant.reads, hasLength(200));
    await app.quit();
  });

  test('a read cancelled at its end neither finishes the pass nor settles the record', () async {
    final pendant = RingPendant(updatedRing(1, 0));
    final app = RingApp(pendant);
    pendant.onLastData = app.sync.cancelSync;
    expect(await app.pass(), isFalse);
    expect(pendant.readSeq, firstSeq);
    expect(await saved(), isEmpty);
    await app.quit();
  });

  test('a pendant still on 3.0.21 hands over the same ring as before', () async {
    final pendant = RingPendant(legacyRecords(60, seconds: ringStart), firmware: '3.0.21');
    final app = RingApp(pendant);
    expect(await app.pass(), isTrue);
    expect(pendant.readSeq, pendant.writeSeq);
    final frames = <List<int>>[];
    for (final wal in await WalFileManager.loadIndexedWals()) {
      expect(wal.downloadRingId, isNull);
      frames.addAll(await framesOf(wal));
    }
    expect(frameHash(frames), frameHash(storedFrames(pendant.records)));
    expect(pendant.reads, [(firstSeq, 36), (firstSeq + 36, 24)]);
    await app.quit();
  });

  group('a pause made on the old firmware holds after the update', () {
    const pausedAt = 10, resumedAt = 25;

    void phoneClock(num second) => LegacyPauseWindowStore.clock =
        () => DateTime.fromMillisecondsSinceEpoch(((ringStart + second) * 1000).round(), isUtc: true);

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
            if (!isMarker(wal)) ...await framesOf(wal)
        ];

    /// What 3.0.21 keeps: a record goes by its one timestamp, whole. The second
    /// of the tap stays, the second of the resume stays.
    bool dropped(Uint8List record, {int from = pausedAt, int? to = resumedAt}) {
      final at = RingProtocol.readRecordTimestamp(record) - ringStart.toInt();
      return at >= from + 1 && (to == null || at < to);
    }

    test('paused records are not saved, the ones before and after are, as on 3.0.21', () async {
      await tapPause(pausedAt + 0.4);
      await tapResume(resumedAt + 0.7);
      await reopenApp(60);
      final old = legacyRecords(400, seconds: ringStart, offset: 1800);
      final fresh = custodyRecords(80, seconds: ringStart + 90, offset: 2400);
      final expected = storedFrames(old.where((r) => !dropped(r)));
      expect(old.where(dropped).length, greaterThan(100));
      // Blocks filled exactly pass the strict reader; they are old and paused all the same.
      expect(old.where((r) => dropped(r) && storedFrames([r]).fold(0, (n, f) => n + f.length + 1) == 439), isNotEmpty);

      final updated = RingPendant([...old, ...fresh]);
      guardRelease(updated);
      var app = RingApp(updated, window: 70);
      expect(await app.pass(), isTrue);
      expect(updated.readSeq, updated.writeSeq, reason: 'released with the rest');
      expect(frameHash(await savedFrames()), frameHash([...expected, ...storedFrames(fresh)]));
      for (final wal in await saved()) {
        final range = updated.records.sublist(wal.downloadSeqStart! - firstSeq, wal.downloadSeqEnd! - firstSeq);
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
      final stayed = RingPendant(old, firmware: '3.0.21');
      app = RingApp(stayed);
      expect(await app.pass(), isTrue);
      expect(stayed.readSeq, stayed.writeSeq);
      expect(frameHash(await savedFrames()), frameHash(expected));
      await app.quit();
    });

    test('a skewed RTC cannot release legacy audio through empty markers after an update', () async {
      await tapPause(pausedAt);
      await tapResume(resumedAt);
      final old = legacyRecords(40, seconds: ringStart + 12);
      expect(old.every(dropped), isTrue);
      final updated = RingPendant(old);
      guardRelease(updated);
      final app = RingApp(updated, clockSkewSeconds: 3600);
      expect(await app.pass(), isTrue);
      expect(updated.readSeq, updated.writeSeq);
      expect((await saved()).any(isMarker), isFalse);
      expect(frameHash(await savedFrames()), frameHash(storedFrames(old)));
      await app.quit();
    });

    test('without the filter the same paused records would be saved', () async {
      LegacyPauseRingDropGate.readFlag = (_) => true;
      await tapPause(pausedAt);
      await tapResume(resumedAt);
      final pendant = RingPendant(updatedRing(400, 10));
      final app = RingApp(pendant);
      expect(await app.pass(), isTrue);
      await expectSaved(pendant);
      await app.quit();
    });

    test('updated while paused and still paused: old records go, new ones are as before', () async {
      await tapPause(pausedAt);
      await reopenApp(70);
      final old = legacyRecords(300, seconds: ringStart);
      final fresh = custodyRecords(40, seconds: ringStart + 90, offset: 1800);
      final pendant = RingPendant([...old, ...fresh]);
      guardRelease(pendant);
      final app = RingApp(pendant, window: 70);
      expect(await app.pass(), isTrue);
      expect(pendant.readSeq, pendant.writeSeq);
      expect(frameHash(await savedFrames()),
          frameHash([...storedFrames(old.where((r) => !dropped(r, to: null))), ...storedFrames(fresh)]));
      await app.quit();
    });

    test('a pendant without a valid clock goes by the stored position, as on 3.0.21', () async {
      await tapPause(pausedAt);
      await SharedPreferencesUtil.enqueueLegacyPauseUpdate((prefs, muted) =>
          LegacyPauseWindowStore.recordPausedStartSeq(prefs, 'pendant-1', firstSeq + 30, currentlyMuted: muted));
      await tapResume(resumedAt); // On the new firmware, which stores no end position.
      await reopenApp(60);
      final old = legacyRecords(60, seconds: ringStart);
      final fresh = custodyRecords(20, seconds: ringStart + 90, offset: 360);
      for (final firmware in ['3.0.26', '3.0.21']) {
        await WalFileManager.saveWals([]);
        final pendant = RingPendant([...old, if (firmware == '3.0.26') ...fresh], firmware: firmware, rtcValid: 0);
        final app = RingApp(pendant, window: 25);
        expect(await app.pass(), isTrue);
        expect(pendant.readSeq, pendant.writeSeq);
        expect(frameHash(await savedFrames()),
            frameHash(storedFrames([...old.take(30), if (firmware == '3.0.26') ...fresh])),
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
        final pendant = RingPendant(updatedRing(120, 30));
        final app = RingApp(pendant);
        expect(await app.pass(), isTrue);
        await expectSaved(pendant);
        await app.quit();
      }
    });

    for (final fault in ['lost notification', 'dropped link', 'app restart']) {
      test('$fault at any point: no paused record is saved, every other one is, once',
          timeout: const Timeout(Duration(minutes: 4)), () async {
        // 30 records before the pause, 40 in it, 21 after it, then 10 new ones.
        final old = [
          ...legacyRecords(30, seconds: ringStart),
          ...legacyRecords(40, seconds: ringStart + 12, offset: 180),
          ...legacyRecords(21, seconds: ringStart + 30, offset: 420),
        ];
        final ring = [...old, ...custodyRecords(10, seconds: ringStart + 90, offset: 600)];
        await tapPause(pausedAt);
        await tapResume(resumedAt);
        for (var at = 0; at < 180; at += 4) {
          await WalFileManager.saveWals([]);
          final pendant = RingPendant(List.of(ring));
          guardRelease(pendant);
          var app = RingApp(pendant, window: 100);
          fault == 'lost notification' ? pendant.loseAt = at : pendant.dropAt = at;
          for (var pass = 0; pass < 5 && pendant.readSeq < pendant.writeSeq; pass++) {
            await app.pass();
            if (fault == 'app restart') {
              await app.quit();
              await reopenApp(60);
              app = RingApp(pendant, window: 100);
            }
          }
          expect(pendant.readSeq, pendant.writeSeq, reason: 'at $at');
          expect(frameHash(await savedFrames()),
              frameHash(storedFrames([...old.where((r) => !dropped(r)), ...ring.skip(91)])),
              reason: 'at $at');
          await app.quit();
        }
      });
    }
  });
}
