import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/audio_backlog.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/pages/settings/device/device_catching_up_card.dart';

Wal _row(int start, WalStatus status, {WalStorage storage = WalStorage.disk}) =>
    Wal(timerStart: start, codec: BleAudioCodec.opus, seconds: 30, status: status, storage: storage);

void main() {
  test('only queued and sending original audio headlines, even during a backup upload', () {
    final queued = _row(10, WalStatus.miss);
    final sending = _row(11, WalStatus.miss)
      ..isSyncing = true
      ..beginSending(const CustodyRow(CustodyState.sending));
    final saved = _row(12, WalStatus.miss)..conversationId = 'saved';
    final backup = _row(13, WalStatus.miss)
      ..conversationId = 'backup'
      ..onDeviceOnly = true;
    final waiting = _row(14, WalStatus.miss)
      ..conversationId = 'waiting'
      ..noteRecordWait(nowSeconds: 1, longestServerHint: false, retryAt: 10);
    final views = WalDerivedViews([queued, sending, saved, backup, waiting]);
    addTearDown(views.dispose);
    expect(views.audioBacklog.phoneSeconds, 60);
    expect(views.audioBacklog.checkingSeconds, 30);
    final before = views.recordingRevision;
    saved
      ..isSyncing = true
      ..beginSending(const CustodyRow(CustodyState.sending));
    waiting.noteRecordWait(nowSeconds: 2, longestServerHint: false, retryAt: 20);
    views.refresh();
    expect(views.recordingRevision, before + 2);
    expect(views.audioBacklog.phoneSeconds, 60);
    expect(views.audioBacklog.checkingSeconds, 30);
  });

  test('Stage 2 ring freshness, saved ranges, virtual rows and device-specific gate', () {
    final source = _row(1700000000, WalStatus.miss, storage: WalStorage.sdcard)..fileNum = -1;
    final copy = _row(1700000000, WalStatus.miss)
      ..filePath = 'download.bin'
      ..downloadRingId = 7
      ..originalStorage = WalStorage.sdcard
      ..downloadSeqStart = 10
      ..downloadSeqEnd = 70;
    AudioBacklog backlog(int now) => AudioBacklog.fromWals([source, copy],
        now: now,
        ringDevice: source.device,
        observation: (
          device: source.device,
          ringId: 7,
          start: 10,
          end: 110,
          observedAt: 100,
          usedBytes: 44400,
          secondsPerRecord: 0.5
        ));
    expect(backlog(101).totalSeconds, 50);
    expect(backlog(101).deviceRecordings('other'), 0);
    expect(backlog(101).deviceRecordings(source.device), 1);
    copy.downloadSeqEnd = 110;
    expect(backlog(101).deviceRecordings(source.device), 0);
    expect(backlog(101).phoneSeconds, 30);
    expect(backlog(220).totalSeconds, isNull);
    expect(backlog(220).pendantUsedBytes, 44400);
    expect(backlog(220).isSynced, isFalse);
    expect(backlog(220).deviceRecordings(source.device), 1);
  });

  test('Stage 2 cleanup requires confirmed evidence for the current file digest', () {
    final row = _row(1700000000, WalStatus.synced)
      ..syncedAt = 1700000100
      ..audioEvidence = WalAudioEvidence.serverAudio
      ..custodyDigest = 'a' * 64
      ..fileSha256 = 'b' * 64;
    expect(row.needsAudioProofForCleanup, isTrue);
    row.fileSha256 = row.custodyDigest;
    expect(row.needsAudioProofForCleanup, isFalse);
    row.syncedAt = 0;
    expect(row.needsAudioProofForCleanup, isTrue);
    row.syncedAt = 1700000100;
    row.status = WalStatus.miss;
    expect(row.needsAudioProofForCleanup, isTrue);
  });

  test('Stage 2 loading, stale bytes and zero-length pending rows never report synced', () {
    AudioBacklog project({bool loading = false, int? used}) =>
        AudioBacklog.fromWals([], now: 1, isLoading: loading, pendantUsedBytes: used);
    expect(project(loading: true).totalSeconds, isNull);
    expect(project(used: 410000000).isSynced, isFalse);
    expect(project().isSynced, isTrue);
    final wal = _row(1, WalStatus.miss)..seconds = 0;
    expect(AudioBacklog.fromWals([wal], now: 1).isSynced, isFalse);
  });

  test('ring receipts neither appear in Sync nor hide pending device audio with the same id', () {
    final device = _row(1700000000, WalStatus.miss, storage: WalStorage.sdcard);
    final marker = _row(device.timerStart, WalStatus.synced)
      ..seconds = 0
      ..filePath = '/old/documents/custody_empty_test.ring-empty';
    expect(marker.id, device.id);
    final views = WalDerivedViews([device, marker]);
    addTearDown(views.dispose);
    void check() {
      expect(views.synced, isEmpty);
      expect(views.missing, [device]);
      expect(views.legacyPending, [device]);
      expect(views.pendingWork, [device]);
      expect(pendingWorkRows([device, marker]), [device]);
      expect(pendingSyncRows([device, marker]), [device]);
    }

    check();
    views.sync([device]);
    marker.status = WalStatus.miss;
    views.sync([device, marker]);
    check();
    views.sync([marker, device]);
    check();
  });

  test('legacy pending lists and counts only the phone copy of an uploaded device twin', () {
    final device = _row(1700000000, WalStatus.miss, storage: WalStorage.sdcard);
    final phone = _row(1700000000, WalStatus.uploaded)..originalStorage = WalStorage.sdcard;
    final views = WalDerivedViews([device]);
    addTearDown(views.dispose);
    expect(views.legacyPending, [device]);

    views.sync([device, phone]);
    expect(views.legacyPendingCount, 1);
    final pending = views.legacyPending;
    expect(pending, [phone]);
    expect(views.legacyPending, same(pending));

    phone.serverHeld = true;
    views.refresh();
    expect(views.legacyPendingCount, 0);
    expect(views.legacyPending, isEmpty);
    expect(views.synced, [phone]);
  });

  test('legacy pending hides device twins of synced phone rows until those rows disappear', () {
    final device = _row(1700000000, WalStatus.miss, storage: WalStorage.flashPage);
    final phone = _row(1700000000, WalStatus.synced);
    final views = WalDerivedViews([device, phone]);
    addTearDown(views.dispose);
    expect(views.legacyPendingCount, 0);
    expect(views.legacyPending, isEmpty);

    views.sync([device]);
    expect(views.legacyPendingCount, 1);
    expect(views.legacyPending, [device]);
  });

  test('all pending surfaces expire uploaded handles and fold device twins', () {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final stale = _row(now - 40 * 86400, WalStatus.uploaded)..uploadedAt = now - 90000;
    final phone = _row(now - 60, WalStatus.uploaded)..uploadedAt = now;
    final twin = _row(now - 60, WalStatus.miss, storage: WalStorage.sdcard);
    final rows = [stale, phone, twin];
    final views = WalDerivedViews(rows);
    addTearDown(views.dispose);
    expect(views.pendingWork, catchUpStaleHandleOff ? [phone, stale] : [phone]);
    final amounts = SyncPipelineAmounts.of(rows);
    expect(amounts.processingSeconds, catchUpStaleHandleOff ? 60 : 30);
    expect(amounts.onDeviceSeconds, 0);
    expect(views.audioBacklog.totalSeconds, 0);
    expect(views.audioBacklog.checkingSeconds, 60);
    expect(
        deviceCatchUpLocal(views.pendingWork, alreadyCollapsed: true, backlog: views.audioBacklog).pendingSeconds, 0);
    expect(stale.status, WalStatus.uploaded);
    expect(walDeletionAllowed(stale), isFalse);
  });

  test('server-only work never inflates the card WAL amount', () {
    final local = deviceCatchUpLocal([_row(1700000000, WalStatus.miss)]);
    const server = PendingWorkItem(
        id: 'synthetic', kind: 'conversation', state: 'transcribing', conversationIds: [], durationSeconds: 7200);
    DeviceCatchUpSummary? card(DeviceCatchUpLocal local) => DeviceCatchUpSummary.from(
        local: local, serverProcessing: false, status: '', pending: [server], conversations: [], processing: []);
    expect(card(local)!.seconds, local.pendingSeconds);
    expect(card(deviceCatchUpLocal([]))!.seconds, 7200);
  });

  test('a mounted consumer is notified at expiry and dispose cancels the next deadline', () {
    fakeAsync((time) {
      final clock = time.getClock(DateTime(2026, 11, 17, 12));
      final now = clock.now().millisecondsSinceEpoch ~/ 1000;
      var notifications = 0;
      final wal = _row(now - 40 * 86400, WalStatus.uploaded)..uploadedAt = now - 86400;
      final views = WalDerivedViews([wal], clock: clock.now, onPendingWorkExpired: () => notifications++);
      expect(views.pendingWork, [wal]);
      time.elapse(const Duration(seconds: 1));
      expect(notifications, catchUpStaleHandleOff ? 0 : 1);
      expect(views.pendingWork, catchUpStaleHandleOff ? [wal] : isEmpty);
      wal.jobPendingConfirmedAt = now + 1;
      views.refresh();
      expect(views.pendingWork, [wal]);
      views.dispose();
      time.elapse(const Duration(minutes: 10));
      expect(notifications, catchUpStaleHandleOff ? 0 : 1);
      expect(wal.status, WalStatus.uploaded);
    });
  });

  test('removing a WAL snapshot row clears cached stalled work and cancels its deadline', () {
    fakeAsync((time) {
      final clock = time.getClock(DateTime(2026, 11, 17, 12));
      final now = clock.now().millisecondsSinceEpoch ~/ 1000;
      var notifications = 0;
      final expiring = _row(now - 60, WalStatus.uploaded)..uploadedAt = now - 86400;
      final stalled = _row(now - 120, WalStatus.uploaded)..uploadedAt = now - 90000;
      final views = WalDerivedViews([expiring, stalled], clock: clock.now, onPendingWorkExpired: () => notifications++);
      expect(views.stalledUploadsAt(nowSeconds: now), catchUpStaleHandleOff ? isEmpty : [stalled]);

      views.sync([]);
      time.elapse(const Duration(seconds: 2));
      expect(notifications, 0);
      expect(views.stalledUploadsAt(nowSeconds: now + 2), isEmpty);
      views.dispose();
    });
  });

  test('an injected past clock never re-arms a zero-delay expiry loop', () {
    fakeAsync((time) {
      final clock = time.getClock(DateTime(2026, 11, 17, 12));
      final deviceNow = clock.now().millisecondsSinceEpoch ~/ 1000;
      // The caller's clock is a day behind the device clock, so the deadline it computes
      // is already in the device's past.
      final callerNow = deviceNow - 86400;
      var notifications = 0;
      final wal = _row(callerNow - 60, WalStatus.uploaded)..uploadedAt = callerNow - 60;
      late WalDerivedViews views;
      views = WalDerivedViews([wal], clock: clock.now, onPendingWorkExpired: () {
        notifications++;
        // A consumer recomputes on notification; cap it so a regression fails instead of hanging.
        if (notifications < 3) views.pendingWorkAt(nowSeconds: callerNow);
      });
      addTearDown(views.dispose);
      views.pendingWorkAt(nowSeconds: callerNow);
      time.elapse(const Duration(seconds: 10));
      expect(notifications, 0);
    });
  });

  test('pending inventory expires at its exact deadline and recovers on confirmation', () {
    final wal = _row(1700000000, WalStatus.uploaded)..uploadedAt = 2000000000;
    final expiry = wal.pendingWorkExpiresAt ?? 2000086401;
    var now = expiry - 1;
    final views = WalDerivedViews([wal], clock: () => DateTime.fromMillisecondsSinceEpoch(now * 1000));
    addTearDown(views.dispose);
    expect(views.pendingNonConversationSeconds, 30);
    expect(views.pendingWorkAt(nowSeconds: expiry - 1), [wal]);
    now = expiry;
    expect(views.pendingNonConversationSeconds, catchUpStaleHandleOff ? 30 : 0);
    expect(views.pendingWorkAt(nowSeconds: expiry), catchUpStaleHandleOff ? [wal] : isEmpty);
    wal.jobPendingConfirmedAt = expiry;
    views.refresh();
    expect(views.pendingWorkAt(nowSeconds: expiry), [wal]);
    expect(views.pendingNonConversationSeconds, 30);
    expect(wal.status, WalStatus.uploaded);
  });

  test('derived partitions/counts match full scans over mixed states and hide device twins', () {
    final rows = [
      for (final status in WalStatus.values) _row(1700000000 + status.index, status),
      _row(1700000100, WalStatus.miss)..retryCount = 1,
      _row(1700000200, WalStatus.miss)..retryCount = walMaxAutoRetries,
      _row(1700000300, WalStatus.miss)..isSyncing = true,
      _row(1700000400, WalStatus.miss)..onDeviceOnly = true,
      _row(1700000500, WalStatus.miss, storage: WalStorage.sdcard),
      _row(1700000500, WalStatus.synced),
      _row(1700000600, WalStatus.miss, storage: WalStorage.flashPage)..seconds = 100,
      _row(1700000610, WalStatus.miss)..originalStorage = WalStorage.flashPage,
      _row(1700000700, WalStatus.uploaded)..seconds = -1,
    ];
    final views = WalDerivedViews(rows);
    for (final status in WalStatus.values) {
      expect(views.statusCounts[status] ?? 0, rows.where((w) => w.status == status).length);
    }
    for (final state in WalSyncDisplayState.values) {
      expect(views.displayCounts[state] ?? 0, rows.where((w) => w.syncDisplayState == state).length);
    }
    expect(views.uploaded.toSet(), rows.where((w) => w.status == WalStatus.uploaded).toSet());
    expect(views.missing.toSet(), rows.where((w) => w.status == WalStatus.miss).toSet());
    expect(views.attention.toSet(), rows.where((w) => isAttentionSyncState(w.syncDisplayState)).toSet());
    expect(views.retryable.toSet(), rows.where(walRetryCanHelp).toSet());
    expect(views.deletable.toSet(), rows.where((w) => !w.isSyncing && w.status == WalStatus.miss).toSet());
    expect(views.syncing.map((w) => w.timerStart), [1700000600, 1700000300, 1700000100, 1700000001]);
    final oldRefusals = WalRefusalSummary.from(rows);
    expect(views.refusalSummary().count, oldRefusals.count);
    expect(views.refusalSummary().seconds, oldRefusals.seconds);
    expect(identical(views.refusalSummary(), views.refusalSummary()), isTrue);
    expect(views.audioBacklog.totalSeconds, 190);
    expect(views.audioBacklog.lostCount, 1);
  });

  test('incremental status, identity, duration and runtime changes match fresh full-scan views', () {
    final rows = [
      _row(1700000000, WalStatus.miss, storage: WalStorage.sdcard)..seconds = 100,
      _row(1700000000, WalStatus.synced)..originalStorage = WalStorage.sdcard,
      _row(1700000010, WalStatus.miss)..originalStorage = WalStorage.sdcard,
      _row(1700000200, WalStatus.miss)..retryCount = walMaxAutoRetries,
      _row(1700000300, WalStatus.uploadRejected)..uploadRejectedAt = 100,
    ];
    final incremental = WalDerivedViews(rows);
    addTearDown(incremental.dispose);
    final mutations = <void Function()>[
      () => rows[1].status = WalStatus.miss,
      () => rows[1].status = WalStatus.uploaded,
      () => rows[0].seconds = 150,
      () => rows[2].timerStart = 1900000000,
      () => rows[3].isSyncing = true,
      () => rows[1].device = 'changed-owner-source',
      () => rows[2].onDeviceOnly = true,
      () => rows[3].markCorrupted(),
      () => rows[4].seconds = 90,
      () => rows[1].status = WalStatus.synced,
    ];
    for (final mutate in mutations) {
      mutate();
      incremental.refresh();
      final full = WalDerivedViews(rows);
      for (final state in WalSyncDisplayState.values) {
        expect(incremental.displayCounts[state] ?? 0, full.displayCounts[state] ?? 0);
      }
      expect(incremental.legacyPending, full.legacyPending);
      expect(incremental.uploaded, full.uploaded);
      expect(incremental.syncing, full.syncing);
      expect(incremental.attention, full.attention);
      expect(incremental.audioBacklog.totalSeconds, full.audioBacklog.totalSeconds);
      expect(incremental.refusalSummary().seconds, full.refusalSummary().seconds);
      final ids = rows.map((w) => w.id).toSet();
      expect(incremental.rowsForIds(ids).toSet(), rows.toSet());
      full.dispose();
    }
  });

  test('refusal reported count advances at the exact seven-day deadline without an inventory refresh', () {
    final w = _row(1700000000, WalStatus.uploadRejected)..uploadRejectedAt = 100;
    final views = WalDerivedViews([w]);
    expect(views.refusalSummary(nowSeconds: 100).reportedCount, 0);
    expect(views.refusalSummary(nowSeconds: 100 + 7 * 86400).reportedCount, 1);
    expect(views.refusalSummary(nowSeconds: 100).reportedCount, 0);
  });
}
