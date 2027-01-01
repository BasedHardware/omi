// Publish Android recording files and their ownership receipts under exclusive names.
// A hold marks the pair while the writer finishes the move or copy.
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:ui' show IsolateNameServer;

import 'package:crypto/crypto.dart';
import 'package:ffi/ffi.dart';

final _lib = DynamicLibrary.process();
final _renameAt = _lib.lookupFunction<Int32 Function(Int32, Pointer<Utf8>, Int32, Pointer<Utf8>, Uint32),
    int Function(int, Pointer<Utf8>, int, Pointer<Utf8>, int)>('renameat2');
final _errno = _lib.lookupFunction<Pointer<Int32> Function(), Pointer<Int32> Function()>(
    Platform.isAndroid ? '__errno' : '__errno_location');

int? _rename(File source, File destination) {
  if (!_lib.providesSymbol('renameat2')) return null;
  return using((arena) {
    final from = source.path.toNativeUtf8(allocator: arena), to = destination.path.toNativeUtf8(allocator: arena);
    const atFdcwd = -100, noReplace = 1;
    final error = _errno();
    return _renameAt(atFdcwd, from, atFdcwd, to, noReplace) == 0 ? 0 : error.value;
  });
}

Future<void> _transfer(File source, File target, int length) async {
  final writer = await target.open(mode: FileMode.append);
  try {
    await for (final chunk in source.openRead(0, length)) {
      await writer.writeFrom(chunk);
    }
    await writer.flush();
  } finally {
    await writer.close();
  }
}

// Only a display hint. The filesystem hold remains authoritative for admission.
// The two Flutter engines share this registry, which dies with the process.
String _publicationKey(String path) => 'batch-publish-${sha256.convert(utf8.encode(path))}';

bool recordingPublicationActive(String path) => IsolateNameServer.lookupPortByName(_publicationKey(path)) != null;

/// Publish a verified part or a flushed temporary receipt. Android 10 lacks
/// the libc symbol. Some filesystems do not support RENAME_NOREPLACE.
Future<bool> publishAndroidRecording(
  File source,
  File target, {
  String? verifiedOwner,
  ({int bytes, FileStat stat})? torn,
  int? Function(File, File) rename = _rename,
  Future<void> Function(File, File)? transfer,
}) async {
  if (source.parent.path != target.parent.path) return false;
  const enosys = 38, einval = 22;
  try {
    final audio = target.path.endsWith('.bin');
    if (torn != null && (!audio || torn.bytes <= 0 || torn.bytes >= torn.stat.size)) return false;
    if (audio) {
      if (verifiedOwner == null || verifiedOwner.isEmpty || verifiedOwner == 'legacy') return false;
    } else if (!target.path.endsWith('.bin.owner.json')) {
      return false;
    }
    final base = audio ? target.path : target.path.substring(0, target.path.length - '.owner.json'.length);
    final hold = File('$base.hold');
    final receipt = File('$base.owner.json');
    if (await FileSystemEntity.type(source.path, followLinks: false) != FileSystemEntityType.file) return false;
    final key = _publicationKey(base);
    await hold.create(exclusive: true);
    var created = false, stamped = false, committed = false;
    RawReceivePort? signal;
    var registered = false;
    try {
      // Only the winner can advertise this transfer. A losing scan never
      // clears a different isolate's registration.
      signal = RawReceivePort()..keepIsolateAlive = false;
      registered = IsolateNameServer.registerPortWithName(signal.sendPort, key);
      // Both rename and copy can change ctime. Preserve the decision made
      // on the original, keeping the pair hidden until it is complete.
      if (audio) {
        if (await FileSystemEntity.type(target.path, followLinks: false) != FileSystemEntityType.notFound) return false;
        await receipt.create(exclusive: true);
        stamped = true;
        await receipt.writeAsString(jsonEncode({'uid': verifiedOwner}), flush: true);
      }
      // Never trim a torn source in place. A failed publish must leave its
      // original mtime and ctime available to the next ownership check.
      final error = torn == null ? rename(source, target) : null;
      if (error == 0) {
        committed = true;
        return true;
      }
      if (error != null && error != enosys && error != einval) return false;

      await target.create(exclusive: true);
      created = true;
      final before = torn?.stat ?? await source.stat();
      final length = torn?.bytes ?? before.size;
      final expected = await sha256.bind(source.openRead(0, length)).first;
      if (transfer == null) {
        await _transfer(source, target, length);
      } else {
        await transfer(source, target);
      }
      if (await target.length() != length ||
          await sha256.bind(target.openRead()).first != expected ||
          await sha256.bind(source.openRead(0, length)).first != expected) {
        return false;
      }
      final after = await source.stat();
      if (after.size != before.size || after.modified != before.modified || after.changed != before.changed) {
        return false;
      }
      await source.delete();
      committed = true;
      return true;
    } finally {
      try {
        if (!committed) {
          if (stamped) await receipt.delete();
          if (created) await target.delete();
        }
        await hold.delete();
      } finally {
        if (registered) IsolateNameServer.removePortNameMapping(key);
        signal?.close();
      }
    }
  } on FileSystemException {
    return false;
  } on ArgumentError {
    return false;
  }
}
