// A phone that uploads to the real API over loopback (backend/testing/phone_upload_stack).
// The upload state machine, HTTP client, persisted waits and WAL index are the app's own code.
// The clock is the machine's: the stack loads a shim that moves DateTime.now, Python and Redis together.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import 'invariants.dart';

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'http://127.0.0.1:1/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _NoTimer implements Timer {
  @override
  void cancel() {}
  @override
  bool get isActive => false;
  @override
  int get tick => 0;
}

int get nowSeconds => DateTime.now().millisecondsSinceEpoch ~/ 1000;

/// One request as the server saw it.
class Seen {
  Seen(this.row);
  final Map<String, dynamic> row;
  int? get status => row['status'] as int?;
  String? get code => row['code'] as String?;
  bool get injected => row['injected'] == true;
  List<String> get files => (row['files'] as List).cast<String>();
  bool get isUpload => row['method'] == 'POST' && row['path'] == '/v2/sync-local-files';
  @override
  String toString() =>
      '${row['method']} ${row['path']} $status $code ${row['headers'] ?? ''}${injected ? '(injected)' : ''}';
}

/// The API process and the shared clock.
class RealServer {
  RealServer._(this.url, this._token, this._clock);

  static RealServer? fromEnvironment() {
    final env = Platform.environment;
    final url = env['OMI_PHONE_STACK_URL'];
    if (url == null) return null;
    return RealServer._(url, env['OMI_PHONE_STACK_TOKEN']!, File(env['OMI_CLOCK_OFFSET_FILE']!));
  }

  final String url;
  final String _token;
  final File _clock;
  final HttpClient _client = HttpClient();

  /// What the server has said about the audio it was sent.
  var audit = CustodyAudit();

  /// The last answer to each uploaded file, by name.
  final answered = <String, String>{};

  /// Moves every process at once. Must not truncate: the processes have the file mapped.
  void advance(Duration by) {
    final before = ByteData.sublistView(_clock.readAsBytesSync()).getInt64(0, Endian.little);
    final next = ByteData(8)..setInt64(0, before + by.inMicroseconds * 1000, Endian.little);
    final file = _clock.openSync(mode: FileMode.append);
    try {
      file.setPositionSync(0);
      file.writeFromSync(next.buffer.asUint8List());
    } finally {
      file.closeSync();
    }
  }

  Future<dynamic> control(String op, [Map<String, Object?> args = const {}]) async {
    final request = await _client.postUrl(Uri.parse('$url/__phone/$op'));
    request.headers
      ..set('X-Omi-Sync-Stack-Control', _token)
      ..contentType = ContentType.json;
    request.write(jsonEncode(args));
    final response = await request.close();
    final body = await utf8.decodeStream(response);
    if (response.statusCode != 200) throw StateError('control $op: ${response.statusCode} $body');
    return (jsonDecode(body) as Map)['result'];
  }

  Future<List<Seen>> log() async {
    final rows = [for (final row in await control('log') as List) (row as Map).cast<String, dynamic>()];
    rows.forEach(audit.heard);
    final seen = rows.map(Seen.new).toList();
    for (final upload in seen.where((s) => s.isUpload)) {
      for (final file in upload.files) {
        answered[file] = '${upload.status} ${upload.code}';
      }
    }
    return seen;
  }

  /// Every upload is answered in front of the app. [answer] null removes it.
  Future<void> edge(Map<String, Object?>? answer) => control('edge', answer ?? const {});

  Future<void> conversation(String uid, String id, int start, int end, [Map<String, Object?> fields = const {}]) =>
      control('conversation', {'uid': uid, 'conversation_id': id, 'start': start, 'end': end, 'fields': fields});
}

/// One app install: its files, preferences and WAL index survive [boot].
class Phone {
  Phone(this.server, this.dir, this.uid);

  final RealServer server;
  final Directory dir;
  final String uid;
  final _files = <String, File>{};
  late LocalWalSyncImpl sync;
  late RecordingWaitDeferrals waits;
  int _seq = 0;
  int _requests = 0;
  int? _limit;

  static Uint8List? _speech;
  static bool _configured = false;

  Future<void> install({String deviceIdHash = '01234567'}) async {
    if (!_configured) Env.init(_Env());
    _configured = true;
    PlatformManager.initializeForLocalHarness(deviceIdHash: deviceIdHash);
    HttpOverrides.global = null;
    SharedPreferencesUtil().uid = uid;
    await server.control('user', {'uid': uid});
    await boot();
  }

  /// A cold start: only what the app persists comes back.
  Future<void> boot({String? as}) async {
    if (as != null) SharedPreferencesUtil().uid = as;
    final owner = SharedPreferencesUtil().uid;
    Env.overrideApiBaseUrl('${server.url}/u/$owner/');
    // A new process forgets the in-memory cooldown and keeps the persisted fair-use one.
    final until = SharedPreferencesUtil().getInt('syncRateLimitedUntilMs');
    final reason = SharedPreferencesUtil().getString('syncRateLimitedReason');
    SyncRateLimiter.instance.clear();
    if (reason == RateLimitReason.fairUse.name) {
      SharedPreferencesUtil().saveInt('syncRateLimitedUntilMs', until);
      SharedPreferencesUtil().saveString('syncRateLimitedReason', reason);
    }
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    late final LocalWalSyncImpl next;
    Future<UploadFilesResult> upload(List<File> files,
        {onUploadProgress,
        conversationId,
        captureEvidence,
        recordingSessionId,
        audioStartSeconds,
        audioEndSeconds,
        claimLiveCapture = false,
        geolocation}) async {
      _requests++;
      try {
        return await uploadLocalFilesV2(files,
            onUploadProgress: onUploadProgress,
            conversationId: conversationId,
            captureEvidence: captureEvidence,
            recordingSessionId: recordingSessionId,
            audioStartSeconds: audioStartSeconds,
            audioEndSeconds: audioEndSeconds,
            claimLiveCapture: claimLiveCapture,
            geolocation: geolocation);
      } finally {
        final limit = _limit;
        if (limit != null && _requests >= limit) next.cancelSync();
      }
    }

    waits = RecordingWaitDeferrals(DateTime.now, persist: true);
    final gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      uploader: upload,
      fairUseStatusLoader: getFairUseStatus,
      recordingWaits: waits,
    );
    next = LocalWalSyncImpl(
      _Listener(),
      jobPoller: SyncJobPoller.instance
        ..resetForTesting()
        ..persistMissingWith(PreferencesSyncJobMissingStore()),
      sleep: (d) async => server.advance(d),
      periodic: (_, __) => _NoTimer(),
      freeDiskBytes: () async => 1 << 40,
      uploadGate: gate,
    );
    sync = next;
    sync.start();
    await sync.walReady;
    // What main, SyncProvider and UserProvider do once per cold start, before the first pass.
    await gate.reconcileFairUseStatus();
    await sync.resetExhaustedAutoRetries();
    // The app's own getter needs a Firebase session, so read its route directly.
    final setting =
        await makeApiCall(url: '${Env.apiBaseUrl}v1/users/private-cloud-sync', headers: {}, method: 'GET', body: '');
    if (setting?.statusCode == 200) {
      waits.confirmAccountSync(owner, (jsonDecode(setting!.body) as Map)['private_cloud_sync_enabled'] == true);
    }
    await sync.testWalIoQuiescent;
  }

  /// What sign-out does to the ledger and preferences, in the app's order.
  Future<void> signOut() async {
    sync.clearUserData();
    SyncRateLimiter.instance.clear();
    await SharedPreferencesUtil().clear();
    await sync.testWalIoQuiescent;
  }

  /// No network: the socket refuses. [boot] undoes it.
  void offline() => Env.overrideApiBaseUrl('http://127.0.0.1:1/');

  /// Writes one finished file, [seconds] of synthetic speech that ended about [endedAgo] ago.
  /// Files are named by start second, so each call moves back by one file length.
  Future<Wal> record({
    Duration endedAgo = Duration.zero,
    int seconds = 4,
    String? conversationId,
    String? session,
  }) async {
    final speech = _speech ??= _fixture();
    final pcm = Uint8List(seconds * 32000);
    for (var at = 0; at < pcm.length; at += speech.length) {
      pcm.setRange(at, (at + speech.length).clamp(0, pcm.length), speech);
    }
    ByteData.sublistView(pcm).setUint32(0, ++_seq, Endian.little); // No two files share content.
    final wal = Wal(
      timerStart: nowSeconds - endedAgo.inSeconds - seconds * _seq,
      codec: BleAudioCodec.pcm16,
      seconds: seconds,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      conversationId: conversationId,
      recordingSessionId: session ?? 'session-$uid-$_seq',
    );
    wal.filePath = wal.getFileName();
    final out = BytesBuilder();
    for (var at = 0; at < pcm.length; at += 3200) {
      out.add((ByteData(4)..setUint32(0, 3200, Endian.little)).buffer.asUint8List());
      out.add(Uint8List.sublistView(pcm, at, at + 3200));
    }
    await File('${dir.path}/${wal.filePath}').writeAsBytes(out.takeBytes(), flush: true);
    _files[wal.filePath!] = File('${dir.path}/${wal.filePath}');
    server.audit.look(_files.values);
    await sync.addExternalWal(wal, admittedGeneration: sync.sessionGeneration);
    return wal;
  }

  /// One foreground sync pass. The app is suspended after [maxRequests] uploads.
  Future<List<Seen>> pass({int? maxRequests}) async {
    await server.log();
    _requests = 0;
    _limit = maxRequests;
    server.audit.look(_files.values);
    await sync.reconcileUploadedWals();
    await sync.syncAll();
    _limit = null;
    return server.log();
  }

  /// The row for [name] after a restart may be a new object, so look it up by file.
  Wal row(Wal wal) => sync.testWals.firstWhere((w) => w.filePath == wal.filePath);

  /// The app will never send this file again by itself.
  bool parked(Wal wal) => waits.isParked(RecordingWaitDeferrals.key(filePath: wal.filePath));

  bool hasAudio(Wal wal) => File('${dir.path}/${wal.filePath}').existsSync();

  /// The phone lost this file outside the app.
  void loseFile(Wal wal) {
    final file = _files.remove(wal.filePath)!..deleteSync();
    server.audit.forget(file);
  }

  /// Why [wal] neither arrived nor asks the person for anything, or null.
  String? stuck(Wal wal) {
    final w = row(wal);
    final why = stuckReason(w, parked: parked(wal), kept: sync.keptForAllowanceWals.contains(w));
    return why == null ? null : '$why last=${server.answered[wal.filePath!.split('/').last]}';
  }

  /// Audio the app deleted without proof. Reads the last answers first.
  Future<List<String>> lostAudio() async {
    await server.log();
    return server.audit.deletedWithoutProof();
  }

  static Uint8List _fixture() {
    final wav = File('../backend/scripts/fixtures/parakeet_route_synthetic.wav').readAsBytesSync();
    final data = latin1.decode(wav).indexOf('data');
    return Uint8List.fromList(wav.sublist(data + 8, data + 8 + 4 * 32000));
  }
}
