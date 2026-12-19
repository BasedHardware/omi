// Owns the saved-recordings route to the user's own live STT server: drained pendant audio in the
// phone-drain custody lane is streamed one recording per WebSocket and committed through the WAL
// ledger only after the server's Done. It never uploads audio to Omi and never deletes custody bytes
// (INV-CAP-1: the ledger stays the only owner; contract in services/wals/CUSTODY.md).
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/widgets.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/services/on_device/on_device_runner.dart'
    show deletePhoneOnlyConversation, groupOnDeviceWork, maxGapSeconds, readOnDeviceChunks;
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/on_device_segment_upload.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/audio_transcoder.dart';
import 'package:omi/utils/logger.dart';

/// One WebSocket to the user's STT server. A seam so tests need no network.
abstract class BacklogSocket {
  /// Text frames from the server, in order. Ends when the socket closes.
  Stream<String> get messages;
  void addBytes(Uint8List data);
  void addText(String text);
  Future<void> close();
}

typedef BacklogSocketConnect = Future<BacklogSocket> Function(Uri url, Map<String, String> headers);

Future<BacklogSocket> connectIoBacklogSocket(Uri url, Map<String, String> headers) async {
  final ws = await WebSocket.connect(url.toString(), headers: headers).timeout(const Duration(seconds: 20));
  return _IoBacklogSocket(ws);
}

class _IoBacklogSocket implements BacklogSocket {
  _IoBacklogSocket(this._ws);
  final WebSocket _ws;
  @override
  Stream<String> get messages => _ws.where((m) => m is String).cast<String>();
  @override
  void addBytes(Uint8List data) => _ws.add(data);
  @override
  void addText(String text) => _ws.add(text);
  @override
  Future<void> close() => _ws.close();
}

/// The server answered with an error or closed before confirming the recording.
class BacklogNotConfirmed implements Exception {
  const BacklogNotConfirmed(this.reason);
  final String reason;
  @override
  String toString() => 'BacklogNotConfirmed($reason)';
}

/// The stream URL for one saved recording: the live provider's URL and params plus the
/// offline-recording parameters (see services/wals/CUSTODY.md).
Uri backlogStreamUrl(CustomSttConfig config, {required String recordingId, required int timerStart}) {
  final request = config.requestConfig;
  final base = Uri.parse((request['url'] as String?) ?? config.effectiveUrl);
  final params = request['params'] != null ? Map<String, String>.from(request['params'] as Map) : (config.params ?? {});
  return base.replace(queryParameters: {
    ...base.queryParameters,
    ...params,
    'source': 'offline',
    'recording_id': recordingId,
    if (timerStart > 0)
      'recorded_at': DateTime.fromMillisecondsSinceEpoch(timerStart * 1000, isUtc: true).toIso8601String(),
  });
}

Map<String, String> backlogHeaders(CustomSttConfig config) {
  final request = config.requestConfig;
  return request['headers'] != null ? Map<String, String>.from(request['headers'] as Map) : (config.headers ?? {});
}

/// Stable per group across retries and restarts: the group only ever holds pending WALs, and a
/// group that grows while it waits gets a new id (its earlier attempt was never confirmed). The
/// device and start time keep it readable; a hash of the members' WAL file names, unique on the
/// phone even when the device clock was unknown (timerStart 0), keeps distinct recordings apart so
/// the server's dedupe never drops one.
String backlogRecordingId(List<Wal> group) {
  final prefix = 'omi-${group.first.id}'.replaceAll(RegExp(r'[^A-Za-z0-9_-]'), '_');
  final digest = sha256.convert(utf8.encode(group.map((w) => w.fileBasename).join('\n'))).toString().substring(0, 16);
  final head = prefix.length > 100 ? prefix.substring(0, 100) : prefix;
  return '$head-$digest';
}

/// The local conversation id for a confirmed recording. The `ondevice-` prefix is what the app
/// treats as phone-only everywhere (kept across server refreshes, deleted with its WAL bytes).
String backlogConversationId(List<Wal> group) => 'ondevice-custom-${backlogRecordingId(group)}';

/// The most segments `from-segments` accepts in one conversation.
const maxUploadSegments = 500;

double _seconds(Object? value) => value is num && value.isFinite ? value.toDouble() : 0;

/// Streams drained pendant audio (custody lane [WalProcessing.phoneDrain]) to the user's own live
/// STT server, one WebSocket per recording, and commits the result through the WAL ledger
/// ([LocalWalSyncImpl.persistOnDeviceConversation]) only after the server's `Done`. The audio
/// stays on the phone under the on-device retention rules; nothing is uploaded to Omi's cloud
/// unless the user also turned on [SharedPreferencesUtil.savedRecordingsTranscriptsToOmi]
/// (transcript only). Never logs transcript text.
class CustomSttBacklogRunner with WidgetsBindingObserver {
  CustomSttBacklogRunner({
    required this.sync,
    required this.publish,
    BacklogSocketConnect? connect,
    this.send,
    this.cloudBaseUrl,
    this.realTimeFactor = 8,
    this.confirmTimeout = const Duration(minutes: 10),
  }) : connect = connect ?? connectIoBacklogSocket;

  final LocalWalSyncImpl sync;
  final void Function(ServerConversation) publish;
  final BacklogSocketConnect connect;
  final ApiSend? send;
  final String? cloudBaseUrl;

  /// Audio is sent this many times faster than real time (0: no pacing, tests only), so a long
  /// backlog never sits in memory waiting for the socket.
  final double realTimeFactor;

  /// How long to wait for `Done` after the last byte, on top of the audio's own duration.
  final Duration confirmTimeout;

  DateTime Function() now = DateTime.now;
  Timer? _timer;
  bool _busy = false;
  bool _cancelled = false;
  DateTime? _backoffUntil;
  int _connectFailures = 0;
  final _groupFailures = <String, int>{};
  final _groupRetryAt = <String, DateTime>{};
  String? lastError;

  static CustomSttBacklogRunner? _active;
  Timer? _settle;

  /// A drained pendant chunk just became durable. Runs once the drain has been quiet for
  /// [drainSettle], so one sitting streams as one recording, and works in the background without a
  /// poll: the pendant's own activity wakes it.
  static void wakeForDrainedChunk() => _active?._scheduleAfterDrain();

  @visibleForTesting
  static Duration drainSettle = const Duration(seconds: 20);

  void _scheduleAfterDrain() {
    if (_cancelled) return;
    _settle?.cancel();
    _settle = Timer(drainSettle, () => unawaited(run()));
  }

  /// Deletes one of this route's conversations with its WAL bytes (the conversation list's delete).
  Future<bool> deleteLocal(String id) => deletePhoneOnlyConversation(sync, id);

  /// The on-device runner registers the same delete when it runs; without it, this runner does.
  void _registerDelete() => OnDeviceTranscriptionController.instance.deleteLocalConversation ??= deleteLocal;

  void start() {
    _active = this;
    _registerDelete();
    WidgetsBinding.instance.addObserver(this);
    _startPolling();
    unawaited(run());
  }

  /// Foreground only (battery rule): the background is driven by [wakeForDrainedChunk].
  void _startPolling() {
    _timer?.cancel();
    _timer = Timer.periodic(const Duration(seconds: 30), (_) => unawaited(run()));
  }

  void dispose() {
    _cancelled = true;
    _timer?.cancel();
    _settle?.cancel();
    if (identical(_active, this)) _active = null;
    final controller = OnDeviceTranscriptionController.instance;
    if (controller.deleteLocalConversation == deleteLocal) controller.deleteLocalConversation = null;
    WidgetsBinding.instance.removeObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    switch (state) {
      case AppLifecycleState.resumed:
        _startPolling();
        unawaited(run());
      case AppLifecycleState.paused:
      case AppLifecycleState.hidden:
        _timer?.cancel();
        _timer = null;
      case AppLifecycleState.inactive:
      case AppLifecycleState.detached:
        break;
    }
  }

  Future<void> run() async {
    final prefs = SharedPreferencesUtil();
    if (_cancelled) return;
    _registerDelete();
    if (!prefs.customSttBacklogActive || _busy) return;
    final backoff = _backoffUntil;
    if (backoff != null && now().isBefore(backoff)) return;
    _busy = true;
    final generation = sync.sessionGeneration;
    try {
      final all = await sync.getAllWals();
      final work = <Wal>[];
      for (final wal in all.where((w) => w.processing == WalProcessing.phoneDrain)) {
        final path = await Wal.getFilePath(wal.filePath);
        if (path != null && await File(path).exists()) work.add(wal);
      }
      if (work.isEmpty) return;
      final config = prefs.customSttConfig;
      for (final group in groupOnDeviceWork(work)) {
        if (_cancelled || generation != sync.sessionGeneration || !prefs.customSttBacklogActive) return;
        final key = backlogRecordingId(group);
        final retry = _groupRetryAt[key];
        if (retry != null && now().isBefore(retry)) continue;
        if (group.any((w) => w.processing != WalProcessing.phoneDrain)) continue;
        sync.claimForOnDevice(group);
        try {
          await _process(group, config, generation);
          _groupFailures.remove(key);
          _groupRetryAt.remove(key);
          _connectFailures = 0;
          lastError = null;
        } on SocketException catch (error) {
          _backOffRun(error);
          return;
        } on TimeoutException catch (error) {
          _backOffRun(error);
          return;
        } on WebSocketException catch (error) {
          _backOffRun(error);
          return;
        } catch (error) {
          // This recording failed on its own (unreadable file, server refused it, too long to post to
          // Omi): it waits, doubling from 2 min to 2 h, audio untouched. The rest of the queue carries on.
          final failures = (_groupFailures[key] ?? 0) + 1;
          _groupFailures[key] = failures;
          _groupRetryAt[key] = now().add(Duration(minutes: (2 << (failures - 1).clamp(0, 6)).clamp(2, 120)));
          lastError = error.runtimeType.toString();
          Logger.debug('[CustomSttBacklog] recording failed (${error.runtimeType}), retry later');
        } finally {
          sync.unclaimForOnDevice(group);
        }
      }
    } catch (error) {
      // Reading the ledger failed: never surface an unhandled async error from unawaited(run()).
      _backOffRun(error);
    } finally {
      _busy = false;
    }
  }

  /// The server is unreachable: the whole run waits, doubling from 1 min to 15 min.
  void _backOffRun(Object error) {
    _connectFailures++;
    final minutes = (1 << (_connectFailures - 1).clamp(0, 4)).clamp(1, 15);
    _backoffUntil = now().add(Duration(minutes: minutes));
    lastError = error.runtimeType.toString();
    Logger.debug('[CustomSttBacklog] server unreachable (${error.runtimeType}), next try in ${minutes}m');
  }

  Future<void> _process(List<Wal> group, CustomSttConfig config, int generation) async {
    final first = group.first;
    final recordingId = backlogRecordingId(group);
    final paths = <String>[];
    for (final member in group) {
      final path = await Wal.getFilePath(member.filePath);
      if (path == null) throw const FileSystemException('Missing WAL path');
      paths.add(path);
    }
    final socket = await connect(
      backlogStreamUrl(config, recordingId: recordingId, timerStart: first.timerStart),
      backlogHeaders(config),
    );
    final segments = <TranscriptSegment>[];
    final done = Completer<Map<String, dynamic>>();
    final subscription = socket.messages.listen(
      (text) {
        final Object? decoded;
        try {
          decoded = jsonDecode(text);
        } on FormatException {
          return;
        }
        if (decoded is! Map<String, dynamic>) return;
        final type = decoded['type'];
        if (type == 'Done' && decoded['recording_id'] == recordingId) {
          if (!done.isCompleted) done.complete(decoded);
        } else if ((type == null || type == 'Results') && decoded['segments'] is List) {
          for (final raw in decoded['segments'] as List) {
            if (raw is! Map || raw['text'] is! String || (raw['text'] as String).trim().isEmpty) continue;
            segments.add(TranscriptSegment(
              id: '${segments.length}',
              text: (raw['text'] as String).trim(),
              speaker: 'SPEAKER_00',
              isUser: false,
              personId: null,
              start: _seconds(raw['start']),
              end: _seconds(raw['end']),
              translations: const [],
              sttProvider: 'custom:${config.provider.name}',
            ));
          }
        }
      },
      onError: (Object error) {
        if (!done.isCompleted) done.completeError(BacklogNotConfirmed('socket error: ${error.runtimeType}'));
      },
      onDone: () {
        if (!done.isCompleted) done.completeError(const BacklogNotConfirmed('closed without Done'));
      },
    );
    var audioSeconds = 0.0;
    try {
      audioSeconds = await _sendAudio(socket, group, paths, done, generation);
      if (_cancelled || generation != sync.sessionGeneration) return;
      if (!done.isCompleted) socket.addText(jsonEncode({'type': 'CloseStream'}));
      final confirmation =
          await done.future.timeout(confirmTimeout + Duration(milliseconds: (audioSeconds * 1000).round()));
      // Results can trail Done by a frame; give the listener a turn.
      await Future<void>.delayed(Duration.zero);
      await _commit(group, segments, confirmation, generation);
      Logger.debug('[CustomSttBacklog] recording confirmed: ${group.length} chunk(s), '
          '${audioSeconds.round()}s audio, ${segments.length} segment(s), '
          'duplicate=${confirmation['duplicate'] == true}');
    } finally {
      await subscription.cancel();
      await socket.close().catchError((_) {});
    }
  }

  /// Streams the group in capture order, with real silence for the gaps between chunks so the
  /// server's timeline matches the device clock. Stops early once the server confirmed (a repeat).
  Future<double> _sendAudio(
    BacklogSocket socket,
    List<Wal> group,
    List<String> paths,
    Completer<Map<String, dynamic>> done,
    int generation,
  ) async {
    final first = group.first;
    final bytesPerSecond = first.sampleRate * 2 * first.channel;
    final transcoder = first.codec.isOpusSupported()
        ? OpusToRawPcmTranscoder(sampleRate: first.sampleRate, channels: first.channel)
        : RawPcmTranscoder(sampleRate: first.sampleRate, channels: first.channel);
    var sent = 0.0;
    for (var index = 0; index < group.length; index++) {
      final wal = group[index];
      if (index > 0) {
        final previous = group[index - 1];
        final gap = (wal.timerStart - (previous.timerStart + previous.seconds)).clamp(0, maxGapSeconds);
        if (gap > 0) {
          socket.addBytes(Uint8List(gap * bytesPerSecond));
          sent += gap;
        }
      }
      final framesPerSecond = wal.codec.getFramesPerSecond();
      await for (final frames in readOnDeviceChunks(File(paths[index]), framesPerSecond)) {
        if (done.isCompleted || _cancelled || generation != sync.sessionGeneration) return sent;
        final pcm = transcoder.transcodeFrames(frames);
        // 1 s frames, like a live stream.
        for (var offset = 0; offset < pcm.length; offset += bytesPerSecond) {
          socket.addBytes(Uint8List.sublistView(pcm, offset, (offset + bytesPerSecond).clamp(0, pcm.length)));
        }
        final seconds = frames.length / framesPerSecond;
        sent += seconds;
        if (realTimeFactor > 0) {
          await Future<void>.delayed(Duration(milliseconds: (seconds * 1000 / realTimeFactor).round()));
        }
      }
    }
    return sent;
  }

  Future<void> _commit(
    List<Wal> group,
    List<TranscriptSegment> segments,
    Map<String, dynamic> confirmation,
    int generation,
  ) async {
    if (_cancelled || generation != sync.sessionGeneration) return;
    // A manual cloud Sync handed custody back meanwhile: the upload path owns these bytes now.
    if (group.any((member) => !member.onDeviceOnly)) return;
    final first = group.first;
    final started = DateTime.fromMillisecondsSinceEpoch(first.timerStart * 1000, isUtc: true);
    final end = segments.isEmpty ? group.fold<int>(0, (sum, w) => sum + w.seconds).toDouble() : segments.last.end;
    final finished = started.add(Duration(milliseconds: (end * 1000).round()));
    final source = first.device.contains('limitless') ? ConversationSource.limitless : ConversationSource.omi;
    final text = segments.map((s) => s.text).join(' ');
    final title = text.isEmpty
        ? (confirmation['duplicate'] == true ? 'Saved recording (transcript on your server)' : 'Saved recording')
        : String.fromCharCodes(text.split(' ').take(8).join(' ').runes.take(100));
    var id = backlogConversationId(group);
    var serverConfirmed = false;
    final prefs = SharedPreferencesUtil();
    final toOmi = prefs.savedRecordingsTranscriptsToOmi && segments.isNotEmpty;
    // Like the on-device runner: a transcript Omi can't take keeps the audio pending, never a
    // silent local-only commit when the user asked for it in Omi.
    if (toOmi && segments.length > maxUploadSegments) {
      throw StateError('Transcript exceeds ingestion limit; audio retained');
    }
    if (toOmi) {
      final baseUrl = cloudBaseUrl ?? Env.apiBaseUrl;
      if (baseUrl != null && baseUrl.isNotEmpty) {
        id = await uploadOnDeviceSegments(
          baseUrl: baseUrl,
          sessionId: id,
          segments: segments,
          metadata: {
            'source': source.name,
            'language': prefs.userPrimaryLanguage.isEmpty ? 'en' : prefs.userPrimaryLanguage,
            'started_at': started.toIso8601String(),
            'finished_at': finished.toIso8601String(),
          },
          send: send,
          canSend: () => !_cancelled && generation == sync.sessionGeneration,
        );
        serverConfirmed = true;
      }
    }
    if (_cancelled || generation != sync.sessionGeneration) return;
    final row = ServerConversation(
      id: id,
      createdAt: started,
      startedAt: started,
      finishedAt: finished,
      structured: Structured(title, ''),
      transcriptSegments: segments,
      source: source,
    );
    final json = row.toJson();
    json['on_device_provenance'] = {
      'engine': 'custom_stt',
      'summary': OnDeviceSummaryOrigin.none.name,
      'reason': OnDeviceReason.savingLiveHours.name,
    };
    if (!await sync.persistOnDeviceConversation(first, json, generation,
        serverConfirmed: serverConfirmed, alsoFor: group.sublist(1))) {
      return;
    }
    publish(ServerConversation.fromJson(json));
  }
}
