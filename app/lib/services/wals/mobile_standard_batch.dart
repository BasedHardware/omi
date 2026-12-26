import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/end_checkpoint.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/batch_ring_proof.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/hot_path.dart';
import 'package:omi/utils/reliability_experiments.dart';

/// Journals pendant or phone mic audio on a local-preview socket. A missing
/// grant or disk admission leaves audio on the ordinary capture path.
class MobileStandardBatch {
  MobileStandardBatch({
    required this.buffer,
    required this.loadVad,
    required this.freeDiskBytes,
    required this.visibility,
    required this.ownerUid,
    required this.now,
    this.onSpeech,
    this.onSilenceChanged,
    this.hasCommittedIndexedEndPrefix,
    PendantRingCustody? custody,
    bool Function()? sealOnOpen,
  })  : custody = custody ?? PendantRingCustody.shared,
        _sealOnOpen = sealOnOpen ?? (() => ReliabilityExperiments.enabled('vendor_recognizer_on_opened_app'));

  final MobileBatchBuffer buffer;
  final bool Function(Wal)? hasCommittedIndexedEndPrefix;
  final PendantRingCustody custody;
  final Future<MobileBatchVad> Function() loadVad;
  final Future<int?> Function() freeDiskBytes;
  final ValueListenable<ListenClientStateSnapshot> visibility;
  final String Function() ownerUid;
  final DateTime Function() now;
  final bool Function() _sealOnOpen;

  /// Told of every frame the VAD scores as speech, with its capture time and
  /// recording. Feeds the end-of-recording clock, which the chunk seal below
  /// never clears.
  void Function(String? recordingSessionId, DateTime at, int? windowRevision)? onSpeech;

  /// Only on VAD edges. Null cancels the quiet deadline on resumed speech.
  final void Function(String recordingSessionId, DateTime? lastSpeech)? onSilenceChanged;
  String? _speechRecording;
  MobileBatchVad? _vad;
  bool _serverAllowed = false;
  String? _authorizedUid;
  bool _ready = false;
  bool _closed = false;
  int _queued = 0;
  bool _initializing = false;
  Future<void>? _closing;
  DateTime? _lastSpeech;
  DateTime? _lastSpaceCheck;
  DateTime? _authorizedAt;
  Future<void> _inference = Future.value();
  Future<void> _initialization = Future.value();
  Future<void> get pendingInitialization => _initialization;
  Future<void> get pendingInference => _inference;
  final Stopwatch inferenceTime = Stopwatch();
  int vadAudioSamples = 0;

  bool _bufferReady = false;

  /// Authorized, but the journal is still completing the disk check. Frames
  /// arriving now are refused (today's WAL path) only until it is ready.
  bool get warmingUp => !_closed && _serverAllowed && !_ready && _initializing;

  /// Account change: frames the local-preview router kept off the socket and
  /// the safety WAL had not yet made durable are written to this journal for
  /// the current (old) owner, regardless of authorization, before the account
  /// cleanup clears the WAL's memory. Synchronous; the sealed file is
  /// recovered and uploaded through sync when that owner is back. Returns
  /// whether every frame was written.
  bool preserveForOwner(
    List<(List<int>, DateTime)> frames, {
    required BleAudioCodec codec,
    String? recordingSessionId,
    bool microphone = false,
  }) {
    // Only the journal files are needed, not the VAD: works during warm-up.
    if (_closed || !_bufferReady || buffer.failed || frames.isEmpty) return false;
    buffer.seal();
    var all = true;
    for (final (payload, capturedAt) in frames) {
      all = buffer.append(payload,
              uid: ownerUid(),
              codec: codec,
              now: capturedAt,
              recordingSessionId: recordingSessionId,
              microphone: microphone,
              preserveAccountChangeFrames: true) &&
          all;
    }
    buffer.seal();
    return all;
  }

  /// Wait for all accepted journal frames to reach the on-disk index for manual Finish.
  Future<void> finishRecording() async {
    buffer.seal();
    await buffer.pending;
    if (buffer.failed) throw StateError('Recording batch is still waiting for durable storage');
  }

  /// Reliability experiment `end_open_conversation`: the person ended the conversation. Seal the speech
  /// file being written, so the audio up to the End is published and uploads in the normal order
  /// instead of waiting for two seconds without speech or the 60 s cap. Frames after this open the
  /// next file. Nothing to seal is a no-op.
  ///
  /// With [endId] (experiment `end_checkpoint`), the sealed file is tagged so its upload names the End
  /// it closes and the server can finalize that conversation once the file is transcribed.
  bool sealForEnd({String? endId, String? recordingId}) {
    if (_closed || !_bufferReady || buffer.failed) return false;
    final closing = buffer.closingWal(recordingId);
    final file = closing?.filePath;
    final tagged = endId != null &&
        closing != null &&
        file != null &&
        hasCommittedEndPrefix(closing, buffer.pendingSeals) &&
        (hasCommittedIndexedEndPrefix?.call(closing) ?? true) &&
        EndCheckpointUploads.tag(file, endId);
    buffer.seal();
    return tagged && !buffer.failed;
  }

  /// The local-preview authorization is connection-scoped and expires.
  void authorize(bool allowed) {
    _serverAllowed = allowed;
    _authorizedUid = ownerUid();
    _authorizedAt = now();
    if (!allowed) buffer.seal();
    if (allowed && !_ready && !_initializing && !_closed) _initialization = _initialize();
  }

  Future<void> _initialize() async {
    _initializing = true;
    try {
      await buffer.initialize(now: now(), background: !visibility.value.foreground);
      _bufferReady = true;
      final bytes = await freeDiskBytes();
      if (bytes == null || bytes < 512 * 1024 * 1024 || _closed) return;
      if (_vad != null) _disableVad();
      _ready = true;
      _lastSpaceCheck = now();
      unawaited(_loadVadAsync());
    } catch (_) {
      // Initialization failure retains today's live/WAL path.
      _ready = false;
    } finally {
      _initializing = false;
    }
  }

  Future<void> _loadVadAsync() async {
    final generation = ++_generation;
    try {
      final model = await loadVad();
      if (_closed || generation != _generation || !_ready) {
        await model.close();
        return;
      }
      _vad = model;
    } catch (_) {
      if (!_closed && generation == _generation) _disableVad();
    }
  }

  int _generation = 0;

  void _disableVad() {
    final vad = _vad;
    _vad = null;
    _lastSpeech = null;
    final recording = _speechRecording;
    if (recording != null) onSilenceChanged?.call(recording, null);
    _speechRecording = null;
    buffer.seal();
    if (vad != null) {
      _inference = _inference.then((_) => vad.close()).catchError((Object _) {});
    }
  }

  bool get eligible =>
      !_closed &&
      _ready &&
      _serverAllowed &&
      !buffer.failed &&
      ownerUid().isNotEmpty &&
      ownerUid() == _authorizedUid &&
      _authorizedAt != null &&
      now().difference(_authorizedAt!) < const Duration(minutes: 2);

  /// Called at the actual packet routing boundary, before ordinary safety WAL
  /// and WS delivery. A true return suppresses BOTH for exactly this packet.
  @hotPath
  bool route(
    List<int> payload, {
    required BleAudioCodec codec,
    required bool realtimeConsumer,
    Geolocation? geolocation,
    String? recordingSessionId,
    int? windowRevision,
    String? deviceId,
    int? packetCounter,
    int? fragmentIndex,
    bool microphone = false,
    int? micSampleStart,
    String? micEpoch,
  }) {
    if (!eligible || realtimeConsumer || !codec.isOpusSupported()) {
      buffer.seal();
      return false;
    }
    final clock = now();
    if (_lastSpaceCheck == null || clock.difference(_lastSpaceCheck!) >= const Duration(seconds: 10)) {
      _lastSpaceCheck = clock;
      unawaited(_checkSpace());
    }
    final context = batchRingProofEnabled && deviceId != null && packetCounter != null && fragmentIndex != null
        ? custody.batchLiveContext(deviceId)
        : null;
    final accepted = buffer.append(payload,
        uid: ownerUid(),
        codec: codec,
        now: clock,
        geolocation: geolocation,
        recordingSessionId: recordingSessionId,
        microphone: microphone,
        micSampleStart: micSampleStart,
        micEpoch: micEpoch,
        liveContext: context,
        observeLiveOrdinal:
            context == null ? null : () => custody.observeBatchFrame(context, packetCounter!, fragmentIndex!));
    if (!accepted) {
      buffer.seal();
      return false;
    }
    // Bound the inference queue. Overload is treated as speech/unknown; its
    // original frames are already safe, and max chunk latency stays at the
    // buffer's file cap (60s by default).
    final vad = _vad;
    if (vad == null) return true;
    if (_queued < 32) {
      _queued++;
      final samples = codec.getFrameSize();
      _inference = _inference.then((_) async {
        inferenceTime.start();
        try {
          if (_vad != vad) return;
          final probability = await vad.probability(payload);
          if (_vad != vad) return;
          vadAudioSamples += samples;
          if (probability >= 0.35) {
            if (recordingSessionId != null && (_lastSpeech == null || _speechRecording != recordingSessionId)) {
              onSilenceChanged?.call(recordingSessionId, null);
            }
            _speechRecording = recordingSessionId;
            _lastSpeech = clock;
            onSpeech?.call(recordingSessionId, clock, windowRevision);
          }
          _closeSilenceEdge(clock, recordingSessionId);
        } catch (_) {
          if (_vad == vad) _disableVad();
        } finally {
          inferenceTime.stop();
          _queued--;
        }
      });
    } else {
      _disableVad();
    }
    return true;
  }

  void _closeSilenceEdge(DateTime clock, String? recordingSessionId) {
    if (_lastSpeech != null && clock.difference(_lastSpeech!) >= const Duration(seconds: 2)) {
      buffer.seal();
      if (recordingSessionId != null && _speechRecording == recordingSessionId) {
        onSilenceChanged?.call(recordingSessionId, _lastSpeech);
      }
      _lastSpeech = null;
    }
  }

  Future<void> _checkSpace() async {
    try {
      final bytes = await freeDiskBytes();
      if (bytes == null || bytes < 512 * 1024 * 1024) {
        _ready = false;
        buffer.seal();
      }
    } catch (_) {
      _ready = false;
      buffer.seal();
    }
  }

  void visibilityChanged() {
    // Reliability experiment vendor_recognizer_on_opened_app: opening a transcript page seals the phone
    // file so the stored text behind the live words arrives sooner.
    if (visibility.value.transcriptVisible && _sealOnOpen()) buffer.seal();
  }

  Future<void> close() => _closing ??= _close();

  Future<void> _close() async {
    _closed = true;
    _serverAllowed = false;
    await _inference;
    await buffer.close();
    await _vad?.close();
    _vad = null;
  }
}
