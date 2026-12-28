import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:sqlite3/sqlite3.dart';

void main() {
  late Directory directory;
  late String path;
  setUp(() {
    directory = Directory.systemTemp.createTempSync('wal_conversations_');
    path = walSqlitePath(directory.path);
    final store = WalSqliteStore.open(path);
    try {
      final rows = [
        for (final (i, owner, text) in [(1, 'a', 'first'), (2, 'a', 'second'), (3, 'b', 'first'), (4, 'a', 'first')])
          Wal(
            timerStart: i,
            seconds: 60,
            codec: BleAudioCodec.opus,
            ownerUid: owner,
            storage: WalStorage.disk,
            status: WalStatus.miss,
            filePath: 'audio_$i.bin',
            onDeviceOnly: true,
            onDeviceConversation: {
              'id': 'same',
              'transcript_segments': [
                {'text': text},
              ],
            },
          ).toJson(),
      ];
      store.applyDelta(changed: [for (final row in rows) (row: row, original: null)]);
      for (final row in rows) {
        File('${directory.path}/${row["file_path"]}').writeAsStringSync('sample');
      }
    } finally {
      store.dispose();
    }
    addTearDown(() => directory.deleteSync(recursive: true));
  });
  List<Wal> load() => walSqliteReadSync(path, custody: false, warmTerminal: 200).value as List<Wal>;
  List<String> snapshot() {
    final db = sqlite3.open(path, mode: OpenMode.readOnly);
    try {
      return [for (final r in db.select('SELECT payload_json FROM wals ORDER BY seq')) r['payload_json'] as String];
    } finally {
      db.dispose();
    }
  }

  test('two offline loads retain each file, owner and revision, sharing only immutable text', () {
    final original = snapshot();
    for (var boot = 0; boot < 2; boot++) {
      final rows = load();
      expect(rows.map((r) => r.ownerUid), ['a', 'a', 'b', 'a']);
      expect(rows.map((r) => r.filePath), [for (var i = 1; i <= 4; i++) 'audio_$i.bin']);
      for (final r in rows) {
        expect(File('${directory.path}/${r.filePath}').readAsStringSync(), 'sample');
      }
      final lists = [for (final r in rows) r.onDeviceConversation!['transcript_segments'] as List];
      expect(lists.map((l) => l.single['text']), ['first', 'second', 'first', 'first']);
      expect(lists[0], same(lists[3]));
      expect(lists[0], isNot(same(lists[2])));
      expect(() => lists[0].clear(), throwsUnsupportedError);
      expect(() => lists[0].single['text'] = 'updated', throwsUnsupportedError);
      expect(snapshot(), original);
    }
  });
  test('retry-only save keeps the last conversation value like Dart JSON decoding', () {
    final payload = snapshot().first;
    final newer = {
      'id': 'new',
      'transcript_segments': [
        {'text': 'later'}
      ]
    };
    final raw = '${payload.substring(0, payload.length - 1)},"on_device_conversation":${jsonEncode(newer)}}';
    final db = sqlite3.open(path);
    db.execute('UPDATE wals SET payload_json=? WHERE timer_start=1', [raw]);
    db.dispose();
    final wal = load().first;
    final before = wal.toJson();
    wal.retryCount++;
    final store = WalSqliteStore.open(path);
    try {
      store.applyDelta(
          changed: [(row: wal.toJson(), original: before)], expectedGeneration: store.generation, rebased: false);
    } finally {
      store.dispose();
    }
    expect(jsonDecode(snapshot().first)['on_device_conversation'], newer);
    expect(load().first.onDeviceConversation, newer);
    expect(load().first.retryCount, wal.retryCount);
  });

  test('both passes bound pages by decoded text even below the row cap', () {
    final store = WalSqliteStore.openReader(path);
    addTearDown(store.dispose);
    for (final inventory in [true, false]) {
      final sizes = <int>[];
      store.visitRows(
        (row, text) {
          expect(row.containsKey('on_device_conversation'), isFalse);
          expect(text == null, inventory);
        },
        inventory: inventory,
        onPage: (_, bytes) => sizes.add(bytes),
        pageRows: 1,
      );
      expect(sizes, hasLength(4));
      final limit = sizes.reduce((a, b) => a > b ? a : b) * 2;
      final pages = <int>[];
      store.visitRows(
        (_, __) {},
        inventory: inventory,
        pageBytes: limit,
        onPage: (count, bytes) {
          expect(bytes, lessThanOrEqualTo(limit));
          pages.add(count);
        },
      );
      expect(pages, [2, 2]);
      final single = <int>[];
      store.visitRows((_, __) {}, inventory: inventory, pageBytes: 1, onPage: (n, _) => single.add(n));
      expect(single, [1, 1, 1, 1]);
    }
  });

  test('unreadable index never authorizes a partial file list', () async {
    final db = sqlite3.open(path);
    db.execute("UPDATE wals SET payload_json='{' WHERE timer_start=2");
    db.dispose();
    final original = snapshot();
    for (var boot = 0; boot < 2; boot++) {
      expect(load, throwsA(isA<FormatException>()));
      final scan = await captureRecordingCensus(
        documents: directory.path,
        phoneSeconds: 1700000000,
        memoryBuckets: {'active': []},
      );
      expect(scan.complete, isFalse);
      expect(snapshot(), original);
      for (var i = 1; i <= 4; i++) {
        expect(File('${directory.path}/audio_$i.bin').readAsStringSync(), 'sample');
      }
    }
  });
}
