import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import '../support/on_device_fakes.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// A server for from-segments and the read-back, scripted per client_session_id.
class _Server {
  final posts = <Map<String, dynamic>>[];
  final reads = <String>[];
  http.Response? Function(String session)? onPost;
  http.Response? Function(String id)? onRead;

  List<Object?> get sessions => [for (final post in posts) post['client_session_id']];

  Future<http.Response> send(dynamic request) async {
    if (request.method == 'POST') {
      final body = jsonDecode(request.body as String) as Map<String, dynamic>;
      posts.add(body);
      final session = body['client_session_id'] as String;
      return onPost?.call(session) ?? http.Response(jsonEncode({'id': 'cloud-$session', 'status': 'completed'}), 200);
    }
    final id = Uri.parse(request.url as String).pathSegments.last;
    reads.add(id);
    return onRead?.call(id) ??
        http.Response(
            jsonEncode(
                ServerConversation(id: id, createdAt: DateTime.utc(2026), structured: Structured('t', 'o')).toJson()),
            200);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;
  late _Server server;
  late DateTime clock;
  late List<int> decodes;
  late List<String> published;
  late List<Object?> outcomes;
  late List<String> cancelled;
  late int segmentsPerRecording;
  final disposals = <void Function()>[];

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('omi-queue-isolation-test-');
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.onDeviceWhisper));
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => directory.path);
    server = _Server();
    clock = DateTime.utc(2026, 12, 23, 12);
    decodes = [];
    published = [];
    outcomes = [];
    cancelled = [];
    segmentsPerRecording = 1;
  });
  tearDown(() async {
    for (final dispose in disposals) {
      dispose();
    }
    disposals.clear();
    AnalyticsManager.resetForTesting();
    OnDeviceRunnerGate.debugReset();
    SyncJobPoller.instance.resetForTesting();
    await directory.delete(recursive: true);
  });

  /// A one-second drained recording; every frame is filled with [marker] to identify its decode.
  Wal recording(int marker, int timerStart, {int seconds = 1}) {
    final builder = BytesBuilder();
    for (var i = 0; i < 100; i++) {
      builder.add((ByteData(4)..setUint32(0, 320, Endian.little)).buffer.asUint8List());
      builder.add(Uint8List(320)..fillRange(0, 320, marker));
    }
    File('${directory.path}/r$marker.bin').writeAsBytesSync(builder.takeBytes());
    return Wal(
        timerStart: timerStart,
        codec: BleAudioCodec.pcm16,
        seconds: seconds,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        filePath: 'r$marker.bin',
        device: 'omi',
        originalStorage: WalStorage.sdcard,
        onDeviceOnly: true,
        capturedOnDeviceOnly: true);
  }

  (LocalWalSyncImpl, OnDeviceRunner) start(List<Wal> wals, {Future<void> Function(List<Wal>)? persist}) {
    final sync = LocalWalSyncImpl(_Listener(), persistWals: persist ?? (_) async {}, serverCancel: (job) async {
      cancelled.add(job);
      return const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
    })
      ..testWals = wals;
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
      ..debugActivate(settings: const OnDeviceSettings(enabled: false));
    final runner = OnDeviceRunner(
        sync: sync,
        controller: controller,
        publish: (row) => published.add(row.id),
        cloudBaseUrl: 'http://127.0.0.1:1/',
        emitUsage: (event) {
          if (event.wireName == 'On Device Queue Outcome') outcomes.add(event.properties['result']);
        },
        transcribeChunk: (wav, _) async {
          decodes.add(wav.last);
          return OnDeviceBatchResult(engine: 'synthetic', text: 'word', words: [
            for (var i = 0; i < segmentsPerRecording * 30; i++) OnDeviceWord('word', i / 100000, (i + 1) / 100000),
          ]);
        },
        send: server.send)
      ..now = () => clock;
    disposals.add(() {
      runner.dispose();
      controller.dispose();
    });
    return (sync, runner);
  }

  /// The same rows after the app restarts: only what the index persists survives.
  List<Wal> reload(List<Wal> wals) =>
      [for (final wal in wals) Wal.fromJson(jsonDecode(jsonEncode(wal.toJson())) as Map<String, dynamic>)];

  final gone = http.Response('{}', 404);

  test('a newer upload that cannot be read back lets the older one finish and is decoded once', () async {
    final older = recording(1, 1700000000), newer = recording(2, 1700010000);
    server.onRead = (id) => id.contains(newer.id) ? gone : null;
    final (_, runner) = start([older, newer]);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);

    expect(published, ['cloud-ondevice-${older.id}']);
    expect(older.status, WalStatus.synced);
    expect(older.onDeviceTranscript, isNull, reason: 'the accepted conversation replaces the saved transcript');
    expect(newer.processing, WalProcessing.phoneDrain, reason: 'its audio is still waiting on the phone');
    expect(File('${directory.path}/r2.bin').existsSync(), isTrue);
    expect(decodes, [2, 1]);
    expect(server.sessions, ['ondevice-${newer.id}', 'ondevice-${older.id}'], reason: 'the refused one waits');
    expect(outcomes, ['waiting_not_found']);

    // After a restart and the wait, the saved transcript is sent again without decoding.
    server.onRead = null;
    final restored = reload([newer]);
    final (_, second) = start(restored);
    await second.run(transcribeNow: true);
    expect(decodes, [2, 1]);
    expect(server.posts.last['transcript_segments'], server.posts.first['transcript_segments']);
    expect(restored.single.status, WalStatus.synced);
    expect(outcomes, ['waiting_not_found', 'transcript_reused']);
  });

  test('the switch restores the old queue: the failure ends each run and is decoded again', () async {
    await SharedPreferencesUtil().saveBool(OnDeviceQueueGate.killSwitchFlag, true);
    final older = recording(1, 1700000000), newer = recording(2, 1700010000);
    server.onRead = (id) => gone;
    final (_, runner) = start([older, newer]);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);
    expect(runner.lastError, 'StateError');
    expect(decodes, [2, 2]);
    expect(older.status, WalStatus.miss);
    expect(newer.onDeviceTranscript, isNull);
    expect(outcomes, isEmpty);
  });

  test('a conversation deleted elsewhere is finished, never recreated, and its audio stays', () async {
    final older = recording(1, 1700000000), deleted = recording(2, 1700010000)..reclaimedServerJobId = 'job';
    server.onPost = (session) => session.contains(deleted.id)
        ? http.Response(jsonEncode({'id': 'cloud-x', 'status': 'deleted', 'discarded': true}), 200)
        : null;
    final (sync, runner) = start([older, deleted]);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);

    expect(server.sessions, ['ondevice-${deleted.id}', 'ondevice-${older.id}']);
    expect(server.reads, ['cloud-ondevice-${older.id}'], reason: 'a deleted conversation is not fetched');
    expect(published, ['cloud-ondevice-${older.id}']);
    expect(outcomes, ['deleted_settled']);
    expect(File('${directory.path}/r2.bin').existsSync(), isTrue, reason: 'finishing never deletes audio');

    final settled = reload([deleted]).single;
    expect(settled.processing, WalProcessing.settled);
    expect(settled.onDeviceTranscript, isNull);
    expect(settled.onDeviceConversation, isNull);
    expect(cancelled, ['job'], reason: 'audio the server held cannot bring it back either');
    expect(settled.syncedAt, greaterThan(0));
    expect(LocalAudioRetention.deletable(settled), isFalse, reason: 'the server never confirmed this audio');
    expect(isAutoUploadEligible(settled), isFalse);
    expect(await sync.releaseDrainedDeviceAudioForUpload(), 0);
  });

  test('a rejected transcript waits alone', () async {
    final older = recording(1, 1700000000), newer = recording(2, 1700010000);
    server.onPost = (session) => session.contains(newer.id) ? http.Response('{}', 422) : null;
    final (_, runner) = start([older, newer]);
    await runner.run(transcribeNow: true);
    expect(published, ['cloud-ondevice-${older.id}']);
    expect(outcomes, ['waiting_unprocessable']);
    clock = clock.add(const Duration(minutes: 31));
    await runner.run(transcribeNow: true);
    expect(server.posts, hasLength(3), reason: 'it is tried again after its wait');
    expect(decodes, [2, 1]);
  });

  test('a server error ends the run, honours Retry-After and keeps the transcript', () async {
    final older = recording(1, 1700000000), newer = recording(2, 1700010000);
    server.onPost = (_) => http.Response('{}', 503, headers: {'retry-after': '600'});
    final (_, runner) = start([older, newer]);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);
    expect(server.posts, hasLength(1));
    server.onPost = null;
    clock = clock.add(const Duration(minutes: 11));
    await runner.run(transcribeNow: true);
    expect(published, ['cloud-ondevice-${newer.id}', 'cloud-ondevice-${older.id}']);
    expect(decodes, [2, 1]);
  });

  test('a server error without Retry-After ends the run as before', () async {
    final older = recording(1, 1700000000), newer = recording(2, 1700010000);
    server.onPost = (_) => http.Response('{}', 500);
    final (_, runner) = start([older, newer]);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);
    expect(server.sessions, ['ondevice-${newer.id}', 'ondevice-${newer.id}']);
    expect(decodes, [2]);
  });

  test('a group over 500 segments splits between recordings, each timed from its own start', () async {
    segmentsPerRecording = 300;
    final first = recording(1, 1700000000), second = recording(2, 1700000060);
    final (_, runner) = start([first, second]);
    await runner.run(transcribeNow: true);
    expect(server.sessions, ['ondevice-${first.id}', 'ondevice-${second.id}']);
    for (final post in server.posts) {
      final segments = post['transcript_segments'] as List;
      expect(segments, hasLength(300));
      expect(segments.first['start'], 0);
    }
    expect([first.status, second.status], everyElement(WalStatus.synced));
  });

  test('a split group whose halves are both refused waits instead of posting every run', () async {
    segmentsPerRecording = 300;
    final (_, runner) = start([recording(1, 1700000000), recording(2, 1700000060)]);
    server.onPost = (_) => http.Response('{}', 422);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);
    expect(server.posts, hasLength(2));
    clock = clock.add(const Duration(minutes: 31));
    await runner.run(transcribeNow: true);
    expect(server.posts, hasLength(4));
    expect(decodes, [1, 2]);
  });

  test('new audio next to a refused recording uploads alone and does not end its wait', () async {
    final refused = recording(1, 1700000000);
    server.onPost = (session) => session.contains(refused.id) ? http.Response('{}', 422) : null;
    final (sync, runner) = start([refused]);
    await runner.run(transcribeNow: true);
    final next = recording(2, 1700000060);
    sync.testWals = [refused, next];
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);
    expect(server.sessions, ['ondevice-${refused.id}', 'ondevice-${next.id}']);
    expect(published, ['cloud-ondevice-${next.id}']);
    expect(refused.processing, WalProcessing.phoneDrain);
  });

  test('sign-out removes the saved words and keeps the audio and the accepted id', () async {
    final accepted = recording(1, 1700000000), waiting = recording(2, 1700010000);
    server.onPost = (session) => session.contains(waiting.id) ? http.Response('{}', 422) : null;
    server.onRead = (_) => gone;
    var saves = 0;
    final (sync, runner) = start([accepted, waiting], persist: (_) async => saves++);
    await runner.run(transcribeNow: true);
    expect(waiting.onDeviceTranscript, isNotNull);
    final savedBefore = saves;
    sync.clearUserData();
    await pumpEventQueue();
    expect(saves, greaterThan(savedBefore), reason: 'the index on disk must lose the words too');
    expect(waiting.toJson()['on_device_transcript'], {'session': 'ondevice-${waiting.id}'});
    expect(accepted.toJson()['on_device_transcript'], {'session': 'ondevice-${accepted.id}'});
    expect(File('${directory.path}/r2.bin').existsSync(), isTrue);

    server.onRead = null;
    final (_, second) = start(reload([accepted]));
    await second.run(transcribeNow: true);
    expect(server.sessions.last, 'ondevice-${accepted.id}');
    expect(decodes, [2, 1, 1]);
  });

  test('one recording over 500 segments keeps its audio and waits while its neighbours finish', () async {
    segmentsPerRecording = 501;
    final long = recording(1, 1700000000);
    final (sync, runner) = start([long]);
    await runner.run(transcribeNow: true);
    expect(server.posts, isEmpty);
    expect(outcomes, ['waiting_too_long']);
    expect(long.processing, WalProcessing.phoneDrain);
    segmentsPerRecording = 1;
    final next = recording(2, 1700000060);
    sync.testWals = [long, next];
    await runner.run(transcribeNow: true);
    expect(server.sessions, ['ondevice-${next.id}']);
    expect(decodes, [1, 2]);
  });

  test('audio drained after an accepted upload never changes that conversation id', () async {
    final first = recording(1, 1700000000);
    server.onRead = (_) => http.Response('{}', 500);
    final (sync, runner) = start([first]);
    await runner.run(transcribeNow: true);
    final next = recording(2, 1700000060);
    sync.testWals = [first, next];
    server.onRead = null;
    await runner.run(transcribeNow: true);
    expect(server.sessions, ['ondevice-${first.id}', 'ondevice-${next.id}', 'ondevice-${first.id}']);
  });

  test('a failed transcript save does not stop the upload', () async {
    var saves = 0;
    final wal = recording(1, 1700000000);
    final (_, runner) = start([wal], persist: (_) async {
      if (saves++ == 0) throw const FileSystemException('full');
    });
    await runner.run(transcribeNow: true);
    expect(published, ['cloud-ondevice-${wal.id}']);
    expect(outcomes, ['transcript_not_saved']);
  });

  test('a transcript made for another language is decoded again; a release to the cloud drops it', () async {
    final wal = recording(1, 1700000000);
    server.onPost = (_) => http.Response('{}', 500);
    final (sync, runner) = start([wal]);
    await runner.run(transcribeNow: true);
    expect(wal.onDeviceTranscript, isNotNull);
    SharedPreferencesUtil().userPrimaryLanguage = 'de';
    await runner.run(transcribeNow: true);
    expect(decodes, [1, 1]);
    OwnProviderHold.approve([wal]);
    expect(await sync.releaseDrainedDeviceAudioForUpload(), 1);
    expect(wal.onDeviceTranscript, isNull);
  });
}
