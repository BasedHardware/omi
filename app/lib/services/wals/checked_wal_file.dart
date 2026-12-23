// Keep consent-bound bytes stable through sparse receipt fallback and HTTP auth replay.
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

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

/// Hash the actual stream consumed by the upload. An interrupted or partial read
/// cannot grant a later retry. Each new request invalidates the previous digest.
final class SentWalFile implements File {
  SentWalFile(this._file);
  final File _file;
  Digest? _digest;
  Digest? get digest => _digest;
  int _generation = 0;

  @override
  String get path => _file.path;
  @override
  Uri get uri => _file.uri;
  @override
  Future<int> length() => _file.length();

  @override
  Stream<List<int>> openRead([int? start, int? end]) {
    _digest = null;
    return _read(++_generation, start, end);
  }

  Stream<List<int>> _read(int generation, int? start, int? end) async* {
    final sink = _CompletedDigest();
    final hash = sha256.startChunkedConversion(sink);
    await for (final bytes in _file.openRead(start, end)) {
      hash.add(bytes);
      yield bytes;
    }
    hash.close();
    if (generation == _generation && (start ?? 0) == 0 && end == null) _digest = sink.result;
  }

  @override
  Future<Uint8List> readAsBytes() async {
    final bytes = BytesBuilder(copy: false);
    await for (final chunk in openRead()) {
      bytes.add(chunk);
    }
    return bytes.takeBytes();
  }

  @override
  Never noSuchMethod(Invocation invocation) => throw UnsupportedError('Only upload reads are supported');
}

class _CompletedDigest implements Sink<Digest> {
  Digest? result;
  @override
  void add(Digest data) => result = data;
  @override
  void close() {}
}
