// Manage Storage clear model: which recordings each clear removes, the hours
// of audio per storage row, and the verified outcome of a clear. Pure and
// synchronous; SyncProvider.clearStorage owns running a clear.
import 'dart:math' show max;

import 'package:omi/services/wals/recording_inventory.dart' show serverSyncLookbackSeconds;
import 'package:omi/services/wals/wal.dart';

/// Whether [wal] has a valid capture timestamp past the 60-day server cutoff.
/// Unknown clocks (`timerStart <= 0`) and implausible clocks (`now <= cutoff`)
/// fail closed; negative durations cannot pull the cutoff backward.
bool walPastServerSyncLookback(Wal wal, int nowSeconds) =>
    wal.timerStart > 0 &&
    nowSeconds > serverSyncLookbackSeconds &&
    wal.timerStart + max(0, wal.seconds) <= nowSeconds - serverSyncLookbackSeconds;

/// These releases cannot prove that a server job preserved the original bytes.
/// Only the current owner's separate, flat playback cache can be freed.
bool walSafeForFreeUpSpace(Wal wal, {String? ownerUid, int? nowSeconds}) {
  if (wal.storage != WalStorage.disk || wal.status != WalStatus.synced || wal.audioReclaimed) return false;
  if (ownerUid == null || !wal.isPlaybackCopyOf(ownerUid)) return false;
  final name = wal.fileBasename;
  return name.isNotEmpty &&
      name != '.' &&
      name != '..' &&
      !name.contains('\\') &&
      !name.contains('\x00') &&
      wal.filePath == '$walPlaybackCopyDirectory/$name';
}

/// What a Manage Storage clear removes.
enum StorageClearScope {
  /// The current account’s playback cache only. Never stops a transfer.
  uploaded,

  /// Audio not uploaded yet that is on this phone (recorded by the phone, or
  /// already read off the pendant). Lost for good.
  notUploadedPhone,

  /// Audio not uploaded yet that is still on the pendant. Lost for good.
  notUploadedOmi,

  /// Phone copies of recordings whose conversation is already saved
  /// ([walIsSavedConversationBackup]). Never part of [uploaded]: any gap
  /// on-device transcription missed is lost with the copy.
  savedBackups,

  /// All of the above, plus recordings that can no longer be uploaded.
  all;

  bool get isNotUploaded => this == notUploadedPhone || this == notUploadedOmi;

  /// A row of this scope sits in the pending stores (`miss`).
  bool get isPending => isNotUploaded || this == savedBackups;

  bool get deletesUploaded => this == uploaded || this == all;
  bool get deletesPending => isPending || this == all;

  /// Which pending phone rows this clear removes: saved conversation backups and audio not
  /// uploaded yet are separate rows on the phone. Null removes them all.
  bool Function(Wal wal)? get phonePendingFilter => switch (this) {
        savedBackups => walIsSavedConversationBackup,
        notUploadedPhone => (w) => !walIsSavedConversationBackup(w),
        _ => null,
      };
}

/// A phone backup of a saved conversation that waits only for transcript coverage
/// ([WalProcessing.phoneBackup] with a conversation). Recovery and recording-wait copies are
/// excluded: they may still hold the only copy of speech the conversation lacks.
bool walIsSavedConversationBackup(Wal wal) =>
    wal.storage == WalStorage.disk &&
    wal.status == WalStatus.miss &&
    wal.conversationId != null &&
    !wal.keptForTranscriptRecovery &&
    !wal.recordWaitCopy &&
    wal.processing == WalProcessing.phoneBackup;

enum StorageClearPhase { stopping, deleting, verifying }

class StorageClearProgress {
  const StorageClearProgress(this.phase, {this.done = 0, this.total = 0});

  final StorageClearPhase phase;
  final int done;
  final int total;
}

/// The verified result of a clear: what was asked for and what is still there
/// after the stores were re-read. Never reports success without that re-read.
class StorageClearOutcome {
  const StorageClearOutcome({
    required this.targetSeconds,
    required this.targetCount,
    required this.remainingSeconds,
    required this.remainingCount,
    required this.remainingOnDeviceSeconds,
    required this.failed,
  });

  final int targetSeconds;
  final int targetCount;
  final int remainingSeconds;
  final int remainingCount;

  /// Part of [remainingSeconds] still on the pendant (not connected, or it did
  /// not confirm the clear).
  final int remainingOnDeviceSeconds;

  /// A store threw, the account changed, or a transfer would not stop in time.
  final bool failed;

  int get deletedSeconds => targetSeconds > remainingSeconds ? targetSeconds - remainingSeconds : 0;
  bool get complete => !failed && remainingCount == 0;
}

/// Hours of audio per Manage Storage row, read from the same rows a clear targets.
class StorageAmounts {
  const StorageAmounts({
    required this.uploadedSeconds,
    required this.uploadedCount,
    required this.phonePendingSeconds,
    required this.devicePendingSeconds,
    required this.phonePendingCount,
    required this.devicePendingCount,
    required this.allCount,
    required this.allSeconds,
    this.otherUnuploadedSeconds = 0,
    this.otherUnuploadedCount = 0,
    this.savedBackupSeconds = 0,
    this.savedBackupCount = 0,
  });

  factory StorageAmounts.of(Iterable<Wal> wals, {int? freshDeviceSeconds, String? ownerUid, int? nowSeconds}) {
    var uploadedSeconds = 0, uploadedCount = 0;
    var phonePending = 0, devicePending = 0, phonePendingCount = 0, devicePendingCount = 0;
    var allCount = 0, allSeconds = 0, otherUnuploadedSeconds = 0, otherUnuploadedCount = 0;
    var backupSeconds = 0, backupCount = 0;
    for (final wal in wals) {
      final scope = storageClearScopeOf(wal, ownerUid: ownerUid, nowSeconds: nowSeconds);
      if (scope == null) continue;
      final seconds = wal.seconds > 0 ? wal.seconds : 0;
      allCount++;
      allSeconds += seconds;
      if (scope == StorageClearScope.uploaded) {
        uploadedCount++;
        uploadedSeconds += seconds;
      } else if (scope == StorageClearScope.notUploadedOmi) {
        devicePendingCount++;
        devicePending += seconds;
      } else if (scope == StorageClearScope.notUploadedPhone) {
        phonePendingCount++;
        phonePending += seconds;
      } else if (scope == StorageClearScope.savedBackups) {
        backupCount++;
        backupSeconds += seconds;
      } else if (wal.status != WalStatus.synced) {
        // Refused, out-of-window, corrupted or unsupported audio: only Delete
        // everything removes it, and it was never uploaded.
        otherUnuploadedCount++;
        otherUnuploadedSeconds += seconds;
      }
    }
    // Fresh INFO supplies the duration when the pendant inventory has none.
    // An unlisted backlog contributes one row to the counts.
    final fresh = freshDeviceSeconds ?? 0;
    if (devicePending == 0 && fresh > 0) {
      devicePending = fresh;
      allSeconds += fresh;
      if (devicePendingCount == 0) {
        devicePendingCount++;
        allCount++;
      }
    }
    return StorageAmounts(
      uploadedSeconds: uploadedSeconds,
      uploadedCount: uploadedCount,
      phonePendingSeconds: phonePending,
      devicePendingSeconds: devicePending,
      phonePendingCount: phonePendingCount,
      devicePendingCount: devicePendingCount,
      allCount: allCount,
      allSeconds: allSeconds,
      otherUnuploadedSeconds: otherUnuploadedSeconds,
      otherUnuploadedCount: otherUnuploadedCount,
      savedBackupSeconds: backupSeconds,
      savedBackupCount: backupCount,
    );
  }

  /// Both sets of rows together (the working set and cold history, SCA-6336).
  StorageAmounts plus(StorageAmounts other) => StorageAmounts(
        uploadedSeconds: uploadedSeconds + other.uploadedSeconds,
        uploadedCount: uploadedCount + other.uploadedCount,
        phonePendingSeconds: phonePendingSeconds + other.phonePendingSeconds,
        devicePendingSeconds: devicePendingSeconds + other.devicePendingSeconds,
        phonePendingCount: phonePendingCount + other.phonePendingCount,
        devicePendingCount: devicePendingCount + other.devicePendingCount,
        allCount: allCount + other.allCount,
        allSeconds: allSeconds + other.allSeconds,
        otherUnuploadedSeconds: otherUnuploadedSeconds + other.otherUnuploadedSeconds,
        otherUnuploadedCount: otherUnuploadedCount + other.otherUnuploadedCount,
        savedBackupCount: savedBackupCount + other.savedBackupCount,
        savedBackupSeconds: savedBackupSeconds + other.savedBackupSeconds,
      );

  final int uploadedSeconds;
  final int uploadedCount;
  final int phonePendingSeconds;
  final int devicePendingSeconds;
  final int phonePendingCount;
  final int devicePendingCount;
  final int allCount;
  final int allSeconds;

  /// Audio only Delete everything removes that was never uploaded (refused,
  /// outside the recovery window, corrupted, unsupported). Deleting it is final.
  final int otherUnuploadedSeconds;
  final int otherUnuploadedCount;

  /// Phone copies of saved conversations ([StorageClearScope.savedBackups]).
  final int savedBackupSeconds;
  final int savedBackupCount;

  int get pendingSeconds => phonePendingSeconds + devicePendingSeconds;
  int get pendingCount => phonePendingCount + devicePendingCount;

  /// Everything Delete everything removes that is not already uploaded.
  int get unuploadedSeconds => pendingSeconds + otherUnuploadedSeconds;
  int get unuploadedCount => pendingCount + otherUnuploadedCount;
}

bool isDeviceStoredWal(Wal wal) => wal.storage == WalStorage.sdcard || wal.storage == WalStorage.flashPage;

/// The narrowest clear that removes [wal], or null when no clear touches it:
/// the live in-memory buffer, and audio the server accepted but has not
/// settled (it is neither safe to drop nor still waiting on the user).
StorageClearScope? storageClearScopeOf(Wal wal, {String? ownerUid, int? nowSeconds}) {
  if (wal.storage == WalStorage.mem || wal.audioReclaimed) return null;
  if (wal.storage == WalStorage.disk && ownerUid != null) {
    final owner = wal.ownerUid;
    if (wal.playbackCopy && !wal.isPlaybackCopyOf(ownerUid)) return null;
    if (owner != null && owner != 'legacy' && owner != ownerUid) return null;
  }
  switch (wal.status) {
    case WalStatus.synced:
      return walSafeForFreeUpSpace(wal, ownerUid: ownerUid) ? StorageClearScope.uploaded : StorageClearScope.all;
    case WalStatus.miss:
      if (isDeviceStoredWal(wal)) return StorageClearScope.notUploadedOmi;
      return walIsSavedConversationBackup(wal) ? StorageClearScope.savedBackups : StorageClearScope.notUploadedPhone;
    case WalStatus.corrupted:
    case WalStatus.outsideRecoveryWindow:
    case WalStatus.unsupportedAudio:
    case WalStatus.uploadRejected:
      return StorageClearScope.all;
    default:
      return null;
  }
}

/// Rows [scope] removes.
List<Wal> storageClearTargets(Iterable<Wal> wals, StorageClearScope scope, {String? ownerUid, int? nowSeconds}) =>
    wals.where((wal) {
      final own = storageClearScopeOf(wal, ownerUid: ownerUid, nowSeconds: nowSeconds);
      if (own == null) return false;
      return scope == StorageClearScope.all || own == scope;
    }).toList();

/// Identity that survives rediscovery. The pendant ring is one virtual row
/// rebuilt with a new id and display time on every read, so it is matched by
/// device; every other row by storage and id.
(WalStorage, String) storageClearIdentity(Wal wal) {
  final ring = wal.storage == WalStorage.sdcard && wal.fileNum == -1;
  return (wal.storage, ring ? 'ring:${wal.device}' : wal.id);
}

/// Compares [targets] with the re-read [current] rows.
///
/// A pendant ring that is still recording refills while it is cleared, so a
/// rebuilt ring row only counts as retained when it holds more audio than
/// could have been recorded during the clear itself ([elapsed] plus slack).
StorageClearOutcome verifyStorageClear({
  required List<Wal> targets,
  required Iterable<Wal> current,
  required Duration elapsed,
  required bool failed,
  int? nowSeconds,
  Set<Wal> retainedFiles = const {},
}) {
  final byIdentity = <(WalStorage, String), Wal>{};
  final remainingFiles = <String>{};
  for (final wal in current) {
    if (wal.storage == WalStorage.disk && wal.filePath != null) remainingFiles.add(wal.fileBasename);
    if (storageClearScopeOf(wal, nowSeconds: nowSeconds) == null) continue;
    byIdentity[storageClearIdentity(wal)] = wal;
  }
  final refillAllowance = elapsed.inSeconds + 30;
  var targetSeconds = 0, remainingSeconds = 0, remainingCount = 0, remainingDevice = 0;
  for (final target in targets) {
    final seconds = target.seconds > 0 ? target.seconds : 0;
    targetSeconds += seconds;
    // Even a row outside this scope (e.g. an accepted upload) can keep a file alive.
    if (retainedFiles.contains(target) ||
        (target.storage == WalStorage.disk &&
            target.filePath != null &&
            remainingFiles.contains(target.fileBasename))) {
      remainingCount++;
      remainingSeconds += seconds;
      continue;
    }
    final match = byIdentity[storageClearIdentity(target)];
    if (match == null) continue;
    final ring = match.storage == WalStorage.sdcard && match.fileNum == -1;
    if (ring && match.seconds <= refillAllowance) continue;
    final left = ring ? (match.seconds < seconds ? match.seconds : seconds) : seconds;
    remainingCount++;
    remainingSeconds += left;
    if (isDeviceStoredWal(match)) remainingDevice += left;
  }
  return StorageClearOutcome(
    targetSeconds: targetSeconds,
    targetCount: targets.length,
    remainingSeconds: remainingSeconds,
    remainingCount: remainingCount,
    remainingOnDeviceSeconds: remainingDevice,
    failed: failed,
  );
}
