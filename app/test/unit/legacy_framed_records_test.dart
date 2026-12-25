// The per-record rule for old-firmware records on updated pendants (#27949),
// against damage. Records come from copies of both firmware writers, which
// ring_after_update_test.dart checks against the firmware's own code.
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/wals/legacy_framed_records.dart';
import 'package:omi/services/wals/ring_drain_policy.dart';

import '../support/cv1_ring_writers.dart';

const _t0 = 1796000000.0;

bool _strictRefuses(Uint8List record) {
  try {
    decodeCustodyRingAudio(record.sublist(4), reservedLastByte: true);
    return false;
  } on FormatException {
    return true;
  }
}

/// How many records of [ring] are read, in order, before one is refused.
int _readable(List<Uint8List> ring) {
  final reader = LegacyFramedRecords();
  for (var seq = 0; seq < ring.length; seq++) {
    try {
      reader.decode(ringId: 1, seq: seq, record: ring[seq], after: ring.sublist(seq + 1), more: false);
    } on FormatException {
      return seq;
    }
  }
  return ring.length;
}

/// Damages record [k] of [ring] in place or by shifting what follows, the way
/// storage bit errors, torn blocks and lost or repeated radio bytes do.
/// Returns the three records the reader would see from [k] on.
List<Uint8List> _damage(List<Uint8List> ring, int k, String kind, math.Random random, List<Uint8List> tails) {
  final stream = [for (var i = k; i < k + 5; i++) ...ring[i]];
  final end = leftoverAt(ring[k]);
  final sizes = [for (var at = 4; at < end; at += 1 + ring[k][at]) at];
  switch (kind) {
    case 'one bit':
      stream[random.nextInt(444)] ^= 1 << random.nextInt(8);
    case 'one bit in a size byte':
      stream[sizes[random.nextInt(sizes.length)]] ^= 1 << random.nextInt(8);
    case 'one bit in the last size byte':
      stream[sizes.last] ^= 1 << random.nextInt(8);
    case 'one bit right behind the last frame':
      if (end < 443) stream[end] ^= 1 << random.nextInt(8); // A filled record has no room there.
    case 'several bits':
      for (var i = 0; i < 2 + random.nextInt(12); i++) {
        stream[random.nextInt(444)] ^= 1 << random.nextInt(8);
      }
    case 'random byte':
      stream[4 + random.nextInt(440)] = random.nextInt(256);
    case 'burst of random bytes':
      final at = 4 + random.nextInt(430);
      for (var i = 0; i < 2 + random.nextInt(8); i++) {
        stream[at + i] = random.nextInt(256);
      }
    case 'cut to zeros':
      stream.fillRange(5 + random.nextInt(439), 444, 0);
    case 'tail from another record':
      final at = 5 + random.nextInt(438);
      // Never of the record in front: 512-byte sectors cannot shift a tail by 444.
      stream.setRange(at, 444, tails[random.nextInt(tails.length)], at);
    case 'bytes lost':
      final at = random.nextInt(444);
      stream.removeRange(at, at + 1 + random.nextInt(443));
    case 'bytes repeated':
      final at = random.nextInt(444);
      stream.insertAll(at, stream.sublist(at, at + 1 + random.nextInt(443)));
  }
  return [for (var i = 0; i < 3; i++) Uint8List.fromList(stream.sublist(i * 444, (i + 1) * 444))];
}

const _kinds = [
  'one bit',
  'one bit in a size byte',
  'one bit in the last size byte',
  'one bit right behind the last frame',
  'several bits',
  'random byte',
  'burst of random bytes',
  'cut to zeros',
  'tail from another record',
  'bytes lost',
  'bytes repeated',
];

void main() {
  final fresh = custodyRecords(440, seconds: _t0);
  final filled = fresh.where((record) => leftoverAt(record) == 443).toList();

  final tails = custodyRecords(440, seconds: _t0, offset: 1250).where((record) => leftoverAt(record) != 443).toList();

  // Pairs of old blocks by the size the second one announces, so that a new
  // record can open with just that size.
  Map<int, List<List<Uint8List>>> byAnnounced(Iterable<List<Uint8List>> pairs) {
    final map = <int, List<List<Uint8List>>>{};
    for (final pair in pairs) {
      map.putIfAbsent(pair.last[leftoverAt(pair.last)], () => []).add(pair);
    }
    return map;
  }

  final old = legacyRecords(2000, seconds: _t0 - 600);
  final lastTwoOld = byAnnounced([
    for (var i = 0; i + 1 < old.length; i++)
      if (lastIsProvable([old[i], old[i + 1]])) [old[i], old[i + 1]]
  ]);
  // The buffer still holds the zeros of a restart behind both.
  final firstTwoOld = byAnnounced([
    for (var i = 0; i < 2000; i++) legacyRecords(2, seconds: _t0 - 600, offset: i, before: 0)
  ].where((pair) => !lastIsProvable(pair)));
  List<Uint8List> announcing(Map<int, List<List<Uint8List>>> pairs, int size, math.Random random) {
    final fitting = pairs[size] ?? pairs.values.first;
    return fitting[random.nextInt(fitting.length)];
  }

  Uint8List otherFilled(int k) => filled.firstWhere((record) => record != fresh[k]);
  final contexts = <String, List<Uint8List> Function(int k, List<Uint8List> seen, math.Random random)>{
    'behind a new record': (k, seen, _) => [fresh[k - 1], ...seen],
    'the first record of a read': (k, seen, _) => seen,
    'the only record': (k, seen, _) => [seen[0]],
    'in front of a filled new record': (k, seen, _) => [seen[0], otherFilled(k), seen[1]],
    'in front of a filled new record, the last': (k, seen, _) => [seen[0], otherFilled(k)],
    'behind a filled new record': (k, seen, _) => [otherFilled(k), ...seen],
    'between filled new records': (k, seen, _) => [otherFilled(k), seen[0], otherFilled(k), otherFilled(k)],
    'behind the last old record': (k, seen, random) => [...announcing(lastTwoOld, fresh[k][4], random), ...seen],
    'behind the second old record since a restart': (k, seen, random) =>
        [...announcing(firstTwoOld, fresh[k][4], random), ...seen],
  };
  contexts.forEach((context, around) {
    test('no damaged new record is taken for an old one: $context', () {
      final random = math.Random(27949);
      for (final kind in _kinds) {
        var strictRefused = 0, accepted = 0;
        for (var n = 0; n < 10000; n++) {
          final k = 1 + random.nextInt(fresh.length - 6);
          final seen = _damage(fresh, k, kind, random, tails);
          if (!_strictRefuses(seen[0])) continue; // Unchanged by the rule: read before and after it alike.
          strictRefused++;
          final ring = around(k, seen, random);
          if (_readable(ring) > ring.indexOf(seen[0])) accepted++;
        }
        // ignore: avoid_print
        print('$context | $kind: 10000 damaged, $strictRefused refused by the new format, $accepted read as old');
        expect(accepted, 0, reason: '$context, $kind');
      }
    }, timeout: const Timeout(Duration(minutes: 3)));
  });

  test('damage to old records: what still passes, against reading them on 3.0.21', () {
    final random = math.Random(3021);
    for (final kind in _kinds) {
      var changed = 0, accepted = 0;
      for (var n = 0; n < 10000; n++) {
        final k = 3 + random.nextInt(old.length - 8);
        final seen = _damage(old, k, kind, random, old.sublist(0, k - 2));
        final truth = storedFrames([old[k]]);
        final got = storedFrames([seen[0]]);
        final sameCut = got.length == truth.length &&
            List.generate(got.length, (i) => got[i].length == truth[i].length).every((same) => same);
        if (sameCut || !_strictRefuses(seen[0])) continue; // Read alike before and after the rule.
        changed++;
        if (_readable([old[k - 2], old[k - 1], ...seen]) > 2) accepted++;
      }
      // ignore: avoid_print
      print('old record | $kind: $changed of 10000 cut differently and refused by the new format, $accepted read');
      // A size that moved the cut by a few bytes passes as it did on 3.0.21; the frame it hit is wrong.
      expect(accepted * 5, lessThanOrEqualTo(changed), reason: kind);
    }
  });

  test('undamaged old records: none is refused inside the old part, whatever restarts and pauses it has', () {
    final random = math.Random(5);
    final writer = Cv1LegacyWriter(seconds: _t0);
    while (writer.records.length < 20000) {
      writer.write(cv1EncoderFrames[random.nextInt(cv1EncoderFrames.length)]);
      if (random.nextInt(400) == 0) writer.restart();
      if (random.nextInt(200) == 0) writer.seconds += random.nextInt(40);
    }
    final ring = [...writer.records, ...legacyRecords(30, seconds: writer.seconds)];
    final reader = LegacyFramedRecords();
    for (var seq = 0; seq < writer.records.length; seq++) {
      final read =
          reader.decode(ringId: 1, seq: seq, record: ring[seq], after: ring.sublist(seq + 1, seq + 20), more: true);
      expect(read?.old, isTrue, reason: 'record $seq');
      expect(read!.frames, storedFrames([ring[seq]]));
    }
  });

  group('one record', () {
    Uint8List at(int seconds, List<int> audio) => Uint8List.fromList([
          ...(ByteData(4)..setUint32(0, seconds, Endian.big)).buffer.asUint8List(),
          ...audio,
          ...List.filled(440 - audio.length, 0),
        ]);
    List<int> frame(int size, [int fill = 0x5a]) => [size, 0xb8, ...List.filled(size - 1, fill)];
    final t = _t0.toInt();
    final five = [for (var i = 0; i < 5; i++) ...frame(80)]; // 405 bytes
    final kept = List.filled(33, 0x77); // What the block before left behind the size.
    final old = at(t, [...five, 90, ...kept]);
    final next = at(t, [...frame(90), ...five.take(324), 70, ...old.sublist(4 + 416, 443)]);
    final opensWith90 = at(t, frame(90));

    ({List<List<int>> frames, bool old})? read(Uint8List record, List<Uint8List> after, {bool more = false}) =>
        LegacyFramedRecords().decode(ringId: 1, seq: 9, record: record, after: after, more: more);

    test('is read as old only with a block of the same buffer', () {
      expect(read(old, [next])!.frames, hasLength(5));
      expect(read(old, [next])!.old, isTrue);
      expect(read(old, [], more: true), isNull, reason: 'the next record can still settle it');
      expect(() => read(old, []), throwsFormatException, reason: 'nothing follows');
      for (final (why, record) in [
        ('it has room left, so the new writer made it', opensWith90),
        ('another size opens it', Uint8List.fromList(next)..[4] = 89),
        ('other bytes stand behind its size', Uint8List.fromList(next)..[430] ^= 1),
        ('only zeros stand behind its size', Uint8List.fromList(next)..fillRange(421, 444, 0)),
        ('empty', Uint8List(444)),
      ]) {
        expect(() => read(old, [record]), throwsFormatException, reason: why);
      }
    });

    test('behind a filled block takes eight equal bytes', () {
      final full = at(t, [...five, ...frame(33)]);
      Uint8List after(int equal) => at(t, [...five, ...frame(32 - equal), 90, ...full.sublist(443 - equal, 443)]);
      expect(leftoverAt(after(8)), 4 + 438 - 8);
      expect(read(full, [after(8)])!.old, isTrue);
      expect(read(full, [after(7)], more: true), isNull);
      expect(read(full, [after(7)])!.old, isFalse, reason: 'read, but nothing proves who wrote it');
      expect(read(full, [opensWith90, full, after(8)])!.old, isFalse);
      // A block without a valid clock is the new writer's too: nothing behind it counts.
      expect(read(full, [Uint8List.fromList(full)..[0] |= 0x80, full, after(8)])!.old, isFalse);
      expect(read(full, [full, after(8)])!.old, isTrue);
    });

    test('is refused when the old writer could not have made it', () {
      Uint8List change(void Function(Uint8List r) edit) => Uint8List.fromList(old)..also(edit);
      final impossible = {
        'uptime flag': change((r) => r[0] |= 0x80),
        'time before the RTC floor': at(1699999999, old.sublist(4, 443)),
        'size the encoder cannot make': change((r) => r[409] = 161),
        'one-byte size': at(t, [...five, ...frame(32), 1]),
        'stereo frame': change((r) => r[5] = 0xbc),
        'reserved byte written': change((r) => r[443] = 1),
        'no whole frame': at(t, [0, ...List.filled(300, 0), 160]),
        'padding before the size': at(t, [...five, 0, 90]),
      };
      impossible.forEach((why, record) {
        expect(() => read(record, [next]), throwsFormatException, reason: why);
        // Nor does it prove another one old.
        expect(() => read(at(t, [...five, 80]), [record]), throwsFormatException, reason: why);
      });
    });

    test('inside the old part a size must still belong where it stands', () {
      final proof = [
        next,
        at(t, [...frame(70), ...five.take(324), 60, ...next.sublist(4 + 396, 443)])
      ];
      expect(read(at(t, [...five, 90, ...kept]), proof), isNotNull, reason: 'it opens the next block');
      expect(read(at(t, [...five, 91]), proof), isNotNull, reason: 'a restart cleared the buffer');
      expect(() => read(at(t, [...five, 91, ...kept]), proof), throwsFormatException, reason: 'a damaged size');
      // The block before vouches even when the next one was never stored.
      final lost = at(t, [...frame(90), ...five.take(324), 60, ...old.sublist(4 + 416, 443)]);
      final reader = LegacyFramedRecords()..decode(ringId: 1, seq: 8, record: old, after: [lost], more: false);
      expect(reader.decode(ringId: 1, seq: 9, record: lost, after: proof, more: false), isNotNull);
    });

    test('a copy of the record before is a repeated notification, never proof', () {
      // The size this block announces is not the one it opens with.
      final reader = LegacyFramedRecords()..decode(ringId: 1, seq: 8, record: old, after: [next], more: false);
      expect(() => reader.decode(ringId: 1, seq: 9, record: Uint8List.fromList(old), after: [next], more: false),
          throwsFormatException);
      // Here it is, so the copy would pass for the block after it.
      final old80 = at(t, [...five, 80, ...kept]);
      expect(() => read(old80, [Uint8List.fromList(old80)]), throwsFormatException);
    });

    test('a record from an earlier read can prove the next one old, never refuse it or call it new', () {
      // Record 8 came in with one byte changed behind the size record 9 opens with.
      final changed = Uint8List.fromList(old)..[430] ^= 1;
      final itsNext = at(t, [...frame(90), ...five.take(324), 70, ...changed.sublist(4 + 416, 443)]);
      final after = [
        at(t, [...frame(70), ...five.take(324), 60, ...next.sublist(4 + 396, 443)])
      ];
      final reader = LegacyFramedRecords()..beginRead();
      expect(reader.decode(ringId: 1, seq: 8, record: changed, after: [itsNext], more: false)?.old, isTrue);
      expect(() => reader.decode(ringId: 1, seq: 9, record: next, after: after, more: false), throwsFormatException,
          reason: 'in the same read, next to the changed record its size looks damaged');
      reader.beginRead();
      expect(reader.decode(ringId: 1, seq: 9, record: next, after: after, more: false)?.old, isTrue);

      // A new record before a filled block makes it new only within one read.
      final full = at(t, [...five, ...frame(33)]);
      final proof = at(t, [...five, ...frame(24), 90, ...full.sublist(435, 443)]);
      reader
        ..beginRead()
        ..decode(ringId: 1, seq: 20, record: opensWith90, after: const [], more: false);
      expect(reader.decode(ringId: 1, seq: 21, record: full, after: [full, proof], more: false)!.old, isFalse);
      reader
        ..beginRead()
        ..decode(ringId: 1, seq: 30, record: opensWith90, after: const [], more: false)
        ..beginRead();
      expect(reader.decode(ringId: 1, seq: 31, record: full, after: [full, proof], more: false)!.old, isTrue);
    });

    test('a filled block without a valid clock proves nothing', () {
      final noClock = at(60, [...five, ...frame(33)]);
      final proof = at(t, [...five, ...frame(24), 90, ...noClock.sublist(435, 443)]);
      expect(read(noClock, [proof])!.old, isFalse);
      expect(read(at(t, noClock.sublist(4, 443)), [proof])!.old, isTrue);
    });

    test('counts per pass', () {
      final reader = LegacyFramedRecords();
      expect(reader.decode(ringId: 1, seq: 9, record: old, after: [], more: true), isNull);
      reader.decode(ringId: 1, seq: 9, record: old, after: [next], more: false);
      expect(() => reader.decode(ringId: 1, seq: 20, record: old, after: [], more: false), throwsFormatException);
      expect((reader.accepted, reader.refused), (1, 1));
      reader.beginPass();
      expect((reader.accepted, reader.refused), (0, 0));
    });

    test('records of another ring or position vouch for nothing', () {
      ({List<List<int>> frames, bool old})? after({int ringId = 1, int seq = 8}) =>
          (LegacyFramedRecords()..decode(ringId: ringId, seq: seq, record: old, after: [next], more: false))
              .decode(ringId: 1, seq: 9, record: next, after: [at(t + 100, five)], more: false);
      expect(after()!.frames, hasLength(5), reason: 'the last old block, in front of a new one');
      expect(() => after(ringId: 2), throwsFormatException);
      expect(() => after(seq: 7), throwsFormatException);
    });
  });
}

extension<T> on T {
  void also(void Function(T) edit) => edit(this);
}
