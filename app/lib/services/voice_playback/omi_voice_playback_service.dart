// Plays Omi's spoken response when the user talks to the device via the
// hardware button. Ports the chunking + pipelined-playback architecture from
// `desktop/Desktop/Sources/FloatingControlBar/FloatingBarVoicePlaybackService.swift`.
// ignore_for_file: experimental_member_use

import 'dart:async';

import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_tts/flutter_tts.dart';

import 'package:omi/backend/http/api/tts.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/voice_playback/device_speaker_pcm.dart';
import 'package:omi/services/voice_playback/progressive_tts_audio_source.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/logger.dart';

/// Registry ints cannot be omitted. Lifecycles that never start audio report this.
const int _noAudioLatencyMs = -1;

/// Output snapshot taken once at the start of a playback attempt.
@visibleForTesting
class VoicePlaybackOutputSnapshot {
  final bool headphonesConnected;
  final bool checkFailed;
  final VoiceReplyPlaybackOutputRoute route;

  const VoicePlaybackOutputSnapshot({
    required this.headphonesConnected,
    required this.checkFailed,
    required this.route,
  });
}

/// Test seam for the process-wide playback singleton. Production leaves this null.
@visibleForTesting
class VoicePlaybackDebugHooks {
  final Future<Uint8List?> Function({
    required String text,
    String? voiceId,
    String outputFormat,
  })? synthesize;
  final TtsSynthesisRequest Function({required String text, String? voiceId})? synthesizeStream;
  final Future<void> Function(Uint8List bytes)? play;
  final Future<Duration> Function(ProgressiveTtsAudioSource source)? playStream;
  final Future<bool> Function(Uint8List pcm8kMono)? playOnDevice;
  final Future<void> Function()? stopPlayback;
  final Future<void> Function(String text)? speak;
  final Future<void> Function()? stopSpeak;
  final Future<VoicePlaybackOutputSnapshot> Function()? probeOutput;
  final Future<bool> Function()? probeOmiDeviceSpeaker;
  final Future<void> Function()? initialize;
  final Future<void> Function()? configureSession;
  final Future<void> Function(bool active)? setSessionActive;
  final DateTime Function()? now;
  final Future<void> Function(Duration duration)? delay;
  final Duration? streamStallTimeout;

  const VoicePlaybackDebugHooks({
    this.synthesize,
    this.synthesizeStream,
    this.play,
    this.playStream,
    this.playOnDevice,
    this.stopPlayback,
    this.speak,
    this.stopSpeak,
    this.probeOutput,
    this.probeOmiDeviceSpeaker,
    this.initialize,
    this.configureSession,
    this.setSessionActive,
    this.now,
    this.delay,
    this.streamStallTimeout,
  });
}

// Chunk-size heuristics ported verbatim from the desktop Swift service.
// First sentence should feel snappy, later sentences can batch more text to
// reduce round trips.
const int _firstChunkMinChars = 40;
const int _firstChunkIdealChars = 120;
const int _firstChunkMaxChars = 200;
const int _chunkMinChars = 320;
const int _chunkIdealChars = 520;
const int _chunkMaxChars = 800;

// Media usage so Android routes replies to Bluetooth A2DP headphones like any
// other media; the assistant usage can stay on the phone speaker or SCO.
const AudioSessionConfiguration _playbackSessionConfiguration = AudioSessionConfiguration(
  avAudioSessionCategory: AVAudioSessionCategory.playback,
  avAudioSessionMode: AVAudioSessionMode.voicePrompt,
  androidAudioAttributes: AndroidAudioAttributes(
    contentType: AndroidAudioContentType.speech,
    usage: AndroidAudioUsage.media,
  ),
  androidAudioFocusGainType: AndroidAudioFocusGainType.gain,
  androidWillPauseWhenDucked: false,
);

class OmiVoicePlaybackService {
  OmiVoicePlaybackService._();
  static final OmiVoicePlaybackService instance = OmiVoicePlaybackService._();

  NativePcmStreamPlayer? _playerField;
  NativePcmStreamPlayer? _previewPlayerField;
  FlutterTts? _fallbackTtsField;
  FlutterTts? _previewFallbackTtsField;
  NativePcmStreamPlayer get _player => _playerField ??= NativePcmStreamPlayer();
  NativePcmStreamPlayer get _previewPlayer => _previewPlayerField ??= NativePcmStreamPlayer();
  FlutterTts get _fallbackTts => _fallbackTtsField ??= FlutterTts();
  FlutterTts get _previewFallbackTts => _previewFallbackTtsField ??= FlutterTts();

  @visibleForTesting
  VoicePlaybackDebugHooks? debugHooks;

  Future<void>? _initFuture;
  int _beginAttemptSeq = 0;
  String? _activeMessageId;

  bool _lifecycleOpen = false;
  int _lifecycleToken = 0;
  DateTime? _lifecycleStartedAt;
  VoiceReplyPlaybackMode _lifecycleMode = VoiceReplyPlaybackMode.off;
  VoiceReplyPlaybackOutputRoute _lifecycleRoute = VoiceReplyPlaybackOutputRoute.unknown;
  int _chunksRequested = 0;
  int _chunksPlayed = 0;
  int _chunksDropped = 0;
  bool _usedFallback = false;
  VoiceReplyPlaybackFallbackReason _fallbackReason = VoiceReplyPlaybackFallbackReason.none;
  DateTime? _firstAudioAt;
  bool _sawFinal = false;

  // What the client already sent to synthesize, measured against the cumulative
  // streamed text. We always use `_spoken` as the slice boundary.
  int _spoken = 0;

  final List<_PendingSynthesis> _synthesisQueue = [];
  final List<_PlaybackChunk> _audioQueue = [];
  TtsSynthesisRequest? _activeSynthesisRequest;
  ProgressiveTtsAudioSource? _activeAudioSource;
  Completer<void>? _debugPlaybackCompletion;
  int _debugPlaybackCompletionSignals = 0;
  bool _synthesizing = false;
  bool _isPlayingQueue = false;
  bool _isPlayingOnDevice = false;

  /// True for voiceResponseMode == 3 (DevKit speaker). Kept separate from the
  /// analytics [VoiceReplyPlaybackMode] enum, which cannot grow new values.
  bool _routeToOmiDevice = false;
  bool _sessionActive = false;
  // The session was activated for a headphone probe and no reply owns it yet.
  bool _probeSessionPending = false;
  bool _pausedByInterruption = false;
  bool _previewActive = false;
  bool _previewOwnsSession = false;
  Completer<void>? _previewStopSignal;
  TtsSynthesisRequest? _previewSynthesisRequest;
  ProgressiveTtsAudioSource? _previewAudioSource;

  bool get isSpeaking =>
      _previewActive ||
      ((_sessionActive || _isPlayingOnDevice) &&
          (_isPlayingQueue || _isPlayingOnDevice || _audioQueue.isNotEmpty || _synthesizing));

  /// Every caller awaits the same initialization, so none proceeds while the
  /// audio session or PCM player is still being set up.
  Future<void> _ensureInitialized() {
    return _initFuture ??= _initialize().catchError((Object e) {
      _initFuture = null;
      throw e;
    });
  }

  Future<void> _initialize() async {
    final hooks = debugHooks;
    if (hooks != null) {
      await hooks.initialize?.call();
      return;
    }

    try {
      final session = await AudioSession.instance;
      await session.configure(_playbackSessionConfiguration);
      session.interruptionEventStream.listen(_onInterruption);
      // Stop immediately when headphones are unplugged mid-playback so the
      // reply doesn't suddenly blast out of the phone speaker in public.
      session.becomingNoisyEventStream.listen((_) {
        debugPrint('OmiVoicePlayback: headphones disconnected — interrupting');
        interrupt(source: VoiceReplyPlaybackInterruptSource.headphonesUnplugged);
      });
    } catch (e) {
      Logger.debug('OmiVoicePlaybackService: audio_session configure failed: $e');
    }

    try {
      await _player.open();
      await _previewPlayer.open();
    } catch (e) {
      Logger.debug('OmiVoicePlaybackService: PCM player initialization failed: $e');
    }

    try {
      await _fallbackTts.setSpeechRate(0.5);
      await _fallbackTts.setVolume(1.0);
      await _fallbackTts.setPitch(1.0);
      await _fallbackTts.awaitSpeakCompletion(true);
    } catch (_) {}
    try {
      await _previewFallbackTts.setSpeechRate(0.5);
      await _previewFallbackTts.setVolume(1.0);
      await _previewFallbackTts.setPitch(1.0);
      await _previewFallbackTts.awaitSpeakCompletion(true);
    } catch (_) {}
  }

  /// Plays one preview regardless of the saved response mode.
  /// Uses the same cloud voice as a real reply; falls back to system TTS unless [allowSystemFallback] is false.
  Future<void> playPreview(String text, {String? voiceId, bool allowSystemFallback = true}) async {
    final cleaned = _cleanedPlaybackText(text);
    if (cleaned.isEmpty) return;

    await _ensureInitialized();
    await _cancelPreview();
    // A settings preview must never cut off or close a real reply lifecycle.
    // The reply path owns the shared audio session while it is active.
    if (_realReplyInFlight) return;

    _previewOwnsSession = !_sessionActive;
    if (_previewOwnsSession) await _activateSession();

    final stopSignal = Completer<void>();
    _previewStopSignal = stopSignal;
    _previewActive = true;

    var fallbackText = cleaned;
    try {
      final request = _synthesize(cleaned, voiceId: voiceId);
      _previewSynthesisRequest = request;
      final audio = await request.response;
      if (!_previewActive || !identical(_previewStopSignal, stopSignal)) return;
      if (audio == null) throw TtsUnavailableException(503);

      final source = _sourceFor(audio);
      _previewAudioSource = source;
      final result = await Future.any<_CloudPlaybackResult?>([
        _playPreviewSource(source).then<_CloudPlaybackResult?>((value) => value),
        stopSignal.future.then<_CloudPlaybackResult?>((_) => null),
      ]);
      if (result == null || !_previewActive || !identical(_previewStopSignal, stopSignal)) return;
      if (result.transfer.state == ProgressiveTtsTransferState.failed) {
        fallbackText = _unplayedRemainder(cleaned, result, source);
        if (fallbackText.isNotEmpty) throw result.transfer.error ?? StateError('Preview TTS stream failed');
      }
    } catch (e) {
      if (_previewActive && identical(_previewStopSignal, stopSignal) && fallbackText.isNotEmpty) {
        if (!allowSystemFallback) rethrow;
        Logger.debug('OmiVoicePlaybackService: preview cloud voice failed, using system voice: $e');
        await _speakPreviewFallback(fallbackText);
      }
    } finally {
      if (identical(_previewStopSignal, stopSignal)) {
        _previewSynthesisRequest = null;
        _previewAudioSource = null;
        _previewActive = false;
        _previewStopSignal = null;
        final ownsSession = _previewOwnsSession;
        _previewOwnsSession = false;
        if (ownsSession && !_realReplyInFlight) await _deactivateSession();
      }
    }
  }

  /// Stops only an active onboarding preview; real reply playback is untouched.
  Future<void> stopPreview() async {
    await _cancelPreview();
  }

  /// Start a new response lifecycle. Cancels any prior in-flight playback.
  Future<void> beginResponse({required String messageId, bool Function()? canBegin}) async {
    final attempt = ++_beginAttemptSeq;
    try {
      await _beginResponse(attempt: attempt, messageId: messageId, canBegin: canBegin);
    } finally {
      // The latest attempt releases a probe-only session that no reply took
      // over, including one an older superseded attempt activated.
      if (attempt == _beginAttemptSeq && _probeSessionPending) {
        _probeSessionPending = false;
        await _deactivateSession();
      }
    }
  }

  Future<void> _beginResponse({required int attempt, required String messageId, bool Function()? canBegin}) async {
    bool stillCurrent() => attempt == _beginAttemptSeq && (canBegin?.call() ?? true);
    final startedAt = _now();
    final mode = SharedPreferencesUtil().voiceResponseMode;
    debugPrint('OmiVoicePlayback: beginResponse messageId=$messageId mode=$mode');
    if (mode == 0) {
      _emitSkip(
        mode: VoiceReplyPlaybackMode.off,
        skipReason: VoiceReplyPlaybackSkipReason.modeOff,
        outputRoute: VoiceReplyPlaybackOutputRoute.unknown,
      );
      return; // Off
    }

    await _ensureInitialized();
    if (!stillCurrent()) return;
    await _cancelPreview();
    if (!stillCurrent()) return;

    final VoicePlaybackOutputSnapshot output;
    final routeToOmiDevice = mode == 3;
    if (routeToOmiDevice) {
      final deviceReady = await _probeOmiDeviceSpeaker();
      if (!stillCurrent()) return;
      if (!deviceReady) {
        // Deliberate: mode 3 is wearable-speaker only. Do not fall back to the
        // phone here (same privacy idea as mode 1 skipping without headphones).
        // Mid-stream BLE failure still falls back to system TTS for that sentence.
        debugPrint('OmiVoicePlayback: no Omi speaker — skipping playback (mode=omi_device)');
        // Closed analytics enum has no dedicated no-device reason; `none` +
        // modeInt-equivalent unknown mode still records the skip.
        _emitSkip(
          mode: VoiceReplyPlaybackMode.unknown,
          skipReason: VoiceReplyPlaybackSkipReason.none,
          outputRoute: VoiceReplyPlaybackOutputRoute.bluetooth,
        );
        return;
      }
      output = const VoicePlaybackOutputSnapshot(
        headphonesConnected: false,
        checkFailed: false,
        // BLE wearable speaker — closest released output_route value.
        route: VoiceReplyPlaybackOutputRoute.bluetooth,
      );
    } else {
      // Preserve upstream active-session route probing for handset playback.
      if (!_sessionActive) _probeSessionPending = true;
      await _configurePlaybackSession();
      await _activateSession();
      if (!stillCurrent()) return;
      output = await _probeOutput();
      if (!stillCurrent()) return;
      // Mode 1 (headphones only): skip if no private-listening output is
      // connected so Omi never blasts a private answer out of the phone
      // speaker in public. Mode 2 (always) bypasses this gate.
      if (mode == 1 && !output.headphonesConnected) {
        debugPrint('OmiVoicePlayback: no headphones — skipping playback (mode=headphones)');
        _emitSkip(
          mode: VoiceReplyPlaybackMode.headphonesOnly,
          skipReason: output.checkFailed
              ? VoiceReplyPlaybackSkipReason.headphoneCheckFailed
              : VoiceReplyPlaybackSkipReason.noHeadphones,
          outputRoute: output.route,
        );
        return;
      }
    }

    if (_activeMessageId == messageId && isSpeaking) {
      // Same response actively in-flight; no-op (rapid-double-call guard).
      _probeSessionPending = false;
      return;
    }

    if (_lifecycleOpen && _activeMessageId != null && _activeMessageId != messageId) {
      _lifecycleToken++;
      _emit(
        outcome: VoiceReplyPlaybackOutcome.interrupted,
        interruptSource: VoiceReplyPlaybackInterruptSource.newVoiceQuery,
      );
    }

    // Admission can be revoked by another begin attempt, but prior audio must
    // still be cleared unless another response actually takes playback over.
    final cleanupOwner = _lifecycleToken;
    await _clearInFlightState(canContinue: () => cleanupOwner == _lifecycleToken);
    if (!stillCurrent()) return;
    final continuing = _lifecycleOpen && _activeMessageId == messageId;
    _probeSessionPending = false;
    _activeMessageId = messageId;
    _spoken = 0;
    _routeToOmiDevice = routeToOmiDevice;
    if (!continuing) {
      _openLifecycle(startedAt: startedAt, mode: _modeFromInt(mode), route: output.route);
    }

    // Phone audio session is only needed when we may play on the handset.
    if (!routeToOmiDevice) {
      await _activateSession();
      if (!stillCurrent()) {
        if (attempt == _beginAttemptSeq) await _deactivateSession();
        return;
      }
    }
  }

  /// True if at least one "private-listening" output is connected — AirPods
  /// (Bluetooth A2DP/LE/SCO), wired 3.5mm / Lightning headphones, USB headset,
  /// or AirPlay. False for the built-in speaker / earpiece alone.
  Future<VoicePlaybackOutputSnapshot> _probeOutput() async {
    final probe = debugHooks?.probeOutput;
    if (probe != null) return probe();
    try {
      final session = await AudioSession.instance;
      final devices = await session.getDevices(includeInputs: false);
      const headphoneTypes = <AudioDeviceType>{
        AudioDeviceType.bluetoothA2dp,
        AudioDeviceType.bluetoothLe,
        AudioDeviceType.bluetoothSco,
        AudioDeviceType.wiredHeadphones,
        AudioDeviceType.wiredHeadset,
        AudioDeviceType.usbAudio,
        AudioDeviceType.airPlay,
        AudioDeviceType.lineAnalog,
        AudioDeviceType.lineDigital,
      };
      final hit = devices.any((d) => headphoneTypes.contains(d.type));
      debugPrint('OmiVoicePlayback: headphones=$hit (devices=${devices.map((d) => d.type).toList()})');
      return VoicePlaybackOutputSnapshot(headphonesConnected: hit, checkFailed: false, route: _coarsenRoute(devices));
    } catch (e) {
      debugPrint('OmiVoicePlayback: headphone check failed: $e — skipping playback');
      // Fail closed: if we can't tell whether headphones are connected,
      // we'd rather stay silent than blast audio from the speaker.
      return const VoicePlaybackOutputSnapshot(
        headphonesConnected: false,
        checkFailed: true,
        route: VoiceReplyPlaybackOutputRoute.unknown,
      );
    }
  }

  /// Called on every streamed text update. [fullText] is the cumulative AI
  /// response so far. [isFinal] means this is the last chunk.
  void updateStreamingResponse({required String messageId, required String fullText, required bool isFinal}) {
    if (SharedPreferencesUtil().voiceResponseMode == 0) return;
    if (_activeMessageId != messageId) {
      Logger.log(
        'OmiVoicePlayback: updateStreamingResponse skipped — activeId=$_activeMessageId != incoming=$messageId',
      );
      return;
    }
    Logger.log('OmiVoicePlayback: updateStreamingResponse len=${fullText.length} isFinal=$isFinal spoken=$_spoken');
    if (isFinal) _sawFinal = true;

    final cleaned = _cleanedPlaybackText(fullText);
    if (_spoken >= cleaned.length && !isFinal) return;

    while (_spoken < cleaned.length) {
      final boundary = _nextChunkBoundary(
        cleaned,
        start: _spoken,
        isFirstChunk: _synthesisQueue.isEmpty && _audioQueue.isEmpty && !_isPlayingQueue,
        isFinal: isFinal,
      );
      if (boundary == null) {
        break; // Not enough text yet — wait for more.
      }
      final sentence = cleaned.substring(_spoken, boundary).trim();
      _spoken = boundary;
      if (sentence.isEmpty) continue;
      _synthesisQueue.add(_PendingSynthesis(sentence));
    }

    if (isFinal && _spoken < cleaned.length) {
      // Flush any trailing text as one final chunk regardless of thresholds.
      final tail = cleaned.substring(_spoken).trim();
      _spoken = cleaned.length;
      if (tail.isNotEmpty) _synthesisQueue.add(_PendingSynthesis(tail));
    }

    _drainSynthesis();
    if (isFinal && _lifecycleOpen && _isIdle) {
      _emit(outcome: _naturalOutcome());
    }
  }

  Future<void> interruptResponse({
    required String messageId,
    VoiceReplyPlaybackInterruptSource source = VoiceReplyPlaybackInterruptSource.none,
  }) async {
    if (_activeMessageId != messageId) return;
    await interrupt(source: source);
  }

  /// Immediately cancel all synthesis + playback.
  Future<void> interrupt({VoiceReplyPlaybackInterruptSource source = VoiceReplyPlaybackInterruptSource.none}) async {
    _beginAttemptSeq++;
    if (_lifecycleOpen) {
      _lifecycleToken++;
      _emit(outcome: VoiceReplyPlaybackOutcome.interrupted, interruptSource: source);
    }
    // A begin attempt can be skipped without taking playback ownership. Only
    // an admitted replacement lifecycle retires cleanup of this response.
    final owner = _lifecycleToken;
    bool stillCurrent() => owner == _lifecycleToken;
    await _cancelPreview();
    if (!stillCurrent()) return;
    _activeMessageId = null;
    _spoken = 0;
    _routeToOmiDevice = false;
    await _clearInFlightState(canContinue: stillCurrent);
    if (!stillCurrent()) return;
    await _stopFallback();
    if (!stillCurrent()) return;
    await _deactivateSession();
  }

  void _onInterruption(AudioInterruptionEvent event) {
    debugPrint(
      'OmiVoicePlayback: interruption begin=${event.begin} type=${event.type} '
      'activeId=$_activeMessageId isSpeaking=$isSpeaking pausedByInt=$_pausedByInterruption',
    );
    if (event.begin) {
      switch (event.type) {
        case AudioInterruptionType.duck:
          break;
        case AudioInterruptionType.pause:
          if (_player.isPlaying) {
            _pausedByInterruption = true;
            _player.pause();
          }
          break;
        case AudioInterruptionType.unknown:
          interrupt(source: VoiceReplyPlaybackInterruptSource.audioInterruption);
          break;
      }
    } else {
      switch (event.type) {
        case AudioInterruptionType.duck:
          break;
        case AudioInterruptionType.pause:
          if (_pausedByInterruption) {
            _pausedByInterruption = false;
            _player.resume();
          }
          break;
        case AudioInterruptionType.unknown:
          break;
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Internals
  // ---------------------------------------------------------------------------

  Future<void> _clearInFlightState({bool Function()? canContinue}) async {
    bool current() => canContinue?.call() ?? true;
    if (!current()) return;
    _synthesisQueue.clear();
    final request = _activeSynthesisRequest;
    _activeSynthesisRequest = null;
    await request?.cancel();
    if (!current()) return;
    final sources = <ProgressiveTtsAudioSource>{
      if (_activeAudioSource != null) _activeAudioSource!,
      for (final chunk in _audioQueue)
        if (chunk is _CloudPlaybackChunk) chunk.source,
    };
    _activeAudioSource = null;
    final debugCompletion = _debugPlaybackCompletion;
    _debugPlaybackCompletion = null;
    _debugPlaybackCompletionSignals = 0;
    if (debugCompletion != null && !debugCompletion.isCompleted) debugCompletion.complete();
    for (final source in sources) {
      await source.cancel();
      if (!current()) return;
    }
    _audioQueue.clear();
    _synthesizing = false;
    _isPlayingQueue = false;
    _isPlayingOnDevice = false;
    _pausedByInterruption = false;
    _cancelDevicePlayback();
    await _stopPlayback();
  }

  bool get _realReplyInFlight =>
      _lifecycleOpen ||
      (_activeMessageId != null &&
          (_sessionActive || _isPlayingOnDevice || _isPlayingQueue || _audioQueue.isNotEmpty || _synthesizing));

  Future<void> _cancelPreview() async {
    if (!_previewActive) return;
    final ownsSession = _previewOwnsSession;
    _previewActive = false;
    _previewOwnsSession = false;
    final stopSignal = _previewStopSignal;
    _previewStopSignal = null;
    if (stopSignal != null && !stopSignal.isCompleted) stopSignal.complete();
    final request = _previewSynthesisRequest;
    _previewSynthesisRequest = null;
    await request?.cancel();
    final source = _previewAudioSource;
    _previewAudioSource = null;
    await source?.cancel();
    await _stopPreviewPlayback();
    if (ownsSession && !_realReplyInFlight) await _deactivateSession();
  }

  Future<void> _drainSynthesis() async {
    if (_synthesizing) return;
    if (_synthesisQueue.isEmpty) return;
    final token = _lifecycleToken;
    _synthesizing = true;

    while (_synthesisQueue.isNotEmpty && token == _lifecycleToken && _lifecycleOpen) {
      if (SharedPreferencesUtil().voiceResponseMode == 0) {
        await interrupt(source: VoiceReplyPlaybackInterruptSource.modeOff);
        break;
      }
      final pending = _synthesisQueue.removeAt(0);
      debugPrint('OmiVoicePlayback: synthesizing "${pending.text}"');
      _chunksRequested++;

      if (_routeToOmiDevice) {
        try {
          final bytes = await _synthesizeBytes(pending.text, outputFormat: 'pcm_16000');
          if (token != _lifecycleToken || !_lifecycleOpen) break;
          debugPrint('OmiVoicePlayback: got ${bytes?.length ?? 0} PCM bytes for device');
          if (bytes != null && bytes.isNotEmpty) {
            final played = await _playDeviceChunk(bytes, token: token);
            if (token != _lifecycleToken || !_lifecycleOpen) break;
            if (played) {
              _chunksPlayed++;
            } else {
              // Device path failed mid-stream — fall back to system TTS for this sentence.
              Logger.log('OmiVoicePlayback: device speaker failed — falling back to system voice');
              _fallbackReason = VoiceReplyPlaybackFallbackReason.noResponse;
              await _speakFallback(pending.text);
            }
          } else {
            _fallbackReason = VoiceReplyPlaybackFallbackReason.noResponse;
            await _speakFallback(pending.text);
          }
        } on TtsUnavailableException catch (e) {
          if (token != _lifecycleToken || !_lifecycleOpen) break;
          Logger.log('TTS unavailable (${e.statusCode}) — falling back to system voice');
          _fallbackReason = _fallbackReasonFromStatus(e.statusCode);
          await _speakFallback(pending.text);
          if (token != _lifecycleToken || !_lifecycleOpen) break;
          for (final rest in _synthesisQueue) {
            await _speakFallback(rest.text);
            if (token != _lifecycleToken || !_lifecycleOpen) break;
          }
          _synthesisQueue.clear();
          break;
        } catch (e) {
          if (token != _lifecycleToken || !_lifecycleOpen) break;
          Logger.debug('synthesizeSpeech failed: $e');
          _chunksDropped++;
        }
        continue;
      }

      TtsSynthesisRequest? request;
      try {
        request = _synthesize(pending.text);
        _activeSynthesisRequest = request;
        final audio = await request.response;
        if (token != _lifecycleToken || !_lifecycleOpen) break;
        if (audio != null) {
          final source = _sourceFor(audio);
          debugPrint('OmiVoicePlayback: TTS response streaming (length=${audio.contentLength ?? 'unknown'})');
          _audioQueue.add(_CloudPlaybackChunk(pending.text, source));
          _tryStartPlayback();
        } else {
          throw TtsUnavailableException(0);
        }
      } on TtsUnavailableException catch (e) {
        if (token != _lifecycleToken || !_lifecycleOpen) break;
        Logger.log('TTS unavailable (${e.statusCode}) — falling back to system voice');
        _fallbackReason = _fallbackReasonFromStatus(e.statusCode);
        _audioQueue.add(_FallbackPlaybackChunk(pending.text));
        for (final rest in _synthesisQueue) {
          _audioQueue.add(_FallbackPlaybackChunk(rest.text));
        }
        _synthesisQueue.clear();
        _tryStartPlayback();
        break;
      } catch (e) {
        if (token != _lifecycleToken || !_lifecycleOpen) break;
        Logger.debug('synthesizeSpeech failed: $e');
        _chunksDropped++;
      } finally {
        if (identical(_activeSynthesisRequest, request)) _activeSynthesisRequest = null;
      }
    }

    if (token == _lifecycleToken) {
      _synthesizing = false;
      _maybeFinish();
    }
  }

  Future<void> _speakFallback(String text) async {
    final token = _lifecycleToken;
    final startedAt = _now();
    try {
      if (_routeToOmiDevice) {
        await _activateSession();
        if (token != _lifecycleToken || !_lifecycleOpen) return;
      }
      if (debugHooks != null) {
        final speak = debugHooks!.speak;
        if (speak == null) {
          throw StateError('Voice playback test hooks are installed without a speak function');
        }
        await speak(text);
      } else {
        await _fallbackTts.speak(text);
      }
      if (token == _lifecycleToken && _lifecycleOpen) {
        _usedFallback = true;
        _noteFirstAudio(startedAt);
      }
    } catch (e) {
      Logger.debug('flutter_tts fallback failed: $e');
    }
  }

  void _tryStartPlayback() {
    if (_isPlayingQueue) return;
    unawaited(_drainPlaybackQueue());
  }

  Future<void> _drainPlaybackQueue() async {
    if (_isPlayingQueue) return;
    _isPlayingQueue = true;
    final token = _lifecycleToken;

    while (_audioQueue.isNotEmpty && token == _lifecycleToken && _lifecycleOpen) {
      final chunk = _audioQueue.removeAt(0);
      if (chunk is _FallbackPlaybackChunk) {
        await _speakFallback(chunk.text);
        continue;
      }

      final cloud = chunk as _CloudPlaybackChunk;
      _activeAudioSource = cloud.source;
      try {
        final result = await _playCloudChunk(cloud.source, token: token);
        if (token != _lifecycleToken || !_lifecycleOpen) break;
        if (result.started) {
          _chunksPlayed++;
        }
        if (result.transfer.state == ProgressiveTtsTransferState.failed) {
          if (!result.started) _chunksDropped++;
          _fallbackReason = VoiceReplyPlaybackFallbackReason.noResponse;
          final remainder = _unplayedRemainder(cloud.text, result, cloud.source);
          Logger.debug(
            'TTS stream failed after ${cloud.source.receivedBytes} bytes; '
            'fallback chars=${remainder.length}: ${result.transfer.error}',
          );
          if (remainder.isNotEmpty) _audioQueue.insert(0, _FallbackPlaybackChunk(remainder));
        }
        if (debugHooks?.playStream == null && debugHooks?.play != null) {
          if (_debugPlaybackCompletionSignals > 0) {
            _debugPlaybackCompletionSignals--;
          } else {
            final completion = Completer<void>();
            _debugPlaybackCompletion = completion;
            await completion.future;
            if (identical(_debugPlaybackCompletion, completion)) _debugPlaybackCompletion = null;
          }
        }
      } catch (e) {
        Logger.debug('progressive TTS playback failed: $e');
        if (token != _lifecycleToken) break;
        _chunksDropped++;
      } finally {
        if (identical(_activeAudioSource, cloud.source)) _activeAudioSource = null;
      }
    }

    if (token != _lifecycleToken) return;
    _isPlayingQueue = false;
    _debugPlaybackCompletionSignals = 0;
    _maybeFinish();
  }

  void _maybeFinish() {
    if (!_isIdle) return;
    // Small grace window so tail chunks from the SSE stream don't flap the
    // foreground service on/off rapidly. The session still deactivates when
    // the window elapses; a natural outcome waits until the stream is final
    // so a slow answer is not closed between chunks.
    final token = _lifecycleToken;
    _delay(const Duration(milliseconds: 500)).then((_) async {
      if (token != _lifecycleToken || !_isIdle) return;
      await _deactivateSession();
      if (token != _lifecycleToken || !_lifecycleOpen || !_isIdle || !_sawFinal) return;
      _emit(outcome: _naturalOutcome());
    });
  }

  Future<void> _configurePlaybackSession() async {
    final hooks = debugHooks;
    if (hooks != null) {
      await hooks.configureSession?.call();
      return;
    }
    try {
      final session = await AudioSession.instance;
      await session.configure(_playbackSessionConfiguration);
    } catch (e) {
      Logger.debug('OmiVoicePlaybackService: audio_session reconfigure failed: $e');
    }
  }

  Future<void> _activateSession() async {
    if (_sessionActive) return;
    _sessionActive = true;
    final hooks = debugHooks;
    if (hooks != null) {
      await hooks.setSessionActive?.call(true);
      return;
    }
    try {
      final session = await AudioSession.instance;
      await session.setActive(true);
    } catch (e) {
      _sessionActive = false;
      Logger.debug('OmiVoicePlaybackService: setActive(true) failed: $e');
    }
  }

  Future<void> _deactivateSession() async {
    if (!_sessionActive) return;
    _sessionActive = false;
    final hooks = debugHooks;
    if (hooks != null) {
      await hooks.setSessionActive?.call(false);
      return;
    }
    try {
      final session = await AudioSession.instance;
      await session.setActive(false);
    } catch (_) {}
  }

  bool get _isIdle =>
      _synthesisQueue.isEmpty && _audioQueue.isEmpty && !_isPlayingQueue && !_isPlayingOnDevice && !_synthesizing;

  DateTime _now() => debugHooks?.now?.call() ?? DateTime.now();

  Future<void> _delay(Duration duration) {
    final delay = debugHooks?.delay;
    if (delay != null) return delay(duration);
    return Future<void>.delayed(duration);
  }

  VoiceReplyPlaybackMode _modeFromInt(int mode) => switch (mode) {
        0 => VoiceReplyPlaybackMode.off,
        1 => VoiceReplyPlaybackMode.headphonesOnly,
        2 => VoiceReplyPlaybackMode.always,
        // Mode 3 (Omi device) maps to `unknown` in the closed analytics enum.
        3 => VoiceReplyPlaybackMode.unknown,
        _ => VoiceReplyPlaybackMode.unknown,
      };

  void _openLifecycle({
    required DateTime startedAt,
    required VoiceReplyPlaybackMode mode,
    required VoiceReplyPlaybackOutputRoute route,
  }) {
    _lifecycleToken++;
    _lifecycleOpen = true;
    _lifecycleStartedAt = startedAt;
    _lifecycleMode = mode;
    _lifecycleRoute = route;
    _chunksRequested = 0;
    _chunksPlayed = 0;
    _chunksDropped = 0;
    _usedFallback = false;
    _fallbackReason = VoiceReplyPlaybackFallbackReason.none;
    _firstAudioAt = null;
    _sawFinal = false;
  }

  void _noteFirstAudio(DateTime startedAt) {
    _firstAudioAt ??= startedAt;
  }

  VoiceReplyPlaybackOutcome _naturalOutcome() {
    if (_chunksPlayed > 0 && _usedFallback) return VoiceReplyPlaybackOutcome.playedWithFallback;
    if (_chunksPlayed > 0) return VoiceReplyPlaybackOutcome.played;
    if (_usedFallback) return VoiceReplyPlaybackOutcome.fallbackOnly;
    return VoiceReplyPlaybackOutcome.failed;
  }

  VoiceReplyPlaybackFallbackReason _fallbackReasonFromStatus(int statusCode) => switch (statusCode) {
        429 => VoiceReplyPlaybackFallbackReason.rateLimited429,
        503 => VoiceReplyPlaybackFallbackReason.unavailable503,
        _ => VoiceReplyPlaybackFallbackReason.noResponse,
      };

  void _emitSkip({
    required VoiceReplyPlaybackMode mode,
    required VoiceReplyPlaybackSkipReason skipReason,
    required VoiceReplyPlaybackOutputRoute outputRoute,
  }) {
    AnalyticsManager().voiceReplyPlayback(
      outcome: VoiceReplyPlaybackOutcome.skipped,
      skipReason: skipReason,
      mode: mode,
      outputRoute: outputRoute,
      chunksRequested: 0,
      chunksPlayed: 0,
      chunksDropped: 0,
      fallbackReason: VoiceReplyPlaybackFallbackReason.none,
      firstAudioLatencyMs: _noAudioLatencyMs,
      interruptSource: VoiceReplyPlaybackInterruptSource.none,
    );
  }

  void _emit({
    required VoiceReplyPlaybackOutcome outcome,
    VoiceReplyPlaybackSkipReason skipReason = VoiceReplyPlaybackSkipReason.none,
    VoiceReplyPlaybackInterruptSource interruptSource = VoiceReplyPlaybackInterruptSource.none,
  }) {
    if (!_lifecycleOpen) return;
    _lifecycleOpen = false;
    final latency = _lifecycleStartedAt != null && _firstAudioAt != null
        ? _firstAudioAt!.difference(_lifecycleStartedAt!).inMilliseconds
        : _noAudioLatencyMs;
    AnalyticsManager().voiceReplyPlayback(
      outcome: outcome,
      skipReason: skipReason,
      mode: _lifecycleMode,
      outputRoute: _lifecycleRoute,
      chunksRequested: _chunksRequested,
      chunksPlayed: _chunksPlayed,
      chunksDropped: _chunksDropped,
      fallbackReason: _fallbackReason,
      firstAudioLatencyMs: latency < 0 ? _noAudioLatencyMs : latency,
      interruptSource: interruptSource,
    );
  }

  TtsSynthesisRequest _synthesize(String text, {String? voiceId}) {
    if (debugHooks != null) {
      final synthesizeStream = debugHooks!.synthesizeStream;
      if (synthesizeStream != null) return synthesizeStream(text: text, voiceId: voiceId);
      final synthesize = debugHooks!.synthesize;
      if (synthesize == null) {
        throw StateError('Voice playback test hooks are installed without a synthesize function');
      }
      return TtsSynthesisRequest(
        response: synthesize(text: text, voiceId: voiceId).then((bytes) {
          if (bytes == null) return null;
          return TtsAudioStream(
            bytes: Stream<List<int>>.value(bytes),
            contentLength: bytes.length,
            contentType: 'audio/mpeg',
            cancel: () async {},
          );
        }),
        cancel: () async {},
      );
    }
    return synthesizeSpeechStream(text: text, voiceId: voiceId);
  }

  Future<Uint8List?> _synthesizeBytes(String text, {required String outputFormat}) {
    if (debugHooks != null) {
      final synthesize = debugHooks!.synthesize;
      if (synthesize == null) {
        throw StateError('Voice playback test hooks are installed without a synthesize function');
      }
      return synthesize(text: text, outputFormat: outputFormat);
    }
    return synthesizeSpeech(text: text, outputFormat: outputFormat);
  }

  /// Check the saved device without reconnecting it just to populate Settings.
  Future<bool> hasConnectedOmiDeviceSpeaker() async {
    final deviceId = SharedPreferencesUtil().btDevice.id;
    if (deviceId.isEmpty || !ServiceManager.isInitialized) return false;
    final connection = ServiceManager.instance().device.connectionFor(deviceId);
    return connection != null && await connection.isConnected() && connection.supportsPcmSpeakerPlayback;
  }

  Future<bool> _probeOmiDeviceSpeaker() async {
    final probe = debugHooks?.probeOmiDeviceSpeaker;
    if (probe != null) return probe();
    try {
      final deviceId = SharedPreferencesUtil().btDevice.id;
      if (deviceId.isEmpty) return false;
      final connection = await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection == null) return false;
      if (!await connection.isConnected()) return false;
      return connection.supportsPcmSpeakerPlayback;
    } catch (e) {
      Logger.debug('OmiVoicePlayback: device speaker probe failed: $e');
      return false;
    }
  }

  Future<bool> _playDeviceChunk(Uint8List pcm16000, {required int token}) async {
    final pcm8k = DeviceSpeakerPcm.downsamplePcm16Le(
      pcm: pcm16000,
      fromRateHz: 16000,
      toRateHz: DeviceSpeakerPcm.sampleRateHz,
    );
    if (pcm8k.isEmpty) return false;

    _isPlayingOnDevice = true;
    try {
      if (debugHooks != null) {
        final playOnDevice = debugHooks!.playOnDevice;
        if (playOnDevice == null) {
          throw StateError('Voice playback test hooks are installed without a playOnDevice function');
        }
        final playback = playOnDevice(pcm8k);
        if (token == _lifecycleToken && _lifecycleOpen) _noteFirstAudio(_now());
        return await playback;
      }

      final deviceId = SharedPreferencesUtil().btDevice.id;
      if (deviceId.isEmpty) return false;
      final connection = await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection == null || !connection.supportsPcmSpeakerPlayback) return false;
      if (token == _lifecycleToken && _lifecycleOpen) _noteFirstAudio(_now());
      return await connection.performPlayPcmToSpeaker(pcm8k);
    } catch (e) {
      Logger.debug('OmiVoicePlayback: device PCM play failed: $e');
      return false;
    } finally {
      if (token == _lifecycleToken) {
        _isPlayingOnDevice = false;
      }
    }
  }

  void _cancelDevicePlayback() {
    if (debugHooks != null) return;
    try {
      final deviceId = SharedPreferencesUtil().btDevice.id;
      if (deviceId.isEmpty) return;
      final connection = ServiceManager.instance().device.connectionFor(deviceId);
      if (connection is OmiDeviceConnection) {
        connection.cancelPcmSpeakerPlayback();
      }
    } catch (_) {}
  }

  ProgressiveTtsAudioSource _sourceFor(TtsAudioStream stream) =>
      ProgressiveTtsAudioSource(stream, stallTimeout: debugHooks?.streamStallTimeout ?? progressiveTtsStallTimeout);

  Future<_CloudPlaybackResult> _playPreviewSource(ProgressiveTtsAudioSource source) async {
    await source.ready;
    if (source.receivedBytes == 0) {
      return _CloudPlaybackResult(started: false, position: Duration.zero, transfer: await source.settled);
    }
    if (debugHooks != null) {
      final playStream = debugHooks!.playStream;
      if (playStream != null) {
        final position = await playStream(source);
        return _CloudPlaybackResult(started: true, position: position, transfer: await source.settled);
      }
      final play = debugHooks!.play;
      if (play == null) {
        throw StateError('Voice playback test hooks are installed without a play function');
      }
      await play(await source.collectBytes());
      return _CloudPlaybackResult(started: true, position: Duration.zero, transfer: await source.settled);
    }
    final playback = await ProgressiveTtsPcmPlayer(_previewPlayer).play(source);
    return _CloudPlaybackResult(started: playback.started, position: playback.position, transfer: playback.transfer);
  }

  Future<void> _speakPreviewFallback(String text) async {
    try {
      if (debugHooks != null) {
        final speak = debugHooks!.speak;
        if (speak == null) {
          throw StateError('Voice playback test hooks are installed without a speak function');
        }
        await speak(text);
      } else {
        await _previewFallbackTts.speak(text);
      }
    } catch (e) {
      Logger.debug('OmiVoicePlaybackService: preview flutter_tts fallback failed: $e');
    }
  }

  Future<_CloudPlaybackResult> _playCloudChunk(ProgressiveTtsAudioSource source, {required int token}) async {
    await source.ready;
    if (source.receivedBytes == 0) {
      return _CloudPlaybackResult(started: false, position: Duration.zero, transfer: await source.settled);
    }
    if (debugHooks != null) {
      final playStream = debugHooks!.playStream;
      if (playStream != null) {
        final playback = playStream(source);
        if (token == _lifecycleToken && _lifecycleOpen) _noteFirstAudio(_now());
        final position = await playback;
        return _CloudPlaybackResult(started: true, position: position, transfer: await source.settled);
      }
      final play = debugHooks!.play;
      if (play == null) {
        throw StateError('Voice playback test hooks are installed without a play function');
      }
      final playback = play(await source.collectBytes());
      if (token == _lifecycleToken && _lifecycleOpen) _noteFirstAudio(_now());
      await playback;
      return _CloudPlaybackResult(started: true, position: Duration.zero, transfer: await source.settled);
    }
    final playback = await ProgressiveTtsPcmPlayer(_player).play(
      source,
      onStarted: () {
        if (token == _lifecycleToken && _lifecycleOpen) _noteFirstAudio(_now());
      },
    );
    return _CloudPlaybackResult(started: playback.started, position: playback.position, transfer: playback.transfer);
  }

  String _unplayedRemainder(String text, _CloudPlaybackResult result, ProgressiveTtsAudioSource source) {
    if (!result.started) return text;

    final expected = source.expectedBytes;
    final received = source.receivedBytes;
    int spokenChars;
    if (expected != null && expected > 0) {
      spokenChars = (text.length * (received / expected).clamp(0.0, 1.0)).ceil();
    } else if (result.position > Duration.zero) {
      // The endpoint is fixed at 128 kbps but a chunked response has no total
      // byte count. Twenty characters/second intentionally advances past the
      // likely spoken word so fallback never repeats a partially heard word.
      spokenChars = (result.position.inMilliseconds * 20 / 1000).ceil();
    } else {
      // Audio started but the native decoder exposed no usable position. It is
      // safer to omit this damaged chunk than to double-speak it.
      return '';
    }

    var boundary = spokenChars.clamp(0, text.length);
    while (boundary < text.length && !RegExp(r'\s').hasMatch(text[boundary])) {
      boundary++;
    }
    return text.substring(boundary).trimLeft();
  }

  Future<void> _stopPlayback() async {
    if (debugHooks != null) {
      final stop = debugHooks!.stopPlayback;
      if (stop != null) {
        try {
          await stop();
        } catch (_) {}
      }
      return;
    }
    try {
      await _player.stop();
    } catch (_) {}
  }

  Future<void> _stopPreviewPlayback() async {
    if (debugHooks != null) {
      final stop = debugHooks!.stopPlayback;
      if (stop != null) {
        try {
          await stop();
        } catch (_) {}
      }
      final stopSpeak = debugHooks!.stopSpeak;
      if (stopSpeak != null) {
        try {
          await stopSpeak();
        } catch (_) {}
      }
      return;
    }
    try {
      await _previewPlayer.stop();
    } catch (_) {}
    try {
      await _previewFallbackTts.stop();
    } catch (_) {}
  }

  Future<void> _stopFallback() async {
    if (debugHooks != null) {
      final stop = debugHooks!.stopSpeak;
      if (stop != null) {
        try {
          await stop();
        } catch (_) {}
      }
      return;
    }
    try {
      await _fallbackTts.stop();
    } catch (_) {}
  }

  VoiceReplyPlaybackOutputRoute _coarsenRoute(Iterable<AudioDevice> devices) {
    var best = VoiceReplyPlaybackOutputRoute.unknown;
    var bestRank = _routeRank(VoiceReplyPlaybackOutputRoute.unknown);
    for (final device in devices) {
      final route = _routeForType(device.type);
      final rank = _routeRank(route);
      if (rank < bestRank) {
        best = route;
        bestRank = rank;
      }
    }
    return best;
  }

  int _routeRank(VoiceReplyPlaybackOutputRoute route) => switch (route) {
        VoiceReplyPlaybackOutputRoute.bluetooth => 0,
        VoiceReplyPlaybackOutputRoute.wired => 1,
        VoiceReplyPlaybackOutputRoute.airplay => 2,
        VoiceReplyPlaybackOutputRoute.usb => 3,
        VoiceReplyPlaybackOutputRoute.speaker => 4,
        VoiceReplyPlaybackOutputRoute.unknown => 5,
      };

  VoiceReplyPlaybackOutputRoute _routeForType(AudioDeviceType type) {
    switch (type.name) {
      case 'bluetoothA2dp':
      case 'bluetoothLe':
      case 'bluetoothSco':
        return VoiceReplyPlaybackOutputRoute.bluetooth;
      case 'wiredHeadphones':
      case 'wiredHeadset':
      case 'lineAnalog':
      case 'lineDigital':
        return VoiceReplyPlaybackOutputRoute.wired;
      case 'airPlay':
        return VoiceReplyPlaybackOutputRoute.airplay;
      case 'usbAudio':
        return VoiceReplyPlaybackOutputRoute.usb;
      case 'builtInSpeaker':
      case 'builtInEarpiece':
        return VoiceReplyPlaybackOutputRoute.speaker;
      default:
        return VoiceReplyPlaybackOutputRoute.unknown;
    }
  }

  @visibleForTesting
  void debugNotifyPlaybackCompleted() {
    final completion = _debugPlaybackCompletion;
    if (completion != null && !completion.isCompleted) {
      completion.complete();
    } else if (_synthesizing || _isPlayingQueue || _audioQueue.isNotEmpty) {
      _debugPlaybackCompletionSignals++;
    }
  }

  @visibleForTesting
  void debugReset() {
    unawaited(_activeSynthesisRequest?.cancel());
    unawaited(_previewSynthesisRequest?.cancel());
    unawaited(_activeAudioSource?.cancel());
    unawaited(_previewAudioSource?.cancel());
    for (final chunk in _audioQueue) {
      if (chunk is _CloudPlaybackChunk) unawaited(chunk.source.cancel());
    }
    debugHooks = null;
    _initFuture = null;
    _beginAttemptSeq = 0;
    _activeMessageId = null;
    _spoken = 0;
    _synthesisQueue.clear();
    _audioQueue.clear();
    _activeSynthesisRequest = null;
    _activeAudioSource = null;
    _debugPlaybackCompletion = null;
    _debugPlaybackCompletionSignals = 0;
    _synthesizing = false;
    _isPlayingQueue = false;
    _isPlayingOnDevice = false;
    _routeToOmiDevice = false;
    _sessionActive = false;
    _probeSessionPending = false;
    _pausedByInterruption = false;
    _previewActive = false;
    _previewOwnsSession = false;
    _previewStopSignal = null;
    _previewSynthesisRequest = null;
    _previewAudioSource = null;
    _lifecycleOpen = false;
    _lifecycleToken++;
    _lifecycleStartedAt = null;
    _lifecycleMode = VoiceReplyPlaybackMode.off;
    _lifecycleRoute = VoiceReplyPlaybackOutputRoute.unknown;
    _chunksRequested = 0;
    _chunksPlayed = 0;
    _chunksDropped = 0;
    _usedFallback = false;
    _fallbackReason = VoiceReplyPlaybackFallbackReason.none;
    _firstAudioAt = null;
    _sawFinal = false;
  }

  // ---------------------------------------------------------------------------
  // Text cleaning + chunking — ports desktop's Swift helpers
  // ---------------------------------------------------------------------------

  String _cleanedPlaybackText(String input) {
    var text = input;

    // Strip code fences entirely
    text = text.replaceAll(RegExp(r'```[\s\S]*?```'), ' ');
    // Strip inline code
    text = text.replaceAll(RegExp(r'`[^`]*`'), ' ');
    // Bold / italic markers
    text = text.replaceAll(RegExp(r'\*\*|__'), '');
    text = text.replaceAll(RegExp(r'(?<!\*)\*(?!\*)'), '');
    text = text.replaceAll(RegExp(r'(?<!_)_(?!_)'), '');
    // Markdown links: [label](url) → label
    text = text.replaceAllMapped(RegExp(r'\[([^\]]+)\]\([^)]+\)'), (m) => m.group(1) ?? '');
    // Bare URLs
    text = text.replaceAll(RegExp(r'https?://\S+'), ' ');
    // Collapse whitespace
    text = text.replaceAll(RegExp(r'\s+'), ' ').trim();
    return text;
  }

  /// Returns the index at which to cut the next chunk, or null if we should
  /// wait for more text. Mirrors `FloatingBarVoicePlaybackService.nextChunkBoundary`.
  int? _nextChunkBoundary(String text, {required int start, required bool isFirstChunk, required bool isFinal}) {
    final remaining = text.length - start;
    final minChars = isFirstChunk ? _firstChunkMinChars : _chunkMinChars;
    final idealChars = isFirstChunk ? _firstChunkIdealChars : _chunkIdealChars;
    final maxChars = isFirstChunk ? _firstChunkMaxChars : _chunkMaxChars;

    if (remaining < minChars && !isFinal) return null;

    // If we're at or past the max, we must cut here.
    if (remaining >= maxChars) {
      final hardCut = start + maxChars;
      return _lastBoundaryAtOrBefore(text, start, hardCut) ?? hardCut;
    }

    // Look for a sentence terminator between minChars and idealChars.
    final idealCut = start + idealChars.clamp(0, remaining);
    final boundary = _lastBoundaryAtOrBefore(text, start + minChars, idealCut);
    if (boundary != null) return boundary;

    // On final chunk, emit whatever we have.
    if (isFinal) return text.length;

    return null;
  }

  int? _lastBoundaryAtOrBefore(String text, int lowerInclusive, int upperExclusive) {
    if (upperExclusive > text.length) upperExclusive = text.length;
    if (lowerInclusive >= upperExclusive) return null;
    for (var i = upperExclusive - 1; i >= lowerInclusive; i--) {
      final c = text[i];
      if (c == '.' || c == '!' || c == '?' || c == '\n') {
        return i + 1; // include the terminator
      }
    }
    for (var i = upperExclusive - 1; i >= lowerInclusive; i--) {
      if (text[i] == ',' || text[i] == ';' || text[i] == ':') {
        return i + 1;
      }
    }
    for (var i = upperExclusive - 1; i >= lowerInclusive; i--) {
      if (text[i] == ' ') {
        return i + 1;
      }
    }
    return null;
  }
}

class _PendingSynthesis {
  final String text;
  _PendingSynthesis(this.text);
}

abstract class _PlaybackChunk {
  final String text;
  const _PlaybackChunk(this.text);
}

class _CloudPlaybackChunk extends _PlaybackChunk {
  final ProgressiveTtsAudioSource source;
  const _CloudPlaybackChunk(super.text, this.source);
}

class _FallbackPlaybackChunk extends _PlaybackChunk {
  const _FallbackPlaybackChunk(super.text);
}

class _CloudPlaybackResult {
  final bool started;
  final Duration position;
  final ProgressiveTtsTransferResult transfer;

  const _CloudPlaybackResult({required this.started, required this.position, required this.transfer});
}
