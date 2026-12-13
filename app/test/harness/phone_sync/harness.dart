// Owns the headless phone-sync harness (SCA-5807): the real upload state machine
// (LocalWalSyncImpl, SyncUploadGate, SyncRateLimiter, batching, deferrals) on a
// virtual clock, fed by modeled pendant, iOS lifecycle and server behaviour.
// It never opens a socket or touches a real account; outputs are numbers only.

import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:clock/clock.dart';
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

/// One speech segment, epoch seconds. [copy] marks audio the server's native
/// record already heard live (the phone WAL is a copy of it).
class Speech {
  final double start, end;
  final bool copy;
  const Speech(this.start, this.end, {this.copy = false});
}

typedef Span = (double, double);

class ServerModel {
  /// `strict`: today's byte comparison; `settle`: phase 2 envelope settlement.
  final String arm;
  final double recordCloseSeconds;
  final double strictCoverProbability;
  final double settleCoverFraction;
  final int waitSeconds;
  final double sttDelaySeconds;
  const ServerModel({
    this.arm = 'strict',
    this.recordCloseSeconds = 120,
    this.strictCoverProbability = 0.1,
    this.settleCoverFraction = 0.98,
    this.waitSeconds = 30,
    this.sttDelaySeconds = 60,
  });

  factory ServerModel.fromJson(Map<String, dynamic> j) => ServerModel(
        arm: j['arm'] as String? ?? 'strict',
        recordCloseSeconds: (j['record_close_s'] as num?)?.toDouble() ?? 120,
        strictCoverProbability: (j['strict_cover_p'] as num?)?.toDouble() ?? 0.1,
        settleCoverFraction: (j['settle_cover_fraction'] as num?)?.toDouble() ?? 0.98,
        waitSeconds: (j['wait_s'] as num?)?.toInt() ?? 30,
        sttDelaySeconds: (j['stt_delay_s'] as num?)?.toDouble() ?? 60,
      );
}

class Scenario {
  final double start, end;
  final List<Speech> speech;
  final List<Span> pendantConnected;
  final List<Span> appAlive;
  final List<Span> ringStalled;
  final ServerModel server;

  /// Old WALs already waiting on the phone at [start] (copies the server refuses).
  final int seedBacklogWals;
  final double drainSpeed; // audio seconds drained per wall second
  final double walSeconds; // WAL chunk length
  final double tickSeconds; // sync pass cadence while alive
  final double preambleSecondsPerWal; // pass preamble cost (flush/index/discard)
  final double uploadSecondsPerAudioMinute;
  final double requestOverheadSeconds;
  final bool refusalRetryProbe; // false: every retry re-sends the body
  final bool drainBlockedByUpload; // builds before SCA-4532: no ring drain during an upload pass

  const Scenario({
    required this.start,
    required this.end,
    required this.speech,
    this.pendantConnected = const [],
    this.appAlive = const [],
    this.ringStalled = const [],
    this.server = const ServerModel(),
    this.seedBacklogWals = 0,
    this.drainSpeed = 3.6,
    this.walSeconds = 60,
    this.tickSeconds = 60,
    this.preambleSecondsPerWal = 0.015,
    this.uploadSecondsPerAudioMinute = 1.5,
    this.requestOverheadSeconds = 0.5,
    this.refusalRetryProbe = true,
    this.drainBlockedByUpload = false,
  });

  static List<Span> _spans(Object? raw) =>
      [for (final s in (raw as List? ?? const [])) (((s as List)[0] as num).toDouble(), (s[1] as num).toDouble())];

  factory Scenario.fromJson(Map<String, dynamic> j, {ServerModel? server}) => Scenario(
        start: (j['start'] as num).toDouble(),
        end: (j['end'] as num).toDouble(),
        speech: [
          for (final s in j['speech'] as List)
            Speech((s['start'] as num).toDouble(), (s['end'] as num).toDouble(), copy: s['copy'] == true)
        ],
        pendantConnected: _spans(j['pendant_connected']),
        appAlive: _spans(j['app_alive']),
        ringStalled: _spans(j['ring_stalled']),
        server: server ?? ServerModel.fromJson((j['server'] as Map?)?.cast<String, dynamic>() ?? const {}),
        seedBacklogWals: (j['seed_backlog_wals'] as num?)?.toInt() ?? 0,
        drainSpeed: (j['drain_speed'] as num?)?.toDouble() ?? 3.6,
        walSeconds: (j['wal_s'] as num?)?.toDouble() ?? 60,
        tickSeconds: (j['tick_s'] as num?)?.toDouble() ?? 60,
        preambleSecondsPerWal: (j['preamble_s_per_wal'] as num?)?.toDouble() ?? 0.015,
        uploadSecondsPerAudioMinute: (j['upload_s_per_audio_min'] as num?)?.toDouble() ?? 1.5,
        requestOverheadSeconds: (j['request_overhead_s'] as num?)?.toDouble() ?? 0.5,
        refusalRetryProbe: j['refusal_retry_probe'] as bool? ?? true,
        drainBlockedByUpload: j['drain_blocked_by_upload'] as bool? ?? false,
      );
}

bool _inside(List<Span> spans, double t) => spans.any((s) => s.$1 <= t && t < s.$2);

/// Virtual time shared by every injected clock.
class VirtualClock {
  double seconds;
  VirtualClock(this.seconds);
  DateTime now() => DateTime.fromMillisecondsSinceEpoch((seconds * 1000).round(), isUtc: true);
  void advance(double by) => seconds += max(0, by);
}

class _Chunk {
  final int speech;
  final double start, end;
  final bool copy, holdsEnd;
  _Chunk(this.speech, this.start, this.end, this.copy, this.holdsEnd);
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class Report {
  final List<double?> lagSeconds; // per speech; null = never arrived
  final int requests, refused, accepted, bytesUploaded, passes;
  final double radioSeconds;
  final int peakPendingWals;
  Report(this.lagSeconds, this.requests, this.refused, this.accepted, this.bytesUploaded, this.passes,
      this.radioSeconds, this.peakPendingWals);

  static double? _q(List<double> xs, double p) => xs.isEmpty ? null : xs[min(xs.length - 1, (xs.length * p).floor())];

  Map<String, Object?> toJson() {
    final arrived = lagSeconds.whereType<double>().toList()..sort();
    return {
      'recordings': lagSeconds.length,
      'arrived': arrived.length,
      'late_over_5m': arrived.where((l) => l > 300).length + (lagSeconds.length - arrived.length),
      'lag_p50_min': _q(arrived, .5) == null ? null : _q(arrived, .5)! / 60,
      'lag_p75_min': _q(arrived, .75) == null ? null : _q(arrived, .75)! / 60,
      'lag_p90_min': _q(arrived, .9) == null ? null : _q(arrived, .9)! / 60,
      'requests': requests,
      'refused': refused,
      'accepted': accepted,
      'bytes_uploaded': bytesUploaded,
      'passes': passes,
      'radio_seconds': radioSeconds.round(),
      'peak_pending_wals': peakPendingWals,
      // Per-recording lags in scenario order: numbers only, for private comparison files.
      if (Platform.environment['PHONE_SYNC_PER_RECORDING'] == '1') 'lag_seconds': lagSeconds,
    };
  }

  @override
  String toString() => const JsonEncoder.withIndent('  ').convert(toJson());
}

/// Runs [scenario] against a fresh LocalWalSyncImpl. The caller provides an
/// initialized Flutter test binding, SharedPreferences and WalFileManager
/// rooted at [dir].
Future<Report> runScenario(Scenario scenario, Directory dir, {int seed = 1}) async {
  final vclock = VirtualClock(scenario.start);
  final rng = Random(seed);
  final server = scenario.server;
  final chunks = <String, _Chunk>{};
  final arrival = <int, double>{};
  final ring = <_Chunk>[]; // pendant-side audio not yet on the phone
  final refusedBundles = <String>{};
  var requests = 0, refused = 0, accepted = 0, bytes = 0, passes = 0, peak = 0;
  var radio = 0.0;
  var nextSpeech = 0;
  var fileSeq = 0;
  late LocalWalSyncImpl sync;

  // Seeded backlog: old copies the strict server refuses.
  final seeded = <Wal>[];
  for (var i = 0; i < scenario.seedBacklogWals; i++) {
    final start = scenario.start - 86400 * 3 - i * scenario.walSeconds;
    final name = 'audio_seed_${i}_${start.toInt()}.bin';
    await File('${dir.path}/$name').writeAsBytes(const [1]);
    chunks[name] = _Chunk(-1, start, start + scenario.walSeconds, true, false);
    seeded.add(Wal(
      timerStart: start.toInt(),
      codec: BleAudioCodec.opus,
      seconds: scenario.walSeconds.toInt(),
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: name,
    )
      ..recordingSessionId = 'seed-${i ~/ 30}'
      ..conversationId = 'seed-conv-${i ~/ 30}');
  }

  Future<void> putOnPhone(_Chunk c) async {
    final name = 'audio_h${fileSeq++}_${c.start.toInt()}.bin';
    await File('${dir.path}/$name').writeAsBytes(const [1]);
    chunks[name] = c;
    final wal = Wal(
      timerStart: c.start.toInt(),
      codec: BleAudioCodec.opus,
      seconds: max(1, (c.end - c.start).round()),
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: name,
    )..recordingSessionId = 'rec-${c.speech}';
    if (c.copy) wal.conversationId = 'conv-${c.speech}';
    await sync.addExternalWal(wal, admittedGeneration: sync.sessionGeneration);
  }

  var drainedTo = scenario.start;
  var drainCredit = 0.0;
  var inPass = false;
  // Brings the world (speech, ring drain) up to the current virtual time.
  Future<void> catchUp() async {
    final t = vclock.seconds;
    while (nextSpeech < scenario.speech.length && scenario.speech[nextSpeech].end <= t) {
      final s = scenario.speech[nextSpeech];
      for (var a = s.start; a < s.end; a += scenario.walSeconds) {
        final b = min(s.end, a + scenario.walSeconds);
        final chunk = _Chunk(nextSpeech, a, b, s.copy, b >= s.end);
        if (s.copy && _inside(scenario.appAlive, s.end)) {
          await putOnPhone(chunk); // live copy written while streaming
        } else {
          ring.add(chunk);
        }
      }
      nextSpeech++;
    }
    // Drain oldest first while connected, alive and not stalled.
    if (inPass && scenario.drainBlockedByUpload) return;
    const step = 5.0;
    for (var u = max(drainedTo, t - 7 * 86400); u < t; u += step) {
      if (ring.isEmpty) break;
      if (!_inside(scenario.pendantConnected, u) ||
          !_inside(scenario.appAlive, u) ||
          _inside(scenario.ringStalled, u)) {
        continue;
      }
      drainCredit += step * scenario.drainSpeed;
      while (ring.isNotEmpty && ring.first.end <= u && ring.first.end - ring.first.start <= drainCredit) {
        final c = ring.removeAt(0);
        drainCredit -= c.end - c.start;
        await putOnPhone(c);
      }
    }
    if (ring.isEmpty) drainCredit = 0;
    drainedTo = t;
  }

  Future<UploadFilesResult> uploader(List<File> files,
      {onUploadProgress,
      conversationId,
      captureEvidence,
      recordingSessionId,
      audioStartSeconds,
      audioEndSeconds,
      claimLiveCapture = false,
      geolocation}) async {
    requests++;
    final names = [for (final f in files) f.uri.pathSegments.last]..sort();
    final cs = [for (final n in names) chunks[n]];
    final audio = cs.fold<double>(0, (a, c) => a + (c == null ? 0 : c.end - c.start));
    // A bundle the server already refused retries as a body-free probe
    // (X-Omi-Wal-Retry); only a first attempt carries the audio.
    final probe = scenario.refusalRetryProbe && refusedBundles.contains(names.join('|'));
    final took = scenario.requestOverheadSeconds + (probe ? 0 : scenario.uploadSecondsPerAudioMinute * audio / 60);
    vclock.advance(took);
    radio += took;
    if (!probe) bytes += (audio * 2000).round(); // ~16 kbit/s Opus
    final now = vclock.seconds;
    final copies = cs.where((c) => c != null && c.copy).cast<_Chunk>().toList();
    if (copies.isNotEmpty) {
      final closed = copies.every((c) => now >= c.end + server.recordCloseSeconds);
      final covered = switch (server.arm) {
        'settle' =>
          closed && copies.every((c) => ((c.start * 7919).floor() % 1000) / 1000 < server.settleCoverFraction),
        _ => closed && rng.nextDouble() < server.strictCoverProbability,
      };
      if (!covered && server.arm == 'settle' && closed) {
        // Phase 2: an uncovered copy of a closed record is held server-side
        // (202 processing); the phone keeps polling but stops re-uploading.
        accepted++;
        await catchUp();
        return UploadFilesResult.queued('held-$requests');
      }
      if (!covered) {
        refused++;
        refusedBundles.add(names.join('|'));
        await catchUp();
        throw SyncUploadHttpException(503, 'Recording custody is pending',
            reasonCode: recordCapturePending, recordingWaitSeconds: server.waitSeconds);
      }
      accepted++;
      for (final c in cs) {
        if (c != null && c.holdsEnd && c.speech >= 0) arrival.putIfAbsent(c.speech, () => now);
      }
      await catchUp();
      return UploadFilesResult.done(SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []));
    }
    accepted++;
    for (final c in cs) {
      if (c != null && c.holdsEnd && c.speech >= 0) arrival.putIfAbsent(c.speech, () => now + server.sttDelaySeconds);
    }
    await catchUp();
    return UploadFilesResult.queued('job-$requests');
  }

  await withClock(Clock(vclock.now), () async {
    SyncRateLimiter.instance.clear();
    sync = LocalWalSyncImpl(
      _Listener(),
      now: vclock.now,
      sleep: (d) async => vclock.advance(d.inMilliseconds / 1000),
      uploadGate: SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        uploader: uploader,
        fairUseStatusLoader: () async => {'stage': 'none'},
        clock: vclock.now,
      ),
    );
    sync.testWals = [...seeded];
    while (vclock.seconds < scenario.end) {
      await catchUp();
      if (_inside(scenario.appAlive, vclock.seconds)) {
        final pending = sync.testWals.where((w) => w.status == WalStatus.miss || w.status == WalStatus.uploadRejected);
        peak = max(peak, pending.length);
        vclock.advance(scenario.preambleSecondsPerWal * sync.testWals.length);
        passes++;
        inPass = true;
        await sync.syncAll();
        inPass = false;
      }
      final next = vclock.seconds + scenario.tickSeconds;
      // Skip dead time quickly: jump to the next alive instant.
      var t = next;
      while (t < scenario.end && !_inside(scenario.appAlive, t)) {
        t += scenario.tickSeconds;
      }
      vclock.seconds = max(vclock.seconds, t);
    }
  });

  if (Platform.environment['PHONE_SYNC_DEBUG'] == '1') {
    for (final w in sync.testWals) {
      final c = chunks[w.filePath];
      // ignore: avoid_print
      print(
          'wal speech=${c?.speech} copy=${c?.copy} status=${w.status} retry=${w.retryCount} job=${w.jobId != null} rej=${w.uploadRejectionReason}');
    }
    // ignore: avoid_print
    print('ring=${ring.length} requests=$requests refused=$refused accepted=$accepted passes=$passes');
  }
  final lags = [
    for (var i = 0; i < scenario.speech.length; i++)
      arrival[i] == null ? null : max(0.0, arrival[i]! - scenario.speech[i].end)
  ];
  return Report(lags, requests, refused, accepted, bytes, passes, radio, peak);
}
