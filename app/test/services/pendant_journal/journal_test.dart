import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/audio_custody_event.dart';
import 'package:omi/services/pendant_journal/store.dart';

import '../../support/pendant_journal/journal_fixture.dart';

const _owner = 'owner-a';

void main() {
  late Directory dir;
  late PendantJournalStore store;
  final path = <String>[];

  setUp(() {
    dir = Directory.systemTemp.createTempSync('omi-journal-');
    path.add('${dir.path}/audio.sqlite');
    store = PendantJournalStore.open(path.last);
  });
  tearDown(() {
    store.dispose();
    dir.deleteSync(recursive: true);
  });

  /// Commits [first] to [end] at 20 ms each, on a clock whose frame 0 is time 0.
  int record(int first, int end, {JournalSource? source, bool live = true, PendantJournalStore? into}) {
    final journal = into ?? store;
    final id = journal.start(source ?? journalSource());
    for (var frame = first; frame < end; frame++) {
      expect(journal.append(id, frame, frame * 20, journalPacket(frame), live: live), isTrue);
    }
    return id;
  }

  group('receipts', () {
    test('mark only the frames whose position and bytes they name', () {
      record(0, 10);
      final confirmed = store.applyReceipt(_owner, journalEvent([(2, 6)], wrongShaAt: '4'));
      expect([for (final run in confirmed) (run.first, run.packets.length)], [(2, 2), (5, 1)]);
      expect(store.pendingFrames(_owner), 7);

      final elsewhere = journalSource(epoch: 1);
      expect(store.applyReceipt(_owner, journalEvent([(0, 10)], source: elsewhere)), isEmpty);
      expect(store.applyReceipt('owner-b', journalEvent([(0, 10)])), isEmpty);
      expect(store.applyReceipt(_owner, journalEvent([(0, 10)], source: journalSource(owner: 'owner-b'))), isEmpty);
      expect(store.pendingFrames(_owner), 7);
    });

    test('that repeat confirm nothing twice', () {
      record(0, 10);
      expect(store.applyReceipt(_owner, journalEvent([(0, 10)])).single.packets, hasLength(10));
      expect(store.applyReceipt(_owner, journalEvent([(0, 10)])), isEmpty);
    });

    test('survive a restart, and so do the frames without one', () {
      record(0, 10);
      store.applyReceipt(_owner, journalEvent([(0, 4)]));
      store.dispose();
      store = PendantJournalStore.open(path.last);
      expect(store.pendingFrames(_owner), 6);
      expect(store.evidence(_owner, journalRoot, 0, 0, 10), isNotNull);
      expect(store.evidence(_owner, journalRoot, 0, 0, 11), isNull);
      expect(store.evidence('owner-b', journalRoot, 0, 0, 10), isNull);
    });
  });

  group('a full journal', () {
    PendantJournalStore small() {
      final journal = PendantJournalStore.open('${dir.path}/small.sqlite', maxPages: 200);
      addTearDown(journal.dispose);
      return journal;
    }

    int fill(PendantJournalStore journal, int source, int frame) {
      while (journal.append(source, frame, frame * 20, journalPacket(frame, length: 200), live: true)) {
        frame++;
      }
      return frame;
    }

    test('refuses new audio and keeps every frame without a receipt', () {
      final journal = small();
      final count = fill(journal, journal.start(journalSource()), 0);
      expect(count, greaterThan(1000));
      expect(journal.pendingFrames(_owner), count);
      expect(() => journal.start(journalSource(epoch: 1)), throwsStateError);
    });

    test('lets go of the oldest receipted frames only', () {
      final journal = small();
      final source = journal.start(journalSource());
      final count = fill(journal, source, 0);
      final receipt = journalReceipt([(100, 400)], packet: (frame) => journalPacket(frame, length: 200));
      journal.applyReceipt(_owner, AudioCustodyEvent.parse(receipt)!);

      expect(journal.append(source, count, 0, journalPacket(count), live: true), isTrue);

      expect(journal.pendingFrames(_owner), count - 300 + 1);
      expect(journal.evidence(_owner, journalRoot, 0, 100, 300), isNull);
      expect(journal.evidence(_owner, journalRoot, 0, 0, 100), isNotNull);
      expect(journal.evidence(_owner, journalRoot, 0, 400, count - 400), isNotNull);
    });

    for (final (age, tail, other) in [('older', 'b', 'a'), ('newer', 'a', 'b')]) {
      test('still knows which offline recording took frames over when it makes room from $age audio', () {
        final journal = small();
        void handOver() {
          journal.closeSource(record(10, 20, into: journal, source: journalSource(recording: tail)));
          journal.decide(_owner, 10000000);
          journal.release(journal.nextOffline(_owner)!, 'offline.bin');
        }

        if (age == 'newer') handOver();
        record(0, 10, into: journal, source: journalSource(recording: other));
        journal.applyReceipt(_owner, journalEvent([(0, 9)]));
        if (age == 'older') handOver();
        List<JournalAdoption> adopted() => journal.held(_owner, journalRoot, 0, 0, 20)!.adopted;

        fill(journal, journal.start(journalSource(recording: 'next', epoch: 1)), 0);
        expect(journal.held(_owner, journalRoot, 0, 0, 20)!.packets.keys, [9], reason: 'receipted frames made room');
        expect(adopted(), [(first: 10, end: 20, file: 'offline.bin')]);
        journal.erase(_owner, accountDeleted: false);
        expect(adopted(), isEmpty);
      });
    }

    test('lets go of ended recordings without frames, also when it holds no frame at all', () {
      final journal = small();
      for (var i = 0; i < 1000; i++) {
        journal.closeSource(journal.start(journalSource(recording: '$i'.padRight(1000))));
      }
      expect(journal.unsettled(_owner).length, lessThan(1000));
    });
  });

  group('a gap between two receipts', () {
    const later = 10000000;

    test('is cut once into minutes that keep the exact rows on both sides', () {
      record(0, 7100);
      // The pack before the gap also holds an older stretch, so its own bounds are not the neighbour's.
      store.applyReceipt(_owner, journalEvent([(0, 20), (50, 100)]));
      store.applyReceipt(_owner, journalEvent([(7000, 7100)]));
      store.decide(_owner, later);

      final pieces = <Map<String, dynamic>>[];
      for (var gap = store.nextGap(_owner, later); gap != null; gap = store.nextGap(_owner, later)) {
        pieces.add(gap.toJson());
        store.failed(gap, later);
      }
      expect(pieces.first['first_frame'], 20);
      expect((pieces.first['before_receipt'] as Map)['end_ts'], closeTo(journalStart(20), 1e-6));
      expect((pieces.first['after_receipt'] as Map)['start_ts'], closeTo(journalStart(50), 1e-6));
      final wide = pieces.where((piece) => piece['first_frame'] >= 100).toList();
      expect([for (final piece in wide) (piece['first_frame'], (piece['frames'] as List).length)],
          [(100, 3000), (3100, 3000), (6100, 900)]);
      for (final piece in wide) {
        expect(piece.keys, {
          'conversation_id', 'recording_session_id', 'capture_root', 'clock_epoch', 'first_frame', 'attempt', //
          'before_receipt', 'after_receipt', 'frames'
        });
        expect(piece['capture_root'], journalRoot);
        expect(piece['clock_epoch'], 0);
        final before = piece['before_receipt'] as Map, after = piece['after_receipt'] as Map;
        expect(before.keys, {'path', 'generation', 'end_ts', 'end_frame'});
        expect(after.keys, {'path', 'generation', 'start_ts', 'start_frame'});
        expect(before['end_frame'], 100, reason: 'exclusive');
        expect(before['end_ts'], closeTo(journalStart(99) + 0.02, 1e-6));
        expect(after['start_frame'], 7000);
        expect(after['start_ts'], closeTo(journalStart(7000), 1e-6));
      }
      expect(base64Decode((wide[1]['frames'] as List).first), journalPacket(3100));
    });

    test('waits until no live receipt can come, unless the socket was down', () {
      record(0, 100);
      record(100, 200, live: false);
      record(200, 500);
      store.applyReceipt(_owner, journalEvent([(0, 100)]));
      store.applyReceipt(_owner, journalEvent([(200, 300)]));
      store.applyReceipt(_owner, journalEvent([(400, 500)]));

      store.decide(_owner, 500 * 20);
      expect(store.nextGap(_owner, 500 * 20)!.first, 100);
      expect(store.pendingRanges(_owner), 1);

      store.decide(_owner, 399 * 20 + PendantJournalStore.receiptWaitMs);
      expect(store.pendingRanges(_owner), 2);
    });

    test('keeps the same cut after a restart and an unknown answer', () {
      record(0, 3300);
      store.applyReceipt(_owner, journalEvent([(0, 100)]));
      store.applyReceipt(_owner, journalEvent([(3200, 3300)]));
      store.decide(_owner, later);
      final first = store.nextGap(_owner, later)!.toJson();
      for (var i = 0; i < 4; i++) {
        store.failed(store.nextGap(_owner, later + i * 86400000)!, later + i * 86400000);
        store.dispose();
        store = PendantJournalStore.open(path.last);
        store.decide(_owner, later);
      }
      final again = store.nextGap(_owner, later + 9 * 86400000)!.toJson();
      expect(again, isNot(first));
      expect({...again, 'first_frame': 0, 'attempt': 0, 'frames': 0},
          {...first, 'first_frame': 0, 'attempt': 0, 'frames': 0});
      expect(again['attempt'], 2, reason: 'the server takes no higher attempt');
      expect(store.pendingFrames(_owner), 3100);
    });

    test('of another conversation is never sent', () {
      record(0, 300);
      store.applyReceipt(_owner, journalEvent([(0, 100)]));
      store.applyReceipt(_owner, journalEvent([(200, 300)], conversation: 'next'));
      store.decide(_owner, later);
      expect(store.nextGap(_owner, later), isNull);
      expect(store.pendingFrames(_owner), 100);
    });

    test('that the server holds in part keeps only the exact proven frames as stored', () {
      record(0, 1200);
      store.applyReceipt(_owner, journalEvent([(0, 100)]));
      store.applyReceipt(_owner, journalEvent([(1100, 1200)]));
      store.decide(_owner, later);
      final gap = store.nextGap(_owner, later)!;
      expect(store.sendRest(gap), isFalse, reason: 'nothing new is proven');
      expect(store.pendingFrames(_owner), 1000);

      store.applyReceipt(_owner, journalEvent([(300, 500)]));
      expect(store.sendRest(gap), isTrue);
      expect(store.pendingFrames(_owner), 800);
      expect(store.evidence(_owner, journalRoot, 0, 0, 1200), isNotNull);
      expect(store.pendingRanges(_owner), 2);
      store.dispose();
      store = PendantJournalStore.open(path.last);
      expect((store.nextGap(_owner, later)!.first, store.nextGap(_owner, later)!.toJson()['attempt']), (100, 0));
    });

    for (final (answer, refuse) in [
      ('closed', (JournalGap gap) => store.closed(gap)),
      ('has other bytes for', (JournalGap gap) => store.conflicted(gap)),
    ]) {
      test('that the server $answer becomes offline recordings once the recording ends', () {
        final id = record(0, 3301);
        store.applyReceipt(_owner, journalEvent([(0, 100)]));
        store.applyReceipt(_owner, journalEvent([(3200, 3300)]));
        store.decide(_owner, later);
        for (var gap = store.nextGap(_owner, later); gap != null; gap = store.nextGap(_owner, later)) {
          refuse(gap);
        }
        store.decide(_owner, later * 2);
        expect(store.nextGap(_owner, later * 2), isNull);
        expect(store.nextOffline(_owner), isNull);
        expect(store.hasWork(_owner), isFalse, reason: 'nothing to do before the recording ends');
        expect(store.evidence(_owner, journalRoot, 0, 0, 3301), isNotNull);

        store.closeSource(id);
        expect(store.hasWork(_owner), isTrue);
        store.decide(_owner, later * 2);
        final taken = <(int, int)>[];
        for (var run = store.nextOffline(_owner); run != null; run = store.nextOffline(_owner)) {
          taken.add((run.first, run.packets.length));
          store.release(run, 'offline.bin');
        }
        expect(taken, [(100, 3000), (3100, 100), (3300, 1)], reason: 'one frame is enough');
        expect(store.pendingFrames(_owner), 0);
        expect(store.hasWork(_owner), isFalse);
      });
    }
  });

  test('a recording with nothing left to do is never looked at again', () {
    for (var i = 0; i < 40; i++) {
      final source = journalSource(recording: 'recording-$i');
      final id = record(i * 10, i * 10 + 10, source: source);
      store.applyReceipt(_owner, journalEvent([(i * 10, i * 10 + (i == 7 ? 9 : 10))]));
      store.closeSource(id);
    }
    final live = record(400, 410, source: journalSource(recording: 'live'));
    expect(store.unsettled(_owner), hasLength(41));
    store.decide(_owner, 10000000);
    expect(store.unsettled(_owner), [(id: live - 33, ended: true), (id: live, ended: false)]);
    store.release(store.nextOffline(_owner)!, 'offline.bin');
    store.decide(_owner, 10000000);
    expect(store.unsettled(_owner), [(id: live, ended: false)]);
  });

  group('on the disk', () {
    final sound = List.generate(200, (i) => i == 0 ? 0xb8 : 0x40 + i % 23);
    bool readable() => dir
        .listSync()
        .whereType<File>()
        .any((file) => latin1.decode(file.readAsBytesSync()).contains(latin1.decode(sound)));

    test('a proof is given only after every commit reached the database file', () {
      record(0, 100);
      int inFile() {
        final copy = File(path.last).copySync('${dir.path}/copy.sqlite');
        final store = PendantJournalStore.open(copy.path);
        final frames = store.pendingFrames(_owner);
        store.dispose();
        return frames;
      }

      expect(store.evidence(_owner, journalRoot, 0, 0, 100), isNotNull);
      expect(inFile(), 100);
    });

    test('nothing that was deleted stays readable, in the log or in the database', () {
      final id = store.start(journalSource());
      expect(store.append(id, 0, 0, sound, live: true), isTrue);
      expect(readable(), isTrue);
      store.erase(_owner, accountDeleted: false);
      expect(readable(), isFalse);

      store.closeSource(store.start(journalSource()));
      final again = store.start(journalSource());
      expect(store.append(again, 0, 0, sound, live: true), isTrue);
      store.closeSource(again);
      store.decide(_owner, 10000000);
      expect(readable(), isTrue);
      store.release(store.nextOffline(_owner)!, 'offline.bin');
      expect(readable(), isFalse);
    });
  });

  test('statements are prepared once and released with the store', () {
    final other = PendantJournalStore.open('${dir.path}/statements.sqlite');
    record(0, 100, into: other);
    final before = other.statements.toList();
    record(100, 1000, into: other);
    expect(other.statements, orderedEquals(before));
    other.dispose();
    expect(other.statements, isEmpty);
    expect(() => before.first.execute(), throwsStateError);
  });

  test('an unfinished or foreign packet never enters', () {
    final id = store.start(journalSource());
    expect(store.append(id, 0, 0, const [], live: true), isFalse);
    expect(store.append(id, 0, 0, const [0xb9, 1], live: true), isFalse, reason: 'two frames in one packet');
    expect(store.pendingFrames(_owner), 0);
  });

  test('erasing one account leaves the other, and a deleted one records again only when restored', () {
    record(0, 10);
    record(0, 5, source: journalSource(owner: 'owner-b'));
    store.erase(_owner, accountDeleted: false);
    expect((store.pendingFrames(_owner), store.pendingFrames('owner-b')), (0, 5));
    record(10, 12);
    store.erase(_owner, accountDeleted: true);
    expect((store.pendingFrames(_owner), store.pendingFrames('owner-b')), (0, 5));
    expect(() => store.start(journalSource()), throwsStateError);
    store.accountRestored(_owner);
    store.start(journalSource());
  });

  test('a hand-over that ends after the owner erased the recording leaves nothing behind', () {
    store.closeSource(record(0, 10));
    store.decide(_owner, 10000000);
    final run = store.nextOffline(_owner)!;
    store.erase(_owner, accountDeleted: false);
    store.release(run, 'offline.bin');
    expect(store.held(_owner, journalRoot, 0, 0, 10)!.adopted, isEmpty);
  });
}
