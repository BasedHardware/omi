import 'dart:async';
import 'dart:math' as math;
import 'dart:io' show File;
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'package:opus_dart/opus_dart.dart';
import 'package:path_provider/path_provider.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/speech_profile.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/episodes/finish_capture.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_coverage.dart';
import 'package:omi/services/live_preview/live_words_coordinator.dart' show LiveWordsCapturing;
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/audio/wav_bytes.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/reliability_experiments.dart';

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
    this.conversationId,
    this.discarded = false,
  });

  final String transcript;
  final String emoji;
  final String title;
  final String overview;
  final List<String> tasks;

  /// Omi had not finished its notes when the reader was moved on; they land on Home later.
  final bool notesPending;

  /// The conversation matched by the capture, when it arrived before [finish] timed out.
  final String? conversationId;

  /// Omi judged the talk not worth keeping, so no memories will come from it.
  final bool discarded;

  /// Omi wrote notes from it; otherwise only [transcript] is shown.
  bool get hasNotes => title.isNotEmpty || overview.isNotEmpty;
}

/// How starting to listen went.
enum ActivationStart {
  listening,

  /// The reader's Omi is not streaming and the phone microphone is not allowed yet: ask for it first.
  needsMicrophone,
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
/// on Home: through the reader's Omi when it is already streaming, otherwise through the phone
/// microphone. Replaceable in tests.
abstract class ActivationCapture {
  /// Whether the words come from the reader's Omi (true) or the phone microphone.
  bool get usesDevice;

  /// What has been heard since [start], updated live, for display: the server's words and, where
  /// the phone has its own recogniser, its words ahead of them.
  ValueListenable<String> get liveText;

  /// The server's words alone since [start]. They decide whether the dictation can be finished and
  /// what its transcript is; the phone's words in [liveText] are display only.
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

/// A capture that says how close its voice sample is to being saved as the voice profile (0–1),
/// by the same rule that saves it: enough loud speech or enough of the server's words. It is full
/// only when the sample would be saved, so a bar that follows it never says "done" too early or late.
abstract class VoiceEnrollProgress {
  ValueListenable<double> get enrollProgress;
}

/// Where the live words stood at one moment (a question opening), so the words said after it can be
/// told apart later. The server's words are placed on the server's own timeline, never the phone's
/// clock: an Omi stops sending audio in silence, so the server's times skip pauses and fall behind
/// the clock.
class LiveTextMark {
  LiveTextMark({
    required this.at,
    this.conversationStartedAt,
    this.textBySegment = const {},
    this.end = 0,
    this.phoneEnd,
    this.untimedPhoneText = const {},
  });

  /// The phone's clock at the mark: the phone's own recogniser words are placed by it.
  final DateTime at;

  /// Where the phone recogniser's own timeline stood at the mark, for when the server sends no live
  /// words. It counts only the audio it got, and an Omi sends nothing in silence, so after a pause it
  /// runs behind [at]. Null while it has written nothing.
  final DateTime? phoneEnd;

  /// The phone's lines at the mark whose words it had not told apart in time (older systems, until a
  /// line is final, and any line of one word): while that lasts, only what is added later is new.
  /// [timed] is a one-word line whose time was real, so [phoneEnd] places its later words.
  final Map<String, ({String text, bool timed})> untimedPhoneText;

  /// The server conversation open at the mark. Another one later means the server rolled over (a
  /// long quiet ends a conversation), so every word in it came after the mark.
  final DateTime? conversationStartedAt;

  /// Each server segment's text at the mark. The server can add later speech to the end of an
  /// earlier segment (same speaker within a few seconds of audio, or an unfinished sentence), so only
  /// what was added after the mark counts.
  final Map<String, String> textBySegment;

  /// Where the server's timeline stood at the mark: the latest segment end, or later where the audio
  /// that arrived since shows it (see [PipelineActivationCapture.markLiveText]). A segment first
  /// seen later that starts before it is older speech: re-sent, split, or still being written when
  /// the question opened (say, words spoken just before a quick Back), not a new answer.
  final double end;
}

/// A capture that can say which of its words came after a moment, so a step that asks several
/// questions in one recording shows each question only its own words. Cutting
/// [ActivationCapture.liveText] by length is not safe: the server's words replace the phone's, so the
/// text can shrink or grow.
abstract class TimedLiveText {
  /// Where the live words stand now.
  LiveTextMark markLiveText();

  /// The words of [ActivationCapture.liveText] said after [mark], in the same order.
  String liveTextSince(LiveTextMark mark);
}

/// A capture that counts the live audio coming in, so a step can tell "no live audio yet" (the Omi is
/// off, far away, or busy sending older recordings) from a quiet room. An Omi sends nothing at all
/// in silence (its microphone sleeps), so a pause after audio has flowed is normal, not a fault.
abstract class CountsAudioArrival {
  /// How many pieces of live audio have arrived since [ActivationCapture.start]; it only grows. Only
  /// the live audio stream counts: older recordings come over the separate storage stream
  /// (`getBleStorageBytesListener`), never through the device audio tap.
  int get audioArrivals;

  /// Whether the Omi is still connected and recording through this phone. False once it
  /// disconnects or is paused: then silence is no longer just a quiet room.
  bool get streaming;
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
    implements
        ActivationCapture,
        VoiceSampleProgress,
        VoiceEnrollProgress,
        EndsRecordingInProgress,
        ResumesPausedCapture,
        TimedLiveText,
        CountsAudioArrival {
  factory PipelineActivationCapture(BuildContext context, {bool expectDevice = false, bool standalone = false}) {
    final capture = context.read<CaptureProvider>();
    final live = context.read<ConversationsV3Provider?>();
    return PipelineActivationCapture.withProviders(
      capture,
      context.read<ConversationProvider>(),
      context.read<HomeProvider>(),
      expectDevice: expectDevice,
      standalone: standalone,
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
    String? Function()? ownedLiveId,
  }) : _ownedLiveId = ownedLiveId ?? _noOwnedLive;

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

  /// Whether this dictation's audio is kept for the voice profile.
  bool get _learnsVoice => standalone || !SharedPreferencesUtil().hasSpeakerProfile;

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

  /// Where the phone's own words stood when the dictation began. Set by the first [markLiveText], so
  /// only a page that asks several questions places the phone's words this way.
  LiveTextMark? _firstMark;

  /// The end of the phone's newest words, on its own timeline, and [_audioSeconds] when it last moved.
  DateTime? _phoneEnd;
  double _phoneEndAudio = 0;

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
  static const voiceTargetSeconds = 12;

  /// PCM chunks louder than this count as speech for [voiceProgress] (same scale as [_pcmLevel]).
  static const _speechLevel = 0.06;
  double _voicedSeconds = 0;

  /// Decodes the Omi's opus packets for the voice sample; made on the first packet.
  SimpleOpusDecoder? _opus;

  @override
  ValueListenable<double> get voiceProgress => _voiceProgress;

  final ValueNotifier<double> _enrollProgress = ValueNotifier(0);

  @override
  ValueListenable<double> get enrollProgress => _enrollProgress;

  /// How close a sample is to being saved: the further of loud speech and server words, full only
  /// when [worthEnrolling] says it would be saved.
  @visibleForTesting
  static double enrollProgressFor({required int pcmBytes, required double voicedSeconds, required int words}) {
    if (worthEnrolling(pcmBytes: pcmBytes, voicedSeconds: voicedSeconds, words: words)) return 1;
    final seconds = voicedSeconds / voiceTargetSeconds;
    final said = words / _minVoiceWords;
    return (seconds > said ? seconds : said).clamp(0.0, 0.99);
  }

  /// The server's words heard so far, counted once each time they change (not on every packet). It
  /// never goes down: it keeps the words of a conversation the server rolled over mid-dictation (a
  /// long quiet ends one), and the most ever counted while the server rewrites its words, so a bar
  /// that said "Got your voice" stays full and the voice is still saved on Done.
  int _heardWords = 0;

  /// The words the voice sample is judged on: [_heardWords].
  @visibleForTesting
  int get voiceWords => _heardWords;

  /// The dictation's words by server segment, and the conversation each segment was first seen in.
  /// A segment is counted once whatever order a roll's updates arrive in; one gone from its own
  /// conversation was merged or rewritten away (its words live on elsewhere), while one gone because
  /// the server rolled over keeps its words.
  final Map<String, int> _segmentWords = {};
  final Map<String, DateTime?> _segmentConversation = {};

  /// The conversation the words are being counted in, to notice a roll.
  DateTime? _countedConversation;

  /// Seconds of the Omi's audio decoded since listening began. The server's timeline advances by the
  /// same audio (it gets every packet this phone gets, and nothing in silence), so the two differ by
  /// a fixed amount within a conversation.
  double _audioSeconds = 0;

  /// How far the server's timeline leads [_audioSeconds] in the current conversation, measured when
  /// its newest written audio last moved: that end is audio the server already had, so the measure is
  /// never more than the true lead. Taken from the newest end only, so if the server ever falls
  /// behind (audio it never got) the next segment brings it down. Null until a segment says, and
  /// again after a roll.
  double? _streamLead;
  double _streamLeadEnd = double.negativeInfinity;

  /// How far past the mark (seconds on the server's timeline) a segment must reach to hold speech from
  /// after it, beyond the second or so the server's timeline can be ahead of what the mark knew.
  @visibleForTesting
  static const spansPastMark = 1.5;

  /// The most the audio since the last written words can move the mark past them: speech still being
  /// written is a few seconds at most, and a wrong lead can never hide more than this of new words.
  @visibleForTesting
  static const maxUnwritten = 8.0;

  /// The bar's next value: it only moves forward while filling, so it never shrinks as the server's
  /// words settle, but it leaves "full" if the sample would no longer be saved, so "done" stays true.
  /// (Every input only grows, so in practice a full bar stays full.)
  @visibleForTesting
  static double nextEnrollProgress(double current, double computed) {
    if (computed >= 1) return 1;
    if (current >= 1) return computed;
    return computed > current ? computed : current;
  }

  void _moveEnroll() {
    final computed = enrollProgressFor(pcmBytes: _voice.length, voicedSeconds: _voicedSeconds, words: _heardWords);
    final next = nextEnrollProgress(_enrollProgress.value, computed);
    if (next != _enrollProgress.value) _enrollProgress.value = next;
  }

  /// Keeps [pcm] (16 kHz mono PCM16) for the voice sample and moves [voiceProgress].
  void _keepVoice(List<int> pcm) {
    if (_voice.length >= _maxVoiceSeconds * _bytesPerSecond) return;
    _voice.add(pcm);
    if (_pcmLevel(pcm) >= _speechLevel) {
      _voicedSeconds += pcm.length / _bytesPerSecond;
      final progress = (_voicedSeconds / voiceTargetSeconds).clamp(0.0, 1.0);
      if (progress - _voiceProgress.value >= 0.01 || progress == 1.0) _voiceProgress.value = progress;
    }
    _moveEnroll();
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

  @override
  int get audioArrivals => _audioArrivals;
  int _audioArrivals = 0;

  @override
  bool get streaming => _listening && _isDeviceRecording;

  /// An Omi sends nothing in silence, so the meter would stay at the last loud packet: with no new
  /// audio between two checks it drops to zero.
  Timer? _meterWatch;
  int _meterSeen = 0;

  @visibleForTesting
  static const meterQuietAfter = Duration(milliseconds: 250);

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
  /// "recording" never re-admits it; a capture that rolls with no stop in between keeps the
  /// server's words only until its next start.
  void _onCaptureChange() {
    if (!_listening) return;
    final capturing = _capture.capturingForLiveWords;
    if (capturing != _screenCapturing) {
      _screenCapturing = capturing;
      _preview?.setScreenCapture(capturing, language: _language);
    }
    _onCapture();
  }

  void _onCapture() {
    if (!_listening) return;
    final segments = _capture.segments;
    final conversation = _capture.liveTranscriptStartedAt;
    // Another conversation means the server rolled over (a long quiet ends one): its words are all new,
    // and the words already counted stay counted.
    final rolled = conversation != null && _countedConversation != null && conversation != _countedConversation;
    if (conversation != null) _countedConversation = conversation;
    if (rolled) {
      _startIndex = 0;
      _streamLead = null;
      _streamLeadEnd = double.negativeInfinity;
    }
    // Fewer segments than when we started means the conversation was reset: all of them are new.
    if (segments.length < _startIndex) _startIndex = 0;
    final start = _startIndex;
    final current = segments.skip(start).toList();
    _learnPhoneEnd();
    _heardText.value = current.map((s) => s.text.trim()).where((t) => t.isNotEmpty).join(' ');
    _live.value = [_heard, _phoneWords(segments)].where((t) => t.isNotEmpty).join(' ');
    _countWords(current);
    _learnStreamLead(current);
    _moveEnroll();
  }

  static final _space = RegExp(r'\s+');

  static List<String> _tokens(String text) {
    final trimmed = text.trim();
    return trimmed.isEmpty ? const [] : trimmed.split(_space);
  }

  void _countWords(List<TranscriptSegment> current) {
    final present = <String>{};
    for (final s in current) {
      present.add(s.id);
      // A segment keeps the conversation it was first seen in, so old segments still on screen when
      // a roll is announced are never counted again under the new conversation.
      _segmentConversation.putIfAbsent(s.id, () => _countedConversation);
      _segmentWords[s.id] = _wordsOf(s.text).length;
    }
    // A segment gone from its own conversation was merged into another one, which now holds its
    // words: drop it so they count once. But when the server closes the conversation it empties the
    // screen and names none until the next begins: those words were said, so they stay counted.
    final closed = _capture.liveTranscriptStartedAt == null && _countedConversation != null;
    if (!closed && current.isNotEmpty) {
      _segmentWords.removeWhere((id, _) => !present.contains(id) && _segmentConversation[id] == _countedConversation);
    }
    final total = _segmentWords.values.fold<int>(0, (sum, n) => sum + n);
    if (total > _heardWords) _heardWords = total;
  }

  void _learnStreamLead(List<TranscriptSegment> current) {
    if (_audioSeconds <= 0) return;
    var newest = double.negativeInfinity;
    for (final s in current) {
      if (s.end.isFinite && s.end > newest) newest = s.end;
    }
    // Only when the newest written audio moves: between segments the audio keeps coming while the
    // words stay put, which says nothing new about the lead.
    if (newest <= _streamLeadEnd) return;
    _streamLeadEnd = newest;
    _streamLead = newest - _audioSeconds;
  }

  @override
  LiveTextMark markLiveText() {
    _learnPhoneEnd();
    final texts = <String, String>{};
    var end = 0.0;
    if (_listening) {
      for (final s in _capture.segments) {
        texts[s.id] = s.text;
        if (s.end.isFinite && s.end > end) end = s.end;
      }
      // Speech the server has heard but not written yet (it lags by a second or two) still belongs
      // before the mark. The audio since the last segment says how far its timeline has got; the
      // estimate is never ahead of it, so words said after the mark are never left out.
      final lead = _streamLead;
      if (lead != null) {
        final heardUpTo = math.min(_audioSeconds + lead, end + maxUnwritten);
        if (heardUpTo > end) end = heardUpTo;
      }
    }
    final mark = LiveTextMark(
      at: DateTime.now(),
      // Between conversations (a long quiet just closed one, the next has not begun) the mark keeps
      // the last one seen, so the next conversation still reads as new and all its words show.
      conversationStartedAt: _capture.liveTranscriptStartedAt ?? _countedConversation,
      textBySegment: texts,
      end: end,
      // Audio since the newest words may hold speech the phone has not written yet, as above.
      phoneEnd: _phoneEnd
          ?.add(Duration(milliseconds: (math.min(_audioSeconds - _phoneEndAudio, maxUnwritten) * 1000).round())),
      untimedPhoneText: {
        for (final line in _preview?.lines ?? const <LivePreviewLine>[])
          if (!_wordsTimed(line)) line.id: (text: line.text, timed: _timed(line)),
      },
    );
    _firstMark ??= mark;
    return mark;
  }

  void _learnPhoneEnd() {
    for (final line in _preview?.lines ?? const <LivePreviewLine>[]) {
      final end = line.endedAt;
      if (end == null || !_timed(line) || !end.isAfter(_phoneEnd ?? end.subtract(_tick))) continue;
      _phoneEnd = end;
      _phoneEndAudio = _audioSeconds;
    }
  }

  static const _tick = Duration(microseconds: 1);

  /// Whether the phone tells the words of [line] apart in time. Some systems give no times, or the
  /// same one for every word until the line is final.
  static bool _wordsTimed(LivePreviewLine line) =>
      line.spans.length > 1 && line.spans.last.startedAt.isAfter(line.spans.first.startedAt);

  /// Whether the times of [line] are real: a lone word of no length has only its line's start.
  static bool _timed(LivePreviewLine line) =>
      _wordsTimed(line) || line.spans.length == 1 && line.spans.first.endedAt.isAfter(line.spans.first.startedAt);

  /// The phone's words said after [mark], placed on the phone recogniser's own timeline.
  static String _phoneWordsAfter(LivePreviewController preview, LiveTextMark mark) {
    final end = mark.phoneEnd;
    final words = <String>[];
    for (final line in preview.lines) {
      final before = mark.untimedPhoneText[line.id];
      if (before != null && !(before.timed && _wordsTimed(line))) {
        words.addAll(_tokens(line.text).skip(_tokens(before.text).length));
      } else if (!_timed(line)) {
        if (line.firstSeenAt?.isAfter(mark.at) ?? false) words.addAll(_tokens(line.text));
      } else {
        // By the middle of each word: one the mark falls inside belongs where most of it was said.
        final after = line.spans
            .where((w) => end == null || w.startedAt.add(w.endedAt.difference(w.startedAt) ~/ 2).isAfter(end));
        words.addAll(_tokens(LivePreviewLine.textOf(after)));
      }
    }
    return words.join(' ');
  }

  @override
  String liveTextSince(LiveTextMark mark) {
    if (!_listening) return '';
    final segments = _capture.segments;
    final conversation = _capture.liveTranscriptStartedAt;
    // A conversation that began after the mark (the server rolled over) holds only later words. A mark
    // taken before the server named any conversation is not a roll: the segments there are placed
    // one by one below, and the audio from before the dictation stays out.
    final marked = mark.conversationStartedAt;
    final rolled = conversation != null && marked != null && conversation != marked;
    final start = rolled || segments.length < _startIndex ? 0 : _startIndex;
    final server = <String>[];
    for (final s in segments.skip(start)) {
      final tokens = _tokens(s.text);
      if (tokens.isEmpty) continue;
      if (rolled) {
        server.add(tokens.join(' '));
        continue;
      }
      // Reaching well past the mark on the server's timeline, a segment holds speech from after it.
      final reachesPast = s.end.isFinite && s.end >= mark.end + spansPastMark;
      final before = mark.textBySegment[s.id];
      if (before != null) {
        final old = _tokens(before);
        if (tokens.length > old.length) {
          // Speech the server added to the end of a segment that was already there.
          server.add(tokens.skip(old.length).join(' '));
        } else if (reachesPast) {
          // Rewritten as new speech joined it (no longer than before): what differs from the start of
          // the earlier text is new.
          var same = 0;
          while (same < old.length && same < tokens.length && old[same] == tokens[same]) {
            same++;
          }
          if (same < tokens.length) server.add(tokens.skip(same).join(' '));
        }
        continue;
      }
      // A segment first seen after the mark: new, unless the server's own times place it wholly
      // before the mark (older speech re-sent, split, or still being written when the question
      // opened). One that began before but reaches well past it holds new speech too, so it shows
      // rather than hide those words. One with a broken time cannot be placed and stays out.
      if (!s.start.isFinite) continue;
      if (s.start >= mark.end || reachesPast) server.add(tokens.join(' '));
    }
    final listening = _listeningSince;
    final since = mark.at;
    final phone =
        _phoneWords(segments, since: listening == null || since.isAfter(listening) ? since : listening, mark: mark);
    return [...server, phone].where((t) => t.isNotEmpty).join(' ');
  }

  /// The phone recogniser's words since the dictation began (or since [since], when untimed words
  /// cannot be placed and stay out) that the server's words do not cover yet. Display only: this
  /// never starts or stops the recogniser.
  String _phoneWords(List<TranscriptSegment> segments, {DateTime? since, LiveTextMark? mark}) {
    final preview = _preview;
    final from = since ?? _listeningSince;
    if (preview == null || from == null) return '';
    // On a page that asks several questions, with no live words from the server at all (it can write
    // the whole recording afterwards), the phone's words are all there is: place them on its own
    // timeline. [LivePreviewController.liveWordsExperiment] mixes in words timed by the clock (and
    // corrects the iPhone's own), so there the rule below is the right one.
    final placeBy = mark ?? _firstMark;
    if (placeBy != null &&
        _heardWords == 0 &&
        _heard.isEmpty &&
        !ReliabilityExperiments.enabled(LivePreviewController.liveWordsExperiment)) {
      return _phoneWordsAfter(preview, placeBy);
    }
    final lines = preview.lines.where((line) {
      final at = line.startedAt ?? line.firstSeenAt;
      return at == null ? since == null : !at.isBefore(from);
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
          _audioArrivals++;
          _meter(_packetLevel(packet));
          // Decoded for every reader, also one whose voice Omi already knows: the seconds of audio
          // place each guided question on the server's timeline. Only a new voice is kept.
          final pcm = _pendantPcm(packet);
          if (pcm == null) return;
          _audioSeconds += pcm.length / _bytesPerSecond;
          if (keepVoice) _keepVoice(pcm);
        };
        _meterWatch?.cancel();
        _meterSeen = _audioArrivals;
        _meterWatch = Timer.periodic(meterQuietAfter, (_) {
          if (_audioArrivals == _meterSeen) _level.value = 0;
          _meterSeen = _audioArrivals;
        });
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
      _countedConversation = _capture.liveTranscriptStartedAt;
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
      // Nothing listens after a failed start: the meter's timer and the audio tap go with it.
      if (!_listening) {
        _meterWatch?.cancel();
        _meterWatch = null;
        if (_device) _capture.deviceAudioTap = null;
      }
      return ActivationStart.failed;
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
    _listening = false;
    _capture.removeListener(_onCaptureChange);
    _preview?.removeListener(_onCapture);
    _screenCapturing = false;
    _preview?.setScreenCapture(false, language: _language);
    _preview = null;
    _capture.deviceAudioTap = null;
    _meterWatch?.cancel();
    _meterWatch = null;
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
  Future<void> _enrollVoice(Uint8List pcm, int words) async {
    if (!_learnsVoice) return;
    if (!worthEnrolling(pcmBytes: pcm.length, voicedSeconds: _voicedSeconds, words: words)) return;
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
      // Every word of the dictation counts, also those of a conversation the server rolled over: the
      // same count that filled the bar.
      unawaited(_enrollVoice(_voice.takeBytes(), _heardWords));
      // Ends the conversation now instead of after the usual silence, and adds it to Home.
      await _capture.forceProcessingCurrentConversation();
      _handBack();
      final conversation = await created.future.timeout(timeout);
      final structured = conversation.structured;
      if (conversation.discarded) {
        return ActivationResult(transcript: transcript, conversationId: conversation.id, discarded: true);
      }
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
        conversationId: conversation.id,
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

  /// The conversation the demo reports, so its sample memories can be found.
  static const conversationId = 'demo-first-memory';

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
      conversationId: DemoActivationCapture.conversationId,
    );
  }

  @override
  Future<void> cancel() async => _timer?.cancel();
}
