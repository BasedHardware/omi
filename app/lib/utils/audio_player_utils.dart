import 'dart:async';
import 'dart:io';

import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/free_disk_space.dart';
import 'package:flutter_sound/flutter_sound.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:omi/utils/share_sheet.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/pages/conversations/recording_display_date.dart';
import 'package:omi/utils/audio/wal_wav_worker.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/wal_cold_history.dart' show walRowKey;
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/waveform_utils.dart';

export 'package:omi/utils/audio/wal_wav_worker.dart' show OpusFrameDecoder;

/// Download all stopped before copying anything: the phone needs about [neededBytes] free.
class AudioExportNoSpace implements Exception {
  const AudioExportNoSpace(this.neededBytes);
  final int neededBytes;

  @override
  String toString() => 'AudioExportNoSpace($neededBytes)';
}

/// A file sheet can outlive its account, and a WAL can change in place while a WAV is built.
/// Hold the selected sources, not just device/second IDs shared by unrelated files.
class RecordingShareSelection {
  RecordingShareSelection(List<Wal> rows) : _rows = [for (final row in rows) (row, walRowKey(row))];

  final int _session = SharedPreferencesUtil().accountSession;
  final List<(Wal, String)> _rows;

  bool get isCurrent {
    final prefs = SharedPreferencesUtil();
    if (prefs.accountSession != _session) return false;
    for (final (row, key) in _rows) {
      if (row.ownerUid != null && row.ownerUid != prefs.uid) return false;
      if (walRowKey(row) != key) return false;
    }
    return true;
  }
}

class AudioPlayerUtils extends ChangeNotifier {
  // Singleton pattern
  static final AudioPlayerUtils _instance = AudioPlayerUtils._internal();
  static AudioPlayerUtils get instance => _instance;

  factory AudioPlayerUtils() => _instance;

  AudioPlayerUtils._internal() {
    _ownerChanges = SharedPreferencesUtil().accountBtDeviceChanges.listen((_) {
      if (_accountSession != SharedPreferencesUtil().accountSession) unawaited(clearUserData());
    });
  }

  late final StreamSubscription<void> _ownerChanges;

  FlutterSoundPlayer? _audioPlayer;
  Future<void> Function()? _releaseIosSession;
  Future<void> _playbackTransition = Future.value();
  int _playbackAttempt = 0;
  // Same-device cuts can share Wal.id. The row key includes the owner and the exact file path.
  String? _currentPlayingKey;
  bool _isProcessingAudio = false;

  Duration _currentPosition = Duration.zero;
  Duration _totalDuration = Duration.zero;
  StreamSubscription<PlaybackDisposition>? _positionSubscription;

  final Map<String, String> _audioFileCache = {};
  // Track every generated copy, including overlapping decodes of the same row.
  List<File> _temporaryCopies = [];
  int _accountSession = SharedPreferencesUtil().accountSession;
  int _generation = 0;
  String? _lastWorkerIsolateName;

  // The player outlives the account. Also handle a direct switch without a provider teardown.
  int _beginAudioJob() {
    if (_accountSession != SharedPreferencesUtil().accountSession) unawaited(clearUserData());
    return _generation;
  }

  bool _isCurrent(int generation) =>
      generation == _generation && _accountSession == SharedPreferencesUtil().accountSession;

  Future<void> clearUserData() async {
    _generation++;
    _accountSession = SharedPreferencesUtil().accountSession;
    final copies = _temporaryCopies;
    _temporaryCopies = [];
    _audioFileCache.clear();
    WaveformUtils.clearCache();
    await stopForConversationPlayback();
    for (final copy in copies) {
      await _removeCopy(copy);
    }
  }

  Future<void> _removeCopy(File copy) async {
    try {
      await copy.delete();
    } on FileSystemException catch (error) {
      // The OS may already have evicted a temporary WAV.
      if (error is! PathNotFoundException) {
        Logger.debug('Could not remove a temporary audio copy: ${error.runtimeType}');
      }
    }
  }

  @visibleForTesting
  OpusFrameDecoder? debugOpusFrameDecoder;

  @visibleForTesting
  String? get lastWorkerIsolateName => _lastWorkerIsolateName;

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

  bool isPlaying(Wal wal) =>
      _currentPlayingKey != null &&
      _accountSession == SharedPreferencesUtil().accountSession &&
      _currentPlayingKey == walRowKey(wal);

  bool canPlayOrShare(Wal wal) {
    if (wal.storage == WalStorage.sdcard && wal.fileNum == -1) {
      return false;
    }
    return (wal.filePath != null && wal.filePath!.isNotEmpty) ||
        wal.data.isNotEmpty ||
        wal.storage == WalStorage.sdcard;
  }

  Future<void> togglePlayback(Wal wal) async {
    if (_accountSession != SharedPreferencesUtil().accountSession) await clearUserData();
    if (!canPlayOrShare(wal)) {
      Logger.error('AudioPlayerUtils: Audio file not available for playback, WAL ${wal.id}');
      AppSnackbar.showSnackbarError(
        globalNavigatorKey.currentContext?.l10n.audioPlaybackUnavailable ?? 'Audio file is not available for playback',
      );
      return;
    }

    if (_isProcessingAudio && !isPlaying(wal)) return;
    await _selectPlayback(isPlaying(wal) ? null : wal);
  }

  /// Let the conversation player activate its own session after any pending WAL release.
  Future<void> stopForConversationPlayback() =>
      _currentPlayingKey == null ? _playbackTransition : _selectPlayback(null);

  Future<void> _selectPlayback(Wal? wal) {
    final attempt = ++_playbackAttempt;
    _currentPlayingKey = wal == null ? null : walRowKey(wal);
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
      _currentPlayingKey = null;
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
      if (isPlaying(wal)) {
        _currentPosition = disposition.position;
        _totalDuration = disposition.duration;
        notifyListeners();
      }
    });

    Timer.periodic(const Duration(milliseconds: 100), (timer) {
      if (!isPlaying(wal) || !(_audioPlayer?.isPlaying ?? false)) {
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
  /// background isolate and named for when its recording started. Reads only: the WALs and their
  /// files are left as they were. Throws when a WAL has no audio on this phone or a WAV cannot be
  /// built. The WAVs are deleted once the share sheet closes.
  Future<ShareResultStatus> shareWalsAsAudio(List<Wal> wals) async {
    final generation = _beginAudioJob();
    if (wals.isEmpty || !wals.every(canPlayOrShare)) {
      throw Exception('Audio file not available for sharing');
    }

    final shareDir = await _openShareDir();
    try {
      final names = <String>{};
      final files = <XFile>[];
      for (final wal in wals) {
        final audioFilePath = await _getOrCreateAudioFile(wal,
            tempDir: shareDir, outputPath: '${shareDir.path}/${datedWavName(wal.timerStart, names)}');
        if (!_isCurrent(generation)) return ShareResultStatus.dismissed;
        if (audioFilePath == null) {
          throw Exception('Unable to create shareable audio file');
        }
        files.add(XFile(audioFilePath, mimeType: 'audio/wav'));
      }

      final result = await SharePlus.instance.share(ShareParams(
        files: files,
        text: wals.length == 1 ? _recordingShareText(wals.single.timerStart) : 'Omi Audio Recordings (${wals.length})',
        // No widget to anchor to here; the fallback is only required to be non-zero.
        sharePositionOrigin: shareSheetOrigin(),
      ));

      if (result.status == ShareResultStatus.success) {
        Logger.debug('Audio file shared successfully');
      }
      return result.status;
    } finally {
      await _closeShareDir(shareDir);
    }
  }

  /// The phone's one audio export (Save All): one WAV per WAL and per entry of [files] (audio with
  /// no WAL, such as owner_unknown files), in one share sheet, each named for when its recording
  /// started. Unlike [shareWalsAsAudio], an item that cannot be decoded is skipped and counted, so
  /// one bad file never stops the rest; the result counts both. [onProgress] reports items done of
  /// the total as they are built. Reads only.
  /// Throws [AudioExportNoSpace] before building anything when the phone lacks room for the WAVs,
  /// and an [Exception] when nothing could be built. The WAVs are deleted once the share sheet closes.
  Future<({ShareResultStatus status, int saved, int skipped})> shareLocalAudio(
    List<Wal> wals,
    List<OrphanAudioExportFile> files, {
    void Function(int done, int total)? onProgress,
  }) async {
    final generation = _beginAudioJob();
    // Opening the folder first clears copies earlier saves left, so they never count against the room.
    final shareDir = await _openShareDir();
    try {
      // The copy must leave the phone above the floor where low storage starts deleting kept audio.
      // Android's share plugin copies every file once more into its own folder before the chooser opens.
      final needed =
          await exportWavBytes(wals, files) * (Platform.isAndroid ? 2 : 1) + LocalAudioRetention.lowDiskFloorBytes;
      final free = await _freeDiskBytes(shareDir.path);
      if (free != null && free < needed) throw AudioExportNoSpace(needed);

      final total = wals.length + files.length;
      final names = <String>{};
      final built = <XFile>[];
      var skipped = 0;
      onProgress?.call(0, total);
      for (final wal in wals) {
        try {
          final path = canPlayOrShare(wal)
              ? await _getOrCreateAudioFile(wal,
                  tempDir: shareDir, outputPath: '${shareDir.path}/${datedWavName(wal.timerStart, names)}')
              : null;
          if (path == null) {
            skipped++;
          } else {
            built.add(XFile(path, mimeType: 'audio/wav'));
          }
        } catch (e) {
          skipped++;
          Logger.error('Audio export: skipped a recording: $e');
        }
        onProgress?.call(built.length + skipped, total);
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
              outputPath: '${shareDir.path}/${datedWavName(file.info.timerStart, names)}',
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
        onProgress?.call(built.length + skipped, total);
      }
      if (!_isCurrent(generation)) return (status: ShareResultStatus.dismissed, saved: 0, skipped: 0);
      if (built.isEmpty) throw Exception('No audio on this phone could be saved');

      final result = await SharePlus.instance.share(ShareParams(
        files: built,
        text: built.length == 1 ? 'Omi Audio Recording' : 'Omi Audio Recordings (${built.length})',
        sharePositionOrigin: shareSheetOrigin(),
      ));
      return (status: result.status, saved: built.length, skipped: skipped);
    } finally {
      await _closeShareDir(shareDir);
    }
  }

  /// About how many bytes the WAVs of [wals] and [files] take: 16-bit samples for Opus and PCM16,
  /// 8-bit for PCM8, over each recording's length. A file with no row has its length estimated from
  /// its size, as the recording list does.
  @visibleForTesting
  static Future<int> exportWavBytes(List<Wal> wals, List<OrphanAudioExportFile> files) async {
    int bytesPerSample(BleAudioCodec codec) => codec.isOpusSupported() || codec == BleAudioCodec.pcm16 ? 2 : 1;
    var bytes = 0;
    for (final wal in wals) {
      bytes += 44 + wal.seconds * wal.sampleRate * wal.channel * bytesPerSample(wal.codec);
    }
    for (final file in files) {
      var size = file.bytes;
      if (size == null) {
        try {
          size = await File(file.path).length();
        } catch (_) {
          size = 0;
        }
      }
      if (size <= 0) continue;
      bytes += 44 + file.info.estimateSeconds(size) * file.info.sampleRate * bytesPerSample(file.info.codec);
    }
    return bytes;
  }

  @visibleForTesting
  Future<int?> Function()? debugFreeDiskBytes;

  /// Free bytes on the volume holding [path], or null when unknown (the export then goes ahead).
  Future<int?> _freeDiskBytes(String path) async {
    final override = debugFreeDiskBytes;
    if (override != null) return override();
    try {
      final bytes = await FreeDiskSpace.instance.bytes(path, fresh: true);
      // The iOS plugin answers 0 when it cannot read the volume.
      return bytes == null || bytes <= 0 ? null : bytes;
    } catch (e) {
      Logger.debug('Audio export: free space unknown: $e');
      return null;
    }
  }

  /// Saved WAVs: one folder per save under this one, deleted when that save's share sheet closes.
  static const _shareRoot = 'omi-shared-audio';
  final Set<String> _openShareDirs = {};
  int _shareDirCount = 0;

  /// A new, empty folder for one save. Anything else under [_shareRoot] that no save in progress
  /// owns is a copy an earlier save could not delete (the app closed while its share sheet was open,
  /// or a version that kept it until the next save), so it is removed first.
  Future<Directory> _openShareDir() async {
    final root = Directory('${(await getTemporaryDirectory()).path}/$_shareRoot');
    final dir = Directory('${root.path}/save-${DateTime.now().microsecondsSinceEpoch}-${_shareDirCount++}');
    _openShareDirs.add(dir.path);
    try {
      if (await root.exists()) {
        await for (final entry in root.list(followLinks: false)) {
          if (_openShareDirs.contains(entry.path)) continue;
          try {
            await entry.delete(recursive: true);
          } catch (e) {
            Logger.debug('Audio export: could not remove an earlier saved copy: $e');
          }
        }
      }
      await dir.create(recursive: true);
    } catch (_) {
      _openShareDirs.remove(dir.path);
      rethrow;
    }
    return dir;
  }

  /// Once the share sheet has closed the copies are not needed: iOS reports the result only after
  /// the share sheet and its activity are gone, and Android's share plugin copied every file into its
  /// own folder before the chooser opened.
  Future<void> _closeShareDir(Directory dir) async {
    try {
      if (await dir.exists()) await dir.delete(recursive: true);
    } catch (e) {
      Logger.debug('Audio export: could not remove the saved copy: $e');
    } finally {
      _openShareDirs.remove(dir.path);
    }
  }

  /// One WAV for a whole recording, oldest file first: a recording can be hundreds of short files,
  /// and sharing them one at a time is not practical. Recovery can skip unavailable files. When sharing the entire
  /// recording, require every selected file to contribute audio before opening the share sheet.
  /// Per-file decode and WAV combination run in a background isolate so multi-hour recordings do
  /// not block the UI isolate; the caller opens the share sheet on the main isolate.
  @visibleForTesting
  Future<File?> writeRecordingWav(List<Wal> wals, {required String outputPath, bool requireAllParts = false}) async {
    final sorted = [...wals]..sort((a, b) => a.timerStart.compareTo(b.timerStart));
    final playable = sorted.where(canPlayOrShare).toList();
    if (playable.isEmpty || (requireAllParts && playable.length != wals.length)) return null;

    final tempDir = await getTemporaryDirectory();
    final items = <WalWavWorkItem>[];
    for (final wal in playable) {
      // A complete share needs every original, even if a cached copy could still play.
      final item = await _prepareWalWavWorkItem(wal, tempDir: tempDir, reusePlayback: !requireAllParts);
      if (requireAllParts && item == null) return null;
      if (item != null) items.add(item);
    }
    if (items.isEmpty) return null;

    final result = await compute(
      buildRecordingWavInIsolate,
      RecordingWavJob(
          items: items, outputPath: outputPath, tempDirectory: tempDir.path, requireAllParts: requireAllParts),
      debugLabel: 'writeRecordingWav',
    );
    _lastWorkerIsolateName = result.isolateName;
    return result.path == null ? null : File(result.path!);
  }

  /// Without a trustworthy start time the recording has no date, here as on its own page.
  static String _recordingShareText(int startSeconds) {
    final date = recordingDisplayDate(startSeconds);
    return date == null ? 'Omi Audio Recording' : 'Omi Audio Recording - ${date.toString().split('.')[0]}';
  }

  Future<void> shareRecordingAsAudio(List<Wal> wals, {bool requireAllParts = false}) async {
    final selection = requireAllParts ? RecordingShareSelection(wals) : null;
    if (selection?.isCurrent == false) return;
    final generation = _beginAudioJob();
    final start = wals.map((w) => w.timerStart).reduce((a, b) => a < b ? a : b);
    final tempDir = await getTemporaryDirectory();
    final shareDir = await tempDir.createTemp('omi-recording-');
    try {
      final file = await writeRecordingWav(wals,
          requireAllParts: requireAllParts, outputPath: '${shareDir.path}/omi_recording_$start.wav');
      if (!_isCurrent(generation) || selection?.isCurrent == false) return;
      if (file == null) throw Exception('No audio on this phone for this recording');
      await SharePlus.instance.share(ShareParams(
        files: [XFile(file.path, mimeType: 'audio/wav')],
        text: _recordingShareText(start),
        sharePositionOrigin: shareSheetOrigin(),
      ));
    } finally {
      await _closeShareDir(shareDir);
    }
  }

  Future<WalWavWorkItem?> _prepareWalWavWorkItem(
    Wal wal, {
    Directory? tempDir,
    bool reusePlayback = true,
    String? outputPath,
  }) async {
    final cachedPath = reusePlayback ? _audioFileCache[walRowKey(wal)] : null;
    if (cachedPath != null && await File(cachedPath).exists()) {
      return WalWavWorkItem.cached(walId: wal.id, cachedWavPath: cachedPath);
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
      tempDirectory: (tempDir ?? await getTemporaryDirectory()).path,
      isOpus: isOpus,
      sampleRate: wal.sampleRate,
      channels: wal.channel,
      bitsPerSample: bitsPerSample,
      opusFrameDecoder: debugOpusFrameDecoder,
      outputPath: outputPath,
    );
  }

  /// [outputPath] names a saved copy; without it the WAV gets a unique temporary name.
  Future<String?> _getOrCreateAudioFile(Wal wal, {Directory? tempDir, String? outputPath}) async {
    final generation = _beginAudioJob();
    final cacheKey = walRowKey(wal);
    final item = await _prepareWalWavWorkItem(wal, tempDir: tempDir, outputPath: outputPath);
    if (item == null || !_isCurrent(generation)) return null;
    final cached = item.cachedWavPath;
    if (cached != null) {
      // A saved copy gets its own name and is deleted with its save; the playback file stays.
      return outputPath == null ? cached : (await File(cached).copy(outputPath)).path;
    }

    final result = await compute(
      decodeWalWorkItemInIsolate,
      item,
      debugLabel: 'decodeWalAudio',
    );
    _lastWorkerIsolateName = result.isolateName;
    final processedFilePath = result.path;

    if (processedFilePath != null && outputPath == null) {
      if (!_isCurrent(generation)) {
        await _removeCopy(File(processedFilePath));
        return null;
      }
      _temporaryCopies.add(File(processedFilePath));
      _audioFileCache[cacheKey] = processedFilePath;
    }

    return processedFilePath;
  }

  Future<void> seekToPosition(Duration position) async {
    if (_audioPlayer != null && _currentPlayingKey != null) {
      await _audioPlayer!.seekToPlayer(position);
      _currentPosition = position;
      notifyListeners();
    }
  }

  Future<void> skipForward({Duration duration = const Duration(seconds: 10)}) async {
    if (_audioPlayer != null && _currentPlayingKey != null) {
      final newPosition = _currentPosition + duration;
      final clampedPosition = newPosition > _totalDuration ? _totalDuration : newPosition;
      await seekToPosition(clampedPosition);
    }
  }

  Future<void> skipBackward({Duration duration = const Duration(seconds: 10)}) async {
    if (_audioPlayer != null && _currentPlayingKey != null) {
      final newPosition = _currentPosition - duration;
      final clampedPosition = newPosition < Duration.zero ? Duration.zero : newPosition;
      await seekToPosition(clampedPosition);
    }
  }

  Future<String?> ensureAudioFileExists(Wal wal) => _getOrCreateAudioFile(wal);

  Future<List<double>?> getWaveform(Wal wal) async {
    final path = canPlayOrShare(wal) ? await ensureAudioFileExists(wal) : null;
    return compute(WaveformUtils.generateWaveform, path);
  }

  @override
  void dispose() {
    _ownerChanges.cancel();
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
