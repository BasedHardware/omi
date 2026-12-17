import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/batch_ring_proof.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/wal.dart';

const _context = BatchLiveContext('pendant', 42, 1, 'live-session');
const _fps = 100; // BleAudioCodec.opus

String _sha(List<int> bytes) => sha256.convert(bytes).toString();

void main() {
  late Directory directory;
  late List<Wal> published;
  late List<Wal> failedPublications;
  late List<(String, int?, int?)> reads;
  late MobileBatchBuffer buffer;
  late int ordinal;
  Object? publishError;
  bool Function(int? start, int? end)? failRead;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('mobile_batch_seal_dedupe_');
    published = [];
    failedPublications = [];
    reads = [];
    ordinal = 1000;
    publishError = null;
    failRead = null;
    buffer = MobileBatchBuffer(
      directory: directory,
      publish: (wal) async {
        if (publishError != null) throw publishError!;
        published.add(wal);
      },
      onPublishFailed: failedPublications.add,
      openRead: (file, [start, end]) {
        reads.add((file.path, start, end));
        if (failRead?.call(start, end) ?? false) return Stream.error(const FileSystemException('injected read'));
        return file.openRead(start, end);
      },
    );
  });
  tearDown(() async => directory.delete(recursive: true));

  // Distinct, variable-length payloads so every prefix has its own digest.
  List<int> payload(int i) => List<int>.generate(20 + i % 13, (k) => (i * 31 + k) & 0xff);

  bool append(int i, {bool live = true}) => buffer.append(payload(i),
      uid: 'owner',
      codec: BleAudioCodec.opus,
      now: DateTime.utc(2026, 12, 16).add(Duration(milliseconds: 10 * i)),
      recordingSessionId: 'rec',
      liveContext: live ? _context : null,
      observeLiveOrdinal: live ? () => ordinal++ : null);

  File audioOf(String journalPath) => File(journalPath.substring(0, journalPath.length - '.batch-journal'.length));
  List<File> journals() =>
      directory.listSync().whereType<File>().where((f) => f.path.endsWith('.batch-journal')).toList();

  test('a 60 s seal on the checkpointed boundary reuses its digest with zero file reads', () async {
    for (var i = 0; i < 6000 - 1; i++) {
      expect(append(i), isTrue);
      if ((i + 1) % _fps == 0) {
        // Each second's checkpoint names the digest of a full reread of its prefix.
        await buffer.pending;
        final journal = journals().single;
        final metadata = jsonDecode(journal.readAsStringSync()) as Map<String, dynamic>;
        final prefix = metadata['storage_total_bytes'] as int;
        final bytes = audioOf(journal.path).readAsBytesSync();
        expect(metadata['file_sha256'], _sha(bytes.sublist(0, prefix)));
        expect(metadata['total_frames'], i + 1);
        expect(metadata['live_ordinal_start'], 1000);
        expect(metadata['live_ordinal_end'], 1000 + i + 1);
      }
    }
    await buffer.pending;
    expect(reads.length, 59);
    expect(reads.every((r) => r.$2 == 0 && r.$3 != null), isTrue);

    // Frame 6,000 is both the last one-second checkpoint and the 60 s cap.
    expect(append(5999), isTrue);
    await buffer.pending;
    expect(reads.length, 60, reason: 'the boundary checkpoint reads once; the seal reads nothing');

    final wal = published.single;
    final bytes = File('${directory.path}/${wal.filePath}').readAsBytesSync();
    expect(wal.fileSha256, _sha(bytes));
    expect(wal.storageTotalBytes, bytes.length);
    expect(wal.totalFrames, 6000);
    expect((wal.liveOrdinalStart, wal.liveOrdinalEnd, wal.liveRingId), (1000, 7000, 42));
    expect(journals(), isEmpty);
  });

  test('End at 59.9 s checkpoints the new prefix once and publishes its full-reread digest', () async {
    for (var i = 0; i < 5990; i++) {
      expect(append(i), isTrue);
    }
    await buffer.pending;
    expect(reads.length, 59);
    buffer.seal();
    await buffer.pending;
    expect(reads.length, 60);
    expect(reads.last.$3, published.single.storageTotalBytes);
    final wal = published.single;
    expect(wal.fileSha256, _sha(File('${directory.path}/${wal.filePath}').readAsBytesSync()));
    expect((wal.totalFrames, wal.liveOrdinalStart, wal.liveOrdinalEnd), (5990, 1000, 6990));
  });

  test('without a live ring context the seal still rereads the whole file', () async {
    for (var i = 0; i < 6000; i++) {
      expect(append(i, live: false), isTrue);
    }
    await buffer.pending;
    expect(reads, [(File('${directory.path}/${published.single.filePath}').path, null, null)]);
    final wal = published.single;
    expect(wal.fileSha256, _sha(File('${directory.path}/${wal.filePath}').readAsBytesSync()));
  });

  test('a failed boundary checkpoint falls back to a full reread, as before', () async {
    for (var i = 0; i < 5999; i++) {
      expect(append(i), isTrue);
    }
    await buffer.pending;
    failRead = (start, end) => end != null; // the next prefix checkpoint fails
    expect(append(5999), isTrue);
    await buffer.pending;
    expect(buffer.failed, isTrue);
    // Boundary checkpoint failed; the seal checkpoint retries and fails; publish rereads the file.
    expect(reads.length, 62);
    expect((reads.last.$2, reads.last.$3), (null, null));
    final wal = published.single;
    expect(wal.fileSha256, _sha(File('${directory.path}/${wal.filePath}').readAsBytesSync()));
  });

  test('a failed publication keeps the journal, and recover() replays the same digest and ordinals', () async {
    publishError = const FileSystemException('index write failed');
    for (var i = 0; i < 6000; i++) {
      expect(append(i), isTrue);
    }
    await buffer.pending;
    expect(published, isEmpty);
    final sealed = failedPublications.single;
    expect(buffer.failed, isTrue);
    expect(reads.length, 60);

    final journal = journals().single;
    final metadata = jsonDecode(journal.readAsStringSync()) as Map<String, dynamic>;
    final bytes = audioOf(journal.path).readAsBytesSync();
    expect(metadata['file_sha256'], _sha(bytes));
    expect(metadata['file_sha256'], sealed.fileSha256);

    final recovered = (await MobileBatchBuffer.recover(directory, [])).single;
    expect(recovered.fileSha256, _sha(bytes));
    expect((recovered.totalFrames, recovered.storageTotalBytes), (6000, bytes.length));
    expect((recovered.liveOrdinalStart, recovered.liveOrdinalEnd, recovered.batchLiveSession),
        (sealed.liveOrdinalStart, sealed.liveOrdinalEnd, 'live-session'));
    expect((recovered.liveOrdinalStart, recovered.liveOrdinalEnd), (1000, 7000));
  });

  test('a torn tail after the last checkpoint is repaired and keeps the checkpointed ordinals', () async {
    for (var i = 0; i < 250; i++) {
      expect(append(i), isTrue);
    }
    await buffer.pending;
    final journal = journals().single;
    final audio = audioOf(journal.path);
    final whole = audio.readAsBytesSync();
    // A process kill mid-write: a length header that promises more than was written.
    audio.writeAsBytesSync([...whole, ...(ByteData(4)..setUint32(0, 100, Endian.little)).buffer.asUint8List(), 1, 2],
        mode: FileMode.writeOnly, flush: true);

    final recovered = (await MobileBatchBuffer.recover(directory, [])).single;
    expect(File('${audio.path}.torn').existsSync(), isTrue);
    expect(audio.readAsBytesSync(), whole);
    expect(recovered.fileSha256, _sha(whole));
    expect(recovered.totalFrames, 250);
    // The 2 s checkpoint proves 200 frames; the 50 after it are recovered without inferred ordinals.
    expect((recovered.liveOrdinalStart, recovered.liveOrdinalEnd), (1000, 1200));
  });

  test('a file truncated below its checkpointed prefix recovers its frames without ordinals', () async {
    for (var i = 0; i < 250; i++) {
      expect(append(i), isTrue);
    }
    await buffer.pending;
    final journal = journals().single;
    final audio = audioOf(journal.path);
    final whole = audio.readAsBytesSync();
    // Keep 150 whole frames and half of the next.
    var offset = 0;
    for (var frame = 0; frame < 150; frame++) {
      offset += 4 + ByteData.sublistView(whole).getUint32(offset, Endian.little);
    }
    audio.writeAsBytesSync(whole.sublist(0, offset + 10), mode: FileMode.writeOnly, flush: true);

    final recovered = (await MobileBatchBuffer.recover(directory, [])).single;
    expect(recovered.totalFrames, 150);
    expect(recovered.fileSha256, _sha(whole.sublist(0, offset)));
    expect((recovered.liveOrdinalStart, recovered.liveOrdinalEnd, recovered.batchLiveSession), (null, null, null));
  });
}
