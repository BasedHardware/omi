// Manage Storage clear model: which recordings each clear removes, the hours
// of audio per storage row, and the verified outcome of a clear. Pure and
// synchronous; SyncProvider.clearStorage owns running a clear.
import 'package:omi/services/wals/wal.dart';

/// What a Manage Storage clear removes.
enum StorageClearScope {
  /// Phone copies of audio the server already turned into conversations.
  /// Loses nothing, so it never stops a transfer.
  uploaded,

  /// Audio not uploaded yet that is on this phone (recorded by the phone, or
  /// already read off the pendant). Lost for good.
  notUploadedPhone,

  /// Audio not uploaded yet that is still on the pendant. Lost for good.
  notUploadedOmi,

  /// All of the above, plus recordings that can no longer be uploaded.
  all;

  bool get isNotUploaded => this == notUploadedPhone || this == notUploadedOmi;
}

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
  });

  factory StorageAmounts.of(Iterable<Wal> wals, {int? freshDeviceSeconds}) {
    var uploadedSeconds = 0, uploadedCount = 0;
    var phonePending = 0, devicePending = 0, phonePendingCount = 0, devicePendingCount = 0;
    var allCount = 0, allSeconds = 0, otherUnuploadedSeconds = 0, otherUnuploadedCount = 0;
    for (final wal in wals) {
      final scope = storageClearScopeOf(wal);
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
    );
  }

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
StorageClearScope? storageClearScopeOf(Wal wal) {
  if (wal.storage == WalStorage.mem) return null;
  switch (wal.status) {
    case WalStatus.synced:
      // "Free up space" removes phone copies only; a synced row still listed
      // on a device store goes with Delete everything.
      return isDeviceStoredWal(wal) ? StorageClearScope.all : StorageClearScope.uploaded;
    case WalStatus.miss:
      return isDeviceStoredWal(wal) ? StorageClearScope.notUploadedOmi : StorageClearScope.notUploadedPhone;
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
List<Wal> storageClearTargets(Iterable<Wal> wals, StorageClearScope scope) => wals.where((wal) {
      final own = storageClearScopeOf(wal);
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
}) {
  final byIdentity = <(WalStorage, String), Wal>{};
  for (final wal in current) {
    if (storageClearScopeOf(wal) == null) continue;
    byIdentity[storageClearIdentity(wal)] = wal;
  }
  final refillAllowance = elapsed.inSeconds + 30;
  var targetSeconds = 0, remainingSeconds = 0, remainingCount = 0, remainingDevice = 0;
  for (final target in targets) {
    final seconds = target.seconds > 0 ? target.seconds : 0;
    targetSeconds += seconds;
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
