// Keep consent-bound bytes stable through sparse receipt fallback and HTTP auth replay.
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show compute;
import 'package:omi/utils/off_ui_isolate.dart';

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

/// Proof of the bytes one upload actually sent, for a refusal that may later let the same file go out again.
/// Almost no upload needs it, so the bytes are hashed only when one asks, and never on the UI isolate. An
/// interrupted or partial read cannot grant a later retry. Each new request invalidates the previous proof.
final class SentWalFile implements File {
  SentWalFile(this._file);
  final File _file;
  // The whole body as sent, never read again from the path. Null for no proof.
  List<List<int>>? _sent;
  int _generation = 0;

  /// SHA-256 of the last fully sent body. Null past [CheckedWalFile.maxBatchBytes]: a retry sends a
  /// [CheckedWalFile], which refuses that size anyway.
  Future<Digest?> get digest async {
    final sent = _sent;
    if (sent == null) return null;
    final result = await _hashOffUiIsolate(sent);
    return identical(sent, _sent) ? result : null;
  }

  @override
  String get path => _file.path;
  @override
  Uri get uri => _file.uri;
  @override
  Future<int> length() => _file.length();

  @override
  Stream<List<int>> openRead([int? start, int? end]) {
    _sent = null;
    return _read(++_generation, (start ?? 0) == 0 && end == null, start, end);
  }

  Stream<List<int>> _read(int generation, bool whole, int? start, int? end) async* {
    var kept = whole ? <List<int>>[] : null;
    var length = 0;
    await for (final bytes in _file.openRead(start, end)) {
      length += bytes.length;
      if (length > CheckedWalFile.maxBatchBytes) kept = null;
      kept?.add(bytes);
      yield bytes;
    }
    if (generation == _generation) _sent = kept;
  }

  @override
  Future<Uint8List> readAsBytes() async {
    // Copied: the caller may change what it gets, and [_sent] must stay what was read.
    final bytes = BytesBuilder();
    await for (final chunk in openRead()) {
      bytes.add(chunk);
    }
    return bytes.takeBytes();
  }

  @override
  Never noSuchMethod(Invocation invocation) => throw UnsupportedError('Only upload reads are supported');
}

/// SHA-256 of what [file] holds, or of what a [SentWalFile] sent. Null when a sent body has no proof.
Future<Digest?> walFileDigest(File file) => switch (file) {
      SentWalFile() => file.digest,
      CheckedWalFile() => _hashOffUiIsolate([file._bytes]),
      _ => _hashPath(file.path),
    };

Future<Digest> _hashPath(String path) => compute(_digestOfPath, path, debugLabel: 'wal_file_digest');

Future<Digest> _digestOfPath(String path) => sha256.bind(File(path).openRead()).first;

Future<Digest> _hashOffUiIsolate(List<List<int>> chunks) {
  final body = _Body(chunks);
  final size = chunks.fold(0, (sum, chunk) => sum + chunk.length);
  return offUiIsolate(body.digest, size: size, threshold: 4096, debugName: 'wal_body_digest');
}

// The worker receives the bytes alone.
final class _Body {
  const _Body(this.chunks);
  final List<List<int>> chunks;

  Digest digest() {
    final sink = _CompletedDigest();
    final hash = sha256.startChunkedConversion(sink);
    chunks.forEach(hash.add);
    hash.close();
    return sink.result!;
  }
}

class _CompletedDigest implements Sink<Digest> {
  Digest? result;
  @override
  void add(Digest data) => result = data;
  @override
  void close() {}
}
