// Keep consent-bound bytes stable through sparse receipt fallback and HTTP auth replay.
import 'dart:io';
import 'dart:typed_data';

/// Read-only file view for the uploader. Preserve names for manifests and ledger
/// lookups, but never reopen a path after its contents have been verified.
final class CheckedWalFile implements File {
  CheckedWalFile._(this.path, this.uri, this._bytes);

  // A 300-second 16 kHz PCM16 batch is under 10 MiB including frame headers.
  // Only an opt-out retry needs a snapshot. Keep exceptional sizes on disk.
  static const maxBatchBytes = 16 * 1024 * 1024;

  static Future<List<File>?> capture(List<File> files) async {
    var remaining = maxBatchBytes;
    final result = <File>[];
    try {
      for (final file in files) {
        final length = await file.length();
        if (length <= 0 || length > remaining) return null;
        final bytes = Uint8List(length);
        var offset = 0;
        await for (final chunk in file.openRead()) {
          if (chunk.length > length - offset) return null;
          bytes.setRange(offset, offset + chunk.length, chunk);
          offset += chunk.length;
        }
        if (offset != length) return null;
        result.add(CheckedWalFile._(file.path, file.uri, bytes));
        remaining -= length;
      }
    } on FileSystemException {
      return null;
    }
    return List.unmodifiable(result);
  }

  @override
  final String path;
  @override
  final Uri uri;
  final Uint8List _bytes;

  @override
  Future<int> length() async => _bytes.length;

  @override
  Future<Uint8List> readAsBytes() async => Uint8List.fromList(_bytes);

  @override
  Stream<List<int>> openRead([int? start, int? end]) async* {
    final last = end ?? _bytes.length;
    for (var pos = start ?? 0; pos < last; pos += 65536) {
      yield _bytes.sublist(pos, (pos + 65536).clamp(pos, last));
    }
  }

  @override
  Never noSuchMethod(Invocation invocation) => throw UnsupportedError('Only verified WAL reads are supported');
}
