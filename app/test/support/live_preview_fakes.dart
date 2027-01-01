import 'dart:async';
import 'dart:typed_data';

import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_engine.dart';
import 'package:omi/services/live_preview/live_preview_telemetry.dart';

LivePreviewController fakeLocalPreview() => LivePreviewController(
      engine: FakeLivePreviewEngine(),
      telemetry: LivePreviewTelemetry(emit: (_) {}),
      platform: LivePreviewPlatform.ios,
      osMajor: 26,
      decodeOpus: (opus) => Int16List(opus.length * 4),
    );

/// Scripted on-device preview engine: no platform channel, no audio leaves.
class FakeLivePreviewEngine implements LivePreviewEngine {
  LivePreviewStart nextStart = const LivePreviewStart(LivePreviewEngineKind.speechTranscriber, LivePreviewReason.ok);
  Completer<LivePreviewStart>? startGate;
  Future<bool> Function()? feedResult;
  final List<String> startedLanguages = [];
  final List<Set<LivePreviewEngineKind>> startExclusions = [];

  /// Starts after the first, in order; falls back to [nextStart] when empty.
  final List<LivePreviewStart> laterStarts = [];
  final List<Uint8List> fed = [];
  final List<DateTime?> fedStartedAt = [];
  int stops = 0;

  /// Runs open now, and the most that were ever open at once.
  int running = 0, mostRunning = 0;
  final StreamController<LivePreviewResult> _results = StreamController.broadcast(sync: true);

  @override
  Stream<LivePreviewResult> get results => _results.stream;

  void emit(String id, String text, bool isFinal,
          {DateTime? startedAt, DateTime? endedAt, List<LivePreviewSpan> spans = const []}) =>
      _results.add(LivePreviewResult(
          segmentId: id, text: text, isFinal: isFinal, startedAt: startedAt, endedAt: endedAt, spans: spans));

  /// The running engine dies (what the native side reports as `failure`).
  void fail(LivePreviewEngineKind engine) => _results.addError(LivePreviewRuntimeFailure(engine));

  @override
  Future<LivePreviewStart> start(String language, {Set<LivePreviewEngineKind> exclude = const {}}) async {
    startedLanguages.add(language);
    startExclusions.add(exclude);
    final gate = startGate;
    final start = await (gate?.future ??
        Future.value(startedLanguages.length > 1 && laterStarts.isNotEmpty ? laterStarts.removeAt(0) : nextStart));
    if (start.running && ++running > mostRunning) mostRunning = running;
    return start;
  }

  @override
  Future<bool> feedPcm16(Uint8List pcm, {DateTime? startedAt}) {
    fed.add(pcm);
    fedStartedAt.add(startedAt);
    return feedResult?.call() ?? Future.value(true);
  }

  @override
  Future<void> stop() async {
    stops++;
    if (running > 0) running--;
  }
}
