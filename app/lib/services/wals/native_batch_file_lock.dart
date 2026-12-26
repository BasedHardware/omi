import 'dart:io';

/// Kernel-enforced cross-engine lock shared with Android's FileChannel.lock().
/// The lock has no age-based reclamation; process death releases it in the OS.
Future<T> withNativeBatchFileLocks<T>(
  Iterable<File> audioFiles,
  Future<T> Function() action,
) async {
  final files = audioFiles
      .where(
        (file) => file.uri.pathSegments.last.startsWith('audio_omimobilebatch') && file.path.endsWith('.bin'),
      )
      .toList()
    ..sort((a, b) => a.path.compareTo(b.path));
  final locks = <RandomAccessFile>[];
  try {
    for (final audio in files) {
      final lockFile = File('${audio.path}.lock');
      await lockFile.parent.create(recursive: true);
      final handle = await lockFile.open(mode: FileMode.append);
      locks.add(handle);
      await _lockExclusively(handle);
    }
    return await action();
  } finally {
    for (final handle in locks.reversed) {
      try {
        await handle.unlock();
      } finally {
        await handle.close();
      }
    }
  }
}

/// Acquires one journal's companion lock for recovery or retirement.
Future<RandomAccessFile> acquireNativeBatchFileLock(File audio) async {
  final lockFile = File('${audio.path}.lock');
  await lockFile.parent.create(recursive: true);
  final handle = await lockFile.open(mode: FileMode.append);
  await _lockExclusively(handle);
  return handle;
}

Future<void> _lockExclusively(RandomAccessFile handle) async {
  while (true) {
    try {
      await handle.lock(FileLock.exclusive);
      return;
    } on FileSystemException catch (error) {
      // Dart's platform lock call can surface EAGAIN instead of waiting for an
      // existing kernel lock. Retry that contention only; no age-based reclaim.
      if (error.osError?.errorCode != 11 && error.osError?.errorCode != 35) {
        rethrow;
      }
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
  }
}
