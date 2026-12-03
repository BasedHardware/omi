// Integration tests of the recorded-audio index with and without its journal (`wal_index_journal`): the real
// ledger, save path, worker isolate and loader on a real directory (see harness.dart). Every restart checks that
// the loaded rows equal the rows of the last acknowledged save field for field, that no row is lost, duplicated
// or back after removal, that loader, inventory and worker agree on tokens, that the inventory's uploaded set is
// right, and that every audio file has exactly one row.
//
// The seeded random run takes more sequences from OMI_WAL_INDEX_SEEDS (and OMI_WAL_INDEX_STEPS), the scale run
// takes its row count from OMI_WAL_INDEX_SCALE_ROWS:
//   OMI_WAL_INDEX_SEEDS=300 OMI_WAL_INDEX_SCALE_ROWS=25000 flutter test test/harness/wal_index
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_worker.dart';

import 'harness.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late IndexWorld world;
  tearDown(() => world.dispose());

  Map<String, int> statuses() {
    final counts = <String, int>{};
    for (final wal in world.allRows) {
      counts.update(wal.status.name, (n) => n + 1, ifAbsent: () => 1);
    }
    return counts;
  }

  /// A mixed stretch of ordinary use; ends with every file check.
  Future<void> work(int round) async {
    for (var i = 0; i < 3; i++) {
      await world.addFile(session: 'rec-$round');
    }
    await world.stampConversation('conv-$round', session: 'rec-$round');
    await world.uploadPass();
    await world.touch(world.allRows.first);
    await world.addFile(session: 'rec-$round-b');
    if (round.isOdd) await world.confirmPass();
    if (round % 3 == 2) await world.retention();
    await world.checkDisk();
    world.checkLedger();
  }

  group('life of the index', () {
    for (final journal in [false, true]) {
      test(
          'recording, upload, confirmation, an End, retention, with restarts between (journal ${journal ? 'on' : 'off'})',
          () async {
        world = await IndexWorld.create(journal: journal);
        await world.boot();

        // Audio arrives: three files through the capture path, four handed over finished.
        for (var i = 0; i < 3; i++) {
          await world.record();
        }
        for (var i = 0; i < 4; i++) {
          await world.addFile(session: 'rec-1');
        }
        expect(statuses(), {'miss': 7});
        await world.checkDisk();
        await world.restart();

        // The conversation is known: its rows are stamped.
        await world.stampConversation('conv-1', session: 'rec-1');
        expect(world.allRows.where((wal) => wal.conversationId == 'conv-1'), hasLength(7));
        await world.checkDisk();
        await world.restart();

        // Upload: every row carries a job id.
        await world.uploadPass();
        expect(statuses(), {'uploaded': 7});
        expect(world.allRows.every((wal) => wal.jobId != null), isTrue);
        await world.checkDisk();
        await world.restart();
        expect(world.allRows.every((wal) => wal.jobId != null && wal.conversationId == 'conv-1'), isTrue);

        // More audio while the first is still at the server, and an End with audio still open.
        await world.addFile(session: 'rec-2');
        await world.addFile(session: 'rec-2');
        world.ledger.onFrameCaptured(WalFrame(payload: [9, 9, 9], syncKey: FrameSyncKey.fromIndex(900)));
        await world.end('conv-2');
        expect(statuses(), {'uploaded': 7, 'miss': 3});
        await world.checkDisk();
        await world.restart();

        // The server confirms the first seven.
        await world.confirmPass();
        expect(statuses(), {'synced': 7, 'miss': 3});
        await world.checkDisk();
        await world.restart();

        // Retention deletes the confirmed rows with their files; the rest go up and are confirmed.
        expect(await world.retention(), 7);
        expect(statuses(), {'miss': 3});
        expect(world.audioFiles(), hasLength(3));
        await world.checkDisk();
        await world.restart();
        await world.uploadPass();
        await world.restart();
        await world.confirmPass();
        expect(statuses(), {'synced': 3});
        await world.checkDisk();
        await world.restart();
        await world.restart();
        expect(world.removed, hasLength(7));
      });
    }
  });

  group('the experiment across restarts', () {
    Future<void> restartWith(bool journal) async {
      await world.shutdown();
      world.journal = journal;
      await world.boot();
    }

    for (final (name, path) in [
      ('off to on', [false, true]),
      ('on to off', [true, false]),
      ('on, off, on', [true, false, true]),
      ('off, on, off, on, off', [false, true, false, true, false]),
    ]) {
      test('$name, a restart at each change', () async {
        world = await IndexWorld.create(journal: path.first);
        await world.boot();
        await work(0);
        for (var i = 1; i < path.length; i++) {
          await restartWith(path[i]);
          await work(i);
          await world.restart();
        }
      });

      test('$name, changed between two saves of one run', () async {
        world = await IndexWorld.create(journal: path.first);
        await world.boot();
        await work(0);
        for (var i = 1; i < path.length; i++) {
          world.journal = path[i];
          await work(i);
        }
        await world.restart();
      });
    }

    test('started with the experiment off and a journal on disk', () async {
      world = await IndexWorld.create(journal: true);
      WalFileManager.journalMaxRecordsForTesting = 100000;
      await world.boot();
      await work(0);
      await work(1);
      await world.shutdown();
      final records = scanWalJournal(await world.journalFile.readAsBytes()).records.length;
      expect(records, greaterThan(3), reason: 'rows that exist only in the journal');

      world.journal = false;
      // The load alone already gives every row, and leaves the files alone.
      await world.boot();
      expect(world.journalFile.existsSync(), isTrue);
      // The first save writes the whole index and removes the journal.
      await world.touch(world.allRows.last);
      await world.checkDisk();
      final envelope = jsonDecode(await world.snapshot.readAsString()) as Map<String, dynamic>;
      expect(envelope.keys, ['version', 'timestamp', 'wals']);
      await world.restart();
      await work(2);
      await world.restart();
    });

    test('switched off while the index is still empty: the journal of the empty index is removed too', () async {
      // Found by the random run: a worker that starts on an empty index reads no file, and did not notice the
      // journal an earlier run had started.
      world = await IndexWorld.create(journal: true);
      await world.boot();
      await world.shutdown();
      if (!world.journalFile.existsSync()) {
        await world.journalFile.writeAsBytes(walJournalFrame(walJournalHeaderBody('0:0:0', null)));
      }
      world.journal = false;
      await world.boot();
      await world.addFile();
      await world.checkDisk();
      await world.restart();
    });

    test('a second writer changes the files between this ledger\'s load and its first save', () async {
      // The Android background transcription isolate has a ledger and a worker of its own. If it saves after
      // this ledger loaded, the tokens this ledger took from disk no longer describe the files.
      world = await IndexWorld.create(journal: true);
      WalFileManager.journalMaxRecordsForTesting = 100000;
      await world.boot();
      await work(0);
      await world.restart(); // loaded; no save yet, so no worker yet
      final other = await WalIndexWorker.start(world.snapshot.path, seedFromDisk: true);
      final image = await world.diskImage();
      final gone = image.tokens == null ? 0 : image.tokens!.first;
      await other.apply({}, [gone], journal: true);
      await other.apply({}, [], journal: true);
      other.close();

      // This ledger's first save: its worker sees files it did not load, refuses to seed from them, and is
      // rebuilt from the ledger's own rows. Last writer wins, as with two whole-file writers.
      await expectLater(world.touch(world.allRows.last), throwsA(isA<FileSystemException>()),
          reason: 'the first save fails closed instead of writing with tokens that no longer fit');
      // The harness took the refused start for a kill; it was not one.
      world.workerDied = false;
      world.arm(null);
      await world.touch(world.allRows.first);
      expect(world.workerDied, isFalse);
      expect(world.writes.last['kind'], 'checkpoint', reason: 'the rebuilt worker writes every row');
      world.acked = world.memoryRows();
      await world.checkDisk();
      world.checkLedger();
      await world.restart();
    });

    test('the experiment flipped while saves are queued', () async {
      world = await IndexWorld.create(journal: true);
      await world.boot();
      await work(0);
      final rows = world.allRows;
      final pending = <Future<void>>[];
      for (var i = 0; i < 24; i++) {
        world.journal = i % 3 != 0;
        final wal = rows[i % rows.length]..retryCount += 1;
        pending.add(world.ledger.persistRetryMetadata(wal));
      }
      await Future.wait(pending);
      await world.ledger.testWalIoQuiescent;
      world.acked = world.memoryRows();
      await world.checkDisk();
      await world.restart();
      world.journal = false;
      await world.touch(world.allRows.first);
      await world.checkDisk();
      await world.restart();
    });

    test('the full-snapshot kill switch turned on while the journal is in use, then off again', () async {
      world = await IndexWorld.create(journal: true);
      WalFileManager.journalMaxRecordsForTesting = 100000;
      await world.boot();
      await work(0);
      await world.shutdown();
      expect(scanWalJournal(await world.journalFile.readAsBytes()).records, isNotEmpty);

      // Next launch: the kill switch routes every save through the whole-file writer; the experiment is still on.
      world.killSwitch = true;
      await world.boot();
      await work(1);
      expect(world.ledger.indexWorkerForTesting, isNull, reason: 'the kill switch never starts a worker');
      expect(world.journalFile.existsSync(), isFalse);
      await world.restart();

      world.killSwitch = false;
      await world.shutdown();
      await world.boot();
      await work(2);
      expect(world.journalFile.existsSync(), isTrue);
      await world.restart();
    });
  });

  group('killed at every step', () {
    // `crash:<point>` ends the worker isolate at that step and the test then treats the process as dead:
    // nothing more is written, no shutdown code runs. `start` is what is on disk when that process begins.
    const cases = [
      // One journal save: the request arrived; the record is written but not flushed; half of it is written;
      // it is flushed but the reply never left.
      (point: 'request', start: 'journal', what: 'worker killed with a request in hand'),
      (point: 'append_written', start: 'journal', what: 'record appended, not yet flushed'),
      (point: 'append', start: 'journal', what: 'record half written'),
      (point: 'append_done', start: 'journal', what: 'record flushed, reply not sent'),
      (point: 'append_done#3', start: 'journal', what: 'the third record flushed, reply not sent'),
      // The checkpoint, between each pair of its steps.
      (point: 'checkpoint_write', start: 'journal', what: 'checkpoint about to write the new snapshot'),
      (point: 'checkpoint_tmp', start: 'journal', what: 'new snapshot written to its temporary file'),
      (point: 'checkpoint_renamed', start: 'journal', what: 'new snapshot renamed, journal still the old one'),
      (point: 'journal_write', start: 'journal', what: 'new journal being written'),
      (point: 'journal_tmp', start: 'journal', what: 'new journal in its temporary file'),
      (point: 'journal_renamed', start: 'journal', what: 'new journal renamed, backup not refreshed'),
      (point: 'checkpoint_journal', start: 'journal', what: 'new journal started, backup not refreshed'),
      (point: 'backup_write', start: 'journal', what: 'backup about to be written'),
      (point: 'backup_tmp', start: 'journal', what: 'backup in its temporary file'),
      // Switching on: the first journal for a snapshot that has none.
      (point: 'journal_write', start: 'snapshot only', what: 'first journal being written'),
      (point: 'journal_tmp', start: 'snapshot only', what: 'first journal in its temporary file'),
      (point: 'journal_renamed', start: 'snapshot only', what: 'first journal renamed, reply not sent'),
      // Switching off: the whole-file save that folds the journal in.
      (point: 'snapshot_write', start: 'journal, experiment now off', what: 'folding snapshot about to be written'),
      (
        point: 'snapshot_renamed',
        start: 'journal, experiment now off',
        what: 'folding snapshot renamed, journal not yet removed'
      ),
      (point: 'request', start: 'journal, experiment now off', what: 'worker killed with a request in hand'),
    ];
    for (final (:point, :start, :what) in cases) {
      test('$what ($point; on disk at start: $start)', () async {
        final seededWithJournal = start != 'snapshot only';
        world = await IndexWorld.create(journal: seededWithJournal);
        WalFileManager.journalMaxRecordsForTesting = 100000;
        await world.boot();
        await work(0);
        await work(1);
        await world.shutdown();
        if (seededWithJournal) {
          expect(scanWalJournal(await world.journalFile.readAsBytes()).records, isNotEmpty);
        } else {
          expect(world.journalFile.existsSync(), isFalse);
        }

        // The process that will be killed.
        world.journal = start != 'journal, experiment now off';
        world.arm('crash:$point');
        await world.boot();
        var before = world.acked;
        var after = before;
        for (var i = 0; i < 8 && !world.workerDied; i++) {
          before = world.acked;
          try {
            if (i.isEven) {
              await world.touch(world.allRows[i % world.allRows.length]);
            } else {
              await world.addFile(session: 'rec-crash');
            }
          } catch (_) {
            // The save that was in hand when the worker died.
          }
          after = world.memoryRows();
        }
        expect(world.workerDied, isTrue, reason: 'the step must be on this path');
        await world.abandon();

        // What the next process finds: each row as before the interrupted save or as that save left it.
        await world.expectBeforeOrAfter(before, after, reason: what);
        final onDisk = (await world.load()).rows;
        // A file whose row never reached the index is left to orphan recovery, which this harness keeps out.
        final orphans = world.audioFiles().difference(onDisk.map(rowName).toSet());
        expect(orphans.length, lessThanOrEqualTo(1));
        for (final name in orphans) {
          File('${world.dir.path}/$name').deleteSync();
        }

        // The next process loads it and carries on, with the journal and then without.
        world.journal = true;
        await world.boot(expected: onDisk);
        await work(2);
        await world.restart();
        world.journal = false;
        await world.touch(world.allRows.first);
        await world.checkDisk();
        await world.restart();
      });
    }
  });

  group('damaged files', () {
    /// Journal on, a checkpoint behind it, then [saves] single-row saves that exist only in the journal.
    Future<void> seed({int saves = 5}) async {
      world = await IndexWorld.create(journal: true);
      WalFileManager.journalMaxRecordsForTesting = 100000;
      await world.boot();
      await work(0);
      await world.restart();
      // The first save of a process is followed by a checkpoint; wait for it so the next saves stay in the journal.
      await world.touch(world.allRows.first);
      while (world.writes.last['kind'] != 'checkpoint') {
        await Future<void>.delayed(const Duration(milliseconds: 5));
      }
      for (var i = 0; i < saves; i++) {
        await (i.isEven ? world.addFile() : world.touch(world.allRows[i]));
      }
      await world.checkDisk();
      await world.shutdown();
    }

    /// The rows the files give when only the first [records] journal records count: replayed here, by hand.
    Future<List<String>> rowsAfter(int records) async {
      final entries = (jsonDecode(await world.snapshot.readAsString()) as Map)['wals'] as List;
      final scan = scanWalJournal(await world.journalFile.readAsBytes());
      final rows = <int, Object?>{};
      for (var i = 0; i < entries.length; i++) {
        rows[scan.tokens == null ? i : scan.tokens![i]] = entries[i];
      }
      for (final record in scan.records.take(records)) {
        rows.addAll(record.changed);
        record.removed.forEach(rows.remove);
      }
      return [for (final token in rows.keys.toList()..sort()) canonicalRow(rows[token])];
    }

    /// The damaged index loads as [expected]; then the app works on, restarts, and switches off cleanly.
    Future<void> loadsAndCarriesOn(List<String> expected) async {
      await world.boot(expected: expected, files: false);
      await world.touch(await world.addFile());
      expect(await world.diskRows(), world.memoryRows());
      await world.restart(files: false);
      world.journal = false;
      await world.touch(world.allRows.last);
      expect(world.journalFile.existsSync(), isFalse);
      await world.restart(files: false);
    }

    test('a torn last journal record: every earlier save is kept', () async {
      await seed();
      final records = scanWalJournal(await world.journalFile.readAsBytes()).records.length;
      expect(records, greaterThanOrEqualTo(5));
      final expected = await rowsAfter(records - 1);
      final bytes = await world.journalFile.readAsBytes();
      await world.journalFile.writeAsBytes(bytes.sublist(0, bytes.length - 7));
      await loadsAndCarriesOn(expected);
    });

    test('a record with a bad checksum in the middle: the saves before it are kept, replay stops there', () async {
      await seed();
      final expected = await rowsAfter(2);
      // Flip one bit inside the third record's body.
      final bytes = await world.journalFile.readAsBytes();
      var offset = 0;
      for (var frame = 0; frame < 3; frame++) {
        offset += 8 + ByteData.sublistView(bytes).getUint32(offset);
      }
      bytes[offset + 8 + 20] ^= 0x04;
      await world.journalFile.writeAsBytes(bytes);
      await loadsAndCarriesOn(expected);
    });

    test('a journal whose header names another snapshot is ignored', () async {
      await seed();
      final expected = await rowsAfter(0);
      final scan = scanWalJournal(await world.journalFile.readAsBytes());
      await world.journalFile.writeAsBytes([
        ...walJournalFrame(walJournalHeaderBody('1:2:3', scan.tokens)),
        for (final (index, record) in scan.records.indexed)
          ...walJournalFrame(walJournalRecordBody(index + 1,
              {for (final entry in record.changed.entries) entry.key: jsonEncode(entry.value)}, record.removed)),
      ]);
      await loadsAndCarriesOn(expected);
    });

    test('an empty journal file', () async {
      await seed();
      final expected = await rowsAfter(0);
      await world.journalFile.writeAsBytes(const []);
      await loadsAndCarriesOn(expected);
    });

    test('a truncated snapshot with a good backup: backup plus journal give every row', () async {
      await seed();
      expect(await world.backup.readAsBytes(), await world.snapshot.readAsBytes());
      final bytes = await world.snapshot.readAsBytes();
      await world.snapshot.writeAsBytes(bytes.sublist(0, bytes.length ~/ 2));
      await world.boot();
      expect(world.dir.listSync().where((entry) => entry.path.contains('wals.json.corrupt-')), hasLength(1));
      await work(5);
      await world.restart();
    });

    test('a corrupt snapshot and a corrupt backup: nothing loads, nothing crashes, saving works again', () async {
      await seed();
      await world.snapshot.writeAsString('{"version":1,"wals":[{"timer_');
      await world.backup.writeAsString('not json');
      await loadsAndCarriesOn(const []);
    });

    test('a captured file whose row was only in a torn record comes back from its capture receipt', () async {
      world = await IndexWorld.create(journal: true);
      WalFileManager.journalMaxRecordsForTesting = 100000;
      await world.boot();
      await world.addFile();
      while (world.writes.last['kind'] != 'checkpoint') {
        await Future<void>.delayed(const Duration(milliseconds: 5));
      }
      final captured = await world.record();
      final name = captured.filePath!;
      await world.shutdown();
      final bytes = await world.journalFile.readAsBytes();
      await world.journalFile.writeAsBytes(bytes.sublist(0, bytes.length - 9));
      // The loader alone no longer has the row.
      expect((await world.load()).rows.map(rowName), isNot(contains(name)));
      // The app's start does: the receipt written before the audio reached disk replays it.
      await world.boot(check: false);
      expect(world.allRows.map((wal) => wal.filePath), contains(name));
      expect(File('${world.dir.path}/$name').existsSync(), isTrue);
      world.checkLedger();
    });

    for (final (fault, what) in [
      ('fail:append#2', 'a full disk during a journal append'),
      ('fail:checkpoint_write', 'a full disk while the checkpoint writes the snapshot'),
      ('fail:journal_write', 'a full disk while the checkpoint starts the new journal'),
      ('fail:backup_write', 'a full disk while the checkpoint refreshes the backup'),
      ('fail:snapshot_write', 'a full disk during the whole-file save that folds the journal in'),
    ]) {
      test('$what: the save fails or the journal stays in charge, and the next save holds everything', () async {
        world = await IndexWorld.create(journal: true);
        WalFileManager.journalMaxRecordsForTesting = 3;
        await world.boot();
        await work(0);
        await world.shutdown();
        world.journal = fault != 'fail:snapshot_write';
        world.arm(fault);
        await world.boot();
        var failures = 0;
        for (var i = 0; i < 10; i++) {
          try {
            await (i.isEven ? world.addFile() : world.touch(world.allRows[i % world.allRows.length]));
          } on FileSystemException {
            failures++;
          }
        }
        expect(world.workerDied, isFalse);
        if (fault == 'fail:append#2' || fault == 'fail:snapshot_write') expect(failures, 1);
        // One more save carries whatever the failed one held.
        await world.touch(world.allRows.first);
        await world.checkDisk();
        world.checkLedger();
        await world.restart();
        expect(scanWalJournal(await world.journalFile.readAsBytes().catchError((_) => Uint8List(0))).torn, isFalse);
      });
    }
  });

  group('files written by a build without the journal', () {
    // test/fixtures/wal_index/main_632ab88db7: synthetic index files written by main at that commit, by its delta
    // worker and by its full-snapshot writer (rows not sent, uploaded with a job, synced, stamped with a
    // conversation, owned by another account, captured through the capture path; after a removal).
    Future<List<String>> adoptFixture(String writer) async {
      final fixture = Directory('test/fixtures/wal_index/main_632ab88db7/$writer');
      for (final name in ['wals.json', 'wals_backup.json']) {
        File('${fixture.path}/$name').copySync('${world.dir.path}/$name');
      }
      for (final name in jsonDecode(File('${fixture.path}/audio_files.json').readAsStringSync()) as List) {
        File('${world.dir.path}/$name').writeAsBytesSync([1, 2, 3]);
      }
      final rows = (jsonDecode(File('${fixture.path}/wals.json').readAsStringSync()) as Map)['wals'] as List;
      return [for (final row in rows) canonicalRow(row)];
    }

    for (final writer in ['delta_writer', 'full_writer']) {
      test('main\'s $writer files, experiment off: loaded, used, restarted', () async {
        world = await IndexWorld.create(journal: false);
        final rows = await adoptFixture(writer);
        expect(rows, hasLength(9));
        await world.boot(expected: rows);
        await work(1);
        await world.restart();
      });

      test('main\'s $writer files, experiment on: adopted without a rewrite, then back to main\'s format', () async {
        world = await IndexWorld.create(journal: true);
        final rows = await adoptFixture(writer);
        final original = await world.snapshot.readAsBytes();
        await world.boot(expected: rows);
        expect(await world.snapshot.readAsBytes(), original, reason: 'starting does not rewrite the index');
        await world.touch(world.allRows.first);
        expect(world.writes.first['kind'], 'adopt', reason: 'the first save starts a journal for the file as it is');
        await work(1);
        await world.restart();
        await work(2);

        // Rollback: one whole-file save, then only what a build without the journal knows how to read.
        await world.shutdown();
        world.journal = false;
        await world.boot();
        await world.touch(world.allRows.first);
        await world.checkDisk();
        final envelope = jsonDecode(await world.snapshot.readAsString()) as Map<String, dynamic>;
        expect(envelope.keys, ['version', 'timestamp', 'wals']);
        expect([for (final row in envelope['wals'] as List) canonicalRow(row)], world.memoryRows(),
            reason: 'the `wals` list alone, read as main reads it, is the whole index');
        expect(
            world.dir.listSync().map((entry) => entry.path.split('/').last).where((name) => name.contains('journal')),
            isEmpty);
        await world.restart();
      });
    }

    test('directories for the loader of main itself (OMI_WAL_INDEX_EXPORT)', () async {
      final out = Directory(Platform.environment['OMI_WAL_INDEX_EXPORT']!);
      void export(String name, Map<String, List<String>> expectations) {
        final target = Directory('${out.path}/$name');
        if (target.existsSync()) target.deleteSync(recursive: true);
        target.createSync(recursive: true);
        for (final entry in world.dir.listSync().whereType<File>()) {
          final file = entry.path.split('/').last;
          if (file.startsWith('wals')) entry.copySync('${target.path}/$file');
        }
        for (final entry in expectations.entries) {
          File('${target.path}/${entry.key}.json').writeAsStringSync(jsonEncode(entry.value));
        }
      }

      world = await IndexWorld.create(journal: true);
      WalFileManager.journalMaxRecordsForTesting = 100000;
      await world.boot();
      await work(0);
      await world.restart();
      await work(1);
      await world.shutdown();
      // A journal still holds the last saves: a build without it sees the last checkpoint.
      final entries = (jsonDecode(await world.snapshot.readAsString()) as Map)['wals'] as List;
      export('journal_left', {
        'expected_with_journal': world.acked,
        'expected_snapshot_only': [for (final row in entries) canonicalRow(row)],
      });
      // After the rollback save.
      world.journal = false;
      await world.boot();
      await world.touch(world.allRows.first);
      await world.shutdown();
      export('folded', {'expected': world.acked});
    }, skip: Platform.environment['OMI_WAL_INDEX_EXPORT'] == null);
  });

  group('random runs', () {
    const journalPoints = [
      'request',
      'append_written',
      'append',
      'append_done',
      'checkpoint_write',
      'checkpoint_tmp',
      'checkpoint_renamed',
      'journal_write',
      'journal_tmp',
      'journal_renamed',
      'checkpoint_journal',
      'backup_write',
      'backup_tmp',
    ];
    const snapshotPoints = ['request', 'snapshot_write', 'snapshot_renamed'];

    /// One sequence. Every step is added to [log], so a failure can be read and replayed from its seed.
    Future<({int restarts, int crashes})> runSequence(int seed, int steps, List<String> log) async {
      final random = Random(seed);
      world = await IndexWorld.create(journal: random.nextBool());
      WalFileManager.journalMaxRecordsForTesting = const [3, 8, 100000][random.nextInt(3)];
      await world.boot();
      var restarts = 0, crashes = 0;
      Wal? pick(bool Function(Wal) test) {
        final rows = world.ledger.testWals.where(test).toList();
        return rows.isEmpty ? null : rows[random.nextInt(rows.length)];
      }

      /// After a kill: disk is before-or-after, the next process loads it.
      Future<void> afterKill(List<String> before, List<String> after, String what) async {
        crashes++;
        await world.abandon();
        await world.expectBeforeOrAfter(before, after, reason: 'seed $seed: $what:');
        final onDisk = (await world.load()).rows;
        final orphans = world.audioFiles().difference(onDisk.map(rowName).toSet());
        expect(orphans.length, lessThanOrEqualTo(1), reason: 'seed $seed: $what');
        for (final name in orphans) {
          File('${world.dir.path}/$name').deleteSync();
        }
        await world.boot(expected: onDisk, reason: 'seed $seed: restart after $what');
        restarts++;
      }

      for (var step = 0; step < steps; step++) {
        final roll = random.nextInt(100);
        if (roll < 22) {
          log.add('add');
          await world.addFile(session: 'rec-${random.nextInt(4)}');
        } else if (roll < 28) {
          log.add('record');
          await world.record();
        } else if (roll < 36) {
          log.add('stamp');
          await world.stampConversation('conv-$step', session: 'rec-${random.nextInt(4)}');
        } else if (roll < 48) {
          log.add('upload');
          await world.uploadPass();
        } else if (roll < 58) {
          log.add('confirm');
          await world.confirmPass();
        } else if (roll < 66) {
          log.add('touch');
          final wal = pick((_) => true);
          if (wal != null) await world.touch(wal);
        } else if (roll < 70) {
          log.add('synced');
          final wal = pick((wal) => wal.status == WalStatus.miss);
          if (wal != null) await world.markSynced(wal);
        } else if (roll < 75) {
          log.add('retention');
          await world.retention();
        } else if (roll < 78) {
          log.add('end');
          world.ledger
              .onFrameCaptured(WalFrame(payload: [7, step % 200], syncKey: FrameSyncKey.fromIndex(5000 + step)));
          await world.end('conv-end-$step');
        } else if (roll < 85) {
          world.journal = !world.journal;
          log.add('journal=${world.journal}');
        } else if (roll < 93 || world.killSwitch) {
          await world.shutdown();
          if (random.nextInt(5) == 0) world.killSwitch = !world.killSwitch;
          if (random.nextInt(3) == 0) world.journal = !world.journal;
          log.add('restart(journal=${world.journal},kill=${world.killSwitch})');
          await world.boot(reason: 'seed $seed step $step: restart');
          restarts++;
        } else {
          // A process that is killed at a chosen step of its first, second or third save.
          await world.shutdown();
          if (random.nextInt(3) == 0) world.journal = !world.journal;
          final points = world.journal ? journalPoints : snapshotPoints;
          final fault = 'crash:${points[random.nextInt(points.length)]}#${1 + random.nextInt(3)}';
          log.add('kill($fault,journal=${world.journal})');
          world.arm(fault);
          await world.boot(reason: 'seed $seed step $step: start of the process to be killed');
          restarts++;
          var before = world.acked, after = world.acked;
          for (var i = 0; i < 6 && !world.workerDied; i++) {
            before = world.acked;
            try {
              final wal = pick((_) => true);
              if (i % 3 == 1 || wal == null) {
                await world.addFile(session: 'rec-${random.nextInt(4)}');
              } else {
                await world.touch(wal);
              }
            } catch (_) {
              // The save in hand when the worker died.
            }
            after = world.memoryRows();
          }
          if (!world.workerDied) {
            // The step was not reached by these saves; the shutdown's own save may still reach it.
            before = world.acked;
            try {
              await world.shutdown();
            } catch (_) {}
            if (world.workerDied) {
              after = before;
              await afterKill(before, after, fault);
            } else {
              world.arm(null);
              await world.boot(reason: 'seed $seed step $step: restart after an unreached $fault');
              restarts++;
            }
          } else {
            await afterKill(before, after, fault);
          }
          world.arm(null);
        }
        if (random.nextInt(4) == 0) {
          await world.checkDisk();
          world.checkLedger();
        }
      }
      await world.checkDisk();
      await world.restart();
      world.journal = false;
      await world.addFile();
      await world.checkDisk();
      await world.restart();
      return (restarts: restarts + 2, crashes: crashes);
    }

    test('seeded sequences of every operation, with restarts, kills and switches', () async {
      final environment = Platform.environment;
      final count = int.parse(environment['OMI_WAL_INDEX_SEEDS'] ?? '6');
      final steps = int.parse(environment['OMI_WAL_INDEX_STEPS'] ?? '60');
      final first = int.parse(environment['OMI_WAL_INDEX_FIRST_SEED'] ?? '1');
      var restarts = 0, crashes = 0;
      for (var seed = first; seed < first + count; seed++) {
        final log = <String>[];
        try {
          final result = await runSequence(seed, steps, log);
          restarts += result.restarts;
          crashes += result.crashes;
        } catch (_) {
          // ignore: avoid_print
          print('FAILED seed $seed at step ${log.length}: ${log.join(' ')}\n'
              'replay: OMI_WAL_INDEX_FIRST_SEED=$seed OMI_WAL_INDEX_SEEDS=1 OMI_WAL_INDEX_STEPS=$steps '
              'flutter test test/harness/wal_index --plain-name "seeded sequences"');
          rethrow;
        } finally {
          await world.dispose();
        }
      }
      // ignore: avoid_print
      print('random sequences passed: $count of $count (seeds $first to ${first + count - 1}, $steps steps each, '
          '$restarts restarts checked, $crashes kills)');
    }, timeout: const Timeout(Duration(hours: 2)));
  });

  group('scale', () {
    test('an index the size of a phone in use: load, journal saves, checkpoints, restart, rollback', () async {
      final count = int.parse(Platform.environment['OMI_WAL_INDEX_SCALE_ROWS'] ?? '4000');
      world = await IndexWorld.create(journal: true);
      WalFileManager.journalMaxRecordsForTesting = 25;
      final rows = List.generate(count, bigRow);
      await world.snapshot.writeAsString(jsonEncode({'version': 1, 'timestamp': 1, 'wals': rows}));
      final megabytes = (await world.snapshot.length()) / 1e6;
      final watch = Stopwatch()..start();
      for (final row in rows) {
        File('${world.dir.path}/${row['file_path']}').writeAsBytesSync(const [1]);
      }
      await world.boot(expected: [for (final row in rows) canonicalRow(row)]);
      final booted = watch.elapsedMilliseconds;
      final random = Random(42);
      world.trackAcked = false;
      for (var i = 0; i < 80; i++) {
        if (i % 4 == 0) {
          await world.addFile();
        } else {
          await world.touch(world.ledger.testWals[random.nextInt(count)]);
        }
      }
      world.trackAcked = true;
      world.acked = world.memoryRows();
      await world.checkDisk();
      await world.restart();
      await world.touch(world.ledger.testWals[random.nextInt(count)]);
      world.journal = false;
      await world.touch(world.ledger.testWals[random.nextInt(count)]);
      await world.checkDisk();
      await world.restart();
      expect(world.allRows, hasLength(count + 20));

      num median(String kind, String field) {
        final values = [
          for (final write in world.writes)
            if (write['kind'] == kind) write[field] as num
        ]..sort();
        return values.isEmpty ? -1 : values[values.length ~/ 2];
      }

      final kinds = <String, int>{};
      for (final write in world.writes) {
        kinds.update(write['kind'] as String, (n) => n + 1, ifAbsent: () => 1);
      }
      expect(kinds['checkpoint'], greaterThanOrEqualTo(3), reason: 'the record cap was crossed more than once');
      // ignore: avoid_print
      print('scale: $count rows, ${megabytes.toStringAsFixed(1)} MB; first start $booted ms; writes $kinds; '
          'median append ${median('append', 'write_ms')} ms / ${median('append', 'bytes')} bytes; '
          'median checkpoint ${median('checkpoint', 'write_ms')} ms; whole-file save ${median('snapshot', 'write_ms')} ms; '
          'whole test ${watch.elapsedMilliseconds} ms');
    }, timeout: const Timeout(Duration(minutes: 10)));
  });
}
