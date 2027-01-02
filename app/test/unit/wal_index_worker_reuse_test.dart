// The index worker copies unchanged rows from its own previous main by byte offset.
// Every save must stay byte-identical to jsonEncode, and foreign bytes are never reused.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_index_worker.dart';

Map<String, dynamic> _row(int start, {String device = 'phone'}) => Wal(
        timerStart: start,
        codec: BleAudioCodec.opus,
        seconds: 30,
        storage: WalStorage.disk,
        device: device,
        filePath: 'audio_$start.bin')
    .toJson();

// This value travels with its row into the worker isolate. jsonEncode invokes
// toJson there, so even a byte-identical redundant encode fails the save.
class _EncodeOnce {
  bool _encoded = false;

  String toJson() {
    if (_encoded) throw StateError('unchanged WAL row encoded again');
    _encoded = true;
    return 'encoded';
  }
}

void main() {
  late Directory directory;
  late String path;
  setUp(() async {
    directory = await Directory.systemTemp.createTemp('wal_index_worker_reuse');
    path = '${directory.path}/wals.json';
  });
  tearDown(() => directory.delete(recursive: true));

  String expected(Map<int, Map<String, dynamic>> rows, Object? timestamp) => jsonEncode({
        'version': 1,
        'timestamp': timestamp,
        'wals': [for (final token in rows.keys.toList()..sort()) rows[token]],
      });

  Future<void> expectByteIdentical(Map<int, Map<String, dynamic>> rows) async {
    final written = await File(path).readAsString();
    final timestamp = (jsonDecode(written) as Map<String, dynamic>)['timestamp'];
    expect(written, expected(rows, timestamp));
  }

  test('repeated saves reuse unchanged rows and stay byte-identical, with multi-byte text', () async {
    final worker = await WalIndexWorker.start(path);
    addTearDown(worker.close);
    final rows = <int, Map<String, dynamic>>{
      for (var i = 0; i < 20; i++) i: _row(1000 + i, device: i.isEven ? 'phone' : 'téléphone 🎙️ $i'),
    };
    await worker.apply(Map.of(rows), const []);
    await expectByteIdentical(rows);

    // Change rows before, between and after multi-byte rows; remove one; insert one.
    final changed = {3: _row(5003, device: 'ß'), 10: _row(5010), 19: _row(5019, device: '日本語')};
    rows.addAll(changed);
    rows.remove(7);
    await worker.apply(changed, const [7]);
    await expectByteIdentical(rows);

    final inserted = {25: _row(6025, device: '🎧')};
    rows.addAll(inserted);
    await worker.apply(inserted, const []);
    await expectByteIdentical(rows);

    await worker.apply(const {}, const []);
    await expectByteIdentical(rows);
  });

  test('a one-row change never re-encodes unchanged rows from the owned snapshot', () async {
    final worker = await WalIndexWorker.start(path);
    addTearDown(worker.close);
    await worker.apply({
      for (var i = 0; i < 8; i++) i: {..._row(1000 + i), 'probe': _EncodeOnce()},
    }, const []);

    await worker.apply({3: _row(5003)}, const []);
    final saved = jsonDecode(await File(path).readAsString())['wals'] as List;
    expect(saved[3]['timer_start'], 5003);
    expect(saved.where((row) => row['probe'] == 'encoded'), hasLength(7));
  });

  test('a same-length foreign edit to main is never reused as this worker\'s rows', () async {
    final worker = await WalIndexWorker.start(path);
    addTearDown(worker.close);
    final rows = <int, Map<String, dynamic>>{0: _row(1000, device: 'aaaa'), 1: _row(2000, device: 'bbbb')};
    await worker.apply(Map.of(rows), const []);

    // Another writer swaps a value without changing the length: valid JSON, same size.
    final original = await File(path).readAsString();
    final foreign = original.replaceFirst('"aaaa"', '"zzzz"');
    expect(foreign.length, original.length);
    await File(path).writeAsString(foreign);

    final changed = {1: _row(2000, device: 'cccc')};
    rows.addAll(changed);
    await worker.apply(changed, const []);
    await expectByteIdentical(rows);
    expect(await File(path).readAsString(), isNot(contains('zzzz')));
    expect(await File('${directory.path}/wals_backup.json').readAsString(), foreign,
        reason: 'a valid foreign main is still validated and backed up, as before');
  });

  test('a failed write falls back to a full encode on the next save', () async {
    final worker = await WalIndexWorker.start(path);
    addTearDown(worker.close);
    final rows = <int, Map<String, dynamic>>{0: _row(1000), 1: _row(2000)};
    await worker.apply(Map.of(rows), const []);

    // Block the rename target so the next write fails, then restore it.
    await File(path).delete();
    await Directory(path).create();
    final changed = {0: _row(3000)};
    rows.addAll(changed);
    await expectLater(worker.apply(changed, const []), throwsA(isA<FileSystemException>()));
    await Directory(path).delete();

    await worker.apply(const {}, const []);
    await expectByteIdentical(rows);
  });
}
