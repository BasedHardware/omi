// ignore_for_file: experimental_member_use
import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:just_audio/just_audio.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/wal_wav_worker.dart';

/// Decodes a WAL's frames to a playable WAV; [decodeWalToWav] unless a test fakes it.
typedef WalWavDecoder = Future<File?> Function(Wal wal, String tempDirectory);

/// Turns one recording file into a WAV in a background isolate (the existing Sync-page decoder:
/// Opus through opus_dart, PCM16 copied). Reads the WAL, never changes it.
Future<File?> decodeWalToWav(Wal wal, String tempDirectory) async {
  final path = await Wal.getFilePath(wal.filePath);
  if (path == null || !await File(path).exists()) return null;
  final isOpus = wal.codec.isOpusSupported();
  final result = await compute(
    decodeWalWorkItemInIsolate,
    WalWavWorkItem.decode(
      walId: wal.id,
      inputPath: path,
      memoryFrames: const [],
      tempDirectory: tempDirectory,
      isOpus: isOpus,
      sampleRate: wal.sampleRate,
      channels: wal.channel,
      bitsPerSample: isOpus || wal.codec == BleAudioCodec.pcm16 ? 16 : 8,
    ),
    debugLabel: 'decodeLocalConversationAudio',
  );
  return result.path == null ? null : File(result.path!);
}

/// The decoded WAVs of one player session. Each file decodes once, on first request, so the first
/// file is ready in a fraction of a second and the rest decode only as playback or a seek reaches
/// them. [dispose] deletes every WAV it made; the recordings themselves are never touched.
class LocalWalWavCache {
  LocalWalWavCache({WalWavDecoder? decoder, Future<String> Function()? tempDirectory})
      : _decoder = decoder ?? decodeWalToWav,
        _tempDirectory = tempDirectory ?? (() async => (await getTemporaryDirectory()).path);

  final WalWavDecoder _decoder;
  final Future<String> Function() _tempDirectory;
  final Map<String, Future<File?>> _decoded = {};
  bool _disposed = false;

  Future<File?> wavFor(Wal wal) {
    if (_disposed) return Future.value(null);
    return _decoded[wal.id] ??= () async {
      final file = await _decoder(wal, await _tempDirectory());
      if (_disposed && file != null) {
        unawaited(file.delete().then((_) {}, onError: (_) {}));
        return null;
      }
      return file;
    }();
  }

  /// Starts decoding [wal] without waiting, so the next file is ready before playback reaches it.
  void prefetch(Wal wal) => unawaited(wavFor(wal));

  Future<void> dispose() async {
    _disposed = true;
    final pending = List.of(_decoded.values);
    _decoded.clear();
    for (final future in pending) {
      try {
        final file = await future;
        if (file != null && await file.exists()) await file.delete();
      } catch (_) {
        // A temp WAV the OS already cleared is fine.
      }
    }
  }
}

/// One recording file as a just_audio source: served from its decoded WAV, decoded on first
/// request. Lives inside a lazily prepared playlist, so only the file being played (and the next
/// one) is ever decoded.
class LocalWalAudioSource extends StreamAudioSource {
  LocalWalAudioSource(this.wal, this.cache, {this.next}) : super(tag: 'local:${wal.id}');

  final Wal wal;
  final LocalWalWavCache cache;

  /// The file after this one, decoded ahead once this one is requested.
  final Wal? next;

  @override
  Future<StreamAudioResponse> request([int? start, int? end]) async {
    final file = await cache.wavFor(wal);
    if (file == null) throw StateError('Local recording unavailable');
    if (next != null) cache.prefetch(next!);
    final length = await file.length();
    final from = (start ?? 0).clamp(0, length);
    final to = (end ?? length).clamp(from, length);
    return StreamAudioResponse(
      sourceLength: length,
      contentLength: to - from,
      offset: from,
      stream: file.openRead(from, to),
      contentType: 'audio/wav',
    );
  }
}
