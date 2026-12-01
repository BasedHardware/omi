import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/phone_mic_source.dart';
import 'package:omi/services/experiments/wal_source_positions.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_ring_position.dart';

void main() {
  tearDown(() => WalSourcePositions.readFlag = null);

  test('drain retains empty record geometry on index reload and rollback omits it', () {
    final wal = Wal(
        codec: BleAudioCodec.opus,
        timerStart: 10,
        seconds: 1,
        totalFrames: 3,
        device: 'fixture',
        fileSha256: 'a' * 64,
        downloadRingId: 12,
        downloadSeqStart: 7,
        downloadSeqEnd: 10,
        ringPosition: WalRingPosition(12, 7, 0, [0, 2, 1]));
    final restored = Wal.fromJson(wal.toJson());
    final files = [File('a.bin')];
    final wire = captureEvidenceUploadHeader([restored], files)!;
    final claim = jsonDecode(wire)['files'].single;
    expect(claim['position'], {
      'device': ringDeviceKey('fixture'),
      'kind': 'drain',
      'ring': '12',
      'seq': 7,
      'offset': 0,
      'counts': [0, 2, 1],
      'sha256': 'a' * 64,
      'samples_per_frame': 160
    });
    expect(claim['capture_root'], isNull);
    expect(captureEvidenceUploadHeader([restored], files), wire);
    WalSourcePositions.readFlag = (_) => true;
    expect(captureEvidenceUploadHeader([restored], files), isNull);
    expect(restored.ringPosition!.counts, [0, 2, 1]);
    final old = Wal.fromJson(wal.toJson()..remove('ring_position'));
    WalSourcePositions.readFlag = (_) => false;
    expect(captureEvidenceUploadHeader([old], files), isNull);
  });

  test('complete bounded marks prove even a WAL starting inside a record', () {
    final marks = RingSourceMarks();
    for (var i = 0; i < 4; i++) {
      expect(
          marks.frame('device', 8, i, 'root', 2, i + 10, 200, owner: 'account', recordingSession: 'session'), isNull);
    }
    expect(marks.forWal('root', 2, 11, 3, 8), isNull); // suppressed
    marks.bracket(20, 22, 0, 4);
    final witness = marks.frame('device', 8, 4, 'root', 2, 14, 200, owner: 'account', recordingSession: 'session');
    expect(witness!['counts'], [2, 2]);
    expect(marks.recordingForDrain(20, [2, 2], 'account'), 'session');
    expect(marks.recordingForDrain(20, [2, 2], 'other'), isNull);
    expect(marks.recordingForDrain(20, [1, 2], 'account'), isNull);
    final slice = marks.forWal('root', 2, 11, 3, 8)!;
    expect([
      slice.seq,
      slice.offset,
      slice.counts
    ], [
      20,
      1,
      [2, 2]
    ]);
    expect(marks.forWal('root', 2, 11, 4, 8), isNull);
    marks.frame('device', 8, 6, 'root', 2, 16, 200);
    expect(marks.forWal('root', 2, 11, 3, 8), isNull);
  });

  test('ambiguous internal boundaries and skipped source frames have no position', () {
    final marks = RingSourceMarks();
    for (var i = 0; i < 3; i++) {
      marks.frame('d', 8, i, 'r', 1, i, 200);
    }
    marks.bracket(1, 3, 0, 3); // either [1,2] or [2,1]
    expect(marks.frame('d', 8, 3, 'r', 1, 3, 10), isNull);
    expect(marks.forWal('r', 1, 0, 3, 8), isNull);
  });

  test('mic counts samples across callbacks and excludes a padded terminal frame', () {
    final mic = PhoneMicSource();
    expect(mic.processBytes([1]), isEmpty);
    final frames = mic.processBytes(List.filled(640, 0));
    expect(frames.map((f) => f.micSampleStart), [0, 160]);
    expect(frames.first.micEpoch, frames.last.micEpoch);
    mic.noteDiscontinuity();
    final resumed = mic.processBytes(List.filled(640, 0));
    expect(resumed.first.micSampleStart, isNull);
    expect(resumed.last.micSampleStart, 0);
    expect(resumed.last.micEpoch, isNot(frames.first.micEpoch));
    expect(mic.flush().single.micSampleStart, isNull);
    expect(PhoneMicSource().processBytes(List.filled(320, 0)).single.micEpoch, isNot(frames.first.micEpoch));
    WalSourcePositions.readFlag = (_) => true;
    expect(mic.processBytes(List.filled(320, 0)).single.micSampleStart, isNull);
  });
}
