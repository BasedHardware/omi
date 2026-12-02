import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'on_device_segment_upload.dart';
import 'on_device_segment_snapshot.dart';
import 'package:omi/services/experiments/client_refactor_flags.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/sherpa_batch_engine.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';
import 'package:omi/services/on_device/on_device_projection.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/on_device_tuning.dart';
import 'package:omi/services/on_device/on_device_usage.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/audio_transcoder.dart';

/// Read only complete frames. Malformed custody is an error, never a partial success.
Stream<List<Uint8List>> readOnDeviceChunks(File file, int framesPerSecond) async* {
  if (framesPerSecond <= 0) throw const FormatException('Invalid frame rate');
  final handle = await file.open();
  final frames = <Uint8List>[];
  try {
    while (true) {
      final header = await handle.read(4);
      if (header.isEmpty) break;
      if (header.length != 4) throw const FormatException('Truncated WAL header');
      final length = ByteData.sublistView(header).getUint32(0, Endian.little);
      if (length == 0 || length > 1024 * 1024) throw const FormatException('Invalid WAL frame');
      final payload = await handle.read(length);
      if (payload.length != length) throw const FormatException('Truncated WAL payload');
      frames.add(payload);
      if (frames.length == framesPerSecond * OnDeviceTuning.decodeChunkSeconds) {
        yield List.of(frames);
        frames.clear();
      }
    }
    if (frames.isNotEmpty) yield List.of(frames);
  } finally {
    await handle.close();
  }
}

class PreparedContinuationDisabled implements Exception {}

/// The audio decoded but held no recognizable speech; it stays on the phone, untouched.
class OnDeviceNoSpeech implements Exception {
  const OnDeviceNoSpeech();
}

/// Drained pendant audio arrives as 60 s chunks. Contiguous chunks from one device (gaps up to
/// [maxGapSeconds], spans up to [maxSpanSeconds]) are one conversation and one from-segments
/// upload. Everything else stays one WAL per conversation. Groups run newest first.
const maxGapSeconds = 120;
const maxSpanSeconds = 3600;

List<List<Wal>> groupOnDeviceWork(List<Wal> pending) {
  bool drained(Wal wal) =>
      wal.onDevicePreparedUpload == null &&
      (wal.originalStorage == WalStorage.sdcard || wal.originalStorage == WalStorage.flashPage);
  final groups = <List<Wal>>[];
  List<Wal>? current;
  for (final wal in pending.where(drained).toList()..sort((a, b) => a.timerStart.compareTo(b.timerStart))) {
    final group = current;
    final previous = group?.last;
    // An unknown device clock (timerStart 0) or overlapping starts never join a group.
    final joins = group != null &&
        previous != null &&
        previous.timerStart > 0 &&
        wal.timerStart >= previous.timerStart + previous.seconds - 2 &&
        previous.device == wal.device &&
        previous.codec == wal.codec &&
        previous.sampleRate == wal.sampleRate &&
        previous.channel == wal.channel &&
        wal.timerStart - (previous.timerStart + previous.seconds) <= maxGapSeconds &&
        wal.timerStart + wal.seconds - group.first.timerStart <= maxSpanSeconds;
    if (joins) {
      group.add(wal);
    } else {
      current = [wal];
      groups.add(current);
    }
  }
  groups.addAll(pending.where((wal) => !drained(wal)).map((wal) => [wal]));
  groups.sort((a, b) => b.first.timerStart.compareTo(a.first.timerStart));
  return groups;
}

/// Owns only finalized phone-only WALs. The WAL generation fences every asynchronous publish.
class OnDeviceRunner with WidgetsBindingObserver {
  OnDeviceRunner(
      {required this.sync,
      required this.controller,
      required this.publish,
      this.transcribeChunk,
      this.send,
      this.cloudBaseUrl,
      this.emitUsage});
  final LocalWalSyncImpl sync;
  final OnDeviceTranscriptionController controller;
  final void Function(ServerConversation) publish;
  final Future<OnDeviceBatchResult> Function(Uint8List, String)? transcribeChunk;
  final ApiSend? send;
  final String? cloudBaseUrl;
  final void Function(RegisteredEvent event)? emitUsage;
  Timer? _timer;
  bool _busy = false;
  Completer<void>? _runDone;
  bool _cancelled = false;
  final _published = <String>{};
  int? _publishedGeneration;
  String? lastError;
  int pendingSeconds = 0;
  // A from-segments 429 pauses every run until the server's Retry-After (bounded).
  DateTime? _backoffUntil;
  // Per-group retry backoff (in memory) for groups that failed for any other reason.
  final _groupFailures = <String, int>{};
  final _groupRetryAt = <String, DateTime>{};

  static bool _drainedDevice(Wal wal) =>
      wal.capturedOnDeviceOnly == true &&
      (wal.originalStorage == WalStorage.sdcard || wal.originalStorage == WalStorage.flashPage);
  DateTime Function() now = DateTime.now;
  static const channel = MethodChannel('com.omi/on_device');

  Future<void> start() async {
    await controller.ensureLoaded();
    if (!controller.runnerEnabled) return;
    WidgetsBinding.instance.addObserver(this);
    controller.runPending = (now) => run(transcribeNow: now);
    controller.deleteLocalConversation = deleteLocal;
    channel.setMethodCallHandler((call) async {
      if (call.method == 'backgroundRun') {
        try {
          await run();
        } finally {
          await channel.invokeMethod<void>('backgroundComplete', {'success': lastError == null});
        }
      } else if (call.method == 'backgroundExpired') {
        await cancel();
      }
    });
    if (Platform.isAndroid) {
      await channel.invokeMethod<void>('scheduleBackground', {
        'charging': controller.settings.schedule.storageId == 'while_charging',
        'schedule': controller.settings.schedule.storageId
      });
    }
    _timer = Timer.periodic(const Duration(seconds: 30), (_) => unawaited(run()));
    if (Platform.isIOS && await channel.invokeMethod<bool>('backgroundReady') == true) return;
    await run();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) unawaited(run());
    if (state == AppLifecycleState.paused) {
      unawaited(channel.invokeMethod<void>('scheduleBackground', {
        'charging': controller.settings.schedule.storageId == 'while_charging',
        'schedule': controller.settings.schedule.storageId
      }).catchError((_) {}));
    }
  }

  Future<void> run({bool transcribeNow = false}) async {
    if (!controller.runnerEnabled) return;
    final backoff = _backoffUntil;
    if (backoff != null && now().isBefore(backoff)) return;
    // Rechecked every run (cached for ten minutes), here and in the Android background worker.
    if (!await OnDeviceRunnerGate.enabled()) {
      await controller.deactivateForKill();
      return;
    }
    if (controller.phoneFirstActive) await controller.refreshPhoneFirst();
    if (_busy) {
      await _runDone?.future;
      return;
    }
    _runDone = Completer<void>();
    _busy = true;
    _cancelled = false;
    final generation = sync.sessionGeneration;
    try {
      if (_publishedGeneration != generation) {
        _published.clear();
        controller.completedRecordingNames.clear();
        _publishedGeneration = generation;
      }
      await intakeOnDeviceOverflow(sync);
      final all = await sync.getAllWals();
      for (final wal in all.where((w) => w.onDeviceConversation != null)) {
        if (generation != sync.sessionGeneration || _cancelled) return;
        if (wal.filePath != null) controller.completedRecordingNames.add(wal.filePath!);
        final row = ServerConversation.fromJson(wal.onDeviceConversation!);
        controller.recordProvenance(row.id, OnDeviceProvenance.fromConversation(row)!);
        if (_published.add(row.id)) publish(row);
      }
      final pending = all
          .where((w) =>
              w.onDeviceOnly &&
              // A receipt-replayed recording needs per-recording consent.
              // The scheduled and bulk manual runs share this queue.
              !(w.holdForUser && w.liveFileWriteId != null) &&
              w.storage == WalStorage.disk &&
              w.status == WalStatus.miss &&
              w.onDeviceConversation == null)
          .toList();
      // Newest first: the conversation the user just had appears before an old backlog.
      pending.sort((a, b) => b.timerStart.compareTo(a.timerStart));
      pendingSeconds = pending.fold(0, (sum, w) => sum + w.seconds);
      controller.setPendingSeconds(pendingSeconds);
      // Drained pendant audio carries its consent from drain time (on-device STT was selected), so
      // it keeps transcribing after a mode switch. Phone overflow audio needs the overflow setting.
      // Audio the server kept on this phone (phone-first free tier, SCA-6157 C) has no other path to
      // a transcript, so it needs no opt-in.
      final work = <Wal>[];
      for (final wal in pending) {
        if (!controller.settings.enabled && !_drainedDevice(wal) && !wal.keptForAllowance) continue;
        final path = await Wal.getFilePath(wal.filePath);
        // A missing file is skipped, never a reason to stall its neighbours.
        if (path != null && await File(path).exists()) work.add(wal);
      }
      if (work.isEmpty) return;
      final drainedWork = work.any(_drainedDevice);
      if (pending.any((w) => w.onDevicePreparedUpload != null) && !await ClientRefactorFlags.chunkUploads()) {
        for (final wal in pending.where((w) => w.onDevicePreparedUpload != null)) {
          await sync.rejectDisabledPreparedUpload(wal, generation);
        }
        throw PreparedContinuationDisabled();
      }
      // Android's model follows the transcription language, which can change while the app runs:
      // re-check which model that needs and whether it is on disk (cheap; no network).
      final model = controller.model;
      if (model is SherpaOnDeviceModel) await model.refresh();
      final hasModel = controller.model.status.isInstalled;
      if (!hasModel && work.any((w) => w.keptForAllowance)) _setUpModelForKeptAudio();
      final resumePrepared = !hasModel && await ClientRefactorFlags.chunkUploads();
      if (!hasModel && !(resumePrepared && work.any((w) => w.onDevicePreparedUpload != null))) return;
      final decision = await controller.evaluate(
          pendingAudio: Duration(seconds: pendingSeconds),
          transcribeNow: transcribeNow,
          foreground: drainedWork && WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed);
      if (!decision.shouldRun) return;
      controller.markRunFailure(false);
      controller.markRun(running: true);
      String? groupError;
      for (final group in groupOnDeviceWork(work)) {
        if (!hasModel && (!resumePrepared || group.first.onDevicePreparedUpload == null)) continue;
        if (_cancelled || generation != sync.sessionGeneration) return;
        final key = group.first.id;
        final retryAt = _groupRetryAt[key];
        if (retryAt != null && now().isBefore(retryAt)) continue;
        sync.claimForOnDevice(group);
        try {
          await _process(group, generation);
          _groupFailures.remove(key);
          _groupRetryAt.remove(key);
        } on Exception catch (error) {
          // A group whose own audio cannot be transcribed (no speech, unreadable or missing bytes)
          // never blocks the rest: it waits 30 min, doubling to a day, with its audio untouched.
          // Anything else (network, server, cancellation) ends the run as before.
          if (error is! OnDeviceNoSpeech && error is! FormatException && error is! FileSystemException) rethrow;
          final failures = (_groupFailures[key] ?? 0) + 1;
          _groupFailures[key] = failures;
          _groupRetryAt[key] = now().add(Duration(minutes: (30 << (failures - 1).clamp(0, 6)).clamp(30, 1440)));
          groupError = error.runtimeType.toString();
        } finally {
          sync.unclaimForOnDevice(group);
        }
      }
      lastError = groupError;
      if (groupError != null) controller.markRunFailure(true);
    } catch (error) {
      // Keep original bytes and retry from them. No transcript content in error logs.
      if (error is OnDeviceUploadRateLimited) {
        final wait = error.retryAfter ?? const Duration(minutes: 5);
        _backoffUntil = now().add(wait < const Duration(minutes: 1)
            ? const Duration(minutes: 1)
            : wait > const Duration(hours: 1)
                ? const Duration(hours: 1)
                : wait);
        lastError = 'rate_limited';
        controller.markRunFailure(true);
      } else if (_cancelled || (error is PlatformException && error.code == 'CANCELLED')) {
        lastError = null;
        controller.markRunFailure(false);
      } else {
        lastError = error is PreparedContinuationDisabled ? 'continuation_disabled' : error.runtimeType.toString();
        controller.markRunFailure(true);
      }
    } finally {
      if (controller.isTranscribing) controller.markRun(running: false);
      _busy = false;
      _runDone?.complete();
      _runDone = null;
    }
  }

  /// Phone-first: kept audio needs a speech engine nobody opted into. Start the same setup the
  /// settings page offers (Wi-Fi only unless the reader changed it); it is a no-op while one runs.
  void _setUpModelForKeptAudio() {
    final phase = controller.model.status.phase;
    if (phase != OnDeviceModelPhase.notDownloaded && phase != OnDeviceModelPhase.waitingForWifi) return;
    unawaited(controller.model.download(wifiOnly: controller.settings.wifiOnlyDownload).catchError((_) {}));
  }

  /// One conversation from [group]: a single WAL, or contiguous drained chunks in capture order
  /// (see [groupOnDeviceWork]). Only single WALs keep a prepared-upload snapshot.
  Future<void> _process(List<Wal> group, int generation) async {
    final wal = group.first;
    final paths = <String>[];
    for (final member in group) {
      final path = await Wal.getFilePath(member.filePath);
      if (path == null) throw StateError('Missing WAL path');
      paths.add(path);
    }
    final single = group.length == 1;
    final totalSeconds = group.fold<int>(0, (sum, member) => sum + member.seconds);
    final chunked = await ClientRefactorFlags.chunkUploads();
    if (_cancelled || generation != sync.sessionGeneration) return;
    if (!chunked && wal.onDevicePreparedUpload != null) {
      await sync.rejectDisabledPreparedUpload(wal, generation);
      throw PreparedContinuationDisabled();
    }
    final prepared = single && chunked && wal.onDevicePreparedUpload != null
        ? OnDeviceSegmentSnapshot.fromJson(wal.onDevicePreparedUpload!)
        : null;
    final source = wal.device.contains('phone')
        ? ConversationSource.phone
        : wal.device.contains('limitless')
            ? ConversationSource.limitless
            : ConversationSource.omi;
    final language = prepared?.language ?? SharedPreferencesUtil().userPrimaryLanguage;
    final apple = AppleBatchEngine();
    // Android: one sherpa-onnx recognizer (the model chosen for this language) for the whole group.
    SherpaBatchEngine? sherpa;
    if (prepared == null && !Platform.isIOS && transcribeChunk == null) {
      final model = controller.model;
      if (model is! SherpaOnDeviceModel) throw StateError('Speech model unavailable');
      sherpa = await model.openEngine(language: language);
      // The language now needs a model that is not installed: skip the group, audio untouched and
      // still pending. The model's status offers the download; the next run after it picks this up.
      if (sherpa == null) return;
    }
    final transcoder = wal.codec.isOpusSupported()
        ? OpusToWavTranscoder(sampleRate: wal.sampleRate, channels: wal.channel)
        : PcmToWavTranscoder(sampleRate: wal.sampleRate, channels: wal.channel);
    final segments = prepared?.segments ?? <TranscriptSegment>[];
    var offset = prepared?.duration ?? 0.0;
    var engine = prepared?.engine ?? 'whisper_tiny';
    var done = 0.0;
    if (prepared == null) {
      try {
        for (var index = 0; index < group.length; index++) {
          // Each chunk starts at its capture offset from the first, so gaps stay gaps.
          offset = (group[index].timerStart - wal.timerStart).toDouble();
          await for (final frames in readOnDeviceChunks(File(paths[index]), wal.codec.getFramesPerSecond())) {
            if (_cancelled || generation != sync.sessionGeneration) return;
            final wav = transcoder.transcodeFrames(frames);
            final duration = frames.length / wal.codec.getFramesPerSecond();
            final result = transcribeChunk != null
                ? await transcribeChunk!(wav, language)
                : sherpa != null
                    ? await sherpa.transcribe(wav, language: language)
                    : await apple.transcribe(wav, language: language.isEmpty ? 'en' : language);
            engine = result.engine;
            final words = result.words.isNotEmpty ? result.words : [OnDeviceWord(result.text, 0, duration)];
            // Phrase groups bound endpoint segment count. Every native word's times are retained
            // within the chunk and group ends always come from recognized audio, not invented speakers.
            for (var i = 0; i < words.length; i += 30) {
              final group = words.skip(i).take(30).where((w) => w.text.trim().isNotEmpty).toList();
              if (group.isEmpty) continue;
              segments.add(TranscriptSegment(
                  id: '${segments.length}',
                  text: group.map((w) => w.text.trim()).join(' '),
                  speaker: 'SPEAKER_00',
                  isUser: false,
                  personId: null,
                  start: offset + group.first.start,
                  end: offset + group.last.end,
                  translations: const [],
                  sttProvider: 'on_device:$engine'));
            }
            offset += duration;
            done += duration;
            controller.setProgress(totalSeconds > 0 ? (done / totalSeconds).clamp(0, 1) : 0);
          }
        }
      } finally {
        await sherpa?.close();
      }
    }
    if (segments.isEmpty) throw const OnDeviceNoSpeech();
    // refactor: superseded by on_device_segment_upload when clients_from_segments_chunks=serve
    if (!chunked && segments.length > 500) throw StateError('Transcript exceeds ingestion limit; audio retained');
    if (_cancelled || generation != sync.sessionGeneration) return;
    final started = DateTime.fromMillisecondsSinceEpoch(wal.timerStart * 1000, isUtc: true);
    final finished = started.add(Duration(milliseconds: (offset * 1000).round()));
    final text = segments.map((s) => s.text).join(' ');
    var summary = OnDeviceSummaryOrigin.none;
    Map<String, dynamic>? projection = controller.settings.keepEverythingOnDevice ? null : prepared?.projection;
    final title = String.fromCharCodes(text.split(' ').take(8).join(' ').runes.take(100));
    var structure = projection == null ? Structured(title, '') : Structured.fromJson(projection['structure']);
    if (projection != null) summary = OnDeviceSummaryOrigin.phone;
    // "Keep everything" explicitly means transcripts only, even on AFM devices.
    if (prepared == null &&
        !controller.settings.keepEverythingOnDevice &&
        Platform.isIOS &&
        await apple.canSummarize()) {
      try {
        final generated = await apple.summarize(text);
        generated['title'] = structure.title;
        structure = Structured.fromJson(generated);
        summary = OnDeviceSummaryOrigin.phone;
        projection = {
          'schema_version': 1,
          'transcript_sha256': onDeviceTranscriptHash(segments),
          'structure': generated,
          'action_items': [],
          'provenance': {
            'model_id': 'apple-foundation-models',
            'runtime': 'local',
            'device_class': 'iphone',
            'generated_at': DateTime.now().toUtc().toIso8601String()
          }
        };
      } on PlatformException {
        recordFallback(const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.degraded));
      }
    }
    if (single && chunked && prepared == null && !controller.settings.keepEverythingOnDevice) {
      final frozen = OnDeviceSegmentSnapshot(
          segments: segments, duration: offset, language: language, engine: engine, projection: projection);
      if (!await sync.persistPreparedSegmentUpload(wal, frozen.toJson(), generation)) return;
    }
    if (_cancelled || generation != sync.sessionGeneration) return;
    // A manual cloud Sync handed custody back: the ordinary upload path owns these bytes now.
    if (group.any((member) => !member.onDeviceOnly)) return;
    var id = single ? 'ondevice-${wal.id}' : 'ondevice-${wal.id}-n${group.length}';
    ServerConversation? server;
    if (!controller.settings.keepEverythingOnDevice) {
      final baseUrl = cloudBaseUrl ?? Env.apiBaseUrl;
      if (baseUrl == null || baseUrl.isEmpty) throw StateError('Cloud endpoint unavailable');
      id = await uploadOnDeviceSegments(
          baseUrl: baseUrl,
          sessionId: id,
          segments: segments,
          metadata: {
            'source': source.name,
            'language': language.isEmpty ? 'en' : language,
            'started_at': started.toIso8601String(),
            'finished_at': finished.toIso8601String()
          },
          chunked: chunked,
          send: send,
          projection: projection,
          canSend: () => !_cancelled && generation == sync.sessionGeneration);
      if (_cancelled || generation != sync.sessionGeneration) return;
      final detail = await ConversationApi(baseUrl: baseUrl, send: send).byId(id);
      switch (detail) {
        case ApiSuccess<ServerConversation>():
          server = detail.data;
        case ApiFailure<ServerConversation>():
          throw StateError('Conversation fetch ${detail.problem.kind.name}');
      }
      if (projection == null) summary = OnDeviceSummaryOrigin.cloud;
    }
    if (_cancelled || generation != sync.sessionGeneration) return;
    if (server != null && projection != null) {
      if (server.clientProcessing?['transcript_sha256'] == onDeviceTranscriptHash(segments)) {
        final serverJson = server.toJson();
        serverJson['structured'] = projection['structure'];
        server = ServerConversation.fromJson(serverJson);
      } else {
        summary = OnDeviceSummaryOrigin.cloud;
        recordFallback(const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.degraded));
      }
    }
    final row = server ??
        ServerConversation(
            id: id,
            createdAt: started,
            startedAt: started,
            finishedAt: finished,
            structured: structure,
            transcriptSegments: segments,
            source: source);
    final json = row.toJson();
    // Drained audio under on-device STT (overflow setting off) is the reader's own choice of
    // on-device transcription, not live hours running out.
    final chose =
        controller.settings.saveLiveHours || (!controller.settings.enabled && source != ConversationSource.phone);
    json['on_device_provenance'] = {
      'engine': engine,
      'summary': summary.name,
      'reason': chose ? OnDeviceReason.savingLiveHours.name : OnDeviceReason.liveHoursUsed.name
    };
    // The server holds the transcript (from-segments, then read back by id): drained pendant
    // audio enters synced retention in the same save, and the auto-remove policy deletes its bytes.
    final confirmed = server != null && source != ConversationSource.phone;
    if (!await sync.persistOnDeviceConversation(wal, json, generation,
        serverConfirmed: confirmed, alsoFor: group.sublist(1))) {
      return;
    }
    OnDeviceUsageTracker(route: OnDeviceUsageRoute.offlineBatch, emit: emitUsage)
      ..record(audioMs: totalSeconds * 1000, segmentCount: segments.length)
      ..flush();
    final stored = ServerConversation.fromJson(json);
    controller.recordProvenance(id, OnDeviceProvenance.fromConversation(stored)!);
    for (final member in group) {
      if (member.filePath != null) controller.completedRecordingNames.add(member.filePath!);
    }
    controller.setPendingSeconds((controller.pendingSeconds - totalSeconds).clamp(0, controller.pendingSeconds));
    _published.add(id);
    publish(stored);
  }

  Future<bool> deleteLocal(String id) async {
    final generation = sync.sessionGeneration;
    final wals = await sync.getAllWals();
    final matches = wals.where((w) => w.onDeviceConversation?['id'] == id).toList();
    for (final wal in matches) {
      if (generation != sync.sessionGeneration) return false;
      await sync.deleteWal(wal);
    }
    return matches.isNotEmpty;
  }

  Future<void> cancel() async {
    _cancelled = true;
    if (Platform.isIOS) await AppleBatchEngine().cancel();
  }

  void dispose() {
    _cancelled = true;
    _timer?.cancel();
    controller.runPending = null;
    controller.deleteLocalConversation = null;
    WidgetsBinding.instance.removeObserver(this);
  }
}
