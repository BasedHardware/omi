// The per-record rule for old-firmware records on updated pendants (#27949),
// against damage. Records come from faithful copies of both firmware writers.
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

/// Damages record [k] of [ring] in place or by shifting what follows, the way
/// storage bit errors, torn blocks and lost or repeated radio bytes do.
/// Returns the three records the reader would see from [k] on.
List<Uint8List> _damage(List<Uint8List> ring, int k, String kind, math.Random random) {
  final stream = [for (var i = k; i < k + 5; i++) ...ring[i]];
  switch (kind) {
    case 'one bit':
      stream[random.nextInt(444)] ^= 1 << random.nextInt(8);
    case 'one bit in a size byte':
      final sizes = <int>[];
      for (var at = 4; at < 443 && stream[at] != 0 && at + 1 + stream[at] <= 443; at += 1 + stream[at]) {
        sizes.add(at);
      }
      stream[sizes[random.nextInt(sizes.length)]] ^= 1 << random.nextInt(8);
    case 'several bits':
      for (var i = 0; i < 2 + random.nextInt(12); i++) {
        stream[random.nextInt(444)] ^= 1 << random.nextInt(8);
      }
    case 'random byte':
      stream[4 + random.nextInt(440)] = random.nextInt(256);
    case 'cut to zeros':
      stream.fillRange(5 + random.nextInt(439), 444, 0);
    case 'tail from another record':
      final at = 5 + random.nextInt(438);
      stream.setRange(at, 444, ring[random.nextInt(ring.length)], at);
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
  'several bits',
  'random byte',
  'cut to zeros',
  'tail from another record',
  'bytes lost',
  'bytes repeated',
];

void main() {
  for (final context in [
    'behind a new record',
    'first record of a read',
    'first record of a read, clock jump behind it',
    'behind the last old record',
    'behind the last old record, clock jump behind it',
  ]) {
    test('no damaged new record is taken for an old one: $context', () {
      final random = math.Random(27949);
      final ring = custodyRecords(440, seconds: _t0);
      final old = legacyRecords(440, seconds: _t0 - 600);
      for (final kind in _kinds) {
        var strictRefused = 0, accepted = 0;
        for (var n = 0; n < 10000; n++) {
          final k = 1 + random.nextInt(ring.length - 6);
          final seen = _damage(ring, k, kind, random);
          if (!_strictRefuses(seen[0])) continue; // Unchanged by the rule: read before and after it alike.
          strictRefused++;
          if (context.endsWith('clock jump behind it') && seen[1][0] == ring[k][0]) {
            ByteData.sublistView(seen[1]).setUint32(0, _t0.toInt() + 600, Endian.big);
          }
          final reader = LegacyFramedRecords();
          if (context == 'behind a new record') {
            reader.decode(ringId: 1, seq: k - 1, record: ring[k - 1], next: null);
          }
          if (context.startsWith('behind the last old record')) {
            // The worst case: the old record announced a frame of just this size.
            final from = random.nextInt(old.length);
            final o = [for (var i = 0; i < old.length; i++) 1 + (from + i) % (old.length - 3)]
                .firstWhere((o) => old[o + 2][4] == ring[k][4], orElse: () => 1 + from % (old.length - 3));
            reader
              ..decode(ringId: 1, seq: k - 2, record: old[o], next: old[o + 1])
              ..decode(ringId: 1, seq: k - 1, record: old[o + 1], next: old[o + 2]);
          }
          try {
            reader.decode(ringId: 1, seq: k, record: seen[0], next: seen[1]);
            accepted++;
          } on FormatException {
            // Stays on the pendant, as before.
          }
        }
        // ignore: avoid_print
        print('$context | $kind: 10000 damaged, $strictRefused refused by the new format, $accepted read as old');
        expect(accepted, 0, reason: '$context, $kind');
      }
    });
  }

  test('damage to old records: what still passes, against reading them on 3.0.21', () {
    final random = math.Random(3021);
    final ring = legacyRecords(440, seconds: _t0);
    for (final kind in _kinds) {
      var changed = 0, accepted = 0;
      for (var n = 0; n < 10000; n++) {
        final k = 2 + random.nextInt(ring.length - 7);
        final seen = _damage(ring, k, kind, random);
        final truth = storedFrames([ring[k]]);
        final got = storedFrames([seen[0]]);
        final sameCut = got.length == truth.length &&
            List.generate(got.length, (i) => got[i].length == truth[i].length).every((same) => same);
        if (sameCut) continue; // Flipped audio bits inside a frame are invisible in either format.
        changed++;
        final reader = LegacyFramedRecords()
          ..decode(ringId: 1, seq: k - 2, record: ring[k - 2], next: ring[k - 1])
          ..decode(ringId: 1, seq: k - 1, record: ring[k - 1], next: ring[k]);
        try {
          if (_strictRefuses(seen[0])) {
            reader.decode(ringId: 1, seq: k, record: seen[0], next: seen[1]);
            accepted++;
          }
        } on FormatException {
          // Stays on the pendant.
        }
      }
      // ignore: avoid_print
      print('old record | $kind: $changed of 10000 cut differently, $accepted read');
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
    final full = [for (var i = 0; i < 5; i++) ...frame(80)]; // 405 bytes
    final old = at(t, [...full, 90, ...List.filled(33, 0x77)]);
    final oldNext = at(t, [...frame(90), ...frame(80), ...frame(80), ...frame(80), ...frame(80), 70]);

    List<List<int>>? read(Uint8List record, Uint8List? next) =>
        LegacyFramedRecords().decode(ringId: 1, seq: 9, record: record, next: next);

    test('is read as old only with the block that continues it', () {
      expect(read(old, oldNext), hasLength(5));
      expect(read(old, null), isNull, reason: 'not settled before the next record is at hand');
      // A matching size alone is no proof: this block has room left, so the new writer made it.
      expect(() => read(old, at(t, frame(90))), throwsFormatException);
      expect(() => read(old, at(t, full)), throwsFormatException);
      expect(() => read(old, Uint8List(444)), throwsFormatException);
    });

    test('is refused when the old writer could not have made it', () {
      Uint8List change(void Function(Uint8List r) edit) => Uint8List.fromList(old)..also(edit);
      final impossible = {
        'uptime flag': change((r) => r[0] |= 0x80),
        'time before the RTC floor': at(1699999999, old.sublist(4, 443)),
        'size the encoder cannot make': change((r) => r[409] = 161),
        'one-byte size': at(t, [...full, ...frame(32), 1]),
        'stereo frame': change((r) => r[5] = 0xbc),
        'reserved byte written': change((r) => r[443] = 1),
        'no whole frame': at(t, [0, ...List.filled(300, 0), 160]),
        'padding before the size': at(t, [...full, 0, 90]),
      };
      impossible.forEach((why, record) => expect(() => read(record, oldNext), throwsFormatException, reason: why));
    });

    test('alone between two restarts is read only with an old record behind it', () {
      final alone = at(t, [...full, 90]); // A restart cleared the buffer behind the size.
      final old2 = at(t + 30, oldNext.sublist(4, 443));
      expect(read(alone, at(t + 30, [...full, 70])), hasLength(5));
      expect(() => read(alone, at(t + 1, [...full, 70])), throwsFormatException, reason: 'no restart');
      // The very last old block: a damaged new block can look the same.
      expect(() => read(alone, at(t + 30, full)), throwsFormatException);
      expect(read(alone, old2), hasLength(5));
    });

    test('counts per pass', () {
      final reader = LegacyFramedRecords()
        ..decode(ringId: 1, seq: 9, record: old, next: null)
        ..decode(ringId: 1, seq: 9, record: old, next: oldNext);
      expect(() => reader.decode(ringId: 1, seq: 20, record: old, next: at(t, full)), throwsFormatException);
      expect((reader.accepted, reader.refused), (1, 1));
      reader.beginPass();
      expect((reader.accepted, reader.refused), (0, 0));
    });

    test('records of another ring or position vouch for nothing', () {
      final last = at(t, [...frame(90), ...full.take(324), 60, ...old.sublist(4 + 416, 443)]);
      List<List<int>>? after({int ringId = 1, int seq = 8}) =>
          (LegacyFramedRecords()..decode(ringId: ringId, seq: seq, record: old, next: oldNext))
              .decode(ringId: 1, seq: 9, record: last, next: at(t + 100, full));
      expect(after(), hasLength(5), reason: 'same uncleared buffer behind the size');
      expect(() => after(ringId: 2), throwsFormatException);
      expect(() => after(seq: 7), throwsFormatException);
    });
  });
}

extension<T> on T {
  void also(void Function(T) edit) => edit(this);
}
