// Owns cross-engine batch journal locking on the Dart side via POSIX flock(2).
// Enforces open-file-description mutual exclusion with Android JNI flock(2)
// (not process-scoped fcntl locks) so Flutter and native background Kotlin
// serialize safely even inside the same Android process.
import 'dart:ffi';
import 'dart:io';

import 'package:ffi/ffi.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;

/// An open-file-description OS lock handle shared with Android JNI `flock(2)`.
///
/// Releasing closes the underlying file description; process death also
/// releases the kernel lock automatically with no age-based reclamation.
class NativeBatchFileLock implements Finalizable {
  NativeBatchFileLock._posix(this._stream, this._fd) : _windows = null {
    _finalizer.attach(this, _stream!, detach: this);
  }

  NativeBatchFileLock._windows(this._windows)
      : _stream = null,
        _fd = -1;

  static const int _lockEx = 2;
  static const int _lockNb = 4;
  static const int _lockUn = 8;
  static const int _eintr = 4;

  static final _lib = DynamicLibrary.process();
  static final _fopen = _lib.lookupFunction<Pointer<Void> Function(Pointer<Utf8>, Pointer<Utf8>),
      Pointer<Void> Function(Pointer<Utf8>, Pointer<Utf8>)>('fopen');
  static final _fileno = _lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fileno');
  static final _fclose = _lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fclose');
  static final _flock = _lib.lookupFunction<Int32 Function(Int32, Int32), int Function(int, int)>(
    'flock',
  );
  static final _mkdir =
      _lib.lookupFunction<Int32 Function(Pointer<Utf8>, Uint32), int Function(Pointer<Utf8>, int)>('mkdir');
  static final _errno = _lib.lookupFunction<Pointer<Int32> Function(), Pointer<Int32> Function()>(
    Platform.isAndroid
        ? '__errno'
        : Platform.isMacOS || Platform.isIOS
            ? '__error'
            : '__errno_location',
  );
  static final _finalizer = NativeFinalizer(
    _lib.lookup<NativeFunction<Int32 Function(Pointer<Void>)>>('fclose').cast(),
  );

  final Pointer<Void>? _stream;
  final int _fd;
  final RandomAccessFile? _windows;
  bool _closed = false;

  static bool _isContendedErrno(int err) => err == 11 || err == 35;

  /// Non-blocking POSIX `flock(LOCK_EX | LOCK_NB)` on a fresh open file
  /// description. Returns `null` when another handle currently holds the lock.
  static NativeBatchFileLock? tryAcquireSync(String lockPath) {
    if (Platform.isWindows) return null;
    return using((arena) {
      final stream = _fopen(
        lockPath.toNativeUtf8(allocator: arena),
        'a+'.toNativeUtf8(allocator: arena),
      );
      if (stream == nullptr) {
        final err = _errno().value;
        throw FileSystemException(
          'opening native batch file lock',
          lockPath,
          OSError('fopen', err),
        );
      }
      final fd = _fileno(stream);
      while (true) {
        final rc = _flock(fd, _lockEx | _lockNb);
        if (rc == 0) {
          return NativeBatchFileLock._posix(stream, fd);
        }
        final err = _errno().value;
        if (err == _eintr) continue;
        _fclose(stream);
        if (_isContendedErrno(err)) return null;
        throw FileSystemException(
          'locking native batch file',
          lockPath,
          OSError('flock', err),
        );
      }
    });
  }

  static void _ensureParentDirSync(String filePath) {
    final slash = filePath.lastIndexOf('/');
    if (slash <= 0) return;
    final dirPath = filePath.substring(0, slash);
    final parts = dirPath.split('/');
    var current = dirPath.startsWith('/') ? '' : '.';
    for (final part in parts) {
      if (part.isEmpty) continue;
      current = '$current/$part';
      using((arena) {
        _mkdir(current.toNativeUtf8(allocator: arena), 0x1ED);
      });
    }
  }

  /// Blocking POSIX `flock(LOCK_EX)` on a fresh open file description.
  static NativeBatchFileLock acquireBlockingSync(String lockPath) {
    return using((arena) {
      final pathPtr = lockPath.toNativeUtf8(allocator: arena);
      final modePtr = 'a+'.toNativeUtf8(allocator: arena);
      var stream = _fopen(pathPtr, modePtr);
      if (stream == nullptr && _errno().value == 2) {
        _ensureParentDirSync(lockPath);
        stream = _fopen(pathPtr, modePtr);
      }
      if (stream == nullptr) {
        final err = _errno().value;
        throw FileSystemException(
          'opening native batch file lock',
          lockPath,
          OSError('fopen', err),
        );
      }
      final fd = _fileno(stream);
      while (true) {
        final rc = _flock(fd, _lockEx);
        if (rc == 0) {
          return NativeBatchFileLock._posix(stream, fd);
        }
        final err = _errno().value;
        if (err == _eintr) continue;
        _fclose(stream);
        throw FileSystemException(
          'locking native batch file',
          lockPath,
          OSError('flock', err),
        );
      }
    });
  }

  void releaseSync() {
    if (_closed) return;
    _closed = true;
    final stream = _stream;
    if (stream != null) {
      _finalizer.detach(this);
      while (_flock(_fd, _lockUn) != 0 && _errno().value == _eintr) {}
      _fclose(stream);
    }
  }

  Future<void> release() async {
    if (_closed) return;
    final windows = _windows;
    if (windows != null) {
      _closed = true;
      try {
        await windows.unlock();
      } finally {
        await windows.close();
      }
      return;
    }
    releaseSync();
  }
}

/// Acquires sorted, deduplicated `flock(2)` locks for every mobile batch file
/// in [audioFiles] before running [action], then releases them in reverse order.
Future<T> withNativeBatchFileLocks<T>(
  Iterable<File> audioFiles,
  Future<T> Function() action,
) async {
  final byPath = <String, File>{};
  for (final file in audioFiles) {
    if (file.uri.pathSegments.last.startsWith('audio_omimobilebatch') && file.path.endsWith('.bin')) {
      byPath[file.path] = file;
    }
  }
  final files = byPath.values.toList()..sort((a, b) => a.path.compareTo(b.path));
  final locks = <NativeBatchFileLock>[];
  try {
    for (final audio in files) {
      locks.add(await acquireNativeBatchFileLock(audio));
    }
    return await action();
  } finally {
    for (final lock in locks.reversed) {
      await lock.release();
    }
  }
}

/// Acquires one journal's companion `.lock` via `flock(2)` without parking the
/// Dart isolate in a blocking C call.
Future<NativeBatchFileLock> acquireNativeBatchFileLock(File audio) async {
  final lockFile = File('${audio.path}.lock');
  await lockFile.parent.create(recursive: true);
  if (Platform.isWindows) {
    final handle = await lockFile.open(mode: FileMode.append);
    try {
      while (true) {
        try {
          await handle.lock(FileLock.exclusive);
          return NativeBatchFileLock._windows(handle);
        } on FileSystemException catch (error) {
          if (error.osError?.errorCode != 11 && error.osError?.errorCode != 35) {
            rethrow;
          }
          await Future<void>.delayed(const Duration(milliseconds: 20));
        }
      }
    } catch (_) {
      await handle.close();
      rethrow;
    }
  }
  while (true) {
    final lock = NativeBatchFileLock.tryAcquireSync(lockFile.path);
    if (lock != null) return lock;
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
}

/// Test hook to exercise Android's `.budget.lock` path on host POSIX platforms.
@visibleForTesting
bool forceNativeBatchBudgetLockForTesting = false;

/// Synchronously serializes `.budget.lock` with Android's native background
/// batch writer using FFI `flock(2)` across the entire budget check and write.
/// No-op when [enabled] is false or on non-Android platforms (where no
/// concurrent native writer exists) unless [forceForTesting] or
/// [forceNativeBatchBudgetLockForTesting] is true.
T withNativeBatchBudgetLockSync<T>(
  Directory directory,
  T Function() action, {
  bool enabled = true,
  bool forceForTesting = false,
}) {
  if (!enabled ||
      Platform.isWindows ||
      (!Platform.isAndroid && !forceForTesting && !forceNativeBatchBudgetLockForTesting)) {
    return action();
  }
  final lock = NativeBatchFileLock.acquireBlockingSync(
    '${directory.path}/.budget.lock',
  );
  try {
    return action();
  } finally {
    lock.releaseSync();
  }
}
