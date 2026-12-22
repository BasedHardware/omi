import 'dart:ffi';
import 'dart:io';
import 'dart:math';

import 'package:ffi/ffi.dart';

/// POSIX fcntl locks used by dart:io belong to the process. Foreground and
/// headless Flutter engines share a process, so use flock on separately opened
/// descriptions. The spawning isolate owns the handle until the worker exits,
/// including a kill in the middle of an asynchronous write. The worker locks
/// through a descriptor of its own, which the spawning isolate takes with
/// [dupFd] before the spawn and the worker [adopt]s: once the spawning isolate
/// exits, its handle is closed by garbage collection, maybe while the worker
/// still writes, and its number can then name any file opened next.
class WalIndexLockHandle implements Finalizable {
  WalIndexLockHandle._(this._stream, this.fd) {
    _finalizer.attach(this, _stream, detach: this);
  }
  final Pointer<Void> _stream;
  final int fd;
  bool _closed = false;
  static final _lib = DynamicLibrary.process();
  static final _open = _lib.lookupFunction<Pointer<Void> Function(Pointer<Utf8>, Pointer<Utf8>),
      Pointer<Void> Function(Pointer<Utf8>, Pointer<Utf8>)>('fopen');
  static final _fileno = _lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fileno');
  static final _dup = _lib.lookupFunction<Int32 Function(Int32), int Function(int)>('dup');
  static final _fdopen =
      _lib.lookupFunction<Pointer<Void> Function(Int32, Pointer<Utf8>), Pointer<Void> Function(int, Pointer<Utf8>)>(
          'fdopen');
  static final _closeFd = _lib.lookupFunction<Int32 Function(Int32), int Function(int)>('close');
  // fclose's integer return value is discarded by the native finalizer.
  static final _finalizer =
      NativeFinalizer(_lib.lookup<NativeFunction<Int32 Function(Pointer<Void>)>>('fclose').cast());
  static final _close = _lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fclose');
  static final _flock = _lib.lookupFunction<Int32 Function(Int32, Int32), int Function(int, int)>('flock');

  static WalIndexLockHandle? open(String path) {
    if (Platform.isWindows) return null;
    return using((arena) {
      final stream = _open(path.toNativeUtf8(allocator: arena), 'a+'.toNativeUtf8(allocator: arena));
      if (stream == nullptr) throw FileSystemException('opening WAL writer lock', path);
      return WalIndexLockHandle._(stream, _fileno(stream));
    });
  }

  /// A second descriptor on [fd]'s open file description, so it shares that
  /// description's lock. Null for null. Take it while the handle that owns
  /// [fd] is still held. The caller owns the result until it is [adopt]ed.
  static int? dupFd(int? fd) {
    if (fd == null) return null;
    final copy = _dup(fd);
    if (copy < 0) throw const FileSystemException('duplicating WAL writer lock');
    return copy;
  }

  static void closeFd(int fd) => _closeFd(fd);

  /// The handle that owns [fd] from now on; [fd] is closed here if that fails.
  /// Null for null.
  static WalIndexLockHandle? adopt(int? fd) {
    if (fd == null) return null;
    final stream = using((arena) => _fdopen(fd, 'a+'.toNativeUtf8(allocator: arena)));
    if (stream == nullptr) {
      _closeFd(fd);
      throw const FileSystemException('adopting WAL writer lock');
    }
    return WalIndexLockHandle._(stream, fd);
  }

  /// Also releases a lock taken through a duplicate, by a worker that was
  /// killed while it held it. Later calls do nothing.
  void close() {
    if (_closed) return;
    _closed = true;
    _finalizer.detach(this);
    _flock(fd, 8);
    _close(_stream);
  }
}

/// Called on the dedicated writer isolate only. The parent can kill a waiting
/// worker, so never park the isolate in a blocking native flock call.
class WalIndexLock {
  WalIndexLock(this.path, this.fd);
  final String path;
  final int? fd;
  RandomAccessFile? _windows;
  static final _errno =
      DynamicLibrary.process().lookupFunction<Pointer<Int32> Function(), Pointer<Int32> Function()>(Platform.isAndroid
          ? '__errno'
          : Platform.isMacOS || Platform.isIOS
              ? '__error'
              : '__errno_location');

  Future<void> acquire() async {
    final descriptor = fd;
    if (descriptor == null) {
      final lock = await File(path).open(mode: FileMode.append);
      try {
        await lock.lock(FileLock.blockingExclusive);
        _windows = lock;
      } catch (_) {
        await lock.close();
        rethrow;
      }
      return;
    }
    while (WalIndexLockHandle._flock(descriptor, 2 | 4) != 0) {
      final errno = _errno().value;
      if (errno != 4 && errno != 11 && errno != 35) {
        throw FileSystemException('locking WAL index', path, OSError('flock', errno));
      }
      await Future<void>.delayed(const Duration(milliseconds: 4));
    }
  }

  Future<void> release() async {
    final descriptor = fd;
    if (descriptor == null) {
      await _windows?.close();
      _windows = null;
    } else if (WalIndexLockHandle._flock(descriptor, 8) != 0) {
      throw FileSystemException('unlocking WAL index', path);
    }
  }
}

/// The version only fences live writers and cached readers. Restart durability
/// is defined by the snapshot and the checksummed journal, never by this file.
Future<String?> readWalWriterVersion(String path) async {
  try {
    return await File('$path.writer').readAsString();
  } on PathNotFoundException {
    return null;
  }
}

final _random = Random.secure();
final _writerId = List.generate(4, (_) => _random.nextInt(1 << 32).toRadixString(16).padLeft(8, '0')).join();
int _sequence = 0;
Future<String> advanceWalWriterVersion(String path) async {
  final version = '$_writerId:${++_sequence}';
  await File('$path.writer').writeAsString(version);
  return version;
}

Future<T> withWalIndexLock<T>(String path, Future<T> Function() operation) async {
  final lockPath = '$path.writer.lock';
  final handle = WalIndexLockHandle.open(lockPath);
  final lock = WalIndexLock(lockPath, handle?.fd);
  try {
    await lock.acquire();
    try {
      return await operation();
    } finally {
      await lock.release();
    }
  } finally {
    handle?.close();
  }
}
