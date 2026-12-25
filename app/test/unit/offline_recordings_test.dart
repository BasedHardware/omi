import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/conversations/offline_recordings.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';

const now = 1798000000;

Wal file(int ago, {int seconds = 10, WalStatus status = WalStatus.miss, String device = 'omi'}) => Wal(
    timerStart: now - ago,
    seconds: seconds,
    device: device,
    codec: BleAudioCodec.opus,
    status: status,
    storage: WalStorage.disk);

void main() {
  test('one four minute recording excludes overlaps and gaps, with independent interleaved devices', () {
    final other = file(5, device: 'other');
    final rows = [file(0), other, file(5), file(125, seconds: 120), file(245, seconds: 115), file(376)];
    final groups = groupOfflineRecordings(List.unmodifiable(rows), nowSeconds: now);
    expect(groups.map((r) => r.members.length), [4, 1, 1]);
    expect(groups.first.seconds, 250);
    expect(groups.first.startSeconds, now - 245);
    expect(groups[1].first, same(other));
    expect(groups.expand((g) => g.members), unorderedEquals(rows));
  });

  test('a swipe never spans owners, sessions, custody states, origins, or untrusted clocks', () {
    for (final change in <void Function(Wal)>[
      (w) => w.ownerUid = 'another',
      (w) => w.storage = WalStorage.sdcard,
      (w) => w.originalStorage = WalStorage.flashPage,
      (w) => w.recordingSessionId = 'session',
      (w) => w.conversationId = 'conversation',
      (w) => w.clockRun = 'run-2',
      (w) => w.status = WalStatus.uploaded,
      (w) => w.retryCount = 1,
      (w) => w.holdForUser = true,
      (w) => w.onDeviceOnly = true,
      (w) => w.isSyncing = true,
      (w) => w.noteRecordWait(nowSeconds: now, longestServerHint: false),
    ]) {
      final second = file(10);
      change(second);
      expect(groupOfflineRecordings([file(0), second], nowSeconds: now), hasLength(2));
    }
    expect(groupOfflineRecordings([file(now - 10), file(now)], nowSeconds: now), hasLength(2));
    final a = file(10)..conversationId = 'a';
    final b = file(20)..conversationId = 'b';
    expect(groupOfflineRecordings([a, b], nowSeconds: now), hasLength(2));
    final run1 = file(20)..clockRun = 'run-1';
    final run2 = file(10)..clockRun = 'run-2';
    expect(groupOfflineRecordings([run1, run2], nowSeconds: now), hasLength(2));
  });

  test('cache survives progress and follows in-place membership, lineage, duration and status changes', () {
    final a = file(20), b = file(10);
    final views = WalDerivedViews([a, b]);
    addTearDown(views.dispose);
    final cache = OfflineRecordingCache();
    List<OfflineRecording> read() {
      views.refresh();
      return cache.update(views.legacyPending, nowSeconds: now);
    }

    final first = read();
    final pending = views.pendingWork;
    expect(first.single.members, [b, a]);
    b.storageOffset = 100;
    b.syncSpeedKBps = 8;
    expect(read(), same(first));
    expect(views.pendingWork, same(pending));
    a.conversationId = 'live';
    expect(read(), hasLength(2));
    expect(cache.pendingCount, 1);
    expect(cache.section(RecordingSection.backups).single.first, a);
    b.conversationId = 'live';
    expect(read().single.seconds, 20);
    expect(cache.pendingCount, 0);
    b.seconds = 20;
    expect(read().single.seconds, 30);
    b.status = WalStatus.synced;
    expect(read().single.members, [a]);
    final synced = views.synced;
    b.seconds = 40;
    views.refresh();
    expect(views.synced, isNot(same(synced)));
  });

  test('100k fragments reuse their recording and section lists across progress notifications', () {
    final files = List.generate(100000, (i) => file(i * 10));
    final cache = OfflineRecordingCache();
    final rows = cache.update(files, nowSeconds: now);
    final phone = cache.section(RecordingSection.phone);
    expect(rows.single.seconds, 1000000);
    for (var i = 0; i < 100; i++) {
      files.first.storageOffset = i;
      expect(cache.update(files, nowSeconds: now + i), same(rows));
      expect(cache.section(RecordingSection.phone), same(phone));
    }
    expect(files.first.status, WalStatus.miss);
    expect(files.last.timerStart, now - 999990);
  });
}
