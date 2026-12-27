import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:clock/clock.dart';
import 'package:crypto/crypto.dart';

import 'package:omi/services/pending_work/pending_work_store.dart' show FailedRecordings;
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// Calls of [groupRecordingBlocks] (foreground work budget).
@visibleForTesting
int groupRecordingBlocksCallsForTesting = 0;

/// Offline Sync lists recordings, not backup files. Capture writes a file every
/// 75 s on the phone and the device hands storage over in fixed chunks, so one
/// continuous recording used to read as a column of identical 1–3 minute rows.
///
/// A gap shorter than this joins two files into one recording. It matches the
/// backend's default `conversation_timeout`: a pause short enough not to end a
/// conversation does not end a recording either.
const recordingBlockGapSeconds = 120;

/// One continuous recording made of one or more consecutive files.
class RecordingBlock {
  RecordingBlock(this.wals) : assert(wals.isNotEmpty);

  /// Newest first, like the list it came from.
  final List<Wal> wals;

  Wal get oldest => wals.last;

  int get startSeconds => oldest.timerStart;

  int get seconds {
    final intervals = <_AudioInterval>[
      for (final w in wals)
        if (w.seconds > 0) _AudioInterval(w.timerStart, w.timerStart + w.seconds),
    ];
    if (intervals.isEmpty) return 0;
    intervals.sort((a, b) {
      final byStart = a.start.compareTo(b.start);
      return byStart != 0 ? byStart : a.end.compareTo(b.end);
    });
    var total = 0;
    var currentStart = intervals.first.start;
    var currentEnd = intervals.first.end;
    for (var i = 1; i < intervals.length; i++) {
      final next = intervals[i];
      if (next.start <= currentEnd) {
        if (next.end > currentEnd) currentEnd = next.end;
      } else {
        total += currentEnd - currentStart;
        currentStart = next.start;
        currentEnd = next.end;
      }
    }
    return total + (currentEnd - currentStart);
  }

  /// The piece whose state the row shows: the most serious one, so a block is
  /// never reported healthier than its worst part.
  Wal get representative => wals.reduce((a, b) => _rankOf(b) > _rankOf(a) ? b : a);

  WalSyncDisplayState get state => representative.syncDisplayState;
}

class _AudioInterval {
  const _AudioInterval(this.start, this.end);

  final int start;
  final int end;
}

/// A server-held upload is listed as synced but was never transcribed: it outranks a synced piece
/// and stays below one still on its way.
int _rankOf(Wal wal) => 2 * _rank(wal.syncDisplayState) + (wal.serverHeld ? 1 : 0);

/// Higher is more serious. A switch, not a list, so a new state cannot compile
/// without a rank and silently read as the healthiest.
int _rank(WalSyncDisplayState state) => switch (state) {
      WalSyncDisplayState.synced => 0,
      WalSyncDisplayState.uploaded => 1,
      WalSyncDisplayState.waiting => 2,
      WalSyncDisplayState.syncing => 3,
      WalSyncDisplayState.retrying => 4,
      WalSyncDisplayState.outsideRecoveryWindow => 5,
      WalSyncDisplayState.unsupportedAudio => 6,
      WalSyncDisplayState.corrupted => 7,
      WalSyncDisplayState.uploadRejected => 8,
      WalSyncDisplayState.failed => 9,
    };

bool _onDevice(Wal wal) => wal.storage == WalStorage.sdcard || wal.storage == WalStorage.flashPage;

bool _copiedFromDevice(Wal wal) =>
    wal.originalStorage == WalStorage.sdcard || wal.originalStorage == WalStorage.flashPage;

Object? _refusalKey(Wal wal) =>
    wal.unresolvedFileWait || wal.syncDisplayState == WalSyncDisplayState.uploadRejected ? walRecordingKey(wal) : null;

/// Groups [newestFirst] into recordings. A file joins the open block from the
/// same device and the same place (on the device or on the phone — the same
/// audio can exist in both) when it ends within [recordingBlockGapSeconds] of
/// where that block's oldest file starts. Each device and place keeps its own
/// open block, because their files interleave in newest-first order.
///
/// With [joinDeviceCopies], a phone copy of device audio counts as on the device: a device drain
/// that stopped part way leaves copied pieces beside the rest still on the device, and both are one
/// recording still on its way.
///
/// A refused file joins only files refused the same way, by the rule of the classic page
/// ([groupOfflineRecordings]): each reason keeps its row, and both pages count the same recordings.
List<RecordingBlock> groupRecordingBlocks(List<Wal> newestFirst, {bool joinDeviceCopies = false}) {
  groupRecordingBlocksCallsForTesting++;
  final blocks = <List<Wal>>[];
  final open = <(String, bool, Object?), List<Wal>>{};
  final nowSeconds = clock.now().millisecondsSinceEpoch ~/ 1000;
  for (final wal in newestFirst) {
    final refusal = _refusalKey(wal);
    final key = (wal.device, _onDevice(wal) || (joinDeviceCopies && _copiedFromDevice(wal)), refusal);
    final current = refusal != null && !deviceCaptureTimePlausible(wal.timerStart, nowSeconds) ? null : open[key];
    final next = current?.last;
    final joins = next != null &&
        wal.timerStart <= next.timerStart &&
        next.timerStart - (wal.timerStart + wal.seconds) <= recordingBlockGapSeconds;
    if (joins) {
      current!.add(wal);
    } else {
      blocks.add(open[key] = [wal]);
    }
  }
  return [for (final wals in blocks) RecordingBlock(wals)];
}

/// [groupRecordingBlocks] for a list rebuilt on every notify: regroups only when a row, or a field
/// the grouping reads, changed. Blocks read their state live, so a reused block never shows stale status.
class RecordingBlocksMemo {
  /// Test-only: how many groupings ran.
  static int groupings = 0;
  List<(Wal, String, WalStorage, WalStorage?, int, int, Object?)>? _input;
  List<RecordingBlock> _blocks = const [];

  List<RecordingBlock> of(List<Wal> newestFirst) {
    final previous = _input;
    if (previous != null && previous.length == newestFirst.length) {
      var same = true;
      for (var i = 0; i < newestFirst.length && same; i++) {
        final w = newestFirst[i], p = previous[i];
        same = identical(p.$1, w) &&
            p.$2 == w.device &&
            p.$3 == w.storage &&
            p.$4 == w.originalStorage &&
            p.$5 == w.timerStart &&
            p.$6 == w.seconds &&
            p.$7 == _refusalKey(w);
      }
      if (same) return _blocks;
    }
    groupings++;
    _input = [
      for (final w in newestFirst) (w, w.device, w.storage, w.originalStorage, w.timerStart, w.seconds, _refusalKey(w))
    ];
    return _blocks = groupRecordingBlocks(newestFirst);
  }
}

/// The files the multi-file Pending list groups into rows: everything not synced, except a backup
/// copy of a saved conversation that is only waiting its turn (internal custody, ruling David 2026-12-14).
List<Wal> offlineSyncListWals(List<Wal> newestFirst) => [
      for (final w in newestFirst)
        if (w.syncDisplayState != WalSyncDisplayState.synced &&
            !((w.syncDisplayState == WalSyncDisplayState.waiting ||
                    w.syncDisplayState == WalSyncDisplayState.retrying) &&
                !w.unresolvedFileWait &&
                walIsConversationCopy(w)))
          w
    ];

/// A failure the signed-in owner can retry: never a hold, a backup or another account's file.
bool _ownerCanRetry(Wal w, String uid) {
  final owner = w.ownerUid;
  if (owner != null && owner != 'legacy' && owner != uid) return false;
  if (w.holdForUser || w.serverHeld || w.allowanceHeldByServer) return false;
  return walRetryCanHelp(w) && !w.playbackCopy && !walIsConversationCopy(w);
}

final _failedRecordings = Expando<(int, FailedRecordings)>();
final _failedFileIds = Expando<(String, String)>();

/// Names the file, not the recording: two files can share [Wal.id]. A file is stored under its
/// basename ([Wal.getFilePath]); a row without one falls back to its generated name and file number.
String _failedFileId(Wal w) {
  final name = (w.filePath ?? '').isEmpty ? '${w.fileBasename}#${w.fileNum}' : w.fileBasename;
  final known = _failedFileIds[w];
  if (known != null && known.$1 == name) return known.$2;
  final id = sha256.convert(utf8.encode(name)).toString();
  _failedFileIds[w] = (name, id);
  return id;
}

/// The failed recordings [uid], the live session's owner, can retry: what the Settings dot points to and Activity log marks
/// seen. Reads only the failures, and only after a recording changed.
FailedRecordings failedRecordings(WalDerivedViews views, String? uid) {
  if (uid == null) return FailedRecordings.none;
  final last = _failedRecordings[views];
  final sameOwner = last != null && last.$2.owner == uid;
  if (sameOwner && last.$1 == views.recordingRevision) return last.$2;
  final ids = [
    for (final w in views.retryable)
      if (_ownerCanRetry(w, uid)) _failedFileId(w),
  ];
  final failed = sameOwner && listEquals(last.$2.ids, ids) ? last.$2 : FailedRecordings(uid, ids);
  _failedRecordings[views] = (views.recordingRevision, failed);
  return failed;
}

/// Whether [uid], the live session's owner, has a failed recording on this phone that Try Again can
/// help. Offline Sync shows its retry without the wearable, so this work skips the device gate.
bool ownerHasPhoneRetry(WalDerivedViews views, String? uid) =>
    uid != null && views.retryable.any((w) => !walIsOnDevice(w) && _ownerCanRetry(w, uid));

/// The multi-file list and its details sheet share one set of Pending rows. Even a waiting
/// file can join two failed pieces, so select the actions only after grouping the whole row.
class PendingRecordingBlocks {
  final _memo = RecordingBlocksMemo();
  (WalDerivedViews, int, int, String)? _key;
  List<RecordingBlock> rows = const [];
  int attentionCount = 0;
  int retryableCount = 0;

  void update(WalDerivedViews views, List<Wal> Function() newestFirst, String uid) {
    final key = (views, views.recordingRevision, views.sortRevision, uid);
    if (_key == key) return;
    final pending = offlineSyncListWals(newestFirst());
    rows = _memo.of(pending);

    // The card groups only attention files. A waiting file can join them in the list and sheet,
    // but must not merge two failures on the card. Reuse the rows when every file needs attention.
    final attention = views.attention;
    attentionCount = attention.isEmpty
        ? 0
        : attention.length == pending.length
            ? rows.length
            : groupRecordingBlocks(attention).length;

    // The sheet discloses only failures the owner can retry, never a hold or a backup.
    retryableCount = rows.where((row) => row.wals.any((w) => _ownerCanRetry(w, uid))).length;
    _key = key;
  }
}

/// Group before selecting status. A manual hold can join two pieces of audio but
/// only the other pieces can determine the automatic upload status.
List<Wal> automaticRecordingMembers(List<Wal> members, String uid) {
  if (uid.isEmpty) return members;
  bool manual(Wal w) =>
      w.ownerUid == uid &&
      walIsUserHeldCandidate(w) &&
      (w.syncDisplayState == WalSyncDisplayState.waiting || w.syncDisplayState == WalSyncDisplayState.retrying);
  if (!members.any(manual)) return members;
  return members.where((w) => !manual(w)).toList();
}

bool _blockAwaitsServer(RecordingBlock block, String uid) {
  final automatic = automaticRecordingMembers(block.wals, uid);
  if (automatic.isEmpty) return false;
  final rep = RecordingBlock(automatic).representative;
  return rep.status == WalStatus.uploaded && !rep.serverHeld && walsAwaitServerConfirmation(automatic);
}

/// Reuses a result derived from [WalDerivedViews.stalledUploadsAt]. That list keeps its identity
/// until an upload expires, a server confirmation renews one, a row changes state or the inventory
/// changes, so progress notifications and timer ticks return the last result without regrouping.
class StalledSnapshotMemo<T, K> {
  StalledSnapshotMemo(this._compute);

  final T Function(List<Wal> stalled, K key) _compute;
  WalDerivedViews? _views;
  List<Wal>? _stalled;
  K? _key;
  late T _value;

  @visibleForTesting
  int computes = 0;

  T of(WalDerivedViews views, K key) {
    final stalled = views.stalledUploadsAt();
    if (identical(views, _views) && identical(stalled, _stalled) && key == _key) return _value;
    _views = views;
    _stalled = stalled;
    _key = key;
    computes++;
    return _value = _compute(stalled, key);
  }
}

/// Recordings the multi-file list labels as waiting on the server. Groups the list's own rows
/// first, so files that are fresh still join a recording the way they do in the list.
StalledSnapshotMemo<int, ({String uid, int heldRevision})> stalledRecordingCount(
        List<Wal> Function() listNewestFirst) =>
    StalledSnapshotMemo((stalled, key) {
      if (stalled.isEmpty) return 0;
      final blocks = groupRecordingBlocks(offlineSyncListWals(listNewestFirst()));
      return blocks.where((block) => _blockAwaitsServer(block, key.uid)).length;
    });
