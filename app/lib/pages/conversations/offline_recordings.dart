// Groups the classic Offline Sync inventory into recordings and current locations.
// This display model never changes the files or their upload and retention state.
import 'dart:math';

import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// A presentation snapshot. Custody, storage totals and sync still read the WALs.
enum RecordingSection { phone, device, processing, backups }

RecordingSection _section(Wal w) {
  if (walIsOnDevice(w)) return RecordingSection.device;
  if (walIsConversationCopy(w)) return RecordingSection.backups;
  if (w.status == WalStatus.uploaded) return RecordingSection.processing;
  return RecordingSection.phone;
}

class OfflineRecording {
  OfflineRecording._(this.members);
  final List<Wal> members;
  Wal get first => members.first;
  int get startSeconds => members.last.timerStart;

  // Members arrive newest first. Count the union of their intervals once,
  // excluding both gaps between files and duplicate overlapping seconds.
  late final int seconds = _duration();
  int _duration() {
    var total = 0, end = startSeconds;
    for (final w in members.reversed) {
      final next = w.timerStart + max<int>(0, w.seconds);
      total += max(0, next - max(end, w.timerStart));
      end = max(end, next);
    }
    return total;
  }
}

/// The derived tab lists are already newest first. Each stream has one open
/// recording, so interleaved devices take one pass and never reorder the input.
/// Explicit identities must agree. Never infer continuity from an unset clock.
List<OfflineRecording> groupOfflineRecordings(List<Wal> newestFirst, {required int nowSeconds}) {
  final open = <Object, List<Wal>>{};
  final result = <OfflineRecording>[];
  for (final w in newestFirst) {
    final key = walRecordingKey(w);
    final dated = deviceCaptureTimePlausible(w.timerStart, nowSeconds);
    final current = dated ? open[key] : null;
    if (current != null &&
        w.timerStart <= current.last.timerStart &&
        current.last.timerStart - (w.timerStart + max<int>(0, w.seconds)) <= recordingBlockGapSeconds) {
      current.add(w);
    } else {
      final members = [w];
      result.add(OfflineRecording._(members));
      if (dated) open[key] = members;
    }
  }
  return result;
}

/// The classic row reads "Uploads waiting on the server" when its newest file is an upload and every
/// upload in it is past its confirmation window. One fresh upload keeps it transcribing.
bool offlineRecordingAwaitsServer(OfflineRecording row) =>
    row.first.status == WalStatus.uploaded && !row.first.serverHeld && walsAwaitServerConfirmation(row.members);

/// The classic row reads "Waiting to process": the server holds its upload for the monthly allowance.
bool offlineRecordingAllowanceHeld(OfflineRecording row) =>
    row.first.status == WalStatus.uploaded && row.first.allowanceHeldByServer;

/// One cache per tab. WalDerivedViews replaces its list on membership, clock
/// or grouping changes and preserves its identity across progress ticks.
class OfflineRecordingCache {
  List<Wal>? _source;
  List<OfflineRecording> _rows = const [];
  Map<RecordingSection, List<OfflineRecording>> _sections = const {};

  List<OfflineRecording> update(List<Wal> newestFirst, {required int nowSeconds}) {
    if (!identical(_source, newestFirst)) {
      _source = newestFirst;
      _rows = groupOfflineRecordings(newestFirst, nowSeconds: nowSeconds);
      _sections = {};
      for (final row in _rows) {
        (_sections[_section(row.first)] ??= []).add(row);
      }
    }
    return _rows;
  }

  List<OfflineRecording> get rows => _rows;
  List<OfflineRecording> section(RecordingSection section) => _sections[section] ?? const [];
  int get pendingCount => rows.length - section(RecordingSection.backups).length;
}

/// Derived from the expiry-aware pending-work list, which can differ from
/// the full inventory. Progress notifications reuse the same snapshot.
/// Backup copies of saved conversations ([walIsConversationCopy]) are internal custody, never
/// waiting user work (ruling David 2026-12-14); they still upload and are kept on disk.
class PendingAudio {
  PendingAudio(this.source, {bool Function(Wal)? parked}) {
    for (final w in source) {
      if (w.status == WalStatus.uploaded) {
        hasUploads = true;
        processingSeconds += max<int>(0, w.seconds);
        if (w.allowanceHeldByServer) {
          allowanceHeldSeconds += max<int>(0, w.seconds);
        } else {
          hasTranscribing = true;
        }
      } else if (w.status == WalStatus.miss && !walIsConversationCopy(w)) {
        if (parked?.call(w) == true) {
          hasParked = true;
          continue;
        }
        hasWaiting = true;
        waitingSeconds += max<int>(0, w.seconds);
        waiting.add(w);
      }
    }
  }

  final List<Wal> source;
  bool hasUploads = false;
  bool hasParked = false;
  bool hasWaiting = false;
  int processingSeconds = 0;
  int waitingSeconds = 0;

  /// Uploads the server holds for the monthly allowance wait; they are not transcribing.
  /// [processingSeconds] still counts them.
  int allowanceHeldSeconds = 0;
  bool hasTranscribing = false;
  int get transcribingSeconds => processingSeconds - allowanceHeldSeconds;

  /// The recordings [waitingSeconds] counts, for a count when their length is unknown.
  final waiting = <Wal>[];

  /// [waiting] as the classic page lists recordings ([groupOfflineRecordings]), once per snapshot.
  int waitingRecordings({required int nowSeconds}) => _waitingRecordings ??= groupOfflineRecordings(
        List.of(waiting)..sort((a, b) => b.timerStart.compareTo(a.timerStart)),
        nowSeconds: nowSeconds,
      ).length;
  int? _waitingRecordings;
}
