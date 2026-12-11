import 'dart:async';
import 'dart:io';

import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';

import 'package:flutter_sound/flutter_sound.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:omi/utils/share_sheet.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/utils/audio/wal_wav_worker.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

export 'package:omi/utils/audio/wal_wav_worker.dart' show OpusFrameDecoder;

class AudioPlayerUtils extends ChangeNotifier {
  // Singleton pattern
  static final AudioPlayerUtils _instance = AudioPlayerUtils._internal();
  static AudioPlayerUtils get instance => _instance;

  factory AudioPlayerUtils() => _instance;

  AudioPlayerUtils._internal();

  FlutterSoundPlayer? _audioPlayer;
  Future<void> Function()? _releaseIosSession;
  Future<void> _playbackTransition = Future.value();
  int _playbackAttempt = 0;
  String? _currentPlayingId;
  bool _isProcessingAudio = false;

  Duration _currentPosition = Duration.zero;
  Duration _totalDuration = Duration.zero;
  StreamSubscription<PlaybackDisposition>? _positionSubscription;

  final Map<String, String> _audioFileCache = {};
  String? _lastWorkerIsolateName;

  @visibleForTesting
  OpusFrameDecoder? debugOpusFrameDecoder;

  @visibleForTesting
  String? get lastWorkerIsolateName => _lastWorkerIsolateName;

  String? get currentPlayingId => _currentPlayingId;
  bool get isProcessingAudio => _isProcessingAudio;
  Duration get currentPosition => _currentPosition;
  Duration get totalDuration => _totalDuration;

  double get playbackProgress {
    if (_totalDuration.inMilliseconds <= 0) return 0.0;
    final progress = _currentPosition.inMilliseconds.toDouble() / _totalDuration.inMilliseconds.toDouble();
    return progress.clamp(0.0, 1.0);
  }

  /// Lazily initialize the audio player only when needed
  Future<void> _ensurePlayerInitialized() async {
    final player = _audioPlayer ??= FlutterSoundPlayer();
    if (!player.isOpen()) {
      await player.openPlayer();
      // onProgress emits nothing unless a subscription interval is set (default 0ms).
      await player.setSubscriptionDuration(const Duration(milliseconds: 100));
    }
  }

  bool isPlaying(String id) => _currentPlayingId == id;

  bool canPlayOrShare(Wal wal) {
    if (wal.storage == WalStorage.sdcard && wal.fileNum == -1) {
      return false;
    }
    return (wal.filePath != null && wal.filePath!.isNotEmpty) ||
        wal.data.isNotEmpty ||
        wal.storage == WalStorage.sdcard;
  }

  Future<void> togglePlayback(Wal wal) async {
    if (!canPlayOrShare(wal)) {
      Logger.error('AudioPlayerUtils: Audio file not available for playback, WAL ${wal.id}');
      AppSnackbar.showSnackbarError(
        globalNavigatorKey.currentContext?.l10n.audioPlaybackUnavailable ?? 'Audio file is not available for playback',
      );
      return;
    }

    if (_isProcessingAudio && !isPlaying(wal.id)) return;
    await _selectPlayback(isPlaying(wal.id) ? null : wal);
  }

  /// Let the conversation player activate its own session after any pending WAL release.
  Future<void> stopForConversationPlayback() => _currentPlayingId == null ? _playbackTransition : _selectPlayback(null);

  Future<void> _selectPlayback(Wal? wal) {
    final attempt = ++_playbackAttempt;
    _currentPlayingId = wal?.id;
    _isProcessingAudio = true;
    _currentPosition = Duration.zero;
    _totalDuration = Duration.zero;
    _positionSubscription?.cancel();
    // An exit, new selection or completion can arrive while decoding or acquiring the session.
    // Finish the previous transition before touching the shared native player or audio session.
    _playbackTransition = _playbackTransition.then((_) => _applyPlayback(wal, attempt));
    notifyListeners();
    return _playbackTransition;
  }

  Future<void> _applyPlayback(Wal? wal, int attempt) async {
    if (attempt != _playbackAttempt) return;
    try {
      if (_audioPlayer?.isStopped == false) await _audioPlayer!.stopPlayer();
      await _releasePlaybackSession();
      if (wal == null || attempt != _playbackAttempt) return;

      await _ensurePlayerInitialized();
      final path = await _getOrCreateAudioFile(wal);
      if (attempt != _playbackAttempt) return;
      if (path == null) throw StateError('No playable audio file');
      if (Platform.isIOS) _releaseIosSession = await acquireWalPlaybackSession(AVAudioSession());
      if (attempt != _playbackAttempt) return;
      await _audioPlayer!.startPlayer(
        fromURI: path,
        whenFinished: () {
          if (attempt == _playbackAttempt) unawaited(_selectPlayback(null));
        },
      );
      if (attempt == _playbackAttempt) _setupPositionTracking(wal);
    } catch (error) {
      await _releasePlaybackSession();
      if (attempt != _playbackAttempt) return;
      _currentPlayingId = null;
      Logger.error('AudioPlayerUtils: Unable to change WAL playback: ${error.runtimeType}');
      AppSnackbar.showSnackbarError(
        globalNavigatorKey.currentContext?.l10n.audioPlaybackFailed ??
            'Unable to play audio. The file may be corrupted or missing.',
      );
    } finally {
      if (attempt == _playbackAttempt) {
        _isProcessingAudio = false;
        notifyListeners();
      }
    }
  }

  Future<void> _releasePlaybackSession() async {
    final release = _releaseIosSession;
    _releaseIosSession = null;
    try {
      await release?.call();
    } catch (error) {
      Logger.error('AudioPlayerUtils: Unable to release WAL playback session: ${error.runtimeType}');
    }
  }

  void _setupPositionTracking(Wal wal) {
    _positionSubscription?.cancel();
    _positionSubscription = _audioPlayer?.onProgress?.listen((disposition) {
      if (_currentPlayingId == wal.id) {
        _currentPosition = disposition.position;
        _totalDuration = disposition.duration;
        notifyListeners();
      }
    });

    Timer.periodic(const Duration(milliseconds: 100), (timer) {
      if (_currentPlayingId != wal.id || !(_audioPlayer?.isPlaying ?? false)) {
        timer.cancel();
        return;
      }

      if (_totalDuration.inMilliseconds > 0) {
        final estimatedPosition = _currentPosition + const Duration(milliseconds: 100);
        if (estimatedPosition <= _totalDuration) {
          _currentPosition = estimatedPosition;
          notifyListeners();
        }
      }
    });

    _totalDuration = Duration(seconds: wal.seconds);
    notifyListeners();
  }

  Future<void> shareAsAudio(Wal wal) async {
    await shareWalsAsAudio([wal]);
  }

  /// One WAV per WAL, all in one system share sheet (Save to Files on iOS). Each file is decoded in a
  /// background isolate. Reads only: the WALs and their files are left as they were. Throws when a
  /// WAL has no audio on this phone or a WAV cannot be built. The WAVs go in one folder that the next
  /// share empties first, so repeated saves of long recordings do not fill the phone.
  Future<ShareResultStatus> shareWalsAsAudio(List<Wal> wals) async {
    if (wals.isEmpty || !wals.every(canPlayOrShare)) {
      throw Exception('Audio file not available for sharing');
    }

    final shareDir = Directory('${(await getTemporaryDirectory()).path}/omi-shared-audio');
    // The previous share's files: its share sheet has closed by the time another share starts.
    if (await shareDir.exists()) await shareDir.delete(recursive: true);
    await shareDir.create(recursive: true);

    final files = <XFile>[];
    for (final wal in wals) {
      final audioFilePath = await _getOrCreateAudioFile(wal, forSharing: true, tempDir: shareDir);
      if (audioFilePath == null) {
        throw Exception('Unable to create shareable audio file');
      }
      files.add(XFile(audioFilePath, mimeType: 'audio/wav'));
    }

    String label(Wal wal) => DateTime.fromMillisecondsSinceEpoch(wal.timerStart * 1000).toString().split('.')[0];
    final result = await SharePlus.instance.share(ShareParams(
      files: files,
      text: wals.length == 1 ? 'Omi Audio Recording - ${label(wals.single)}' : 'Omi Audio Recordings (${wals.length})',
      // No widget to anchor to here; the fallback is only required to be non-zero.
      sharePositionOrigin: shareSheetOrigin(),
    ));

    if (result.status == ShareResultStatus.success) {
      Logger.debug('Audio file shared successfully');
    }
    return result.status;
  }

  /// The phone's one audio export (Save All): one WAV per WAL and per entry of [files] (audio with
  /// no WAL, such as owner_unknown files), in one share sheet. Unlike [shareWalsAsAudio], an item
  /// that cannot be decoded is skipped and counted, so one bad file never stops the rest. Reads
  /// only. Throws when nothing could be built.
  Future<({ShareResultStatus status, int saved, int skipped})> shareLocalAudio(
    List<Wal> wals,
    List<OrphanAudioExportFile> files, {
    void Function(int skipped)? onPartial,
  }) async {
    final shareDir = Directory('${(await getTemporaryDirectory()).path}/omi-shared-audio');
    // The previous share's files: its share sheet has closed by the time another share starts.
    if (await shareDir.exists()) await shareDir.delete(recursive: true);
    await shareDir.create(recursive: true);

    final built = <XFile>[];
    var skipped = 0;
    for (final wal in wals) {
      try {
        final path = canPlayOrShare(wal) ? await _getOrCreateAudioFile(wal, forSharing: true, tempDir: shareDir) : null;
        if (path == null) {
          skipped++;
        } else {
          built.add(XFile(path, mimeType: 'audio/wav'));
        }
      } catch (e) {
        skipped++;
        Logger.error('Audio export: skipped a recording: $e');
      }
    }
    for (final file in files) {
      try {
        final isOpus = file.info.codec.isOpusSupported();
        final result = await compute(
          decodeWalWorkItemInIsolate,
          WalWavWorkItem.decode(
            walId: 'orphan_${built.length}_$skipped',
            inputPath: file.path,
            memoryFrames: const [],
            tempDirectory: shareDir.path,
            isOpus: isOpus,
            sampleRate: file.info.sampleRate,
            channels: 1,
            bitsPerSample: isOpus ? 16 : (file.info.codec == BleAudioCodec.pcm16 ? 16 : 8),
            opusFrameDecoder: debugOpusFrameDecoder,
          ),
          debugLabel: 'decodeOrphanAudio',
        );
        _lastWorkerIsolateName = result.isolateName;
        if (result.path == null) {
          skipped++;
        } else {
          built.add(XFile(result.path!, mimeType: 'audio/wav'));
        }
      } catch (e) {
        skipped++;
        Logger.error('Audio export: skipped a file: $e');
      }
    }
    if (built.isEmpty) throw Exception('No audio on this phone could be saved');
    // A partial export says so before the share sheet opens, so a skipped file never reads as saved.
    if (skipped > 0) onPartial?.call(skipped);

    final result = await SharePlus.instance.share(ShareParams(
      files: built,
      text: built.length == 1 ? 'Omi Audio Recording' : 'Omi Audio Recordings (${built.length})',
      sharePositionOrigin: shareSheetOrigin(),
    ));
    return (status: result.status, saved: built.length, skipped: skipped);
  }

  /// One WAV for a whole recording, oldest file first: a recording can be hundreds of short files,
  /// and sharing them one at a time is not practical. Files with no audio on the phone are left out.
  /// Per-file decode and WAV combination run in a background isolate so multi-hour recordings do
  /// not block the UI isolate; the caller opens the share sheet on the main isolate.
  @visibleForTesting
  Future<File?> writeRecordingWav(List<Wal> wals, {required String outputPath}) async {
    final sorted = [...wals]..sort((a, b) => a.timerStart.compareTo(b.timerStart));
    final playable = sorted.where(canPlayOrShare).toList();
    if (playable.isEmpty) return null;

    final tempDir = await getTemporaryDirectory();
    final items = <WalWavWorkItem>[];
    for (final wal in playable) {
      final item = await _prepareWalWavWorkItem(wal, tempDir: tempDir, forSharing: true);
      if (item != null) items.add(item);
    }
    if (items.isEmpty) return null;

    final result = await compute(
      buildRecordingWavInIsolate,
      RecordingWavJob(items: items, outputPath: outputPath, tempDirectory: tempDir.path),
      debugLabel: 'writeRecordingWav',
    );
    _lastWorkerIsolateName = result.isolateName;
    return result.path == null ? null : File(result.path!);
  }

  Future<void> shareRecordingAsAudio(List<Wal> wals) async {
    final start = wals.map((w) => w.timerStart).reduce((a, b) => a < b ? a : b);
    final tempDir = await getTemporaryDirectory();
    final shareDir = await tempDir.createTemp('omi-recording-');
    File? file;
    try {
      file = await writeRecordingWav(wals, outputPath: '${shareDir.path}/omi_recording_$start.wav');
    } catch (_) {
      await shareDir.delete(recursive: true);
      rethrow;
    }
    if (file == null) {
      await shareDir.delete(recursive: true);
      throw Exception('No audio on this phone for this recording');
    }
    await SharePlus.instance.share(ShareParams(
      files: [XFile(file.path, mimeType: 'audio/wav')],
      text: 'Omi Audio Recording - ${DateTime.fromMillisecondsSinceEpoch(start * 1000).toString().split('.')[0]}',
      sharePositionOrigin: shareSheetOrigin(),
    ));
  }

  Future<WalWavWorkItem?> _prepareWalWavWorkItem(
    Wal wal, {
    required Directory tempDir,
    bool forSharing = false,
  }) async {
    final cacheKey = forSharing ? '${wal.id}_share' : wal.id;

    if (!forSharing && _audioFileCache.containsKey(cacheKey)) {
      final cachedPath = _audioFileCache[cacheKey]!;
      if (await File(cachedPath).exists()) {
        return WalWavWorkItem.cached(walId: wal.id, cachedWavPath: cachedPath);
      }
    }

    // Sharing reuses the already-decoded playback file (e.g. the one produced when
    // the waveform loaded) instead of decoding the whole recording again.
    if (forSharing) {
      final playbackCached = _audioFileCache[wal.id];
      if (playbackCached != null && await File(playbackCached).exists()) {
        return WalWavWorkItem.cached(walId: wal.id, cachedWavPath: playbackCached);
      }
    }

    // Resolve platform directories here; frame traversal and all byte conversion belong to the worker.
    String? audioFilePath;
    if (wal.filePath != null && wal.filePath!.isNotEmpty) {
      final path = await Wal.getFilePath(wal.filePath);
      if (path != null && await File(path).exists()) audioFilePath = path;
    }
    if (audioFilePath == null && wal.data.isEmpty) return null;

    final isOpus = wal.codec.isOpusSupported();
    final bitsPerSample = isOpus ? 16 : (wal.codec == BleAudioCodec.pcm16 ? 16 : 8);

    return WalWavWorkItem.decode(
      walId: wal.id,
      inputPath: audioFilePath,
      memoryFrames: audioFilePath == null ? wal.data : const [],
      tempDirectory: tempDir.path,
      isOpus: isOpus,
      sampleRate: wal.sampleRate,
      channels: wal.channel,
      bitsPerSample: bitsPerSample,
      opusFrameDecoder: debugOpusFrameDecoder,
    );
  }

  Future<String?> _getOrCreateAudioFile(Wal wal, {bool forSharing = false, Directory? tempDir}) async {
    final cacheKey = forSharing ? '${wal.id}_share' : wal.id;
    tempDir ??= await getTemporaryDirectory();
    final item = await _prepareWalWavWorkItem(wal, tempDir: tempDir, forSharing: forSharing);
    if (item == null) return null;
    if (item.cachedWavPath != null) return item.cachedWavPath;

    final result = await compute(
      decodeWalWorkItemInIsolate,
      item,
      debugLabel: 'decodeWalAudio',
    );
    _lastWorkerIsolateName = result.isolateName;
    final processedFilePath = result.path;

    if (processedFilePath != null && !forSharing) {
      _audioFileCache[cacheKey] = processedFilePath;
    }

    return processedFilePath;
  }

  Future<void> seekToPosition(Duration position) async {
    if (_audioPlayer != null && _currentPlayingId != null) {
      await _audioPlayer!.seekToPlayer(position);
      _currentPosition = position;
      notifyListeners();
    }
  }

  Future<void> skipForward({Duration duration = const Duration(seconds: 10)}) async {
    if (_audioPlayer != null && _currentPlayingId != null) {
      final newPosition = _currentPosition + duration;
      final clampedPosition = newPosition > _totalDuration ? _totalDuration : newPosition;
      await seekToPosition(clampedPosition);
    }
  }

  Future<void> skipBackward({Duration duration = const Duration(seconds: 10)}) async {
    if (_audioPlayer != null && _currentPlayingId != null) {
      final newPosition = _currentPosition - duration;
      final clampedPosition = newPosition < Duration.zero ? Duration.zero : newPosition;
      await seekToPosition(clampedPosition);
    }
  }

  String? getCachedAudioPath(String id) => _audioFileCache[id];

  Future<String?> ensureAudioFileExists(Wal wal) async {
    final cacheKey = wal.id;

    if (_audioFileCache.containsKey(cacheKey)) {
      final cachedPath = _audioFileCache[cacheKey]!;
      if (await File(cachedPath).exists()) {
        return cachedPath;
      }
    }

    return await _getOrCreateAudioFile(wal, forSharing: false);
  }

  @override
  void dispose() {
    _positionSubscription?.cancel();
    ++_playbackAttempt;
    unawaited(_playbackTransition.then((_) async {
      try {
        await _audioPlayer?.closePlayer();
      } finally {
        await _releasePlaybackSession();
      }
    }));
    super.dispose();
  }
}

/// Promote only an ambient session, which iOS silences with the Ring/Silent switch.
/// A microphone, CallKit, or another player keeps its existing session configuration.
Future<Future<void> Function()?> acquireWalPlaybackSession(AVAudioSession session) async {
  final category = await session.category;
  if (category != AVAudioSessionCategory.ambient && category != AVAudioSessionCategory.soloAmbient) return null;
  final options = await session.categoryOptions;
  final mode = await session.mode;
  if (await session.category != category) return null;
  final playbackOptions = category == AVAudioSessionCategory.ambient
      ? AVAudioSessionCategoryOptions.mixWithOthers
      : AVAudioSessionCategoryOptions.none;
  await session.setCategory(AVAudioSessionCategory.playback, playbackOptions, AVAudioSessionMode.defaultMode);

  Future<bool> stillOwned() async =>
      await session.mode == AVAudioSessionMode.defaultMode &&
      await session.categoryOptions == playbackOptions &&
      await session.category == AVAudioSessionCategory.playback;

  Future<void> release() async {
    if (!await stillOwned()) return;
    try {
      await session.setActive(false, avOptions: AVAudioSessionSetActiveOptions.notifyOthersOnDeactivation);
    } finally {
      if (await stillOwned()) await session.setCategory(category, options, mode);
    }
  }

  try {
    if (!await session.setActive(true)) throw StateError('Audio session unavailable');
  } catch (_) {
    if (await stillOwned()) await session.setCategory(category, options, mode);
    rethrow;
  }
  return release;
}
