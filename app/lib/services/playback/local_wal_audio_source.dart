// ignore_for_file: experimental_member_use
// A just_audio stream source over the phone's own recording files: decodes each WAL slice on
// demand so a recent conversation plays instantly without waiting for the server's audio build.
import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:just_audio/just_audio.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart' show walRowKey;
import 'package:omi/utils/audio/pcm_wav_header.dart';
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
        _tempDirectory = tempDirectory ?? (() async => (await getTemporaryDirectory()).path) {
    _ownerChanges = SharedPreferencesUtil().accountBtDeviceChanges.listen((_) {
      if (_session != SharedPreferencesUtil().accountSession) unawaited(dispose());
    });
  }

  final _session = SharedPreferencesUtil().accountSession;
  late final StreamSubscription<void> _ownerChanges;
  bool get _retired => _disposed || _session != SharedPreferencesUtil().accountSession;

  final WalWavDecoder _decoder;
  final Future<String> Function() _tempDirectory;
  final Map<String, Future<File?>> _decoded = {};
  bool _disposed = false;

  Future<File?> wavFor(Wal wal) {
    if (_retired) return Future.value(null);
    return _decoded[walRowKey(wal)] ??= () async {
      final file = await _decoder(wal, await _tempDirectory());
      if (_retired && file != null) {
        unawaited(file.delete().then((_) {}, onError: (_) {}));
        return null;
      }
      return file;
    }();
  }

  /// Starts decoding [wal] without waiting, so the next file is ready before playback reaches it.
  void prefetch(Wal wal) => unawaited(wavFor(wal));

  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    unawaited(_ownerChanges.cancel());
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

/// The byte window of a decoded 16-bit WAV that plays [skipSeconds] into the file for [seconds]
/// (null: to its end). Sample-aligned; the header stays the file's 44 bytes.
({int from, int to}) wavDataWindow({
  required int fileLength,
  required int sampleRate,
  required int channels,
  double skipSeconds = 0,
  double? seconds,
}) {
  const header = 44;
  final frame = 2 * channels;
  final bytesPerSecond = sampleRate * frame;
  int align(double bytes) => (bytes / frame).floor() * frame;
  final limit = fileLength < header ? header : fileLength;
  final from = (header + align(skipSeconds * bytesPerSecond)).clamp(header, limit);
  final to = seconds == null ? limit : (from + align(seconds * bytesPerSecond)).clamp(from, limit);
  return (from: from, to: to);
}

/// One recording file as a just_audio source: served from its decoded WAV, decoded on first
/// request. Lives inside a lazily prepared playlist, so only the file being played (and the next
/// one) is ever decoded. [skipSeconds] and [seconds] serve only the part placed on the
/// conversation's timeline: a head outside the conversation or overlapping the previous file is
/// cut, never played twice.
class LocalWalAudioSource extends StreamAudioSource {
  LocalWalAudioSource(this.wal, this.cache, {this.next, this.skipSeconds = 0, this.seconds})
      : super(tag: 'local:${wal.id}');

  final Wal wal;
  final LocalWalWavCache cache;
  final double skipSeconds;
  final double? seconds;

  /// The file after this one, decoded ahead once this one is requested.
  final Wal? next;

  @override
  Future<StreamAudioResponse> request([int? start, int? end]) async {
    final file = await cache.wavFor(wal);
    if (file == null) throw StateError('Local recording unavailable');
    if (next != null) cache.prefetch(next!);
    final window = wavDataWindow(
      fileLength: await file.length(),
      sampleRate: wal.sampleRate,
      channels: wal.channel,
      skipSeconds: skipSeconds,
      seconds: seconds,
    );
    final dataSize = window.to - window.from;
    final header =
        pcmWavHeader(sampleRate: wal.sampleRate, channels: wal.channel, bitsPerSample: 16, dataSize: dataSize);
    final length = header.length + dataSize;
    final from = (start ?? 0).clamp(0, length);
    final to = (end ?? length).clamp(from, length);
    Stream<List<int>> body() async* {
      if (from < header.length) yield header.sublist(from, to < header.length ? to : header.length);
      final dataFrom = (from - header.length).clamp(0, dataSize);
      final dataTo = (to - header.length).clamp(0, dataSize);
      if (dataTo > dataFrom) yield* file.openRead(window.from + dataFrom, window.from + dataTo);
    }

    return StreamAudioResponse(
      sourceLength: length,
      contentLength: to - from,
      offset: from,
      stream: body(),
      contentType: 'audio/wav',
    );
  }
}
