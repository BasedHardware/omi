import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/wals/undecodable_ring_records.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/cv1_ring_writers.dart';
import '../support/wals/ring_update.dart';

void main() {
  RingFixture();

  for (final fault in [
    'lost notification',
    'repeated notification',
    'repeated record',
    'dropped link',
    'app restart'
  ]) {
    test('$fault at any point: nothing damaged is saved, the next reads finish it once',
        timeout: const Timeout(Duration(minutes: 4)), () async {
      // 30 records are 56 notifications; the border is after record 16.
      // A new record sent twice is read twice, as on main: the strict reader cannot tell.
      for (var at = 0; at < (fault == 'repeated record' ? 16 : 56); at++) {
        await WalFileManager.saveWals([]);
        final ring = updatedRing(16, 14, offset: 600 + at);
        final pendant = RingPendant(ring);
        guardRelease(pendant);
        var app = RingApp(pendant, window: 30);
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
            app = RingApp(pendant, window: 30);
          }
        }
        expect(pendant.readSeq, pendant.writeSeq, reason: '$fault at $at');
        await expectSaved(pendant);
        await app.quit();
      }
    });
  }

  test('random rings: no wrong, doubled or early released audio, and only the end of the old part may stay',
      timeout: const Timeout(Duration(minutes: 4)), () async {
    for (var seed = 1; seed <= 40; seed++) {
      UndecodableRingRecords.readFlag = (_) => true;
      await WalFileManager.saveWals([]);
      final random = math.Random(seed * 104729);
      final writer = Cv1LegacyWriter(seconds: ringStart);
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
      final pendant = RingPendant([...writer.records, ...fresh.records])
        ..notifyBytes = [60, 120, 241][random.nextInt(3)];
      guardRelease(pendant);
      final window = [1, 2, 5, 10, 60][random.nextInt(5)];
      var app = RingApp(pendant, window: window);
      final fault = random.nextInt(3);
      if (fault == 1) pendant.dropAt = random.nextInt(40);
      for (var pass = 0; pass < 4 && pendant.readSeq < pendant.writeSeq; pass++) {
        await app.pass();
        if (fault == 1 && random.nextBool()) {
          await app.quit();
          app = RingApp(pendant, window: window);
        }
      }
      final read = pendant.readSeq - firstSeq;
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
}
