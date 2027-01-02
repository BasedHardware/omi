import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/held_local_replay.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/on_device/server_held_local_replay.dart';

import 'on_device_segment_upload.dart';

import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/sherpa_batch_engine.dart';
import 'package:omi/services/on_device/sherpa_decode_guard.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';
import 'package:omi/services/on_device/on_device_projection.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/on_device_tuning.dart';
import 'package:omi/services/on_device/on_device_usage.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/audio_transcoder.dart';

/// Read only complete frames. Malformed custody is an error, never a partial success.
Stream<List<Uint8List>> readOnDeviceChunks(File file, int framesPerSecond, {bool avoidSingleTail = false}) async* {
  if (framesPerSecond <= 0) throw const FormatException('Invalid frame rate');
  final limit = framesPerSecond * OnDeviceTuning.decodeChunkSeconds;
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
      // Look ahead two packets for Parakeet. A single 2.5 ms Opus packet cannot form a feature frame.
      if (frames.length == limit + (avoidSingleTail ? 2 : 0)) {
        yield frames.sublist(0, limit);
        frames.removeRange(0, limit);
      }
    }
    if (frames.length == limit + 1) {
      yield frames.sublist(0, limit - 1);
      yield frames.sublist(limit - 1);
    } else if (frames.isNotEmpty) {
      yield frames;
    }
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
        // The server already answered for these recordings under one id: later audio never joins them.
        previous.onDeviceTranscript?['session'] == wal.onDeviceTranscript?['session'] &&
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

/// One recording's transcript, timed from the start of that recording.
class _DecodedRecording {
  const _DecodedRecording(this.wal, this.segments, this.engine, this.seconds);
  final Wal wal;
  final List<TranscriptSegment> segments;
  final String engine;
  final double seconds;

  Map<String, dynamic> toJson(String language) => {
        'language': language,
        'engine': engine,
        'seconds': seconds,
        'segments': [for (final segment in segments) segment.toJson()],
      };

  /// The transcript saved with [wal], or null when it must be decoded: none, unreadable, or made for
  /// another language before the server answered for it.
  static _DecodedRecording? restore(Wal wal, String language) {
    final json = wal.onDeviceTranscript;
    if (json == null || (json['session'] == null && json['language'] != language)) return null;
    try {
      return _DecodedRecording(
        wal,
        [
          for (final segment in json['segments'] as List)
            TranscriptSegment.fromJson(Map<String, dynamic>.from(segment as Map)),
        ],
        json['engine'] as String,
        (json['seconds'] as num).toDouble(),
      );
    } catch (_) {
      return null;
    }
  }
}

/// Deletes a phone-only (`ondevice-`) conversation with its WAL bytes. Shared by every runner that
/// commits phone-only conversations, so deleting one works whichever of them is running.
Future<bool> deletePhoneOnlyConversation(LocalWalSyncImpl sync, String id) async {
  final generation = sync.sessionGeneration;
  final wals = await sync.getAllWals();
  final matches = wals.where((w) => w.onDeviceConversation?['id'] == id).toList();
  for (final wal in matches) {
    if (generation != sync.sessionGeneration) return false;
    await sync.deleteWal(wal);
  }
  return matches.isNotEmpty;
}

/// Owns only finalized phone-only WALs. The WAL generation fences every asynchronous publish.
class OnDeviceRunner with WidgetsBindingObserver {
  OnDeviceRunner({
    required this.sync,
    required this.controller,
    required this.publish,
    this.transcribeChunk,
    this.send,
    this.cloudBaseUrl,
    this.emitUsage,
  });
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
  SherpaOnDeviceModel? _heldModel;
  bool _stoppedForHeat = false;
  final _published = <String>{};
  int? _publishedGeneration;
  String? lastError;
  int pendingSeconds = 0;
  // A from-segments 429 pauses every run until the server's Retry-After (bounded).
  DateTime? _backoffUntil;
  // Per-group retry backoff (in memory) for groups that failed for any other reason.
  final _groupFailures = <String, int>{};
  final _groupRetryAt = <String, ({DateTime until, String? groupLastId})>{};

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
          await run(forceOverflowScan: true);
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
        'schedule': controller.settings.schedule.storageId,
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
      unawaited(
        channel.invokeMethod<void>('scheduleBackground', {
          'charging': controller.settings.schedule.storageId == 'while_charging',
          'schedule': controller.settings.schedule.storageId,
        }).catchError((_) {}),
      );
    }
  }

  Future<void> run({bool transcribeNow = false, bool forceOverflowScan = false}) async {
    if (!controller.runnerEnabled) return;
    // Rechecked every run (cached for ten minutes), here and in the Android background worker.
    if (!await OnDeviceRunnerGate.enabled()) {
      await controller.deactivateForKill();
      return;
    }
    if (controller.phoneFirstActive) await controller.refreshPhoneFirst();
    // Only after the refresh: a paused upload must not freeze what sync advertises.
    final backoff = _backoffUntil;
    if (backoff != null && now().isBefore(backoff)) return;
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
      // Native finalization and resume already trigger intake. A locked
      // timer can still process indexed work without walking Documents.
      final force = transcribeNow || forceOverflowScan;
      if (force || defaultTargetPlatform != TargetPlatform.iOS || ListenClientState.instance.value.foreground) {
        await intakeOnDeviceOverflow(sync, force: force, now: now);
      }
      if (controller.settings.enabled || PhoneTranscriptionChoice.isPinned(SharedPreferencesUtil())) {
        await sync.reclaimAllowanceHeldForOnDevice(generation: generation);
      }
      final all = await sync.getAllWals();
      for (final wal in all.where((w) => w.onDeviceConversation != null)) {
        if (generation != sync.sessionGeneration || _cancelled) return;
        if (wal.filePath != null) controller.completedRecordingNames.add(wal.filePath!);
        final saved = wal.onDeviceConversation!;
        final id = saved['id'];
        if (id is String && _published.contains(id)) {
          // A later member can change the summary origin. Incomplete legacy
          // metadata needs the normal parser to infer it from the transcript.
          final origin = saved['on_device_provenance'];
          final known = controller.provenanceFor(id);
          if (known != null &&
              origin is Map &&
              origin['engine'] is String &&
              origin['engine'] == known.engine &&
              origin['summary'] == known.summary.name &&
              origin['reason'] == known.reason.name) {
            continue;
          }
        }
        final row = ServerConversation.fromJson(saved);
        // Rows from the own-STT-server route carry no on-device provenance.
        final provenance = OnDeviceProvenance.fromConversation(row);
        if (provenance != null) controller.recordProvenance(row.id, provenance);
        if (_published.add(row.id)) publish(row);
      }
      // Count only work this runner may actually take. Offline Sync reports
      // the remaining phone inventory independently of model readiness.
      // Drained pendant audio belongs to CustomSttBacklogRunner while saved recordings go to the
      // user's own STT server; this runner leaves it alone.
      final backlogToCustomStt = SharedPreferencesUtil().customSttBacklogActive;
      final pending = all.where((w) {
        final state = w.processing;
        if (backlogToCustomStt && state == WalProcessing.phoneDrain) return false;
        return state.canRunLocally(overflowEnabled: controller.settings.enabled) ||
            state == WalProcessing.phonePrepared;
      }).toList();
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
        final path = await Wal.getFilePath(wal.filePath);
        // A missing file is skipped, never a reason to stall its neighbours.
        if (path != null && await File(path).exists()) work.add(wal);
      }
      final prefs = SharedPreferencesUtil();
      final serverHeldEligible = !controller.settings.keepEverythingOnDevice &&
          (PhoneTranscriptionChoice.isPinned(prefs) || prefs.onDeviceSttSelected);
      if (work.isEmpty && !serverHeldEligible) return;
      final drainedWork = work.any((w) => w.processing == WalProcessing.phoneDrain);
      // A prepared continuation snapshot only came from a build with the retired continuation
      // upload. Its transcript is discarded and the WAL is rejected; the audio stays on the phone.
      if (pending.any((w) => w.onDevicePreparedUpload != null)) {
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
      if (!hasModel) {
        if (work.any((w) => w.keptForAllowance) || serverHeldEligible) {
          final setup = _setUpModelForKeptAudio();
          // A headless engine is destroyed as soon as this run returns.
          if (controller.manageNativeCustody) {
            unawaited(setup);
          } else {
            await setup;
          }
        }
        return;
      }
      final decision = await controller.evaluate(
        pendingAudio: Duration(seconds: pendingSeconds > 0 ? pendingSeconds : 1),
        transcribeNow: transcribeNow,
        foreground:
            (drainedWork || serverHeldEligible) && WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed,
      );
      if (!decision.shouldRun) return;
      controller.markRunFailure(false);
      controller.markRun(running: true);
      String? groupError;
      final isolate = !await OnDeviceQueueGate.disabled();
      for (final group in groupOnDeviceWork(work)) {
        if (_cancelled || generation != sync.sessionGeneration) return;
        // The rest of the queue waits for a cooler phone; its audio stays where it is.
        if (!transcribeNow && await controller.phoneIsHot()) {
          _stoppedForHeat = true;
          break;
        }
        final key = group.first.id;
        final retry = _groupRetryAt[key];
        // New contiguous audio must not inherit a short recording's backoff.
        if (retry != null &&
            now().isBefore(retry.until) &&
            (retry.groupLastId == null || retry.groupLastId == group.last.id)) {
          continue;
        }
        // File/model/thermal checks yield. A confirmed handoff can win in between.
        if (generation != sync.sessionGeneration ||
            group.any((w) => !w.processing.canRunLocally(overflowEnabled: controller.settings.enabled))) {
          continue;
        }
        sync.claimForOnDevice(group);
        try {
          await _process(group, generation, isolate: isolate);
          _groupFailures.remove(key);
          _groupRetryAt.remove(key);
        } on OnDeviceUploadRefused catch (error) {
          // [_process] already gave the refused recording its own wait.
          groupError = error.runtimeType.toString();
        } on Exception catch (error) {
          // A group whose own audio cannot be transcribed (no speech, unreadable or missing bytes,
          // or a failed native engine call, such as iOS without the offline speech pack) never
          // blocks the rest: it waits 30 min, doubling to a day, with its audio untouched.
          // Anything else (network, server, cancellation) ends the run as before.
          final quarantinedChunk = error is SherpaDecodeQuarantined && error.scope == SherpaQuarantineScope.chunk;
          if (error is! OnDeviceNoSpeech &&
              error is! FormatException &&
              error is! FileSystemException &&
              !(error is PlatformException && error.code == 'ON_DEVICE_FAILED') &&
              !quarantinedChunk) {
            rethrow;
          }
          _waitForGroup(key, lastId: error is SherpaShortWindow ? group.last.id : null);
          groupError = error.runtimeType.toString();
        } finally {
          sync.unclaimForOnDevice(group);
        }
      }
      if (serverHeldEligible && !_stoppedForHeat && !_cancelled && generation == sync.sessionGeneration) {
        final heldOutcome = await _drainServerHeldAudio(generation, all, transcribeNow: transcribeNow);
        if (heldOutcome.stoppedForHeat) _stoppedForHeat = true;
        groupError ??= heldOutcome.error;
      }
      lastError = groupError;
      if (groupError != null) controller.markRunFailure(true);
    } catch (error) {
      // Keep original bytes and retry from them. No transcript content in error logs.
      if (error is OnDeviceUploadRateLimited) {
        final wait = error.retryAfter ?? const Duration(minutes: 5);
        _backoffUntil = now().add(
          wait < const Duration(minutes: 1)
              ? const Duration(minutes: 1)
              : wait > const Duration(hours: 1)
                  ? const Duration(hours: 1)
                  : wait,
        );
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
      if (controller.isTranscribing) controller.markRun(running: false, completed: !_stoppedForHeat);
      _stoppedForHeat = false;
      _busy = false;
      _runDone?.complete();
      _runDone = null;
    }
  }

  void _waitForGroup(String key, {String? lastId}) {
    final failures = (_groupFailures[key] ?? 0) + 1;
    _groupFailures[key] = failures;
    _groupRetryAt[key] = (
      until: now().add(Duration(minutes: (30 << (failures - 1).clamp(0, 6)).clamp(30, 1440))),
      groupLastId: lastId,
    );
  }

  void _emitOutcome(OnDeviceQueueOutcomeResult result) {
    try {
      (emitUsage ?? const TypedEvents().emit)(OnDeviceQueueOutcome(result: result));
    } catch (_) {
      // Telemetry never affects custody.
    }
  }

  /// Best effort: the audio is still the durable copy, so a failed save only costs another decode.
  Future<void> _saveTranscripts(Map<Wal, Map<String, dynamic>> transcripts, int generation) async {
    var saved = false;
    try {
      saved = await sync.saveOnDeviceTranscripts(transcripts, generation);
    } catch (_) {}
    if (!saved && generation == sync.sessionGeneration) _emitOutcome(OnDeviceQueueOutcomeResult.transcriptNotSaved);
  }

  /// Phone-first: kept audio needs a speech engine nobody opted into. Start the same setup the
  /// settings page offers (Wi-Fi only unless the reader changed it); it is a no-op while one runs.
  Future<void> _setUpModelForKeptAudio() async {
    final phase = controller.model.status.phase;
    if (phase != OnDeviceModelPhase.notDownloaded && phase != OnDeviceModelPhase.waitingForWifi) return;
    await controller.model.download(wifiOnly: controller.settings.wifiOnlyDownload).catchError((_) {});
  }

  Future<ServerHeldReplayOutcome> _drainServerHeldAudio(
    int generation,
    List<Wal> allWals, {
    required bool transcribeNow,
  }) async {
    final baseUrl = cloudBaseUrl ?? Env.apiBaseUrl;
    if (baseUrl == null || baseUrl.isEmpty) return const ServerHeldReplayOutcome();
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    // Injected transports own their own synthetic principal in hermetic tests.
    final session = send == null ? AuthService.instance.captureSessionSnapshot(expectedUid: owner) : null;
    bool stillActive() =>
        !_cancelled &&
        generation == sync.sessionGeneration &&
        owner.isNotEmpty &&
        (send != null || (session != null && AuthService.instance.isSessionSnapshotCurrent(session))) &&
        prefs.uid == owner &&
        !controller.settings.keepEverythingOnDevice &&
        (PhoneTranscriptionChoice.isPinned(prefs) || prefs.onDeviceSttSelected);
    final defaultLanguage = SharedPreferencesUtil().userPrimaryLanguage;
    final activeLocalJobIds = <String>{
      for (final wal in allWals)
        if (wal.jobId != null && wal.jobId!.isNotEmpty && wal.onDeviceConversation == null) wal.jobId!,
    };
    final apple = AppleBatchEngine();
    SherpaBatchEngine? sherpa;
    final needsSherpa = !Platform.isIOS && transcribeChunk == null;
    final model = controller.model;
    if (needsSherpa && model is! SherpaOnDeviceModel) return const ServerHeldReplayOutcome();
    try {
      final replay = ServerHeldLocalReplay(
        now: now,
        rollback: await HeldReplayGate.disabled(),
        api: HeldLocalReplayApi(baseUrl: baseUrl, send: send, canSend: stillActive, now: now),
        conversations: ConversationApi(baseUrl: baseUrl, send: send),
      );
      return await replay.drain(
        controller: controller,
        prepareTranscription: needsSherpa
            ? (language) async {
                final code = normalizeAsrLanguage(language, deviceLocale: Platform.localeName);
                if (sherpa?.supportsLanguage(code) == true) return true;
                final selected = model as SherpaOnDeviceModel;
                var source = selected;
                if (selected.choice?.spec?.languages.contains(code) != true) {
                  // Bound downloads to one additional pack per run. Other packs
                  // wait for a future drain, without claiming their recordings.
                  final replayModel = _heldModel ??= selected.forHeldReplay(code);
                  if (replayModel == null) return false;
                  source = replayModel;
                  if (source.choice == null) {
                    await source.download(wifiOnly: controller.settings.wifiOnlyDownload);
                  }
                  if (source.choice?.spec?.languages.contains(code) != true || !source.status.isInstalled) return false;
                }
                await sherpa?.close();
                sherpa = null;
                if (!stillActive()) return false;
                sherpa = await source.openEngine(language: code);
                return sherpa?.supportsLanguage(code) == true;
              }
            : null,
        transcribeWav: (wav, lang) => transcribeChunk != null
            ? transcribeChunk!(wav, lang)
            : sherpa != null
                ? sherpa!.transcribe(wav,
                    language: normalizeAsrLanguage(lang, deviceLocale: Platform.localeName), allowLongAudio: true)
                : apple.transcribe(wav, language: lang.isEmpty ? 'en' : lang),
        publish: (conv) {
          if (_published.add(conv.id)) publish(conv);
        },
        shouldContinue: stillActive,
        defaultLanguage: defaultLanguage,
        activeLocalJobIds: activeLocalJobIds,
        hasLocalClaim: (jobs) async =>
            jobs.isNotEmpty &&
            (await sync.getAllWals()).any((w) => w.onDeviceConversation == null && jobs.contains(w.jobId)),
        transcribeNow: transcribeNow,
      );
    } finally {
      final held = _heldModel;
      _heldModel = null;
      try {
        await sherpa?.close();
        if (held != null && held.status.isInstalled) await held.remove();
      } finally {
        held?.dispose();
      }
    }
  }

  /// One conversation from [group]: a single WAL, or contiguous drained chunks in capture order
  /// (see [groupOnDeviceWork]).
  Future<void> _process(List<Wal> group, int generation, {required bool isolate}) async {
    final wal = group.first;
    final paths = <String>[];
    for (final member in group) {
      final path = await Wal.getFilePath(member.filePath);
      if (path == null) throw StateError('Missing WAL path');
      paths.add(path);
    }
    final totalSeconds = group.fold<int>(0, (sum, member) => sum + member.seconds);
    if (_cancelled || generation != sync.sessionGeneration) return;
    final language = SharedPreferencesUtil().userPrimaryLanguage;
    final apple = AppleBatchEngine();
    final saved = {
      if (isolate)
        for (final member in group)
          if (_DecodedRecording.restore(member, language) case final transcript?) member: transcript,
    };
    // Android: one recognizer (the model chosen for this language) for the whole group.
    SherpaBatchEngine? sherpa;
    if (!Platform.isIOS && transcribeChunk == null && saved.length < group.length) {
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
    final runs = <List<_DecodedRecording>>[];
    Exception? skippedChunk;
    var run = <_DecodedRecording>[];
    var done = 0.0;
    void finishRun() {
      if (run.any((recording) => recording.segments.isNotEmpty)) runs.add(run);
      run = [];
    }

    try {
      for (var index = 0; index < group.length; index++) {
        var recording = saved[group[index]];
        if (recording != null) {
          done += recording.seconds;
          controller.setProgress(totalSeconds > 0 ? (done / totalSeconds).clamp(0, 1) : 0);
        } else {
          final segments = <TranscriptSegment>[];
          var engine = run.isEmpty ? 'whisper_tiny' : run.last.engine;
          var offset = 0.0;
          try {
            await for (final frames in readOnDeviceChunks(File(paths[index]), wal.codec.getFramesPerSecond(),
                avoidSingleTail: sherpa?.spec.id == AsrModelId.parakeetV3)) {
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
                segments.add(
                  TranscriptSegment(
                    id: '${segments.length}',
                    text: joinOnDeviceWords(group),
                    speaker: 'SPEAKER_00',
                    isUser: false,
                    personId: null,
                    start: offset + group.first.start,
                    end: offset + group.last.end,
                    translations: const [],
                    sttProvider: 'on_device:${result.engine}',
                  ),
                );
              }
              offset += duration;
              done += duration;
              controller.setProgress(totalSeconds > 0 ? (done / totalSeconds).clamp(0, 1) : 0);
            }
          } on Exception catch (error) {
            final quarantined = error is SherpaDecodeQuarantined && error.scope == SherpaQuarantineScope.chunk;
            if (!quarantined && error is! SherpaShortWindow) rethrow;
            skippedChunk ??= error;
            // WAL custody is atomic. Leave this entire WAL pending, including any decoded prefix.
            finishRun();
            continue;
          }
          recording = _DecodedRecording(group[index], segments, engine, offset);
        }
        // An upload over the segment limit becomes two conversations, split between recordings.
        final count = run.fold<int>(0, (sum, member) => sum + member.segments.length);
        if (isolate && count > 0 && count + recording.segments.length > maxOnDeviceSegments) finishRun();
        run.add(recording);
      }
      finishRun();
    } finally {
      await sherpa?.close();
    }
    if (runs.isEmpty) {
      if (skippedChunk != null) throw skippedChunk;
      throw const OnDeviceNoSpeech();
    }
    if (isolate && !controller.settings.keepEverythingOnDevice) {
      final fresh = {
        for (final recording in runs.expand((run) => run))
          if (!saved.containsKey(recording.wal))
            recording.wal: {
              ...recording.toJson(language),
              if (recording.wal.onDeviceTranscript?['session'] case final session?) 'session': session,
            },
      };
      if (fresh.isNotEmpty) await _saveTranscripts(fresh, generation);
    }
    OnDeviceUploadRefused? refused;
    for (final run in runs) {
      try {
        await _commitDecodedGroup(run, language, generation,
            isolate: isolate, reused: run.any((recording) => saved.containsKey(recording.wal)));
      } on OnDeviceUploadRefused catch (error) {
        // Pinned, so new audio starts its own conversation instead of being refused with this one.
        if (run.first.wal.onDeviceTranscript?['session'] == null) await _pinSession(run, language, generation);
        _waitForGroup(run.first.wal.id);
        _emitOutcome(error.reason);
        refused ??= error;
      }
    }
    if (refused != null) throw refused;
  }

  static String _defaultSession(List<Wal> group) =>
      group.length == 1 ? 'ondevice-${group.first.id}' : 'ondevice-${group.first.id}-n${group.length}';

  /// The id [group] uploads under. Once pinned it stays, even if a member has since left the group.
  static String _sessionOf(List<Wal> group) =>
      group.first.onDeviceTranscript?['session'] as String? ?? _defaultSession(group);

  Future<void> _pinSession(List<_DecodedRecording> run, String language, int generation) {
    final session = _sessionOf([for (final recording in run) recording.wal]);
    return _saveTranscripts({
      for (final recording in run) recording.wal: {...recording.toJson(language), 'session': session},
    }, generation);
  }

  Future<void> _commitDecodedGroup(
    List<_DecodedRecording> run,
    String language,
    int generation, {
    required bool isolate,
    required bool reused,
  }) async {
    final group = [for (final recording in run) recording.wal];
    final wal = group.first;
    final engine = run.last.engine;
    // Rebase on the first recording and preserve capture gaps.
    double offsetOf(Wal member) => (member.timerStart - wal.timerStart).toDouble();
    final end = offsetOf(group.last) + run.last.seconds;
    final segments = <TranscriptSegment>[];
    for (final recording in run) {
      final offset = offsetOf(recording.wal);
      for (final segment in recording.segments) {
        segments.add(
          TranscriptSegment(
            id: '${segments.length}',
            text: segment.text,
            speaker: segment.speaker,
            isUser: segment.isUser,
            personId: segment.personId,
            start: offset + segment.start,
            end: offset + segment.end,
            translations: const [],
            sttProvider: segment.sttProvider,
          ),
        );
      }
    }
    if (segments.length > maxOnDeviceSegments) {
      if (isolate) throw const OnDeviceUploadRefused(OnDeviceQueueOutcomeResult.waitingTooLong);
      throw StateError('Transcript exceeds ingestion limit; audio retained');
    }
    if (_cancelled || generation != sync.sessionGeneration) return;
    final totalSeconds = group.fold<int>(0, (sum, member) => sum + member.seconds);
    final source = wal.device.contains('phone')
        ? ConversationSource.phone
        : wal.device.contains('limitless')
            ? ConversationSource.limitless
            : ConversationSource.omi;
    final started = DateTime.fromMillisecondsSinceEpoch(wal.timerStart * 1000, isUtc: true);
    final finished = started.add(Duration(milliseconds: (end * 1000).round()));
    final text = segments.map((s) => s.text).join(' ');
    var summary = OnDeviceSummaryOrigin.none;
    Map<String, dynamic>? projection;
    final title = String.fromCharCodes(text.split(' ').take(8).join(' ').runes.take(100));
    var structure = Structured(title, '');
    final apple = AppleBatchEngine();
    // "Keep everything" explicitly means transcripts only, even on AFM devices.
    if (!controller.settings.keepEverythingOnDevice && Platform.isIOS && await apple.canSummarize()) {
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
            'generated_at': DateTime.now().toUtc().toIso8601String(),
          },
        };
      } on PlatformException {
        recordFallback(const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.degraded));
      }
    }
    if (_cancelled || generation != sync.sessionGeneration) return;
    // A manual cloud Sync handed custody back: the ordinary upload path owns these bytes now.
    if (group.any((member) => !member.onDeviceOnly)) return;
    var id = _defaultSession(group);
    ServerConversation? server;
    if (!controller.settings.keepEverythingOnDevice) {
      final baseUrl = cloudBaseUrl ?? Env.apiBaseUrl;
      if (baseUrl == null || baseUrl.isEmpty) throw StateError('Cloud endpoint unavailable');
      final accepted = await uploadOnDeviceSegments(
        baseUrl: baseUrl,
        sessionId: _sessionOf(group),
        isolate: isolate,
        segments: segments,
        metadata: {
          'source': source.name,
          'language': language.isEmpty ? 'en' : language,
          'started_at': started.toIso8601String(),
          'finished_at': finished.toIso8601String(),
        },
        send: send,
        projection: projection,
        canSend: () => !_cancelled && generation == sync.sessionGeneration,
      );
      if (_cancelled || generation != sync.sessionGeneration) return;
      if (accepted == null) {
        if (await sync.settleDeletedOnDeviceRecordings(group, generation)) {
          _finishPending(totalSeconds);
          _emitOutcome(OnDeviceQueueOutcomeResult.deletedSettled);
        }
        return;
      }
      id = accepted;
      final detail = await ConversationApi(baseUrl: baseUrl, send: send).byId(id);
      switch (detail) {
        case ApiSuccess<ServerConversation>():
          server = detail.data;
        case ApiFailure<ServerConversation>():
          final problem = detail.problem;
          if (isolate) {
            // The server has this conversation. Pin its id so audio drained later cannot change it.
            await _pinSession(run, language, generation);
            if (problem.kind == ApiProblemKind.notFound) {
              throw const OnDeviceUploadRefused(OnDeviceQueueOutcomeResult.waitingNotFound);
            }
            if (problem.kind == ApiProblemKind.rateLimited || problem.retryAfter != null) {
              throw OnDeviceUploadRateLimited(problem.retryAfter);
            }
          }
          throw StateError('Conversation fetch ${problem.kind.name}');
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
          source: source,
        );
    final json = row.toJson();
    // Drained audio under on-device STT (overflow setting off) is the reader's own choice of
    // on-device transcription, not live hours running out.
    final chose =
        controller.settings.saveLiveHours || (!controller.settings.enabled && source != ConversationSource.phone);
    json['on_device_provenance'] = {
      'engine': engine,
      'summary': summary.name,
      'reason': chose ? OnDeviceReason.savingLiveHours.name : OnDeviceReason.liveHoursUsed.name,
    };
    // The server holds the transcript (from-segments, then read back by id): drained pendant
    // audio enters synced retention in the same save, and the auto-remove policy deletes its bytes.
    final confirmed = server != null && source != ConversationSource.phone;
    if (!await sync.persistOnDeviceConversation(
      wal,
      json,
      generation,
      serverConfirmed: confirmed,
      alsoFor: group.sublist(1),
    )) {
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
    _finishPending(totalSeconds);
    if (reused) _emitOutcome(OnDeviceQueueOutcomeResult.transcriptReused);
    _published.add(id);
    publish(stored);
  }

  void _finishPending(int seconds) =>
      controller.setPendingSeconds((controller.pendingSeconds - seconds).clamp(0, controller.pendingSeconds));

  Future<bool> deleteLocal(String id) => deletePhoneOnlyConversation(sync, id);

  Future<void> cancel() async {
    _cancelled = true;
    _heldModel?.cancel();
    if (!controller.manageNativeCustody) controller.model.cancel();
    if (Platform.isIOS) await AppleBatchEngine().cancel();
  }

  void dispose() {
    _cancelled = true;
    _heldModel?.cancel();
    _timer?.cancel();
    controller.runPending = null;
    if (controller.deleteLocalConversation == deleteLocal) controller.deleteLocalConversation = null;
    WidgetsBinding.instance.removeObserver(this);
  }
}
