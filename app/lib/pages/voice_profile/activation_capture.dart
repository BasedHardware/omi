import 'dart:async';
import 'dart:math' as math;
import 'dart:io' show File;
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'package:opus_dart/opus_dart.dart';
import 'package:path_provider/path_provider.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/speech_profile.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/episodes/finish_capture.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart' show MicrophonePermissionDenied;
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_coverage.dart';
import 'package:omi/services/live_preview/live_words_coordinator.dart' show LiveWordsCapturing;
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/audio/wav_bytes.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// What the first-run dictation became: the conversation Omi wrote from it, or (when Omi could not
/// make one in time, or judged it not worth keeping) just the words the reader said.
@immutable
class ActivationResult {
  const ActivationResult({
    required this.transcript,
    this.emoji = '',
    this.title = '',
    this.overview = '',
    this.tasks = const [],
    this.notesPending = false,
  });

  final String transcript;
  final String emoji;
  final String title;
  final String overview;
  final List<String> tasks;

  /// Omi had not finished its notes when the reader was moved on; they land on Home later.
  final bool notesPending;

  /// Omi wrote notes from it; otherwise only [transcript] is shown.
  bool get hasNotes => title.isNotEmpty || overview.isNotEmpty;
}

/// How starting to listen went.
enum ActivationStart {
  listening,

  /// The phone microphone is not allowed yet: ask for it first (only the reader's tap asks).
  needsMicrophone,

  /// The system will not show another prompt. Only Settings can grant access.
  microphoneBlocked,
  failed,

  /// The reader already has a recording running (only checked outside first run): the voice page
  /// does not start, so that recording is never stopped, paused or folded into the dictation.
  busy,

  /// The reader's Omi is connected and paused with no open conversation: ask them to resume
  /// recording before listening.
  paused,
}

/// The recording behind first run's "Omi is already listening" step and the voice profile page
/// (`TeachVoiceView`).
///
/// Uses the app's own capture pipeline, so the dictation becomes a real conversation that is first
/// on Home: through the reader's Omi when it is already streaming, or through the phone microphone
/// when the host asked for it (the capture layer decides whether the phone may start). Replaceable
/// in tests.
abstract class ActivationCapture {
  /// Whether the words come from the reader's Omi (true) or the phone microphone.
  bool get usesDevice;

  /// What has been heard since [start], updated live, for display: the server's words and, where
  /// the phone has its own recogniser, its words ahead of them.
  ValueListenable<String> get liveText;

  /// The server's words alone since [start]. They decide what the transcript is and whether a voice
  /// sample can be finished; with no sample to learn, [liveText] decides that.
  ValueListenable<String> get heardText;

  /// How loud the audio coming in is, 0–1, updated live: Omi visibly hears the person before any
  /// words come back.
  ValueListenable<double> get level;

  /// Starts listening.
  Future<ActivationStart> start();

  /// Stops listening and waits (up to [timeout]) for Omi's notes.
  Future<ActivationResult> finish({Duration timeout});

  /// Stops listening without making notes.
  Future<void> cancel();
}

/// A capture that also collects the reader's voice for their voice profile, and says how far along
/// that sample is (0–1), so a step can show it filling and know when there is enough.
abstract class VoiceSampleProgress {
  ValueListenable<double> get voiceProgress;
}

/// A capture that can end the recording that made [ActivationCapture.start] return
/// [ActivationStart.busy], so the voice page can listen after it ("End Conversation and Teach").
abstract class EndsRecordingInProgress {
  /// Whether the running recording is one this page can end (an Omi conversation). A phone or
  /// system-audio recording keeps its own controls.
  bool get canEndRecordingInProgress;

  /// Ends and saves the running recording, the same close as End or a pendant double-tap. True once
  /// nothing is running any more, so [ActivationCapture.start] can listen.
  Future<bool> endRecordingInProgress();
}

/// A capture that can resume the paused pendant that made [ActivationCapture.start] return
/// [ActivationStart.paused], so the voice page can listen after it ("Resume Recording").
abstract class ResumesPausedCapture {
  /// Resumes the paused pendant through Device Settings' resume path. True once capture is no
  /// longer paused so [ActivationCapture.start] can listen.
  Future<bool> resumePausedCapture();
}

class PipelineActivationCapture
    implements ActivationCapture, VoiceSampleProgress, EndsRecordingInProgress, ResumesPausedCapture {
  factory PipelineActivationCapture(BuildContext context,
      {bool expectDevice = false, bool standalone = false, bool phone = false}) {
    final capture = context.read<CaptureProvider>();
    final live = context.read<ConversationsV3Provider?>();
    return PipelineActivationCapture.withProviders(
      capture,
      context.read<ConversationProvider>(),
      context.read<HomeProvider>(),
      expectDevice: expectDevice,
      standalone: standalone,
      phone: phone,
      ownedLiveId: () => ownedLiveConversationId(live, capture),
    );
  }

  @visibleForTesting
  PipelineActivationCapture.withProviders(
    this._capture,
    this._conversations,
    this._home, {
    this.expectDevice = false,
    this.standalone = false,
    this.phone = false,
    String? Function()? ownedLiveId,
    Future<PermissionStatus> Function()? microphoneStatus,
  })  : _ownedLiveId = ownedLiveId ?? _noOwnedLive,
        _microphoneStatus = microphoneStatus ?? _systemMicrophoneStatus;

  /// Reads the permission; never asks. Only the reader's tap on Allow asks.
  static Future<PermissionStatus> _systemMicrophoneStatus() => Permission.microphone.status;

  final Future<PermissionStatus> Function() _microphoneStatus;

  static String? _noOwnedLive() => null;

  /// The account's open conversation when this phone captures it (the End button's own check), or
  /// null. The capture's in-progress snapshot is account-wide, so a conversation another device
  /// feeds can make the page busy while an Omi streams through this phone.
  final String? Function() _ownedLiveId;

  static bool _hasOpenConversation(CaptureProvider capture) =>
      capture.segments.isNotEmpty || capture.photos.isNotEmpty || capture.liveTranscriptStartedAt != null;

  /// Whether the reader's Omi is paused with no open conversation (nothing to end or keep paused for
  /// a meeting; resuming lets the page listen).
  static bool pausedPendant(CaptureProvider capture) =>
      capture.recordingState == RecordingState.pause &&
      capture.liveCaptureSource != 'phone' &&
      !capture.isCallActive &&
      !capture.pendantPausedForCall &&
      !_hasOpenConversation(capture);

  /// Whether capture moved out of the paused-pendant state into streaming or an active recording,
  /// so a paused voice page can restart listening without another Resume tap.
  static bool movedOutOfPausedPendant(CaptureProvider capture) =>
      !pausedPendant(capture) &&
      (capture.recordingState == RecordingState.deviceRecord || recordingInProgress(capture));

  /// Whether the reader already has a recording running that the voice page must leave alone. An
  /// Omi conversation counts once it has words or photos: starting would close it early. The voice page cannot pause either and resume it
  /// afterwards, because the dictation runs through the same capture session and would land in that
  /// recording's conversation, so it does not start at all.
  @visibleForTesting
  static bool recordingInProgress(CaptureProvider capture) {
    switch (capture.recordingState) {
      case RecordingState.record:
      case RecordingState.pause:
      case RecordingState.interrupted:
      case RecordingState.systemAudioRecord:
        return true;
      case RecordingState.initialising:
      case RecordingState.stop:
      case RecordingState.deviceRecord:
      case RecordingState.error:
        break;
    }
    // A conversation the server already has open counts even before its words reach the phone.
    return _hasOpenConversation(capture);
  }

  /// The reader connected an Omi: wait for it to stream rather than taking over with the phone.
  final bool expectDevice;

  /// Opened from Home or Settings rather than first run. The sample replaces any existing voice
  /// profile (the reader asked to redo it); when the page is done, Transcribe Later comes back if
  /// the page turned it off, and live capture reconnects so it uses the new profile.
  final bool standalone;

  /// First run with no Omi, and the capture layer says the phone may record: the dictation listens
  /// through the phone microphone. Its audio stays inside capture, so no voice sample is kept; the
  /// voice profile is taught later, with an Omi, from Home or Settings.
  final bool phone;

  /// Whether this dictation's audio is kept for the voice profile.
  bool get _learnsVoice => !phone && (standalone || !SharedPreferencesUtil().hasSpeakerProfile);

  final CaptureProvider _capture;
  final ConversationProvider _conversations;
  final HomeProvider _home;
  final ValueNotifier<String> _live = ValueNotifier('');
  final ValueNotifier<double> _level = ValueNotifier(0);
  final ValueNotifier<double> _voiceProgress = ValueNotifier(0);

  /// The server's words alone: they decide which conversation is the dictation and whether its
  /// audio is worth a voiceprint. [_live] adds the phone's own words on top, for display.
  final ValueNotifier<String> _heardText = ValueNotifier('');
  String get _heard => _heardText.value;

  /// The phone's own speech recogniser, shown word by word while the server's words (which come a
  /// sentence at a time) catch up. Null where the platform has none.
  LivePreviewController? _preview;

  /// Whether capture was running at the last capture change: the recogniser's screen reason
  /// follows its edges only (see [_onCaptureChange]).
  bool _screenCapturing = false;
  int _startIndex = 0;
  bool _device = false;
  bool _listening = false;

  /// [start] got past the busy check and may have changed capture; until then [cancel] touches
  /// nothing, so a recording the reader already had keeps running untouched.
  bool _engaged = false;

  /// [start] suspended Transcribe Later, so a standalone page restores it.
  bool _suspendedBatch = false;

  /// Set by [cancel]. [start] checks it after each wait, so a Skip while it is still starting does
  /// not leave the phone microphone recording behind the next screen.
  bool _cancelled = false;

  /// When the dictation began, to tell its conversation from the audio before it.
  DateTime? _listeningSince;

  /// The dictation's own audio, kept to enroll the reader's voice (without it Omi cannot tell the
  /// reader apart from the people they talk to). From the phone
  /// microphone, or decoded from the Omi's packets, so the profile is learned on the microphone
  /// that will later hear the reader.
  final BytesBuilder _voice = BytesBuilder(copy: false);

  // 16 kHz mono PCM16. The server takes 5–180 s; a few sentences is plenty.
  static const _bytesPerSecond = 16000 * 2;
  static const _minVoiceSeconds = 6;

  /// Words the reader must have said for the audio to be worth a voiceprint: silence, a TV or
  /// someone else talking makes few or no words of the reader's own.
  static const _minVoiceWords = 10;
  static const _maxVoiceSeconds = 170;

  /// Seconds of speech (not silence) that make a good sample; the progress fills toward this.
  /// Only loud chunks count, so 12 s of speech is about half a minute of talking: twice the
  /// server's 6 s minimum, and short enough that the step does not drag.
  static int get voiceTargetSeconds => RetentionKnob.firstRecordingVoiceSeconds.value;

  /// PCM chunks louder than this count as speech for [voiceProgress] (same scale as [_pcmLevel]).
  static const _speechLevel = 0.06;
  double _voicedSeconds = 0;

  /// Decodes the Omi's opus packets for the voice sample; made on the first packet.
  SimpleOpusDecoder? _opus;

  @override
  ValueListenable<double> get voiceProgress => _voiceProgress;

  /// Keeps [pcm] (16 kHz mono PCM16) for the voice sample and moves [voiceProgress].
  void _keepVoice(List<int> pcm) {
    if (_voice.length >= _maxVoiceSeconds * _bytesPerSecond) return;
    _voice.add(pcm);
    if (_pcmLevel(pcm) >= _speechLevel) {
      _voicedSeconds += pcm.length / _bytesPerSecond;
      final progress = (_voicedSeconds / voiceTargetSeconds).clamp(0.0, 1.0);
      if (progress - _voiceProgress.value >= 0.01 || progress == 1.0) _voiceProgress.value = progress;
    }
  }

  /// The PCM inside one Omi packet: the three-byte transport header comes off, then opus is decoded
  /// (pcm16 pendants send it raw). Null for codecs the server's voice profile cannot take.
  List<int>? _pendantPcm(List<int> packet) {
    if (packet.length <= 3) return null;
    final payload = Uint8List.fromList(packet.sublist(3));
    final codec = _capture.pendantTapCodec;
    if (codec == BleAudioCodec.pcm16) return payload;
    if (!codec.isOpusSupported()) return null;
    try {
      final samples = (_opus ??= SimpleOpusDecoder(sampleRate: 16000, channels: 1)).decode(input: payload);
      final bytes = Uint8List(samples.length * 2);
      final view = ByteData.view(bytes.buffer);
      for (var i = 0; i < samples.length; i++) {
        view.setInt16(i * 2, samples[i], Endian.little);
      }
      return bytes;
    } catch (_) {
      return null;
    }
  }

  @override
  bool get usesDevice => _device;

  @override
  ValueListenable<String> get liveText => _live;

  @override
  ValueListenable<String> get heardText => _heardText;

  @override
  ValueListenable<double> get level => _level;

  /// Eases toward [target] so the meter moves with speech without flickering.
  void _meter(double target) {
    final next = _level.value * 0.6 + target.clamp(0.0, 1.0) * 0.4;
    if ((next - _level.value).abs() > 0.01) _level.value = next;
  }

  /// Loudness of 16-bit little-endian PCM: speech sits roughly between 500 and 6000 RMS.
  static double _pcmLevel(List<int> pcm) {
    var sum = 0.0;
    var n = 0;
    for (var i = 0; i + 1 < pcm.length; i += 2) {
      var v = pcm[i] | (pcm[i + 1] << 8);
      if (v >= 0x8000) v -= 0x10000;
      sum += v * v;
      n++;
    }
    if (n == 0) return 0;
    return ((math.sqrt(sum / n) - 300) / 4000).clamp(0.0, 1.0);
  }

  /// The pendant's packets are compressed: louder speech makes bigger packets, silence small ones.
  static double _packetLevel(List<int> packet) => ((packet.length - 30) / 110).clamp(0.0, 1.0);

  /// Capture changed: a capture start asks for the recogniser again (a capture end drops it), and a
  /// capture stop lets it go. Only an edge counts. A capture end can reach the recogniser before
  /// capture's own state moves (a session roll ends the preview first), so a state still reading
  /// "recording" never re-admits it. An update of the Omi that is already recording is no end: the
  /// recogniser goes on. A roll to another Omi keeps the server's words only until its next start.
  void _onCaptureChange() {
    if (!_listening) return;
    if (phone && !_ownsPhone) {
      _stopListening();
      return;
    }
    final capturing = _capture.capturingForLiveWords;
    if (capturing != _screenCapturing) {
      _screenCapturing = capturing;
      _preview?.setScreenCapture(capturing, language: _language);
    }
    _onCapture();
  }

  void _onCapture() {
    if (!_listening || (phone && !_ownsPhone)) return;
    final segments = _capture.segments;
    // Fewer segments than when we started means the conversation was reset: all of them are new.
    if (segments.length < _startIndex) _startIndex = 0;
    final start = _startIndex;
    _heardText.value = segments.skip(start).map((s) => s.text.trim()).where((t) => t.isNotEmpty).join(' ');
    _live.value = [_heard, _phoneWords(segments)].where((t) => t.isNotEmpty).join(' ');
  }

  /// The phone recogniser's words since the dictation began that the server's words do not cover
  /// yet. Display only: this never starts or stops the recogniser.
  String _phoneWords(List<TranscriptSegment> segments) {
    final preview = _preview;
    final since = _listeningSince;
    if (preview == null || since == null) return '';
    final lines = preview.lines.where((line) {
      final at = line.startedAt ?? line.firstSeenAt;
      return at == null || !at.isBefore(since);
    }).toList();
    if (lines.isEmpty) return '';
    return LivePreviewCoverage.uncovered(lines, segments, _capture.liveTranscriptStartedAt)
        .map((line) => line.text.trim())
        .where((t) => t.isNotEmpty)
        .join(' ');
  }

  static String get _language {
    final preferences = SharedPreferencesUtil();
    return preferences.hasSetPrimaryLanguage ? preferences.userPrimaryLanguage : 'multi';
  }

  @override
  Future<ActivationStart> start() async {
    try {
      if (phone) return await _startPhone();
      if (pausedPendant(_capture)) return ActivationStart.paused;
      if (_busy) return ActivationStart.busy;
      _engaged = true;
      // Live words need the streaming transport, not "transcribe later".
      _suspendedBatch = true;
      _handedBack = false;
      await _capture.suspendBatchModeForOnboarding();
      // Every await below can let a recording start (an Omi connecting mid-conversation, a phone
      // recording from a quick action) or pause: check again after each one.
      if (pausedPendant(_capture)) return _yield(ActivationStart.paused);
      if (_busy) return _yield();
      // A just-connected Omi can take a moment to start streaming.
      for (var waited = 0; expectDevice && !_isDeviceRecording && waited < 5000; waited += 250) {
        await Future<void>.delayed(const Duration(milliseconds: 250));
        if (_cancelled) return ActivationStart.failed;
        if (pausedPendant(_capture)) return _yield(ActivationStart.paused);
        if (_busy) return _yield();
      }
      if (_cancelled) return ActivationStart.failed;
      // Last check, with no await between it and taking the Omi or the microphone.
      if (pausedPendant(_capture)) return _yield(ActivationStart.paused);
      if (_busy) return _yield();
      _device = _isDeviceRecording;
      if (_device) {
        final keepVoice = _learnsVoice;
        _capture.deviceAudioTap = (packet) {
          _meter(_packetLevel(packet));
          if (!keepVoice) return;
          final pcm = _pendantPcm(packet);
          if (pcm != null) _keepVoice(pcm);
        };
        // First run: the Omi has been listening since it connected (unboxing, the screens before
        // this one). Close that first, so the dictation is a conversation of its own. A standalone
        // page never closes a conversation here: one with words in it made [_busy] true above.
        if (!standalone && _capture.segments.isNotEmpty) await _capture.forceProcessingCurrentConversation();
      } else {
        // Conversations are captured only by a wearable (SCA-4440): with no Omi streaming there is
        // nothing to listen through.
        _handBack();
        return ActivationStart.failed;
      }
      if (_cancelled) return ActivationStart.failed;
      _capture.suppressShortCaptureNotice = true;
      _startIndex = _capture.segments.length;
      _listeningSince = DateTime.now();
      _listening = true;
      // omi-perf-allow: unselected-provider-listener -- Follow capture edges and in-place transcript updates.
      _capture.addListener(_onCaptureChange);
      _preview = _capture.livePreview?..addListener(_onCapture);
      _screenCapturing = _capture.capturingForLiveWords;
      _preview?.setScreenCapture(_screenCapturing, language: _language);
      return ActivationStart.listening;
    } catch (e) {
      Logger.debug('Activation capture could not start: $e');
      return ActivationStart.failed;
    }
  }

  /// The phone microphone is running for this dictation, so [cancel] and [finish] must stop it.
  String? _phoneSessionKey;

  bool get _ownsPhone => _phoneSessionKey != null && _capture.ownsPhoneMicSession(_phoneSessionKey!);

  /// Listens through the phone. Reading the permission never asks: without it the reader is shown the
  /// reason and an Allow or Open Settings button. The capture layer has the last word on whether
  /// the phone may start (a kill switch, a call, another owner), also after the waits below.
  Future<ActivationStart> _startPhone() async {
    final status = await _microphoneStatus();
    if (status.isPermanentlyDenied) return ActivationStart.microphoneBlocked;
    if (!status.isGranted) return ActivationStart.needsMicrophone;
    if (_cancelled) return ActivationStart.failed;
    _engaged = true;
    // The phone starts only while Transcribe Later is off, as for the Omi.
    _suspendedBatch = true;
    _handedBack = false;
    await _capture.suspendBatchModeForOnboarding();
    if (_cancelled || !_capture.canStartPhoneMic) return ActivationStart.failed;
    try {
      _phoneSessionKey = await _capture.startPhoneMicSession();
    } on MicrophonePermissionDenied {
      return (await _microphoneStatus()).isPermanentlyDenied
          ? ActivationStart.microphoneBlocked
          : ActivationStart.needsMicrophone;
    }
    if (!_ownsPhone) return ActivationStart.failed;
    if (_cancelled) {
      // Skipped or left while the phone was starting: it must not keep recording behind the next screen.
      await _stopPhone();
      return ActivationStart.failed;
    }
    _device = false;
    _capture.suppressShortCaptureNotice = true;
    _startIndex = _capture.segments.length;
    _listeningSince = DateTime.now();
    _listening = true;
    // omi-perf-allow: unselected-provider-listener -- Follow capture edges and in-place transcript updates.
    _capture.addListener(_onCaptureChange);
    _preview = _capture.livePreview?..addListener(_onCapture);
    _screenCapturing = _capture.capturingForLiveWords;
    _preview?.setScreenCapture(_screenCapturing, language: _language);
    return ActivationStart.listening;
  }

  /// The one Finish (ux-contract 17.7): stops the phone, seals its audio and processes it. Whatever was
  /// said becomes a conversation as with any phone recording; a Finish that cannot run falls back to a
  /// plain stop, so no phone capture is left running into Home.
  Future<void> _stopPhone() async {
    if (!_ownsPhone) return;
    final key = _phoneSessionKey!;
    _phoneSessionKey = null;
    try {
      await _capture.finishPhoneMicSession(key, liveConversationId: _ownedLiveId());
    } on FinishMadeNoRequest {
      // Nothing was left to process: the capture already stopped.
    } catch (e) {
      Logger.debug('Activation phone capture could not finish, stopping it: $e');
      await _capture
          .stopPhoneMicSession(key)
          .catchError((Object e) => Logger.debug('Activation phone capture could not stop: $e'));
    }
  }

  bool get _isDeviceRecording => _capture.recordingState == RecordingState.deviceRecord;

  /// How long [endRecordingInProgress] waits for the capture to let go of the ended conversation.
  @visibleForTesting
  static Duration endTimeout = const Duration(seconds: 10);

  /// Only an Omi streaming through this phone into the account's open conversation, verified the way
  /// End verifies it: a server-side conversation may belong to another device, and a paused one
  /// stays the reader's to resume or end.
  @override
  bool get canEndRecordingInProgress => _isDeviceRecording && (_endTarget ?? _ownedLiveId()) != null;

  /// The conversation an End was sent for and not confirmed closed. The capture clears its local
  /// conversation before the request goes out, so after a failure "nothing running" here is not
  /// evidence the server closed it, and the local evidence of ownership is gone: the next End sends
  /// again for the same conversation.
  String? _endTarget;

  @override
  Future<bool> endRecordingInProgress() async {
    if (_endTarget == null && !recordingInProgress(_capture)) return true;
    if (!_isDeviceRecording) return false;
    final target = _endTarget ?? _ownedLiveId();
    if (target == null) return false;
    _endTarget = target;
    final FinishOutcome outcome;
    try {
      // The Finish path's typed answer, aimed at the verified conversation: the page moves on only
      // once the server has closed it, never on a request that failed or left it open.
      outcome = FinishOutcome.fromProcess(await _capture.finishCaptureWithOutcome(liveConversationId: target),
          heardSomething: true);
    } on FinishMadeNoRequest {
      return false;
    } catch (e) {
      Logger.debug('Activation capture could not end the running recording: $e');
      return false;
    }
    final closed = switch (outcome) {
      FinishOpened() || FinishProcessing() || FinishDiscarded() || FinishNothingNew() => true,
      FinishAwaitingResult() || FinishNotReceived() || FinishSavedForLater() || FinishFailed() => false,
    };
    if (!closed) return false;
    _endTarget = null;
    // The close clears the conversation from capture once the audio on disk is handed over.
    final deadline = DateTime.now().add(endTimeout);
    while (recordingInProgress(_capture)) {
      if (_cancelled || DateTime.now().isAfter(deadline)) return false;
      await Future<void>.delayed(const Duration(milliseconds: 200));
    }
    return !_cancelled;
  }

  @override
  Future<bool> resumePausedCapture() async {
    if (_cancelled) return false;
    if (!pausedPendant(_capture)) {
      return _capture.recordingState != RecordingState.pause && !_capture.isPaused;
    }
    try {
      await _capture.resumeCapture(source: CaptureMuteSource.deviceSettings);
    } catch (e) {
      Logger.debug('Activation capture could not resume the paused pendant: $e');
      return false;
    }
    if (_cancelled) return false;
    return !pausedPendant(_capture) && !_capture.isPaused && _capture.recordingState != RecordingState.pause;
  }

  /// A standalone page found a recording the reader is running.
  bool get _busy => standalone && recordingInProgress(_capture);

  /// How far the server's conversation start may lead the page's own clock and still count as the
  /// dictation (the two clocks can differ a little).
  static const _clockSkew = Duration(seconds: 3);

  /// A standalone page's current conversation began before the page did: speech from just before
  /// the page opened whose transcript landed afterwards. First run closes such audio on purpose.
  bool get _conversationPredatesPage {
    if (!standalone) return false;
    final began = _capture.liveTranscriptStartedAt;
    final since = _listeningSince;
    return began != null && since != null && began.isBefore(since.subtract(_clockSkew));
  }

  /// Steps back from a recording that started while [start] was waiting: nothing was attached or
  /// closed yet, so only Transcribe Later is restored, and [cancel] then touches nothing.
  ActivationStart _yield([ActivationStart result = ActivationStart.busy]) {
    _handBack();
    _engaged = false;
    return result;
  }

  static final _word = RegExp(r"[\p{L}\p{N}']+", unicode: true);

  static Iterable<String> _wordsOf(String text) => _word.allMatches(text.toLowerCase()).map((m) => m.group(0)!);

  /// Whether [conversation] holds the dictation. The audio from before it (the unboxing, the screens
  /// before this one) can become a conversation in the same moment, so: it must not have begun well
  /// before the dictation, and its transcript must share most of the reader's first real words
  /// (whole words; "a", "to" and the like match anything).
  bool _isDictation(ServerConversation conversation, String heard) {
    final began = conversation.startedAt;
    final since = _listeningSince;
    // Server and phone clocks can differ a little; the earlier audio began minutes before.
    if (began != null && since != null && began.isBefore(since.subtract(const Duration(seconds: 20)))) {
      return false;
    }
    final words = _wordsOf(heard).where((w) => w.length > 2).take(6).toList();
    if (words.isEmpty) return true;
    final said = _wordsOf(conversation.transcriptSegments.map((s) => s.text).join(' ')).toSet();
    // Not loaded with the list: trust it only when its start time says it is the dictation.
    if (said.isEmpty) return began != null && since != null;
    return words.where(said.contains).length >= (words.length / 2).ceil();
  }

  void _stopListening() {
    if (phone && !_listening) return;
    _listening = false;
    _capture.removeListener(_onCaptureChange);
    _preview?.removeListener(_onCapture);
    _screenCapturing = false;
    _preview?.setScreenCapture(false, language: _language);
    _preview = null;
    if (!phone) _capture.deviceAudioTap = null;
    _capture.suppressShortCaptureNotice = false;
    _level.value = 0;
    _opus?.destroy();
    _opus = null;
  }

  /// Whether the dictation's audio is worth a voiceprint: long enough, and either a full voice bar
  /// (the reader's own loud speech) or enough of the server's words. Live words can fail to come
  /// back while the Omi's audio is fine (#27519); the server checks the sample for speech itself.
  @visibleForTesting
  static bool worthEnrolling({required int pcmBytes, required double voicedSeconds, required int words}) =>
      pcmBytes >= _minVoiceSeconds * _bytesPerSecond &&
      (voicedSeconds >= voiceTargetSeconds || words >= _minVoiceWords);

  /// Uploads the dictation as the reader's voice profile, in the background: it never holds up the
  /// notes, and a failure only means the Home card or Settings asks for it later.
  Future<void> _enrollVoice(Uint8List pcm, String heard) async {
    if (!_learnsVoice) return;
    if (!worthEnrolling(pcmBytes: pcm.length, voicedSeconds: _voicedSeconds, words: _wordsOf(heard).length)) return;
    File? file;
    try {
      final directory = await getTemporaryDirectory();
      file = await File('${directory.path}/omi-first-voice-${DateTime.now().millisecondsSinceEpoch}.wav')
          .writeAsBytes(WavBytes.fromPcm(pcm, sampleRate: 16000, numChannels: 1).asBytes());
      if (await uploadProfile(file).timeout(const Duration(seconds: 45))) {
        SharedPreferencesUtil().hasSpeakerProfile = true;
        _home.setSpeakerProfile(true);
        PlatformManager.instance.analytics.speechProfileUploadSucceeded();
        PlatformManager.instance.analytics.speechProfileEmbeddingStored();
        // First run reconnects on its own when Home starts capture; a page over Home does it now.
        if (standalone) unawaited(_capture.onRecordProfileSettingChanged());
      }
    } on SpeechProfileUploadException catch (e) {
      PlatformManager.instance.analytics.speechProfileUploadFailed(
        reason: 'http_${e.statusCode}',
        statusCode: e.statusCode,
      );
    } catch (e) {
      Logger.debug('Activation voice enrollment failed: $e');
      PlatformManager.instance.analytics.speechProfileUploadFailed(reason: 'activation_upload_failed');
    } finally {
      if (file != null && await file.exists()) await file.delete();
    }
  }

  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async {
    final transcript = _heard;
    _stopListening();
    if (phone) {
      await _stopPhone();
      return ActivationResult(transcript: transcript);
    }
    final known = _conversations.conversations.map((c) => c.id).toSet();
    final created = Completer<ServerConversation>();
    void watch() {
      for (final conversation in _conversations.conversations) {
        if (conversation.id == OptimisticProcessingPlaceholder.id || known.contains(conversation.id)) continue;
        // The audio from before the dictation may land here too; only the dictation's own counts.
        if (!_isDictation(conversation, transcript)) {
          known.add(conversation.id);
          continue;
        }
        if (!created.isCompleted) created.complete(conversation);
        return;
      }
    }

    // omi-perf-allow: unselected-provider-listener -- Waits for the new matching conversation only until finish settles.
    _conversations.addListener(watch);
    try {
      if (_conversationPredatesPage) {
        // The words came into a conversation that began before the page (a meeting whose
        // transcript was still on its way): never close it early, and never learn the reader's
        // voice from it. The dictation stays part of that conversation.
        Logger.debug('Voice page: the current conversation began before the page; leaving it open');
        _voice.clear();
        _handBack();
        return ActivationResult(transcript: transcript);
      }
      unawaited(_enrollVoice(_voice.takeBytes(), transcript));
      // Ends the conversation now instead of after the usual silence, and adds it to Home.
      await _capture.forceProcessingCurrentConversation();
      _handBack();
      final conversation = await created.future.timeout(timeout);
      final structured = conversation.structured;
      if (conversation.discarded) return ActivationResult(transcript: transcript);
      return ActivationResult(
        transcript: transcript,
        emoji: '${structured.getEmoji()}',
        title: structured.title.trim(),
        overview: structured.overview.trim(),
        tasks: structured.actionItems
            .where((a) => !a.deleted)
            .map((a) => a.description.trim())
            .where((d) => d.isNotEmpty)
            .take(4)
            .toList(),
      );
    } catch (e) {
      Logger.debug('Activation notes not ready: $e');
      return ActivationResult(transcript: transcript);
    } finally {
      _conversations.removeListener(watch);
      _handBack();
    }
  }

  /// First run leaves Transcribe Later off until Home's next session restores it; a standalone page
  /// restores it as it closes (as the device tutorial does). A failed restore still self-heals on the
  /// next device session, which restores any suspension left behind.
  void _handBack() {
    if (!standalone || !_suspendedBatch || _handedBack) return;
    _handedBack = true;
    unawaited(_capture.restoreBatchModeAfterOnboarding());
  }

  bool _handedBack = false;

  @override
  Future<void> cancel() async {
    _cancelled = true;
    if (!_engaged) return;
    _stopListening();
    _voice.clear();
    _handBack();
    // Back can dispose this page while the widget tree is locked. Finish publishes a mute
    // change synchronously, so detach now and recheck ownership after disposal returns.
    if (phone) await Future<void>.microtask(_stopPhone);
  }
}

/// Debug-only stand-in for local servers without speech-to-text: "hears" [script] word by word and
/// returns sample notes, so the activation can be reviewed end to end. Turn on with
/// `--dart-define=OMI_ACTIVATION_DEMO=1`, or `=device` to also act as if an Omi were connected
/// (simulators have no Bluetooth). Never active in release builds.
class DemoActivationCapture implements ActivationCapture, VoiceSampleProgress {
  DemoActivationCapture({required this.script, required this.result});

  static const _flag = String.fromEnvironment('OMI_ACTIVATION_DEMO');
  static bool get enabled => kDebugMode && (_flag == '1' || _flag == 'device');

  /// Review the device owner's path without a device.
  static bool get pretendsDevice => kDebugMode && _flag == 'device';

  final String script;
  final ActivationResult result;
  final ValueNotifier<String> _live = ValueNotifier('');
  final ValueNotifier<double> _level = ValueNotifier(0);
  final ValueNotifier<double> _voiceProgress = ValueNotifier(0);
  Timer? _timer;

  @override
  ValueListenable<double> get voiceProgress => _voiceProgress;
  int _beat = 0;

  @override
  bool get usesDevice => pretendsDevice;

  @override
  ValueListenable<String> get liveText => _live;

  @override
  ValueListenable<String> get heardText => _live;

  @override
  ValueListenable<double> get level => _level;

  @override
  Future<ActivationStart> start() async {
    final words = script.split(' ');
    var shown = 0;
    _timer = Timer.periodic(const Duration(milliseconds: 260), (timer) {
      if (shown >= words.length) {
        _level.value = 0;
        return timer.cancel();
      }
      shown++;
      _live.value = words.take(shown).join(' ');
      _voiceProgress.value = (shown / words.length).clamp(0.0, 1.0);
      // A speaking rhythm for the meter.
      _level.value = 0.35 + 0.5 * ((_beat++ * 7) % 10) / 10;
    });
    return ActivationStart.listening;
  }

  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async {
    _timer?.cancel();
    await Future<void>.delayed(const Duration(seconds: 2));
    return ActivationResult(
      transcript: _live.value,
      emoji: result.emoji,
      title: result.title,
      overview: result.overview,
      tasks: result.tasks,
    );
  }

  @override
  Future<void> cancel() async => _timer?.cancel();
}
