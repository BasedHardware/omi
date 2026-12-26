import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';

const _t0 = 1790000000;

Wal _wal(
  int start,
  int seconds, {
  WalStatus status = WalStatus.miss,
  WalStorage storage = WalStorage.disk,
  WalStorage? originalStorage,
  String device = 'pendant-a',
  int retryCount = 0,
}) =>
    Wal(
      timerStart: _t0 + start,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: status,
      storage: storage,
      originalStorage: originalStorage,
      device: device,
      retryCount: retryCount,
    );

List<Wal> _newestFirst(List<Wal> wals) => wals..sort((a, b) => b.timerStart.compareTo(a.timerStart));

void main() {
  test('back-to-back 75 s backup files read as one recording', () {
    // The screenshot in #20455's follow-up: 7:23, 7:24, 7:25, 7:26, 7:28.
    final wals = _newestFirst([for (var i = 0; i < 5; i++) _wal(i * 75, 75)]);

    final blocks = groupRecordingBlocks(wals);

    expect(blocks, hasLength(1));
    expect(blocks.single.wals, hasLength(5));
    expect(blocks.single.startSeconds, _t0);
    expect(blocks.single.seconds, 5 * 75);
  });

  test('3 minute device chunks join, and a pause longer than the gap splits', () {
    final wals = _newestFirst([
      _wal(0, 180, storage: WalStorage.sdcard),
      _wal(180, 180, storage: WalStorage.sdcard),
      _wal(360 + recordingBlockGapSeconds, 180, storage: WalStorage.sdcard),
      _wal(540 + recordingBlockGapSeconds + recordingBlockGapSeconds + 1, 180, storage: WalStorage.sdcard),
    ]);

    final blocks = groupRecordingBlocks(wals);

    expect([for (final b in blocks) b.wals.length], [1, 3]);
  });

  test('phone and device copies of the same recording interleave but group separately', () {
    // The same audio can exist on the phone and on the device, so newest-first
    // order alternates between the two places.
    final wals = _newestFirst([
      for (var i = 0; i < 2; i++) ...[
        _wal(i * 75, 75),
        _wal(i * 75, 75, storage: WalStorage.sdcard),
      ],
    ]);

    final blocks = groupRecordingBlocks(wals);

    expect(blocks, hasLength(2));
    expect([for (final b in blocks) b.wals.length], [2, 2]);
    expect(blocks.map((b) => b.wals.map((w) => w.storage).toSet().length), everyElement(1));
  });

  test('two devices recording at the same time interleave but group separately', () {
    final wals = _newestFirst([
      for (var i = 0; i < 3; i++) ...[
        _wal(i * 75, 75),
        _wal(i * 75 + 5, 75, device: 'pendant-b'),
      ],
    ]);

    final blocks = groupRecordingBlocks(wals);

    expect(blocks, hasLength(2));
    expect([for (final b in blocks) b.wals.first.device], ['pendant-b', 'pendant-a']);
    expect([for (final b in blocks) b.wals.length], [3, 3]);
  });

  test('a different device or the device copy of phone audio never merges', () {
    final wals = _newestFirst([
      _wal(0, 75),
      _wal(75, 75, device: 'pendant-b'),
      _wal(150, 75, storage: WalStorage.sdcard),
    ]);

    expect(groupRecordingBlocks(wals), hasLength(3));
  });

  test('a block shows its most serious piece', () {
    final wals = _newestFirst([
      _wal(0, 75, status: WalStatus.synced),
      _wal(75, 75, status: WalStatus.outsideRecoveryWindow),
      _wal(150, 75, status: WalStatus.miss, retryCount: walMaxAutoRetries),
      _wal(225, 75, status: WalStatus.uploaded),
    ]);

    final block = groupRecordingBlocks(wals).single;

    expect(block.state, WalSyncDisplayState.failed);
    expect(block.representative.timerStart, _t0 + 150);
  });

  test('gaps between grouped chunks are excluded from recording duration', () {
    // Three 5-second WALs at 08:00, 08:01, and 08:02 group as one recording
    // (gaps of 55 s <= 120 s) and must count 15 s of audio, not 2m 5s (125 s).
    final wals = _newestFirst([
      _wal(0, 5),
      _wal(60, 5),
      _wal(120, 5),
    ]);

    final blocks = groupRecordingBlocks(wals);

    expect(blocks, hasLength(1));
    expect(blocks.single.wals, hasLength(3));
    expect(blocks.single.startSeconds, _t0);
    expect(blocks.single.seconds, 15);
  });

  test('overlapping phone and device copies count once while gaps stay excluded', () {
    final wals = _newestFirst([
      _wal(0, 60, storage: WalStorage.sdcard),
      _wal(0, 60, storage: WalStorage.disk, originalStorage: WalStorage.sdcard),
      _wal(30, 60, storage: WalStorage.disk, originalStorage: WalStorage.sdcard),
      _wal(150, 30, storage: WalStorage.sdcard),
      _wal(150, 20, storage: WalStorage.disk, originalStorage: WalStorage.sdcard),
    ]);

    final blocks = groupRecordingBlocks(wals, joinDeviceCopies: true);

    expect(blocks, hasLength(1));
    expect(blocks.single.wals, hasLength(5));
    // [0, 90] union [150, 180] = 90 + 30 = 120 s (excludes the 60 s gap [90, 150]).
    expect(blocks.single.seconds, 120);
  });

  test('zero and negative chunk lengths do not inflate or turn duration negative', () {
    final emptyWals = _newestFirst([
      _wal(0, 0),
      _wal(60, -5),
    ]);
    expect(RecordingBlock(emptyWals).seconds, 0);

    final mixedWals = _newestFirst([
      _wal(0, 0),
      _wal(30, 10),
      _wal(90, -10),
      _wal(100, 15),
    ]);
    expect(RecordingBlock(mixedWals).seconds, 25);
  });

  group('stalled recording count', () {
    const account = (uid: 'owner-a', heldRevision: 0);
    int nowS() => DateTime.now().millisecondsSinceEpoch ~/ 1000;
    // Uploaded a day and more ago, never confirmed since: past its confirmation window.
    Wal upload(int offset, {int? uploadedAt}) => Wal(
          timerStart: _t0 + offset,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.uploaded,
          storage: WalStorage.disk,
          device: 'phone',
          uploadedAt: uploadedAt ?? _t0,
        );

    test('reuses the count across progress and invalidates on confirmation', () {
      final wals = [upload(3600), upload(0)];
      final views = WalDerivedViews(wals);
      addTearDown(views.dispose);
      var listed = 0;
      final count = stalledRecordingCount(() {
        listed++;
        return wals;
      });

      expect(count.of(views, account), 2);
      for (var i = 0; i < 20; i++) {
        // Byte progress, ETA and speed notify the views but change no row's state or freshness.
        wals.first.syncEtaSeconds = i;
        wals.first.syncSpeedKBps = i.toDouble();
        views.refresh();
        expect(count.of(views, account), 2);
      }
      expect(count.computes, 1);
      expect(listed, 1);

      // A server confirmation renews one upload: it is transcribing again, and the count follows.
      wals.first.jobPendingConfirmedAt = nowS();
      views.refresh();
      expect(count.of(views, account), 1);
      expect(count.computes, 2);
      wals.last.jobPendingConfirmedAt = nowS();
      views.refresh();
      expect(count.of(views, account), 0);
    });

    test('recounts once an upload passes its confirmation window', () async {
      // Expires two seconds from now (uploadedAt + 86401).
      final wals = [upload(0, uploadedAt: nowS() - 86399)];
      final views = WalDerivedViews(wals);
      addTearDown(views.dispose);
      final count = stalledRecordingCount(() => wals);
      expect(count.of(views, account), 0);
      expect(count.of(views, account), 0);
      expect(count.computes, 1);
      await Future<void>.delayed(const Duration(milliseconds: 2600));
      expect(count.of(views, account), 1);
      expect(count.computes, 2);
    });

    test('only a waiting manual hold for this owner yields to the uploaded part', () {
      final held = Wal(
        timerStart: _t0,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone',
        ownerUid: 'owner-a',
        filePath: 'held.bin',
        holdForUser: true,
      );
      final wals = [upload(60), held];
      final views = WalDerivedViews(wals);
      addTearDown(views.dispose);
      final count = stalledRecordingCount(() => wals);
      int waiting() {
        views.refresh();
        return count.of(views, (uid: 'owner-a', heldRevision: views.heldRevision));
      }

      expect(waiting(), 1);
      held.holdForUser = false;
      expect(waiting(), 0, reason: 'real pending work outranks the stalled upload');
      held.holdForUser = true;
      expect(waiting(), 1);
      held.retryCount = walMaxAutoRetries;
      expect(waiting(), 0, reason: 'a failure keeps its own action');
      held.retryCount = 1;
      wals.first.uploadedAt = nowS();
      expect(waiting(), 0, reason: 'a fresh upload is transcribing');
    });

    test('groups the visible list before counting, as the list does', () {
      final fresh = nowS();
      int countOf(List<Wal> wals) {
        final v = WalDerivedViews(wals);
        addTearDown(v.dispose);
        return stalledRecordingCount(() => wals).of(v, account);
      }

      // Five consecutive files with only the endpoints stale: the list shows one transcribing recording.
      expect(
          countOf([
            upload(240),
            upload(180, uploadedAt: fresh),
            upload(120, uploadedAt: fresh),
            upload(60, uploadedAt: fresh),
            upload(0),
          ]),
          0);
      // Stale newest file, fresh older file: one transcribing recording.
      expect(countOf([upload(60), upload(0, uploadedAt: fresh)]), 0);
      // Fresh newest file, stale older file: still one transcribing recording.
      expect(countOf([upload(60, uploadedAt: fresh), upload(0)]), 0);
      // Two separate stalled recordings.
      expect(countOf([upload(3600), upload(0)]), 2);
      // One stalled recording beside a fresh one.
      expect(countOf([upload(3600, uploadedAt: fresh), upload(0)]), 1);
      // A failed piece outranks the stalled upload in its recording.
      expect(
          countOf([
            upload(60),
            Wal(
                timerStart: _t0,
                codec: BleAudioCodec.opus,
                seconds: 60,
                status: WalStatus.miss,
                storage: WalStorage.disk,
                device: 'phone',
                retryCount: walMaxAutoRetries),
          ]),
          0);
    });
  });
}
