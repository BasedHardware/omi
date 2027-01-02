import 'dart:async';
import 'dart:collection';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart' show AppLifecycleListener, AppLifecycleState, WidgetsBinding;

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/live_preview/live_preview_engine.dart';
import 'package:omi/services/live_preview/live_preview_notes.dart';
import 'package:omi/services/live_preview/live_preview_word_budget.dart';
import 'package:omi/services/live_preview/live_preview_telemetry.dart';
import 'package:omi/services/live_preview/live_words_cut.dart';
import 'package:omi/services/live_preview/live_words_merge.dart';
import 'package:omi/services/live_preview/own_draft_language.dart';
import 'package:omi/services/live_preview/local_preview_admission.dart';
import 'package:omi/utils/reliability_experiments.dart';

/// What the live transcript surface shows for an admitted local-preview session.
enum LivePreviewPhase {
  /// Not admitted: the surface shows today's cloud live transcript.
  inactive,

  /// Admitted; the on-device engine is being selected and started.
  starting,

  /// An on-device engine runs. [LivePreviewController.lines] may still be empty.
  streaming,

  /// Admitted, but this phone has no usable on-device engine: calm "Transcribing…".
  unavailable,
}

@immutable
class LivePreviewLine {
  const LivePreviewLine(
      {required this.id,
      required this.text,
      required this.isFinal,
      this.startedAt,
      this.endedAt,
      this.firstSeenAt,
      this.spans = const []});

  final String id;
  final String text;

  /// False while the recognizer may still revise the words (volatile).
  final bool isFinal;
  final DateTime? startedAt;
  final DateTime? endedAt;

  /// First recognizer result time for this id, used only when audio timing is
  /// unavailable and the server's settled watermark eventually passes it.
  final DateTime? firstSeenAt;
  final List<LivePreviewSpan> spans;

  static final _whiteSpace = RegExp(r'\s+');

  /// The text of [spans] as one line. The phone's own recogniser returns word pieces that carry
  /// their own leading space (" Where", " are"); the vendor's words carry none. Either way the
  /// result has single spaces and none at its ends, so a line rebuilt from part of its words starts
  /// at the same left edge as every other line.
  static String textOf(Iterable<LivePreviewSpan> spans) {
    final spaced = spans.any((span) => span.text.isNotEmpty && span.text != span.text.trim());
    final raw = spaced ? spans.map((span) => span.text).join() : spans.map((span) => span.text).join(' ');
    return raw.replaceAll(_whiteSpace, ' ').trim();
  }
}

/// Display-only on-device preview for mobile local-preview sessions.
///
/// It is deliberately a separate model from CaptureController.segments: preview
/// text never reaches LocalSegmentStore, the in-progress REST poll, the segment
/// arrival ledger used for WAL retention, or conversation creation. Audio is a
/// decoded COPY taken off the capture taps; the BLE/mic path only enqueues
/// into a bounded queue, and on overload preview audio is dropped, never capture
/// audio.
class LivePreviewController extends ChangeNotifier {
  LivePreviewController({
    required LivePreviewEngine engine,
    required this.telemetry,
    required this.platform,
    required this.osMajor,
    LivePreviewNotesEngine? notesEngine,
    DateTime Function()? now,
    Duration Function()? conversationGap,
    List<int> Function(Uint8List opus)? decodeOpus,
    Future<bool> Function()? requestAllowed,
    bool Function()? ownResultsMuted,
    bool Function()? retimeOwnResults,
    bool Function()? cascade,
    bool Function(String language)? ownDraftAllowed,
    this.cascadeSettle = const Duration(seconds: 20),
    this.watchdogSilence = const Duration(seconds: 10),
    this.watchdogMinInterval = const Duration(minutes: 3),
    this.watchdogMinWords = 4,
    this.liveWordsLog,
    this.maxLines = 200,
    this.maxQueuedPackets = 64,
    this.maxInFlightFeeds = 4,
    this.feedChunkBytes = 3200,
    this.maxPacketsPerTurn = 8,
  })  : _engine = engine,
        _now = now ?? DateTime.now,
        _conversationGap = conversationGap ?? (() => const Duration(minutes: 2)),
        _decodeOpus = decodeOpus,
        _requestAllowed = requestAllowed ?? (() async => true),
        _ownResultsMuted = ownResultsMuted ?? (() => ReliabilityExperiments.enabled(muteExperiment)),
        _retimeOwnResults = retimeOwnResults ??
            (() => platform == LivePreviewPlatform.ios && ReliabilityExperiments.enabled(liveWordsExperiment)),
        _cascade = cascade ?? cascadeEnabled,
        _ownDraftAllowedOverride = ownDraftAllowed {
    // Notes draft from the preview text on this phone; they clear with it.
    notes = LivePreviewNotes(
      engine: notesEngine ?? noLivePreviewNotesEngine,
      telemetry: telemetry,
      platform: platform,
      now: _now,
    )..attach(this);
  }

  final LivePreviewEngine _engine;
  final LivePreviewTelemetry telemetry;
  final LivePreviewPlatform platform;

  late final LivePreviewNotes notes;

  /// OS major version for telemetry; Android resolves it after composition.
  int osMajor;
  final DateTime Function() _now;
  final Duration Function() _conversationGap;
  final List<int> Function(Uint8List opus)? _decodeOpus;
  final Future<bool> Function() _requestAllowed;
  final bool Function() _ownResultsMuted;
  final bool Function() _retimeOwnResults;
  final bool Function() _cascade;
  final bool Function(String language)? _ownDraftAllowedOverride;

  static const liveWordsExperiment = 'vendor_recognizer_on_opened_app';

  /// Reliability experiment `live_words_cascade`: the vendor's words come first, an End cuts the live
  /// words, and the End request carries them. It builds on [liveWordsExperiment] and does nothing
  /// without it.
  static const cascadeExperiment = 'live_words_cascade';

  static bool cascadeEnabled() =>
      ReliabilityExperiments.enabled(cascadeExperiment) && ReliabilityExperiments.enabled(liveWordsExperiment);

  /// Whether the phone's own recogniser may draft words for [language]. Always, unless the cascade is
  /// on and the language is multi-language or outside the recogniser's list ([OwnDraftLanguage]).
  bool ownDraftAllowed(String language) =>
      _ownDraftAllowedOverride?.call(language) ?? (!_cascade() || OwnDraftLanguage.allowed(language, platform));

  /// Cascade counters look only at audio at least this old: the vendor's words trail speech by seconds.
  final Duration cascadeSettle;

  /// Test-only reliability experiment: the phone's recogniser runs, and its results are dropped before
  /// display, so the vendor fallback can be seen on a phone whose recogniser works.
  static const muteExperiment = 'phone_recogniser_mute';

  /// Vendor words spanning this long with no result from a recogniser that claims to be streaming
  /// mean it has stalled.
  final Duration watchdogSilence;

  /// A stalled recogniser is restarted at most this often.
  final Duration watchdogMinInterval;
  final int watchdogMinWords;

  /// Local record of what the live-words layer did (counts and times, never text).
  final void Function(String event, Map<String, Object?> fields)? liveWordsLog;
  final int maxLines;
  final int maxQueuedPackets;
  final int maxInFlightFeeds;
  final int feedChunkBytes;

  /// Packets decoded per event-loop turn before yielding.
  final int maxPacketsPerTurn;

  bool get engineUnavailable => _start != null && !_start!.running;
  bool _vendorFallbackActive = false;
  bool get vendorFallbackActive => _vendorFallbackActive;

  void enableVendorFallback() {
    if (_phase != LivePreviewPhase.unavailable || !engineUnavailable) return;
    _vendorFallbackActive = true;
    _phase = LivePreviewPhase.streaming;
    notifyListeners();
  }

  LivePreviewPhase _phase = LivePreviewPhase.inactive;
  LivePreviewPhase get phase => _phase;
  bool get admitted => _phase != LivePreviewPhase.inactive;

  final List<LivePreviewLine> _lines = [];
  late final UnmodifiableListView<LivePreviewLine> _linesView = UnmodifiableListView(_lines);

  /// What every screen shows. The phone's own recogniser's lines; under reliability experiment
  /// `vendor_recognizer_on_opened_app`, also the vendor stream's words for the stretches the phone's
  /// recogniser returned nothing for ([LiveWordsMerge]). Without vendor lines this is the same list
  /// object as before.
  ///
  /// Under reliability experiment `live_words_cascade` the vendor's words come first and the phone's
  /// own show only where the vendor has none, and after an End only the words spoken after it show
  /// ([cutAtEnd]).
  List<LivePreviewLine> get lines {
    final cut = _cutAt;
    final cascade = _cascade();
    if (_vendorLines.isEmpty && cut == null && !cascade) return _linesView;
    return _merged ??= UnmodifiableListView(cut == null ? _mergedLines() : LiveWordsCut.after(_mergedLines(), cut));
  }

  List<LivePreviewLine> _mergedLines() {
    // The cascade also runs with no vendor words yet: it joins the phone's recogniser's phrases.
    if (_cascade()) return LiveWordsMerge.cascade(_lines, _vendorLines);
    return _vendorLines.isEmpty ? _lines : LiveWordsMerge.merge(_lines, _vendorLines);
  }

  // ------------------------------------------------------ the End cut (display) --

  // Reliability experiment live_words_cascade. Words before the cut stay in the two lists (the End
  // request reads them, the conversation they belong to shows them until stored text replaces them,
  // and the stalled-recogniser check needs them); only [lines] leaves them out.
  DateTime? _cutAt;

  // The End instants of this capture, oldest first (the newest few).
  final List<DateTime> _endCuts = [];
  static const _maxEndCuts = 8;

  /// Where the current stretch of live words begins: the last End, or the last silence as long as a
  /// conversation; null when there was neither in this capture.
  DateTime? get cutAt => _cutAt;

  /// A conversation's first stored line can start a little after its first live word.
  static const conversationLead = Duration(seconds: 30);

  /// Reliability experiment `live_words_cascade`: the live words of one conversation, whatever its
  /// state: those that start at or after its start (less [conversationLead], and never before the End
  /// that preceded it) and before [until], the instant it ended. With no [until] the conversation runs
  /// to the first End pressed after its start, or is still open. The page that shows them drops the
  /// words stored text has replaced and the ones that waited too long ([LivePreviewCoverage]).
  List<LivePreviewLine> wordsFor({required DateTime startedAt, DateTime? until}) {
    var from = startedAt.subtract(conversationLead);
    var before = until;
    for (final cut in _endCuts) {
      if (!cut.isAfter(startedAt)) {
        if (cut.isAfter(from)) from = cut;
      } else {
        before ??= cut;
      }
    }
    return LiveWordsCut.within(_mergedLines(), from: from, before: before);
  }

  /// A silence as long as a conversation, under `live_words_cascade`: the stretch the Listening row and
  /// page show starts again, as it always did, but the earlier words are kept for the conversation they
  /// belong to until stored text replaces them, instead of being wiped at once.
  void _silenceBoundary(DateTime lastHeardAt) {
    _sessionGeneration++;
    _totalWordsSeen = 0;
    _lineWordHighWater.clear();
    final cut = _cutAt;
    if (cut == null || lastHeardAt.isAfter(cut)) _cutAt = lastHeardAt;
    _merged = null;
  }

  /// The live words between the previous End (or the start of the list) and [endedAt], per word, by
  /// the same priority the screens use: what the phone was showing for the conversation being ended.
  List<LivePreviewLine> wordsUntil(DateTime endedAt) =>
      List.unmodifiable(LiveWordsCut.within(_mergedLines(), from: _cutAt, before: endedAt));

  /// The same stretch as [wordsUntil], from the streaming recogniser alone: the words the End request
  /// carries (`live_tail`). The phone's own recogniser's words stay on the screen and go nowhere.
  List<LivePreviewLine> vendorWordsUntil(DateTime endedAt) =>
      List.unmodifiable(LiveWordsCut.within(_vendorLines, from: _cutAt, before: endedAt));

  /// A conversation was ended at [endedAt] (the instant the End request carries): from now on [lines]
  /// holds only words spoken at or after it, split per word.
  void cutAtEnd(DateTime endedAt) {
    if (_cutHolds > 0) {
      final held = _heldCut;
      if (held == null || endedAt.isAfter(held)) _heldCut = endedAt;
      return;
    }
    final cut = _cutAt;
    if (cut != null && !endedAt.isAfter(cut)) return;
    _cutAt = endedAt;
    _endCuts.add(endedAt);
    if (_endCuts.length > _maxEndCuts) _endCuts.removeRange(0, _endCuts.length - _maxEndCuts);
    _merged = null;
    notifyListeners();
  }

  // Experimental design: a page that is ending its conversation keeps its words until it has closed.
  int _cutHolds = 0;
  DateTime? _heldCut;

  /// The page whose End was tapped keeps showing the words it shows: a cut that arrives while it holds
  /// waits for the returned release (the page closing, or its End failing). Releasing twice is safe.
  VoidCallback holdEndCut() {
    _cutHolds++;
    var released = false;
    return () {
      if (released) return;
      released = true;
      if (--_cutHolds > 0) return;
      final held = _heldCut;
      _heldCut = null;
      if (held != null) cutAtEnd(held);
    };
  }

  // Vendor stream lines (display only, never stored), kept apart from the phone's own.
  final List<LivePreviewLine> _vendorLines = [];
  List<LivePreviewLine>? _merged;
  List<LivePreviewLine> get vendorLinesForTesting => List.unmodifiable(_vendorLines);

  /// The newest non-empty preview line, for the home capture card's last-line slot.
  String? get latestLine {
    for (final line in lines.reversed) {
      final text = line.text.trim();
      if (text.isNotEmpty) return text;
    }
    return null;
  }

  LivePreviewStart? _start;
  LivePreviewStart? get selected => _start;

  // Separate from socket/engine generation: a silence boundary also clears
  // display state, even when the same engine immediately fills the next line.
  int _sessionGeneration = 0;
  int get sessionGeneration => _sessionGeneration;
  int _totalWordsSeen = 0;
  final Map<String, int> _lineWordHighWater = {};
  int get totalWordsSeen => _totalWordsSeen;

  int _generation = 0;
  Future<void> _serial = Future.value();
  StreamSubscription<LivePreviewResult>? _results;
  DateTime? _lastResultAt;

  // Audio feed (bounded, preview-only).
  final Queue<_PreviewAudio> _queue = Queue();
  bool _drainScheduled = false;
  final BytesBuilder _pending = BytesBuilder(copy: false);
  int _inFlight = 0;
  DateTime? _pendingStartedAt;

  // Per-session telemetry.
  DateTime? _firstAudioAt;
  bool _firstWordSent = false;
  int _fedBytes = 0;
  int _droppedBytes = 0;
  int _droppedPackets = 0;
  final Map<String, int> _finalWordCounts = {};

  int get droppedPacketsForTesting => _droppedPackets;
  int get queuedPacketsForTesting => _queue.length;

  /// One verdict measurement per declaring socket (observational).
  void reportVerdict(LocalPreviewVerdictReport report) => telemetry.verdict(report, platform: platform);

  String? _lastNotRequested;

  /// Reports a client-side refusal once per capture and reason.
  void clientRefused(String reasonWireName, {required bool midSession}) {
    final key = '$reasonWireName/$midSession';
    if (_lastNotRequested == key) return;
    _lastNotRequested = key;
    telemetry.notRequested(reasonWireName, midSession: midSession);
  }

  /// Whether this client may declare `local_preview=enabled` (kill switch).
  Future<bool> requestAllowed() => _requestAllowed();

  // Why the recogniser runs: the server's grant ([admit]); under reliability experiment
  // `vendor_recognizer_on_opened_app`, capture being active with the app in front ([setFrontCapture]);
  // or a screen showing live words of its own ([setScreenCapture], onboarding's first conversation).
  // It stops when none holds. Without the experiment or such a screen only the grant is ever set.
  bool _grantAdmitted = false;
  bool _frontAdmitted = false;
  bool _screenAdmitted = false;

  /// The recogniser runs (also) because capture is active and the app is in front.
  bool get frontAdmitted => _frontAdmitted;

  /// Reliability experiment `vendor_recognizer_on_opened_app`: capture is active and the app is in
  /// front (or no longer). Starts the recogniser without the server's grant, and stops it when the
  /// app leaves the front unless the grant keeps it running. Audio routing is not touched.
  void setFrontCapture(bool active, {required String language}) {
    if (_frontAdmitted == active) return;
    _frontAdmitted = active;
    liveWordsLog?.call('own_recogniser_front', {'active': active, 'granted': _grantAdmitted, 'phase': _phase.name});
    if (active) {
      if (_phase == LivePreviewPhase.inactive) _begin(language);
    } else if (!_grantAdmitted && !_screenAdmitted) {
      _end();
    }
  }

  /// A screen that shows live words of its own (onboarding's first conversation) is listening, or no
  /// longer. Starts the recogniser without the server's grant, display only: audio routing and the
  /// `local_preview` declaration are not touched, and the server's transcript stays the record.
  void setScreenCapture(bool active, {required String language}) {
    if (_screenAdmitted == active) return;
    _screenAdmitted = active;
    if (active) {
      if (_phase == LivePreviewPhase.inactive) _begin(language);
    } else if (!_grantAdmitted && !_frontAdmitted) {
      _end();
    }
  }

  /// The server admitted this socket session. Starts (or keeps) the engine.
  void admit({required String language}) {
    _grantAdmitted = true;
    // The foreground vendor lane may have skipped Apple's probe for auto language.
    final retryAutomatic = _phase == LivePreviewPhase.unavailable &&
        _start?.reason == LivePreviewReason.localeUnsupported &&
        _canResolveAutomaticOnIOS(language);
    if (_phase == LivePreviewPhase.inactive || retryAutomatic) _begin(language);
  }

  // Whether someone can see the preview. In the background the recogniser is stopped: it is display only,
  // and decoding a locked phone's audio costs more CPU than capture itself.
  bool _visible = true;
  AppLifecycleListener? _lifecycle;

  /// Follow the app's lifecycle with [setVisible] until [dispose]. A start in the background has no
  /// lifecycle state yet, and that is not visible.
  void followLifecycle() {
    _lifecycle ??= AppLifecycleListener(onStateChange: _onLifecycle);
    _onLifecycle(WidgetsBinding.instance.lifecycleState);
  }

  void _onLifecycle(AppLifecycleState? state) =>
      setVisible(state == AppLifecycleState.resumed || state == AppLifecycleState.inactive);

  /// Stops the recogniser while the preview cannot be seen and starts it again when it can. The admission,
  /// the lines and the End cuts stay. The new run gets its own audio clock, so the first words after an
  /// hour in the background are not timed an hour early.
  void setVisible(bool visible) {
    if (_visible == visible) return;
    _visible = visible;
    if (_vendorFallbackActive || _phase == LivePreviewPhase.inactive || _phase == LivePreviewPhase.unavailable) return;
    final generation = ++_generation;
    _stopEngine();
    _phase = LivePreviewPhase.starting;
    notifyListeners();
    _startEngine(generation);
  }

  void _begin(String language) {
    _vendorFallbackActive = false;
    final generation = ++_generation;
    _language = language;
    _failedEngines.clear();
    _phase = LivePreviewPhase.starting;
    notifyListeners();
    _startEngine(generation);
  }

  String _language = 'multi';

  /// The language the preview was admitted for (the notes draft in it).
  String get language => _language;

  /// Engines that failed at runtime in this admitted session. One fallback to
  /// the next engine is allowed; a second failure is the no-engine state.
  final Set<LivePreviewEngineKind> _failedEngines = {};

  bool _canResolveAutomaticOnIOS(String language) =>
      platform == LivePreviewPlatform.ios && OwnDraftLanguage.isAutomatic(language);

  void _startEngine(int generation) {
    if (!_visible) return; // [setVisible] starts it.
    _serial = _serial.then((_) async {
      if (generation != _generation) return;
      // Reliability experiment live_words_cascade: no draft from the phone's recogniser for a language
      // it cannot do; the session is the same calm no-engine state an unsupported locale gives.
      // An admitted iOS batch preview has no vendor draft. Let Apple resolve
      // the phone language and installed fallback for an automatic request.
      final resolveAutomatic = _grantAdmitted && _canResolveAutomaticOnIOS(_language);
      final start = (resolveAutomatic || ownDraftAllowed(_language))
          ? await _engine.start(_language, exclude: Set.of(_failedEngines))
          : const LivePreviewStart.none(LivePreviewReason.localeUnsupported);
      if (generation != _generation) {
        if (start.running) await _engine.stop();
        return;
      }
      _start = start;
      _resetSessionTelemetry();
      _resetFeedClock();
      telemetry.engineSelected(start, platform: platform, osMajor: osMajor);
      if (start.running) {
        _results = _engine.results.listen((result) {
          if (generation == _generation) _onResult(result);
        }, onError: (Object error) => _onRuntimeFailure(generation, error));
        _phase = LivePreviewPhase.streaming;
      } else {
        _phase = LivePreviewPhase.unavailable;
      }
      notifyListeners();
    });
  }

  /// The running engine died: close its run, then try the next engine once;
  /// otherwise settle in the calm no-engine state. Lines already shown stay.
  void _onRuntimeFailure(int generation, Object error) {
    final failed = _start;
    if (generation != _generation || failed == null || !failed.running) return;
    _failedEngines.add(failed.engine);
    _stopEngine();
    if (_failedEngines.length > 1) {
      _phase = LivePreviewPhase.unavailable;
      _start = const LivePreviewStart.none(LivePreviewReason.engineError);
      telemetry.engineSelected(_start!, platform: platform, osMajor: osMajor);
      notifyListeners();
      return;
    }
    _startEngine(generation);
  }

  /// Admission ended (socket closed, server revoked, reconnecting). Lines are
  /// kept so a quick re-admission within the same capture continues them.
  void revoke() {
    _vendorFallbackActive = false;
    _grantAdmitted = false;
    // Capture in front keeps the recogniser (reliability experiment vendor_recognizer_on_opened_app).
    if (_frontAdmitted || _screenAdmitted) return;
    _end();
  }

  void _end() {
    if (_phase == LivePreviewPhase.inactive) return;
    _generation++;
    _phase = LivePreviewPhase.inactive;
    _stopEngine();
    notifyListeners();
  }

  /// The same capture goes on under a new session. Capture still reads as recording, so a screen that
  /// shows live words would never ask again: it keeps its recogniser and lines.
  void rollCapture() => _screenAdmitted ? revoke() : endCapture();

  /// The capture ended (stop, account change, dispose): the record replaces the
  /// preview through the conversation list's normal refresh, so drop it all.
  void endCapture() {
    _vendorFallbackActive = false;
    final hadState = _phase != LivePreviewPhase.inactive || _lines.isNotEmpty || _vendorLines.isNotEmpty;
    _grantAdmitted = false;
    _frontAdmitted = false;
    _screenAdmitted = false;
    _generation++;
    _phase = LivePreviewPhase.inactive;
    _stopEngine();
    _clearLines();
    _lastResultAt = null;
    _lastNotRequested = null;
    _lastOwnWordsAt = null;
    _unansweredSince = null;
    _unansweredWords = 0;
    _cutAt = null;
    _heldCut = null;
    _endCuts.clear();
    _heard.clear();
    _lastSettleAt = null;
    if (hadState) notifyListeners();
  }

  void _stopEngine() {
    final start = _start;
    _start = null;
    final results = _results;
    _results = null;
    _queue.clear();
    _pending.clear();
    _pendingStartedAt = null;
    if (start != null && start.running) {
      telemetry.sessionEnded(
        start.engine,
        previewWords: _finalWordCounts.values.fold(0, (sum, count) => sum + count),
        previewAudioMs: _fedBytes ~/ 32,
        // Queue/decoder drops are counted per packet (20 ms Opus frames).
        droppedAudioMs: _droppedBytes ~/ 32 + _droppedPackets * 20,
      );
    }
    _serial = _serial.then((_) async {
      await results?.cancel();
      if (start != null && start.running) await _engine.stop();
    });
  }

  void _resetSessionTelemetry() {
    _firstAudioAt = null;
    _firstWordSent = false;
    _fedBytes = 0;
    _droppedBytes = 0;
    _droppedPackets = 0;
    _finalWordCounts.clear();
  }

  // ---------------------------------------------------------------- audio --

  bool get _feeding => _phase == LivePreviewPhase.streaming && (_start?.running ?? false);

  /// Pendant tap: a raw BLE packet including its three-byte transport header.
  /// The packet is copied; capture's own bytes are never touched.
  void onPendantPacket(List<int> packet, BleAudioCodec codec) {
    if (!_feeding || packet.length <= 3) return;
    onCaptureFrame(packet.sublist(3), codec);
  }

  void onCaptureFrame(List<int> payload, BleAudioCodec codec) {
    if (!_feeding || payload.isEmpty) return;
    final isOpus = codec.isOpusSupported();
    if (!isOpus && codec != BleAudioCodec.pcm16) return;
    _enqueue(_PreviewAudio(Uint8List.fromList(payload), opus: isOpus, receivedAt: _now()));
  }

  /// Phone-mic tap: PCM16 16 kHz mono.
  void onPhonePcm(List<int> pcm) {
    if (!_feeding || pcm.isEmpty) return;
    _enqueue(_PreviewAudio(Uint8List.fromList(pcm), opus: false, receivedAt: _now()));
  }

  void _enqueue(_PreviewAudio audio) {
    if (_queue.length >= maxQueuedPackets) {
      _droppedPackets++;
      return;
    }
    _queue.add(audio);
    _scheduleDrain();
  }

  /// Decode work runs on later event-loop turns (a timer, not a microtask), at
  /// most [maxPacketsPerTurn] packets per turn, so a burst never delays the
  /// next capture callback (BLE, mic, socket, WAL) by more than one bounded
  /// slice.
  void _scheduleDrain() {
    if (_drainScheduled) return;
    _drainScheduled = true;
    Timer.run(_drain);
  }

  void _drain() {
    _drainScheduled = false;
    var budget = maxPacketsPerTurn;
    while (_queue.isNotEmpty) {
      if (budget-- == 0) {
        _scheduleDrain();
        return;
      }
      final audio = _queue.removeFirst();
      if (!_feeding) continue;
      List<int> pcm;
      if (audio.opus) {
        try {
          pcm = _pcmBytes(_decode(audio.bytes));
        } catch (_) {
          _droppedPackets++;
          continue;
        }
      } else {
        pcm = audio.bytes;
      }
      _pendingStartedAt ??= audio.receivedAt.subtract(Duration(microseconds: pcm.length * 1000000 ~/ 32000));
      _pending.add(pcm);
      if (_pending.length >= feedChunkBytes) _flush();
    }
  }

  List<int> _decode(Uint8List opus) {
    final decode = _decodeOpus;
    if (decode == null) throw StateError('No Opus decoder');
    return decode(opus);
  }

  static List<int> _pcmBytes(List<int> samples) {
    if (samples is Int16List) return samples.buffer.asUint8List(samples.offsetInBytes, samples.lengthInBytes);
    final out = Int16List(samples.length);
    for (var i = 0; i < samples.length; i++) {
      out[i] = samples[i];
    }
    return out.buffer.asUint8List();
  }

  void _flush() {
    final chunk = _pending.takeBytes();
    final startedAt = _pendingStartedAt;
    _pendingStartedAt = null;
    if (chunk.isEmpty) return;
    if (_inFlight >= maxInFlightFeeds) {
      _droppedBytes += chunk.length;
      return;
    }
    _firstAudioAt ??= _now();
    _inFlight++;
    final generation = _generation;
    if (startedAt != null && _retimeOwnResults()) _noteFed(chunk.length, startedAt);
    _engine.feedPcm16(chunk, startedAt: startedAt).then((accepted) {
      if (generation != _generation) return;
      if (accepted) {
        _fedBytes += chunk.length;
      } else {
        _droppedBytes += chunk.length;
      }
    }).whenComplete(() => _inFlight--);
  }

  // -------------------------------------------------------------- results --

  void _onResult(LivePreviewResult result) {
    if (_phase != LivePreviewPhase.streaming) return;
    final now = _now();
    final text = result.text.trim();
    if (text.isNotEmpty) {
      // The recogniser is alive, whatever is done with its words below.
      ownResultsHeard++;
      _lastOwnWordsAt = now;
      _unansweredSince = null;
      _unansweredWords = 0;
    }
    if (_ownResultsMuted()) return;
    _merged = null;
    if (_feedOrigin != null && _retimeOwnResults()) result = _retimed(result);
    final last = _lastResultAt;
    if (text.isNotEmpty) {
      // A silence as long as the conversation timeout is a conversation
      // boundary: the earlier span becomes its own record, so stop showing it.
      if (last != null && now.difference(last) >= _conversationGap()) {
        _cascade() ? _silenceBoundary(last) : _clearLines();
      }
      _lastResultAt = now;
      _noteFirstWord(now);
    }
    final index = _lines.indexWhere((line) => line.id == result.segmentId);
    if (text.isEmpty) {
      if (index >= 0 && !_lines[index].isFinal) _lines.removeAt(index);
      if (result.isFinal) _finalWordCounts.remove(result.segmentId);
    } else {
      final previousWords = _lineWordHighWater[result.segmentId] ?? 0;
      final newWords = _wordCount(text);
      if (newWords > previousWords) {
        _totalWordsSeen += newWords - previousWords;
        _lineWordHighWater[result.segmentId] = newWords;
      }
      final line = LivePreviewLine(
          id: result.segmentId,
          text: text,
          isFinal: result.isFinal,
          startedAt: result.startedAt,
          endedAt: result.endedAt,
          firstSeenAt: index >= 0 ? (_lines[index].firstSeenAt ?? now) : now,
          spans: result.spans);
      if (index >= 0) {
        _lines[index] = line;
      } else {
        _lines.add(line);
        if (_lines.length > maxLines) {
          final evicted = _lines.length - maxLines;
          for (final line in _lines.take(evicted)) {
            _lineWordHighWater.remove(line.id);
          }
          _lines.removeRange(0, evicted);
        }
      }
      if (result.isFinal) _finalWordCounts[result.segmentId] = _wordCount(text);
    }
    notifyListeners();
  }

  void _clearLines() {
    _sessionGeneration++;
    _totalWordsSeen = 0;
    _lineWordHighWater.clear();
    _lines.clear();
    _vendorLines.clear();
    _merged = null;
  }

  // ------------------------------------------ the engine's clock (retiming) --

  // Reliability experiment vendor_recognizer_on_opened_app. The iOS engines time a result on one
  // unbroken audio timeline that starts at the first chunk fed (ios/Runner/LivePreviewPlugin.swift keeps
  // its buffers contiguous on purpose). A pendant that sends nothing while it is quiet makes that
  // timeline fall behind the capture clock by every gap, so a line can be stamped a minute before the
  // audio that produced it. These anchors remember where each stretch of fed audio really sat, and a
  // result is moved back onto the capture clock before anything reads its times: the merge with the
  // vendor's words, the coverage by stored text, and the words-after-an-End rule.
  DateTime? _feedOrigin;
  double _fedMs = 0;
  final List<(double, DateTime)> _feedAnchors = [];
  static const _maxFeedAnchors = 2000;

  void _resetFeedClock() {
    _feedOrigin = null;
    _fedMs = 0;
    _feedAnchors.clear();
  }

  void _noteFed(int bytes, DateTime startedAt) {
    // The engine is told milliseconds; keep the same value it took as its origin.
    final at = DateTime.fromMillisecondsSinceEpoch(startedAt.millisecondsSinceEpoch, isUtc: true);
    _feedOrigin ??= at;
    final last = _feedAnchors.isEmpty ? null : _feedAnchors.last;
    final expected = last?.$2.add(Duration(microseconds: ((_fedMs - last.$1) * 1000).round()));
    // A new anchor where the fed audio leaves its own timeline (a gap in capture), and now and then.
    if (expected == null || at.difference(expected).inMilliseconds.abs() > 200 || _fedMs - last!.$1 >= 5000) {
      _feedAnchors.add((_fedMs, at));
      if (_feedAnchors.length > _maxFeedAnchors) _feedAnchors.removeRange(0, _feedAnchors.length - _maxFeedAnchors);
    }
    _fedMs += bytes / 32;
  }

  /// [at] as the engine reported it (its origin plus audio fed) on the capture clock.
  DateTime _onCaptureClock(DateTime at) {
    final origin = _feedOrigin;
    if (origin == null || _feedAnchors.isEmpty) return at;
    final ms = at.difference(origin).inMicroseconds / 1000;
    if (ms < 0) return at;
    var low = 0, high = _feedAnchors.length - 1;
    while (low < high) {
      final mid = (low + high + 1) >> 1;
      if (_feedAnchors[mid].$1 <= ms) {
        low = mid;
      } else {
        high = mid - 1;
      }
    }
    final (anchorMs, anchorAt) = _feedAnchors[low];
    return anchorAt.add(Duration(microseconds: ((ms - anchorMs) * 1000).round()));
  }

  LivePreviewResult _retimed(LivePreviewResult result) => LivePreviewResult(
        segmentId: result.segmentId,
        text: result.text,
        isFinal: result.isFinal,
        startedAt: result.startedAt == null ? null : _onCaptureClock(result.startedAt!),
        endedAt: result.endedAt == null ? null : _onCaptureClock(result.endedAt!),
        spans: [
          for (final span in result.spans)
            LivePreviewSpan(
                text: span.text, startedAt: _onCaptureClock(span.startedAt), endedAt: _onCaptureClock(span.endedAt)),
        ],
      );

  // ------------------------------------------------- vendor words (display) --

  DateTime? _lastOwnWordsAt;
  DateTime? _unansweredSince;
  int _unansweredWords = 0;
  DateTime? _lastWatchdogRestartAt;

  /// Local reliability measure (reliability experiment `vendor_recognizer_on_opened_app`): words and
  /// milliseconds of speech the vendor stream supplied where the phone's recogniser had returned
  /// nothing when they arrived, and how often a stalled recogniser was restarted. Counts only.
  int ownResultsHeard = 0;
  int vendorWordsSeen = 0;
  int vendorFilledWords = 0;
  int vendorFilledSpeechMs = 0;
  int watchdogRestarts = 0;

  /// Local reliability measure under `live_words_cascade` (counts only, never text), in place of the
  /// two "filled" numbers: words of the phone's recogniser the vendor's words replaced on screen, words
  /// only the phone's recogniser had (the vendor was sent that audio and returned nothing for it), and
  /// milliseconds of audio sent to the vendor that neither recogniser returned a word for (pauses and
  /// other sound included). The last two count audio older than [cascadeSettle].
  int vendorReplacedWords = 0;
  int ownOnlyWords = 0;
  int neitherMs = 0;

  // Stretches of audio the display connection carried, oldest first, until they are counted.
  final List<(DateTime, DateTime)> _heard = [];
  DateTime? _lastSettleAt;
  static const _maxHeard = 600;

  /// The display connection carried [ms] of audio captured from [capturedAt] (reliability experiment
  /// `live_words_cascade`; nothing is kept without it).
  void noteAudioSent(DateTime capturedAt, double ms) {
    if (!_cascade() || ms <= 0) return;
    final end = capturedAt.add(Duration(microseconds: (ms * 1000).round()));
    if (_heard.isNotEmpty) {
      final (start, lastEnd) = _heard.last;
      if (capturedAt.difference(lastEnd).inMilliseconds.abs() <= 500) {
        if (end.isAfter(lastEnd)) _heard[_heard.length - 1] = (start, end);
        return;
      }
    }
    _heard.add((capturedAt, end));
    if (_heard.length > _maxHeard) _heard.removeRange(0, _heard.length - _maxHeard);
  }

  /// Counts the audio older than [cascadeSettle] into [ownOnlyWords] and [neitherMs].
  void settleCascadeCounters() {
    if (_heard.isEmpty || !_cascade()) return;
    final now = _now();
    final until = now.subtract(cascadeSettle);
    if (!_heard.first.$1.isBefore(until)) return;
    _lastSettleAt = now;
    final settled = <(DateTime, DateTime)>[];
    while (_heard.isNotEmpty) {
      final (start, end) = _heard.first;
      if (!start.isBefore(until)) break;
      if (end.isAfter(until)) {
        settled.add((start, until));
        _heard[0] = (until, end);
        break;
      }
      settled.add((start, end));
      _heard.removeAt(0);
    }
    final vendor = LiveWordsMerge.coverage(_vendorLines);
    final own = LiveWordsMerge.coverage(_lines);
    for (final (start, end) in settled) {
      neitherMs +=
          LiveWordsMerge.uncoveredMicros(start.microsecondsSinceEpoch, end.microsecondsSinceEpoch, vendor, own) ~/ 1000;
    }
    bool sent(DateTime at) => settled.any((stretch) => !at.isBefore(stretch.$1) && at.isBefore(stretch.$2));
    for (final line in _lines) {
      for (final span in line.spans) {
        if (span.text.trim().isEmpty || !sent(span.startedAt)) continue;
        if (!LiveWordsMerge.covered(vendor, span.startedAt, span.endedAt)) ownOnlyWords++;
      }
    }
  }

  /// New or longer lines from the vendor stream, timed on the phone's capture clock. Display only:
  /// they join [lines] where the phone's recogniser has nothing, and are never stored.
  void onVendorLines(List<LivePreviewLine> updates) {
    if (_phase == LivePreviewPhase.inactive || updates.isEmpty) return;
    final now = _now();
    final last = _lastResultAt;
    // The same conversation boundary as the phone's own lines.
    if (last != null && now.difference(last) >= _conversationGap()) {
      _cascade() ? _silenceBoundary(last) : _clearLines();
    }
    _lastResultAt = now;
    final own = LiveWordsMerge.coverage(_lines);
    final cascade = _cascade();
    final vendorBefore = cascade ? LiveWordsMerge.coverage(_vendorLines) : const <(int, int)>[];
    for (final line in updates) {
      final index = _vendorLines.indexWhere((existing) => existing.id == line.id);
      final previousWords = _lineWordHighWater[line.id] ?? 0;
      final words = line.spans.isEmpty ? _wordCount(line.text) : line.spans.length;
      if (words > previousWords) {
        _totalWordsSeen += words - previousWords;
        vendorWordsSeen += words - previousWords;
        _lineWordHighWater[line.id] = words;
        for (final span in line.spans.skip(previousWords)) {
          if (LiveWordsMerge.covered(own, span.startedAt, span.endedAt)) continue;
          vendorFilledWords++;
          vendorFilledSpeechMs += span.endedAt.difference(span.startedAt).inMilliseconds.clamp(0, 60000);
          _noteUnanswered(span, now);
        }
      }
      if (index >= 0) {
        _vendorLines[index] = line;
      } else {
        _vendorLines.add(line);
        if (_vendorLines.length > maxLines) {
          final evicted = _vendorLines.length - maxLines;
          for (final old in _vendorLines.take(evicted)) {
            _lineWordHighWater.remove(old.id);
          }
          _vendorLines.removeRange(0, evicted);
        }
      }
    }
    _merged = null;
    if (cascade) {
      _countReplaced(updates, vendorBefore);
      final settledAt = _lastSettleAt;
      if (settledAt == null || now.difference(settledAt) >= const Duration(seconds: 1)) settleCascadeCounters();
    }
    _checkStalledRecogniser(now);
    notifyListeners();
  }

  /// Words of the phone's recogniser that these vendor [updates] have just covered: they were on screen
  /// as the draft and the vendor's words now stand in their place.
  void _countReplaced(List<LivePreviewLine> updates, List<(int, int)> vendorBefore) {
    if (_lines.isEmpty) return;
    DateTime? earliest;
    for (final line in updates) {
      final start = line.startedAt;
      if (start != null && (earliest == null || start.isBefore(earliest))) earliest = start;
    }
    if (earliest == null) return;
    final from = earliest.subtract(LiveWordsMerge.tolerance * 2);
    final vendorNow = LiveWordsMerge.coverage(_vendorLines);
    for (final line in _lines) {
      final end = line.endedAt;
      if (end != null && end.isBefore(from)) continue;
      for (final span in line.spans) {
        if (span.text.trim().isEmpty || span.endedAt.isBefore(from)) continue;
        if (LiveWordsMerge.covered(vendorNow, span.startedAt, span.endedAt) &&
            !LiveWordsMerge.covered(vendorBefore, span.startedAt, span.endedAt)) {
          vendorReplacedWords++;
        }
      }
    }
  }

  /// A vendor word the phone's recogniser has not answered: no line of its own for that audio, and
  /// no result at all since shortly before the word was spoken.
  void _noteUnanswered(LivePreviewSpan span, DateTime now) {
    final ownAt = _lastOwnWordsAt;
    if (ownAt != null && !ownAt.isBefore(span.startedAt.subtract(LiveWordsMerge.tolerance))) return;
    _unansweredSince ??= span.startedAt;
    if (span.startedAt.isBefore(_unansweredSince!)) _unansweredSince = span.startedAt;
    _unansweredWords++;
  }

  /// Vendor words for [watchdogSilence] of speech and none from a recogniser that claims to be
  /// streaming: it has stalled. Restart it, at most once per [watchdogMinInterval].
  void _checkStalledRecogniser(DateTime now) {
    final since = _unansweredSince;
    if (since == null || _unansweredWords < watchdogMinWords) return;
    if (_phase != LivePreviewPhase.streaming || !(_start?.running ?? false)) return;
    if (now.difference(since) < watchdogSilence) return;
    final lastRestart = _lastWatchdogRestartAt;
    if (lastRestart != null && now.difference(lastRestart) < watchdogMinInterval) return;
    _lastWatchdogRestartAt = now;
    watchdogRestarts++;
    liveWordsLog?.call('own_recogniser_restart', {
      'unanswered_words': _unansweredWords,
      'silent_ms': now.difference(since).inMilliseconds,
      'restarts': watchdogRestarts,
    });
    _unansweredSince = null;
    _unansweredWords = 0;
    final generation = ++_generation;
    _stopEngine();
    _phase = LivePreviewPhase.starting;
    _startEngine(generation);
  }

  void _noteFirstWord(DateTime now) {
    final firstAudio = _firstAudioAt;
    final start = _start;
    if (_firstWordSent || firstAudio == null || start == null) return;
    _firstWordSent = true;
    final latency = now.difference(firstAudio).inMilliseconds;
    telemetry.firstWord(start.engine, latencyMs: latency < 0 ? 0 : latency);
  }

  static int _wordCount(String text) => LivePreviewWordBudget.count(text);

  @override
  void dispose() {
    _lifecycle?.dispose();
    endCapture();
    notes.dispose();
    super.dispose();
  }
}

class _PreviewAudio {
  _PreviewAudio(this.bytes, {required this.opus, required this.receivedAt});

  final Uint8List bytes;
  final bool opus;
  final DateTime receivedAt;
}
