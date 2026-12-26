import 'dart:async';

import 'package:omi/services/audio_sources/microphone_access.dart';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:path_provider/path_provider.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/recording_inventory.dart' show ownerIsAnotherAccount;
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/audio/wav_bytes.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/wal_file_manager.dart';

enum VoiceRecorderState { idle, recording, transcribing, transcribeSuccess, transcribeFailed, pendingRecovery }

typedef VoiceMessageTranscriber = Future<String> Function(List<File> audioFiles);
typedef VoiceWavSplitter = Future<List<File>> Function(File wavFile, int sampleRate, int channels);

class VoiceRecorderProvider extends ChangeNotifier {
  /// Where [account]'s unsent note is saved.
  static String _wavPathKey(String account) => '$_unnamedWavPathKey:$account';

  /// Where an older version saved the note, without its account. See [_claimUnnamedNote].
  static const _unnamedWavPathKey = 'voice_recorder_pending_wav_path';

  static String? get _signedInAccount {
    final auth = AuthService.instance;
    return auth.isSignedIn() ? auth.signingUid : null;
  }

  /// Maximum WAV chunk size in bytes (10 MB of PCM data per chunk).
  /// Each chunk gets its own 44-byte WAV header so the backend can decode it independently.
  static const maxChunkPcmBytes = 10 * 1024 * 1024;

  VoiceRecorderState _state = VoiceRecorderState.idle;
  String _transcript = '';
  bool _isProcessing = false;
  int _recordingGeneration = 0;

  /// The session that recorded the note.
  AuthSessionSnapshot? _session;

  // Disk-based recording: PCM chunks stream to a temp file instead of RAM
  IOSink? _pcmSink;
  File? _pcmFile;
  int _pcmBytesWritten = 0;

  /// Who the current note belongs to.
  String? _account;

  // Persisted WAV file for retry (kept until transcription succeeds or user closes)
  File? _wavFile;
  Future<File>? _wavConversion;

  // Audio visualization — more bars give the wave a denser, more "speech-like"
  // look that matches modern voice-mode designs.
  final List<double> _audioLevels = List.generate(50, (_) => 0.05);
  Timer? _waveformTimer;

  /// Ticks at ~60Hz while recording. Only the waveform listens to it; the
  /// provider itself notifies on state changes, so the chat composer is not
  /// rebuilt 60 times a second while the user dictates.
  final ValueNotifier<int> _waveformTick = ValueNotifier<int>(0);
  Listenable get waveformTick => _waveformTick;

  // Callbacks for UI integration
  Function(String transcript, bool autoSend)? _onTranscriptReady;
  VoidCallback? _onClose;

  // Set by the caller (e.g. tapping the send button mid-recording) before
  // processRecording() — instructs the chat page to send immediately after
  // filling the text field instead of waiting for a manual send tap.
  bool _autoSendRequested = false;
  void requestAutoSendOnNextTranscript() {
    _autoSendRequested = true;
  }

  final VoiceMessageTranscriber _transcribeVoiceMessage;
  final VoiceWavSplitter _splitWavFile;

  // Injected only by tests — ServiceManager is a singleton initialised from
  // native plumbing, so the mic is resolved lazily at call time otherwise.
  final IMicRecorderService? _micOverride;
  final bool _configuresIosAudioSession;

  VoiceRecorderProvider({
    VoiceMessageTranscriber? transcriber,
    VoiceWavSplitter? splitter,
    IMicRecorderService? mic,
    @visibleForTesting bool? configuresIosAudioSession,
  })  : _transcribeVoiceMessage = transcriber ?? transcribeVoiceMessage,
        _splitWavFile = splitter ?? splitWavFileIfNeeded,
        _micOverride = mic,
        _configuresIosAudioSession = configuresIosAudioSession ?? Platform.isIOS;

  IMicRecorderService get _mic => _micOverride ?? ServiceManager.instance().mic;

  VoiceRecorderState get state => _state;
  String get transcript => _transcript;
  bool get isProcessing => _isProcessing;
  List<double> get audioLevels => List.unmodifiable(_audioLevels);
  bool get isRecording => _state == VoiceRecorderState.recording;
  bool get isActive => _state != VoiceRecorderState.idle;
  bool get hasPendingRecording => _state == VoiceRecorderState.pendingRecovery;

  /// The accounts whose saved note was looked for in this run.
  final _checkedAccounts = <String>{};

  /// Offers the WAV file the signed-in account left in a previous run. Call this when chat opens, never when the
  /// recorder is created: the clean-up of a leaving account can be what creates it, with the next one signed in.
  Future<void> checkPendingRecording() async {
    final account = AuthService.instance.cachedAccountSession?.ownerUid;
    if (account == null || isActive || !_checkedAccounts.add(account)) return;
    var path = SharedPreferencesUtil().getString(_wavPathKey(account));
    if (path.isEmpty) path = await _claimUnnamedNote(account);
    if (isActive || AuthService.instance.cachedAccountSession?.ownerUid != account) return;
    if (path.isEmpty) return;

    final file = File(path);
    if (file.existsSync()) {
      _account = account;
      _wavFile = file;
      _session = AuthService.instance.cachedAccountSession;
      _state = VoiceRecorderState.pendingRecovery;
      notifyListeners();
    } else {
      // File was cleaned up externally — clear the stale preference
      await SharedPreferencesUtil().remove(_wavPathKey(account));
    }
  }

  /// Where the note that names nobody is, if nothing on this phone points to an account other than [account].
  /// Empty when there is none. What cannot be read or saved now is tried again: the note keeps its old place.
  Future<String> _claimUnnamedNote(String account) async {
    final prefs = SharedPreferencesUtil();
    final path = prefs.getString(_unnamedWavPathKey);
    if (path.isEmpty) return '';
    try {
      final documents = await getApplicationDocumentsDirectory();
      if (await LegacyRecordingOwners.anotherAccountIn(documents, account)) return '';
      final older = await LegacyRecordingOwners.read(documents);
      final recordings = await WalFileManager.loadIndexedWals();
      final owners = [...older.stamps.values, for (final recording in recordings) recording.ownerUid];
      if (owners.any((owner) => ownerIsAnotherAccount(owner, account))) return '';
      if (prefs.uid != account) return ''; // it left meanwhile, and took the note along
      if (await prefs.saveString(_wavPathKey(account), path)) await prefs.remove(_unnamedWavPathKey);
      return path;
    } catch (e) {
      Logger.debug('VoiceRecorderProvider: could not tell whose the older note is: ${e.runtimeType}');
      _checkedAccounts.remove(account);
      return '';
    }
  }

  void setCallbacks({Function(String transcript, bool autoSend)? onTranscriptReady, VoidCallback? onClose}) {
    _onTranscriptReady = onTranscriptReady;
    _onClose = onClose;
  }

  void clearCallbacks() {
    _onTranscriptReady = null;
    _onClose = null;
  }

  /// Drops the callbacks only while they are still [onTranscriptReady]'s, so a widget that
  /// replaced the owner keeps its own.
  void clearCallbacksOwnedBy(Function(String transcript, bool autoSend) onTranscriptReady) {
    if (identical(_onTranscriptReady, onTranscriptReady)) clearCallbacks();
  }

  /// Sign-out of [ownerUid]: discards its pending, recording or in-flight voice note so the next account can
  /// neither retry nor receive the previous account's audio or transcript. A saved note of another account stays.
  Future<void> clearUserData({required String ownerUid}) async {
    clearCallbacks();
    // A note chat did not open in this run is known only by its saved path.
    final saved = SharedPreferencesUtil().getString(_wavPathKey(ownerUid));
    if (!hasPendingRecording || _account == ownerUid) await discardRecording();
    if (saved.isNotEmpty) await _deleteWav(File(saved), ownerUid);
    // An older note without a name leaves with whoever leaves first, as it did in the version that saved it.
    final unnamed = SharedPreferencesUtil().getString(_unnamedWavPathKey);
    if (unnamed.isEmpty) return;
    await _deleteFile(File(unnamed));
    await SharedPreferencesUtil().remove(_unnamedWavPathKey);
  }

  static const _audioSessionChannel = MethodChannel('com.omi.ios/audioSession');

  // True while the Bluetooth session set up for this voice note is still active.
  // Left active, `.playAndRecord` + HFP keeps the iOS app unsuspended.
  bool _audioSessionActive = false;
  Timer? _audioSessionRetry;
  int _audioSessionRetries = 0;
  static const _maxAudioSessionRetries = 5;

  /// Deactivate the session [startRecording] configured. Skipped while any
  /// recorder holds the mic (ours is still stopping, or a conversation owns it):
  /// the recorder's onStop, a later stop path or the bounded retry timer tries
  /// again, since the provider sits idle and app-scoped after a voice note.
  /// Never throws.
  Future<void> _releaseAudioSession() async {
    if (!_audioSessionActive) return;
    if (!MicrophoneAccess.available) {
      _scheduleAudioSessionRetry();
      return;
    }
    _audioSessionActive = false;
    try {
      await _audioSessionChannel.invokeMethod('deactivate');
      _audioSessionRetries = 0;
    } catch (e) {
      // No channel off iOS (MissingPluginException): nothing to retry. Otherwise
      // iOS refused (e.g. I/O still running): retry shortly.
      if (e is! MissingPluginException) {
        _audioSessionActive = true;
        _scheduleAudioSessionRetry();
      }
      Logger.debug('VoiceRecorderProvider: Failed to deactivate audio session: $e');
    }
  }

  void _scheduleAudioSessionRetry() {
    if (_audioSessionRetry?.isActive == true || _audioSessionRetries >= _maxAudioSessionRetries) return;
    _audioSessionRetries++;
    _audioSessionRetry = Timer(Duration(seconds: 2 * _audioSessionRetries), () {
      unawaited(_releaseAudioSession());
    });
  }

  /// Starts a new voice note. Does nothing while one is recording, transcribing or waiting to be
  /// retried: a new note deletes the audio of the last one, so that takes an explicit discard.
  Future<void> startRecording() async {
    if (isActive) return;
    await _startNewRecording();
  }

  Future<void> _startNewRecording() async {
    final generation = ++_recordingGeneration;
    _session = AuthService.instance.cachedAccountSession;

    _state = VoiceRecorderState.recording;
    _transcript = '';
    _pcmBytesWritten = 0;

    // Clean up any previous WAV file
    final cleaned = _cleanupWavFile();
    _account = _signedInAccount;
    await cleaned;
    if (generation != _recordingGeneration) return;

    // Create a persisted PCM file for streaming audio to disk.
    final recordingsDir = await _recordingsDirectory();
    if (generation != _recordingGeneration) return;
    final pcm = File('${recordingsDir.path}/voice_recording_${DateTime.now().millisecondsSinceEpoch}.pcm');
    _pcmFile = pcm;
    // Create the file before opening the sink. IOSink.openWrite() may defer
    // file creation until the first event-loop turn, which can leave the
    // recording session with no visible PCM file immediately after a
    // successful start under load.
    await pcm.create();
    if (generation != _recordingGeneration) {
      await _deleteFile(pcm);
      return;
    }
    _pcmSink = pcm.openWrite();

    // Reset audio levels
    for (int i = 0; i < _audioLevels.length; i++) {
      _audioLevels[i] = 0.1;
    }
    notifyListeners();

    await Permission.microphone.request();
    if (generation != _recordingGeneration) return;

    // Configure audio session for Bluetooth before starting recorder.
    if (_configuresIosAudioSession && MicrophoneAccess.available) {
      _audioSessionRetry?.cancel();
      _audioSessionRetries = 0;
      try {
        await _audioSessionChannel.invokeMethod('configureForBluetooth');
        _audioSessionActive = true;
      } catch (e) {
        Logger.debug('VoiceRecorderProvider: Failed to configure audio session for Bluetooth: $e');
      }
    }
    if (generation != _recordingGeneration) {
      await _releaseAudioSession();
      return;
    }

    // Repaint at ~60Hz so the wave flows smoothly. Levels are shifted in
    // onByteReceived (audio callback rate, much faster than the UI), but the
    // canvas only re-renders on a tick — so a slower timer made the wave
    // appear frozen / laggy. Tick [waveformTick], not the whole provider.
    // omi-perf-allow: fast-periodic-timer -- ticks only waveformTick, which only the waveform paints from
    _waveformTimer = Timer.periodic(const Duration(milliseconds: 16), (_) {
      if (_state == VoiceRecorderState.recording) {
        _waveformTick.value++;
      }
    });

    try {
      await _mic.start(
        onByteReceived: (bytes) {
          if (generation == _recordingGeneration && _state == VoiceRecorderState.recording) {
            // Write to disk instead of accumulating in RAM
            _pcmSink?.add(bytes);
            _pcmBytesWritten += bytes.length;

            // Update audio visualization based on actual audio levels
            if (bytes.isNotEmpty) {
              double rms = 0;
              for (int i = 0; i < bytes.length - 1; i += 2) {
                int sample = bytes[i] | (bytes[i + 1] << 8);
                if (sample > 32767) {
                  sample = sample - 65536;
                }
                rms += sample * sample;
              }

              int sampleCount = bytes.length ~/ 2;
              if (sampleCount > 0) {
                rms = math.sqrt(rms / sampleCount) / 32768.0;
              } else {
                rms = 0;
              }

              // Wider dynamic range so quiet sections stay near zero and loud
              // peaks reach the full bar height. The 0.5 exponent boosts mid
              // levels so normal speech has visible amplitude.
              final level = math.pow(rms, 0.5).toDouble().clamp(0.02, 1.0);

              for (int i = 0; i < _audioLevels.length - 1; i++) {
                _audioLevels[i] = _audioLevels[i + 1];
              }
              _audioLevels[_audioLevels.length - 1] = level;
            }
          }
        },
        onRecording: () {
          if (generation != _recordingGeneration) return;
          Logger.debug('VoiceRecorderProvider: Recording started');
          _state = VoiceRecorderState.recording;
          // Reset audio levels
          for (int i = 0; i < _audioLevels.length; i++) {
            _audioLevels[i] = 0.1;
          }
          notifyListeners();
        },
        onStop: () {
          Logger.debug('VoiceRecorderProvider: Recording stopped');
          unawaited(_releaseAudioSession());
        },
        onInitializing: () {
          Logger.debug('VoiceRecorderProvider: Initializing');
        },
      );
    } catch (e) {
      if (generation != _recordingGeneration) return;
      // Mic contention (a conversation already holds the recorder) or a native
      // start failure. Never rethrows: this runs from a fire-and-forget tap
      // handler, so an escaping error is an unhandled async crash.
      Logger.debug('VoiceRecorderProvider: failed to start recording: $e');
      await _unwindFailedStart();
    }
  }

  /// Undo everything [startRecording] armed before handing the mic over — the
  /// waveform timer, the open PCM sink and its file — and return to idle so the
  /// chat bar drops back to the text field instead of wedging in `recording`.
  Future<void> _unwindFailedStart() async {
    final generation = _recordingGeneration;
    _waveformTimer?.cancel();
    _waveformTimer = null;
    final sink = _pcmSink;
    _pcmSink = null;
    final pcm = _pcmFile;
    _pcmFile = null;
    try {
      await sink?.close();
    } catch (e) {
      Logger.debug('Error closing PCM sink after failed start: $e');
    }
    await _deleteFile(pcm);
    await _releaseAudioSession();
    if (generation != _recordingGeneration) return;
    _pcmBytesWritten = 0;
    _autoSendRequested = false;
    _state = VoiceRecorderState.idle;
    for (int i = 0; i < _audioLevels.length; i++) {
      _audioLevels[i] = 0.1;
    }
    notifyListeners();
  }

  void stopRecording() {
    _waveformTimer?.cancel();
    _mic.stop();
    unawaited(_releaseAudioSession());
  }

  Future<void> processRecording() async {
    if (_isProcessing) return;
    // Every wait below can outlive this note: hold its own files, and look at the shared fields only
    // while it is still the current one.
    final generation = _recordingGeneration;
    final account = _account;
    final sink = _pcmSink;
    final pcm = _pcmFile;

    _state = VoiceRecorderState.transcribing;
    _isProcessing = true;
    notifyListeners();

    stopRecording();

    try {
      // Flush and close the PCM sink
      await sink?.flush();
      await sink?.close();
      if (generation != _recordingGeneration) return;
      _pcmSink = null;

      // Check minimum audio length (0.5 seconds at 16kHz PCM16 = 16000 bytes)
      const int minAudioBytes = 16000;
      final pcmLength = pcm != null && pcm.existsSync() ? await pcm.length() : _pcmBytesWritten;
      if (generation != _recordingGeneration) return;
      if (pcmLength < minAudioBytes) {
        Logger.debug('Audio too short ($pcmLength bytes), closing without error');
        close();
        // The note vanishes, so say why (H5).
        final l10n = globalNavigatorKey.currentContext?.l10n;
        if (l10n != null) AppSnackbar.showSnackbar(l10n.voiceNoteTooShort);
        return;
      }

      // Convert PCM file to WAV file (reads from disk, writes to disk — no full-file RAM copy)
      // Keep PCM file until WAV is confirmed on disk — if conversion fails, PCM is the only copy
      final conversion = _convertPcmFileToWavFile(pcm!, 16000, 1);
      _wavConversion = conversion;
      final wav = await conversion;
      if (generation != _recordingGeneration) {
        await _deleteFile(wav);
        return;
      }
      _wavConversion = null;
      _wavFile = wav;

      // Persist WAV path so user can retry if the app is closed
      if (account != null) await SharedPreferencesUtil().saveString(_wavPathKey(account), wav.path);
      if (generation != _recordingGeneration) {
        await _deleteWav(wav, account);
        return;
      }

      // WAV conversion succeeded — safe to delete PCM file now
      await _cleanupPcmFile();
      if (generation != _recordingGeneration) return;

      // Split into chunks if the WAV is large, then transcribe
      final chunks = await _splitWavFile(wav, 16000, 1);
      try {
        if (generation != _recordingGeneration) return;
        final transcript = await _transcribeVoiceMessage(chunks);
        if (generation != _recordingGeneration) return;
        if (transcript.trim().isNotEmpty) {
          _transcript = transcript;
          _state = VoiceRecorderState.transcribeSuccess;
          _isProcessing = false;
          notifyListeners();
          _deliverTranscript(transcript);
          close();
        } else {
          _markTranscriptionFailed(
            const VoiceTranscriptionException(statusCode: 200, outcome: 'empty_transcript', retryable: false),
            retry: false,
          );
        }
      } finally {
        _cleanupChunkFiles(chunks, wav);
      }
    } catch (e) {
      if (generation != _recordingGeneration) return;
      _wavConversion = null;
      _logTranscriptionFailure(e, retry: false);
      // Only clean up PCM if WAV exists (conversion succeeded).
      // If WAV conversion failed, keep PCM as the only surviving copy.
      if (_wavFile != null && _wavFile!.existsSync()) {
        await _cleanupPcmFile();
        if (generation != _recordingGeneration) return;
      }
      _state = VoiceRecorderState.transcribeFailed;
      _isProcessing = false;
      notifyListeners();
      _showTranscriptionFailedSnackbar(e);
    }
  }

  Future<void> retry() async {
    if (_wavFile != null && _wavFile!.existsSync()) {
      // Retry transcription with existing WAV file on disk (no re-encoding needed)
      await _retryTranscription();
    } else if (_pcmFile != null && _pcmFile!.existsSync()) {
      // WAV conversion failed but PCM survived — retry from PCM
      await processRecording();
    } else {
      // No audio survived, so there is nothing to protect.
      await _startNewRecording();
    }
  }

  Future<void> _retryTranscription() async {
    if (_isProcessing) return;
    final generation = _recordingGeneration;
    _session ??= AuthService.instance.cachedAccountSession; // Launch can find the note before the account is known.

    _state = VoiceRecorderState.transcribing;
    _isProcessing = true;
    notifyListeners();

    try {
      final wav = _wavFile!;
      final chunks = await _splitWavFile(wav, 16000, 1);
      try {
        if (generation != _recordingGeneration) return;
        final transcript = await _transcribeVoiceMessage(chunks);
        if (generation != _recordingGeneration) return;
        if (transcript.trim().isNotEmpty) {
          _transcript = transcript;
          _state = VoiceRecorderState.transcribeSuccess;
          _isProcessing = false;
          notifyListeners();
          _deliverTranscript(transcript);
          close();
        } else {
          _markTranscriptionFailed(
            const VoiceTranscriptionException(statusCode: 200, outcome: 'empty_transcript', retryable: false),
            retry: true,
          );
        }
      } finally {
        _cleanupChunkFiles(chunks, wav);
      }
    } catch (e) {
      if (generation != _recordingGeneration) return;
      _logTranscriptionFailure(e, retry: true);
      _state = VoiceRecorderState.transcribeFailed;
      _isProcessing = false;
      notifyListeners();
      _showTranscriptionFailedSnackbar(e);
    }
  }

  /// Chat takes the transcript while it is open. If it closed meanwhile, the words join the saved
  /// draft chat restores, since [close] is about to delete the audio. A draft belongs to one session.
  void _deliverTranscript(String transcript) {
    final autoSend = _autoSendRequested;
    _autoSendRequested = false;
    final onTranscriptReady = _onTranscriptReady;
    if (onTranscriptReady != null) {
      onTranscriptReady(transcript, autoSend);
      return;
    }
    final session = _session;
    if (session != null && !AuthService.instance.isSessionSnapshotCurrent(session)) return;
    final prefs = SharedPreferencesUtil();
    prefs.chatMessageDraft = appendDictation(prefs.chatMessageDraft, transcript);
  }

  /// [transcript] after whatever is already [typed].
  static String appendDictation(String typed, String transcript) =>
      typed.trim().isEmpty ? transcript : '${typed.trimRight()} $transcript';

  static Future<Directory> _recordingsDirectory() async {
    final supportDir = await getApplicationSupportDirectory();
    final directory = Directory('${supportDir.path}/voice_recordings');
    if (!directory.existsSync()) {
      await directory.create(recursive: true);
    }
    return directory;
  }

  /// Convert a PCM file on disk to a WAV file on disk.
  /// Reads and writes in chunks to avoid loading the entire file into memory.
  static Future<File> _convertPcmFileToWavFile(File pcmFile, int sampleRate, int channels) async {
    final pcmLength = await pcmFile.length();
    final wavHeader = WavBytesUtil.getWavHeader(pcmLength, sampleRate, channelCount: channels);

    final recordingsDir = await _recordingsDirectory();
    final wavPath = '${recordingsDir.path}/voice_recording_${DateTime.now().millisecondsSinceEpoch}.wav';
    final wavFile = File(wavPath);
    final sink = wavFile.openWrite();

    try {
      // Stream PCM data in chunks — never loads entire file into RAM.
      sink.add(wavHeader);
      await for (final chunk in pcmFile.openRead()) {
        sink.add(chunk);
      }
      await sink.flush();
      await sink.close();
    } catch (_) {
      try {
        await sink.close();
      } finally {
        if (await wavFile.exists()) await wavFile.delete();
      }
      rethrow;
    }

    Logger.debug('WAV file created: $wavPath (${pcmLength + 44} bytes from $pcmLength PCM bytes)');
    return wavFile;
  }

  // Each takes the note's file out of the shared field before it waits, so the next note's file is never touched.
  Future<void> _cleanupPcmFile() {
    final pcm = _pcmFile;
    _pcmFile = null;
    return _deleteFile(pcm);
  }

  Future<void> _cleanupWavFile() {
    final wav = _wavFile;
    _wavFile = null;
    return _deleteWav(wav, _account);
  }

  static Future<void> _deleteFile(File? file) async {
    try {
      if (file != null && file.existsSync()) await file.delete();
    } catch (e) {
      Logger.debug('Error cleaning up voice note file: $e');
    }
  }

  static Future<void> _deleteWav(File? wav, String? account) async {
    await _deleteFile(wav);
    if (wav == null || account == null) return;
    final prefs = SharedPreferencesUtil();
    if (prefs.getString(_wavPathKey(account)) == wav.path) await prefs.remove(_wavPathKey(account));
  }

  /// Split a WAV file into multiple chunk files if it exceeds [maxChunkPcmBytes].
  /// Each chunk is a standalone WAV file with its own header.
  /// Returns the original file in a single-element list if no splitting is needed.
  @visibleForTesting
  static Future<List<File>> splitWavFileIfNeeded(File wavFile, int sampleRate, int channels) async {
    final fileLength = await wavFile.length();
    final pcmLength = fileLength - 44; // subtract WAV header

    if (pcmLength <= maxChunkPcmBytes) {
      return [wavFile];
    }

    final chunks = <File>[];
    final tempDir = await getTemporaryDirectory();
    final timestamp = DateTime.now().millisecondsSinceEpoch;
    final reader = wavFile.openRead(44); // skip the original WAV header

    int chunkIndex = 0;
    int pcmBytesRemaining = pcmLength;
    final buffer = BytesBuilder(copy: false);

    await for (final data in reader) {
      buffer.add(data);

      while (buffer.length >= maxChunkPcmBytes && pcmBytesRemaining > 0) {
        final chunkBytes = buffer.takeBytes();
        final chunkPcmSize = chunkBytes.length < maxChunkPcmBytes ? chunkBytes.length : maxChunkPcmBytes;

        final chunkFile = File('${tempDir.path}/voice_chunk_${timestamp}_$chunkIndex.wav');
        final sink = chunkFile.openWrite();
        sink.add(WavBytesUtil.getWavHeader(chunkPcmSize, sampleRate, channelCount: channels));
        sink.add(chunkBytes.sublist(0, chunkPcmSize));
        await sink.flush();
        await sink.close();

        chunks.add(chunkFile);
        pcmBytesRemaining -= chunkPcmSize;
        chunkIndex++;

        // Put leftover bytes back
        if (chunkBytes.length > chunkPcmSize) {
          buffer.add(chunkBytes.sublist(chunkPcmSize));
        }
      }
    }

    // Write remaining bytes as the final chunk
    if (buffer.length > 0) {
      final remaining = buffer.takeBytes();
      final chunkFile = File('${tempDir.path}/voice_chunk_${timestamp}_$chunkIndex.wav');
      final sink = chunkFile.openWrite();
      sink.add(WavBytesUtil.getWavHeader(remaining.length, sampleRate, channelCount: channels));
      sink.add(remaining);
      await sink.flush();
      await sink.close();
      chunks.add(chunkFile);
    }

    Logger.debug('Split WAV into ${chunks.length} chunks from $pcmLength PCM bytes');
    return chunks;
  }

  /// Clean up chunk files after transcription (but not the original WAV).
  void _cleanupChunkFiles(List<File> chunks, File wav) {
    for (final chunk in chunks) {
      // Don't delete the original WAV file — only delete split chunks
      if (chunk.path != wav.path) {
        try {
          if (chunk.existsSync()) chunk.deleteSync();
        } catch (e) {
          Logger.debug('Error cleaning up chunk file: $e');
        }
      }
    }
  }

  void _markTranscriptionFailed(Object error, {required bool retry}) {
    _logTranscriptionFailure(error, retry: retry);
    _state = VoiceRecorderState.transcribeFailed;
    _isProcessing = false;
    notifyListeners();
    _showTranscriptionFailedSnackbar(error);
  }

  /// Records why transcription failed in the shareable debug log. Never logs
  /// audio or transcript text — only the status, outcome and error type.
  void _logTranscriptionFailure(Object error, {required bool retry}) {
    final fields = <String, Object?>{'retry': retry};
    if (error is VoiceTranscriptionException) {
      fields['http_status'] = error.statusCode;
      fields['outcome'] = error.outcome;
      fields['retryable'] = error.retryable;
      fields['server_side'] = error.isServerSide;
      if (error.cause != null) fields['cause'] = error.cause;
    } else {
      fields['cause'] = error.runtimeType.toString();
    }
    Logger.debug('Voice message transcription failed: $fields');
    DebugLogManager.logEvent('voice_transcription_failed', fields);
  }

  void _showTranscriptionFailedSnackbar(Object error) {
    final context = globalNavigatorKey.currentContext;
    if (context == null) return;
    final serverSide = error is VoiceTranscriptionException && error.isServerSide;
    AppSnackbar.showSnackbarError(
      serverSide ? context.l10n.chatReplyServerError : context.l10n.voiceFailedToTranscribe,
    );
  }

  void close() {
    if (_state == VoiceRecorderState.idle) {
      return;
    }

    if (_state == VoiceRecorderState.recording) {
      stopRecording();
    }
    _waveformTimer?.cancel();
    _state = VoiceRecorderState.idle;
    _transcript = '';
    _isProcessing = false;
    _pcmBytesWritten = 0;
    _autoSendRequested = false;

    // Close PCM sink if still open
    _pcmSink?.close();
    _pcmSink = null;

    // Clean up temp files
    _cleanupPcmFile();
    _cleanupWavFile();
    unawaited(_releaseAudioSession());

    // Reset audio levels
    for (int i = 0; i < _audioLevels.length; i++) {
      _audioLevels[i] = 0.1;
    }

    notifyListeners();
    _onClose?.call();
  }

  /// Discard the active draft without entering the transcription path. Await
  /// sink closure before deleting files so a late disk write cannot recreate
  /// a recording after the user has cancelled it.
  Future<void> discardRecording() async {
    if (_state == VoiceRecorderState.idle) return;
    final generation = ++_recordingGeneration;
    if (_state == VoiceRecorderState.recording) stopRecording();
    _waveformTimer?.cancel();
    _waveformTimer = null;
    _state = VoiceRecorderState.idle;
    _transcript = '';
    _isProcessing = false;
    _pcmBytesWritten = 0;
    _autoSendRequested = false;
    // The next note can start during the waits below, so this one's files leave the shared fields first.
    final sink = _pcmSink;
    _pcmSink = null;
    final pcm = _pcmFile;
    _pcmFile = null;
    final wav = _wavFile;
    _wavFile = null;
    final account = _account;
    final conversion = _wavConversion;
    _wavConversion = null;
    try {
      await sink?.close();
    } catch (e) {
      Logger.debug('Error closing discarded PCM sink: $e');
    }
    try {
      await conversion;
    } catch (_) {
      // Conversion removes its partial WAV on failure.
    }
    await _deleteFile(pcm);
    await _deleteWav(wav, account);
    if (generation != _recordingGeneration) return;
    await _releaseAudioSession();
    if (generation != _recordingGeneration) return;
    for (int i = 0; i < _audioLevels.length; i++) {
      _audioLevels[i] = 0.1;
    }
    notifyListeners();
    _onClose?.call();
  }

  @override
  void dispose() {
    _waveformTimer?.cancel();
    _waveformTick.dispose();
    _pcmSink?.close();
    if (_state == VoiceRecorderState.recording) {
      _mic.stop();
    }
    _audioSessionRetry?.cancel();
    _audioSessionRetries = _maxAudioSessionRetries;
    unawaited(_releaseAudioSession());
    super.dispose();
  }
}
