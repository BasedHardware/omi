import 'dart:convert';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/services/wals/recording_inventory.dart' show serverSyncLookbackSeconds;
import 'package:omi/services/wals/wal.dart';

/// The 7-day / 2 GB on-phone audio policy for new installs (ruling David 2026-11-29). Pure: it
/// decides which retained recordings may go and in what order; `LocalWalSyncImpl` deletes them.
///
/// Only two kinds of file are ever deletable here: pendant playback copies (never custody; they go
/// first) and confirmed, retained audio (`synced` with `syncedAt > 0`). Local-only on-device
/// runner results (`onDeviceConversation != null`) are never deletable; confirmed live on-device
/// STT backups (`onDeviceOnly` with `onDeviceConversation == null`, whose live transcript is
/// strictly confirmed on the server) always keep at least [confirmationGraceSeconds] even under
/// cap or low-disk pressure.
/// Audio released only because the saved transcript seems to cover it ([Wal.releasedByTranscriptOnly])
/// may be the last copy of words the server never received: it does not expire at [days] but at
/// [transcriptOnlyRetentionSeconds], and the cap and low disk take it last.
/// Custody (waiting, uploading, failed, refused), on-device pending, Transcribe Later holds,
/// transport-only `syncedAt == 0` rows and local-only runner results are never selected (CUSTODY rule 2).
class LocalAudioRetention {
  const LocalAudioRetention({
    this.days = defaultDays,
    this.capBytes = defaultCapBytes,
    this.lowDiskEnabled = true,
  });

  static const defaultDays = 7;
  static const speechRetentionSeconds = 60 * Duration.secondsPerDay;

  static bool speechAgeProtected(Wal wal, int nowSeconds) =>
      wal.speechDetectedNoText && wal.syncedAt > nowSeconds - speechRetentionSeconds;

  /// The server refuses audio captured longer ago than this, so past it the file can no longer repair
  /// a conversation.
  static const transcriptOnlyRetentionSeconds = serverSyncLookbackSeconds;

  static bool transcriptOnlyAgeProtected(Wal wal, int nowSeconds) =>
      wal.releasedByTranscriptOnly && wal.timerStart + wal.seconds > nowSeconds - transcriptOnlyRetentionSeconds;

  /// Kept past the ordinary age limit; only the cap and low disk may still remove it.
  static bool ageProtected(Wal wal, int nowSeconds) =>
      speechAgeProtected(wal, nowSeconds) || transcriptOnlyAgeProtected(wal, nowSeconds);

  static const defaultCapBytes = 2 * 1024 * 1024 * 1024;

  /// Below this much free space, retained audio is freed oldest first until [lowDiskTargetBytes].
  static const lowDiskFloorBytes = 2 * 1024 * 1024 * 1024;
  static const lowDiskTargetBytes = 2560 * 1024 * 1024;

  /// Confirmed audio younger than this many seconds since confirmation always stays, so an old
  /// backlog that just uploaded is not deleted on the same day.
  static const confirmationGraceSeconds = 86400;

  /// PostHog payload that tunes the policy remotely: `{"days": 7, "cap_mb": 2048, "low_disk": true}`.
  static const remoteFlag = 'local_audio_retention';

  /// Kill switch: only an explicit `true` restores the legacy 30-day sweep for new installs.
  static const killSwitchFlag = 'local_audio_retention_v2_off';

  static final _uploadWindowStart = DateTime.utc(2026, 12, 13, 16, 51).millisecondsSinceEpoch ~/ 1000;
  static final _uploadWindowEnd = DateTime.utc(2026, 12, 23, 5, 10).millisecondsSinceEpoch ~/ 1000;
  static final _uploadWindowKeptUntil = DateTime.utc(2027, 1, 31).millisecondsSinceEpoch ~/ 1000;

  /// Below 2 GB free the other recordings go first; these only once less than this is free. New
  /// recordings are refused below 512 MB, so they must go before that.
  static const uploadWindowFloorBytes = 768 * 1024 * 1024;

  /// Finished without the server ever confirming the sound, so this file may be the only copy:
  /// released on a transcript match, transcribed on the phone, or written by an app that stored no
  /// evidence.
  static bool _lacksAudioEvidence(Wal wal) =>
      !wal.playbackCopy && wal.syncedAt > 0 && wal.audioEvidence != WalAudioEvidence.serverAudio;

  /// What automatic clean-up keeps past every age and size limit. Audio without evidence stays however
  /// full the phone is. Recordings from these dates stay until January 31, unless it is nearly full:
  /// the stored upload time alone cannot tell them (a reply without a job leaves it empty and a later
  /// attempt replaces it), nor can the recording time (a device clock can run ahead).
  static bool keepsUploadWindow(Wal wal, int nowSeconds, int? freeBytes) =>
      _lacksAudioEvidence(wal) ||
      (freeBytes == null || freeBytes >= uploadWindowFloorBytes) &&
          nowSeconds < _uploadWindowKeptUntil &&
          (wal.uploadedAt >= _uploadWindowStart || wal.syncedAt >= _uploadWindowStart) &&
          (wal.timerStart <= _uploadWindowEnd || (wal.uploadedAt > 0 && wal.uploadedAt <= _uploadWindowEnd));

  final int days;
  final int capBytes;

  /// Whether low disk frees retained audio before its time (the payload can turn this off).
  final bool lowDiskEnabled;

  /// Reads a remote payload defensively: days 1–30 and cap 256 MB–10 GB (whole numbers, ints or
  /// integral doubles), `low_disk` a boolean. Any other value, type or shape keeps that default.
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
    int? whole(Object? value) {
      if (value is int) return value;
      if (value is double && value.isFinite && value == value.truncateToDouble()) return value.toInt();
      return null;
    }

    final days = whole(data['days']);
    final capMb = whole(data['cap_mb']);
    final lowDisk = data['low_disk'];
    return LocalAudioRetention(
      days: days != null && days >= 1 && days <= 30 ? days : defaultDays,
      capBytes: capMb != null && capMb >= 256 && capMb <= 10240 ? capMb * 1024 * 1024 : defaultCapBytes,
      lowDiskEnabled: lowDisk is bool ? lowDisk : true,
    );
  }

  /// A file's size from the index alone, without touching the disk: the recorded byte count when
  /// the producer stored one, else the codec's rate. Opus WALs run about 4.4 KB/s with framing
  /// (32 kbps VBR, DESIGN §2.1); PCM16 is exact.
  static int estimatedBytes(Wal wal) {
    if (wal.storageTotalBytes > 0) return wal.storageTotalBytes;
    final seconds = wal.seconds > 0 ? wal.seconds : 0;
    final perSecond = switch (wal.codec) {
      BleAudioCodec.pcm16 => wal.sampleRate * 2 * wal.channel + 400,
      BleAudioCodec.pcm8 => wal.sampleRate * wal.channel + 400,
      BleAudioCodec.opusFS320 => 8400,
      _ => 4600,
    };
    return seconds * perSecond;
  }

  // Upgrades use confirmation age, never a capture-age or pressure shortcut.
  // Even if the 2 GB target cannot be met, the seven-day floor wins.
  static bool existingInstallEligible(Wal wal, int nowSeconds) {
    final age = nowSeconds - wal.syncedAt;
    return !wal.playbackCopy &&
        deletable(wal) &&
        !keepsUploadWindow(wal, nowSeconds, null) &&
        wal.filePath?.endsWith('.bin') == true &&
        age >= defaultDays * Duration.secondsPerDay &&
        age >= confirmationGraceSeconds &&
        !ageProtected(wal, nowSeconds) &&
        (!wal.releasedByTranscriptOnly || age >= transcriptOnlyRetentionSeconds);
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
    final chosen = <Wal>[];
    final kept = <Wal>[];
    for (final wal in candidates) {
      if (expiresByAge(wal, nowSeconds)) {
        chosen.add(wal);
      } else {
        kept.add(wal);
      }
    }
    var retained = kept.fold<int>(0, (total, wal) => total + sizeOf(wal));
    final byAge = [
      for (final wal in kept)
        if (!wal.onDeviceOnly || wal.syncedAt <= nowSeconds - confirmationGraceSeconds) wal,
    ]..sort((a, b) {
        final rank = _pressureRank(a).compareTo(_pressureRank(b));
        return rank != 0 ? rank : _oldestFirst(a, b);
      });
    var index = 0;
    while (retained > capBytes && index < byAge.length) {
      final wal = byAge[index++];
      chosen.add(wal);
      retained -= sizeOf(wal);
    }
    if (lowDiskEnabled && freeBytes != null && freeBytes < lowDiskFloorBytes) {
      var freed = chosen.fold<int>(0, (total, wal) => total + sizeOf(wal));
      while (freeBytes + freed < lowDiskTargetBytes && index < byAge.length) {
        final wal = byAge[index++];
        chosen.add(wal);
        freed += sizeOf(wal);
      }
    }
    return chosen;
  }

  bool expiresByAge(Wal wal, int nowSeconds) =>
      wal.timerStart + wal.seconds <= nowSeconds - days * Duration.secondsPerDay &&
      (wal.playbackCopy || wal.syncedAt <= nowSeconds - confirmationGraceSeconds) &&
      !ageProtected(wal, nowSeconds);

  /// Under the cap and low disk: ordinary copies, then uploads whose speech gave no text, then audio
  /// the server never confirmed.
  static int _pressureRank(Wal wal) => wal.releasedByTranscriptOnly
      ? 2
      : wal.speechDetectedNoText
          ? 1
          : 0;

  /// Playback copies before confirmed audio, then the oldest recording first.
  static int _oldestFirst(Wal a, Wal b) {
    if (a.playbackCopy != b.playbackCopy) return a.playbackCopy ? -1 : 1;
    return (a.timerStart + a.seconds).compareTo(b.timerStart + b.seconds);
  }
}
