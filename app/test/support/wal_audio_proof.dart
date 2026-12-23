// Only synthetic fixtures use this helper. Tests bind their actual file contents
// so replacing a file invalidates the original confirmation during cleanup.
import 'dart:async';
import 'dart:io';

import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'package:crypto/crypto.dart';

String confirmedDigest([List<int> bytes = const [1, 2, 3]]) => sha256.convert(bytes).toString();

/// Remove the old file at verification. Publish the new one after the missing stat
/// was sampled, before the caller can use that result.
final class ReappearingWal extends IOOverrides {
  final File file;
  final int probe;
  int _seen = 0;
  bool replaced = false;
  File get sidecar => File(nativeBatchGeolocationSidecarPath(file.path));

  ReappearingWal(this.file, {required this.probe});

  void _remove(String path) {
    if (path == file.path && ++_seen == probe) file.deleteSync();
  }

  FileStat _restore(String path, FileStat sampled) {
    if (path == file.path && sampled.type == FileSystemEntityType.notFound && !replaced) {
      replaced = true;
      file.writeAsBytesSync([9]);
      sidecar.writeAsBytesSync([8]);
    }
    return sampled;
  }

  @override
  Future<FileSystemEntityType> fseGetType(String path, bool followLinks) {
    _remove(path);
    return Zone.root.run(() => FileSystemEntity.type(path, followLinks: followLinks));
  }

  @override
  FileSystemEntityType fseGetTypeSync(String path, bool followLinks) {
    _remove(path);
    return super.fseGetTypeSync(path, followLinks);
  }

  @override
  Future<FileStat> stat(String path) async => _restore(path, await super.stat(path));

  @override
  FileStat statSync(String path) => _restore(path, super.statSync(path));
}
