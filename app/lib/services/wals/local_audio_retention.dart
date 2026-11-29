import 'dart:convert';

import 'package:omi/services/wals/wal.dart';

/// The 7-day / 2 GB on-phone audio policy for new installs (ruling David 2026-11-29). Pure: it
/// decides which retained recordings may go and in what order; `LocalWalSyncImpl` deletes them.
///
/// Only two kinds of file are ever deletable here: pendant playback copies (never custody; they go
/// first) and confirmed, retained audio (`synced` with `syncedAt > 0`), never the only copy of a
/// conversation's audio (an on-device result has no server audio).
/// Custody (waiting, uploading, failed, refused), on-device pending, Transcribe Later holds,
/// transport-only `syncedAt == 0` rows and sole copies are never selected (CUSTODY rule 2).
class LocalAudioRetention {
  const LocalAudioRetention({
    this.days = defaultDays,
    this.capBytes = defaultCapBytes,
    this.lowDiskFloorBytes = defaultLowDiskFloorBytes,
    this.lowDiskTargetBytes = defaultLowDiskTargetBytes,
  });

  static const defaultDays = 7;
  static const defaultCapBytes = 2 * 1024 * 1024 * 1024;
  static const defaultLowDiskFloorBytes = 2 * 1024 * 1024 * 1024;
  static const defaultLowDiskTargetBytes = 2560 * 1024 * 1024;

  /// Confirmed audio younger than this many seconds since confirmation always stays, so an old
  /// backlog that just uploaded is not deleted on the same day.
  static const confirmationGraceSeconds = 86400;

  /// PostHog payload that tunes the policy remotely: `{"days": 7, "cap_mb": 2048}`.
  static const remoteFlag = 'local_audio_retention';

  final int days;
  final int capBytes;
  final int lowDiskFloorBytes;
  final int lowDiskTargetBytes;

  /// Reads a remote payload, clamped to 1–30 days and 256 MB–10 GB; anything unreadable keeps the
  /// compiled defaults.
  static LocalAudioRetention fromPayload(Object? payload) {
    Object? data = payload;
    if (data is String) {
      try {
        data = jsonDecode(data);
      } catch (_) {
        return const LocalAudioRetention();
      }
    }
    if (data is! Map) return const LocalAudioRetention();
    final days = data['days'];
    final capMb = data['cap_mb'];
    return LocalAudioRetention(
      days: days is int && days >= 1 && days <= 30 ? days : defaultDays,
      capBytes: capMb is int && capMb >= 256 && capMb <= 10240 ? capMb * 1024 * 1024 : defaultCapBytes,
    );
  }

  /// Whether retention may ever delete [wal].
  static bool deletable(Wal wal) {
    if (wal.storage != WalStorage.disk) return false;
    // A playback copy is never custody: always deletable, and deleted first.
    if (wal.playbackCopy) return true;
    return wal.status == WalStatus.synced &&
        wal.syncedAt > 0 &&
        wal.onDeviceConversation == null &&
        !wal.holdForUser &&
        !wal.isSyncing;
  }

  /// Deletion order for [rows]: expired first (oldest recording first), then the oldest until retained audio fits [capBytes], then, when
  /// [freeBytes] is below [lowDiskFloorBytes], the oldest until [lowDiskTargetBytes] would be free.
  /// [sizeOf] is each file's size in bytes; [protectedIds] (files being played) are skipped.
  List<Wal> select(
    Iterable<Wal> rows, {
    required int nowSeconds,
    required int Function(Wal wal) sizeOf,
    int? freeBytes,
    Set<String> protectedIds = const {},
  }) {
    final candidates = rows.where((wal) => deletable(wal) && !protectedIds.contains(wal.id)).toList()
      ..sort(_oldestFirst);
    final cutoff = nowSeconds - days * 86400;
    final chosen = <Wal>[];
    final kept = <Wal>[];
    for (final wal in candidates) {
      final recordedEnd = wal.timerStart + wal.seconds;
      final confirmedLongEnough = wal.playbackCopy || wal.syncedAt <= nowSeconds - confirmationGraceSeconds;
      if (recordedEnd <= cutoff && confirmedLongEnough) {
        chosen.add(wal);
      } else {
        kept.add(wal);
      }
    }
    var retained = kept.fold<int>(0, (total, wal) => total + sizeOf(wal));
    final byAge = List.of(kept)..sort(_oldestFirst);
    var index = 0;
    while (retained > capBytes && index < byAge.length) {
      final wal = byAge[index++];
      chosen.add(wal);
      retained -= sizeOf(wal);
    }
    if (freeBytes != null && freeBytes < lowDiskFloorBytes) {
      var freed = chosen.fold<int>(0, (total, wal) => total + sizeOf(wal));
      while (freeBytes + freed < lowDiskTargetBytes && index < byAge.length) {
        final wal = byAge[index++];
        chosen.add(wal);
        freed += sizeOf(wal);
      }
    }
    return chosen;
  }

  /// Playback copies before confirmed audio, then the oldest recording first.
  static int _oldestFirst(Wal a, Wal b) {
    if (a.playbackCopy != b.playbackCopy) return a.playbackCopy ? -1 : 1;
    return (a.timerStart + a.seconds).compareTo(b.timerStart + b.seconds);
  }
}
