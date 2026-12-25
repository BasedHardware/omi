// Keep consent-bound bytes stable through sparse receipt fallback and HTTP auth replay.
import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show compute, visibleForTesting;
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/persistent_isolate.dart';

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

/// Proof of the bytes one upload actually sent: for a receipt that may later let the phone drop its copy, or
/// a refusal that may let the same file go out again. Hashed only when one asks, and not on the UI isolate. An
/// interrupted or partial read proves nothing. Each new request invalidates the previous proof.
final class SentWalFile implements File {
  SentWalFile(this._file);
  final File _file;
  // The whole body as sent, never read again from the path. Null for no proof.
  List<List<int>>? _sent;
  // A body past [CheckedWalFile.maxBatchBytes] is hashed by a worker as it is sent instead of kept in memory.
  Digest? _streamed;
  int _generation = 0;

  /// SHA-256 of the last fully sent body, or null.
  Future<Digest?> get digest async => (await sentWalDigests([this])).single;

  @override
  String get path => _file.path;
  @override
  Uri get uri => _file.uri;
  @override
  Future<int> length() => _file.length();

  @override
  Stream<List<int>> openRead([int? start, int? end]) {
    _sent = null;
    _streamed = null;
    return _read(++_generation, (start ?? 0) == 0 && end == null, start, end);
  }

  Stream<List<int>> _read(int generation, bool whole, int? start, int? end) async* {
    var kept = whole ? <List<int>>[] : null;
    _StreamDigest? overflow;
    var length = 0;
    try {
      await for (final bytes in _file.openRead(start, end)) {
        length += bytes.length;
        // Decided by what was read, not by the file's size, which can grow while it is sent.
        if (kept != null && length > CheckedWalFile.maxBatchBytes) {
          overflow = _StreamDigest();
          for (final earlier in kept) {
            await overflow.add(earlier);
          }
          kept = null;
        }
        kept?.add(bytes);
        if (overflow != null) await overflow.add(bytes);
        yield bytes;
      }
      final digest = await overflow?.finish(length);
      if (generation != _generation) return;
      _sent = kept;
      _streamed = digest;
    } finally {
      overflow?.close();
    }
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
Future<Digest?> walFileDigest(File file) async => switch (file) {
      SentWalFile() || CheckedWalFile() => (await sentWalDigests([file])).single,
      _ => await compute(_digestOfPath, file.path, debugLabel: 'wal_file_digest'),
    };

Future<Digest> _digestOfPath(String path) => sha256.bind(File(path).openRead()).first;

/// SHA-256 of each body one upload sent, in order, all in one worker run. Null for a body with no proof.
Future<List<Digest?>> sentWalDigests(List<File> files) async {
  final sent = [
    for (final file in files)
      switch (file) {
        SentWalFile() => file._sent,
        CheckedWalFile() => [file._bytes],
        _ => null,
      }
  ];
  final bodies = _Bodies([for (final body in sent) body ?? const []]);
  final digests =
      await offUiIsolate(bodies.digests, size: bodies.length, threshold: 4096, debugName: 'wal_body_digest');
  return [
    for (final (i, file) in files.indexed)
      if (sent[i] != null && (file is! SentWalFile || identical(sent[i], file._sent)))
        digests[i]
      else
        file is SentWalFile ? file._streamed : null
  ];
}

// The worker receives the bytes alone.
final class _Bodies {
  const _Bodies(this.bodies);
  final List<List<List<int>>> bodies;

  int get length => bodies.fold(0, (sum, body) => body.fold(sum, (sum, chunk) => sum + chunk.length));

  List<Digest> digests() => [
        for (final chunks in bodies) _digestOf(chunks),
      ];

  static Digest _digestOf(List<List<int>> chunks) {
    final sink = _CompletedDigest();
    final hash = sha256.startChunkedConversion(sink);
    chunks.forEach(hash.add);
    hash.close();
    return sink.result!;
  }
}

/// Bodies hashed by a worker while they were sent, for tests.
@visibleForTesting
int walStreamDigestsForTesting = 0;

/// SHA-256 of a body too large to keep, one chunk at a time on its own worker. The caller waits for each chunk,
/// so at most one is in flight. A failure loses the proof and never the upload.
final class _StreamDigest {
  final _worker = PersistentIsolate('wal_stream_digest', _hashChunk);
  bool _failed = false;

  Future<void> add(List<int> bytes) async {
    if (_failed) return;
    try {
      await _worker.request<Object?>(bytes);
    } catch (error) {
      _failed = true;
      Logger.debug('Upload stream digest unavailable: $error');
    }
  }

  /// Null unless the worker hashed all [length] bytes: one that died and respawned has seen only the rest.
  Future<Digest?> finish(int length) async {
    if (_failed) return null;
    try {
      final (digest, hashed) = await _worker.request<(Digest, int)>(null);
      if (hashed != length) return null;
      walStreamDigestsForTesting++;
      return digest;
    } catch (error) {
      Logger.debug('Upload stream digest unavailable: $error');
      return null;
    }
  }

  void close() => unawaited(_worker.dispose());

  // Worker state: each worker hashes one body.
  static final _result = _CompletedDigest();
  static final _hash = sha256.startChunkedConversion(_result);
  static int _hashed = 0;

  static Object? _hashChunk(Object? message) {
    if (message is List<int>) {
      _hash.add(message);
      _hashed += message.length;
      return null;
    }
    if (message != null) return null; // [PersistentIsolate.stop]
    _hash.close();
    return (_result.result!, _hashed);
  }
}

class _CompletedDigest implements Sink<Digest> {
  Digest? result;
  @override
  void add(Digest data) => result = data;
  @override
  void close() {}
}
