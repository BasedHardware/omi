import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/custom_stt_backlog/custom_stt_backlog_protocol.dart';
import 'package:omi/services/custom_stt_backlog/custom_stt_backlog_runner.dart';
import 'package:omi/services/on_device/on_device_segment_upload.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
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

/// Drained pendant audio as `persistDeviceChunk(phoneOnly: true)` stamps it.
Wal drained(String file, int timerStart, {int seconds = 1}) => Wal(
    timerStart: timerStart,
    codec: BleAudioCodec.pcm16,
    seconds: seconds,
    status: WalStatus.miss,
    storage: WalStorage.disk,
    filePath: file,
    device: 'omi',
    originalStorage: WalStorage.sdcard,
    onDeviceOnly: true,
    capturedOnDeviceOnly: true);

/// A synthetic STT server: records what the app sent; on CloseStream it answers with one segment
/// and `Done` (or whatever [onClose] does instead).
class FakeServer implements BacklogSocket {
  FakeServer({this.answerDoneAtOnce = false, this.closeWithoutDone = false, this.segments});
  final bool answerDoneAtOnce;
  final bool closeWithoutDone;

  /// What the Results message carries; one well-formed segment by default.
  final List<Object?>? segments;
  final _out = StreamController<String>();
  final bytes = BytesBuilder();
  final texts = <String>[];
  Uri? url;
  Map<String, String>? headers;
  bool closed = false;

  String get recordingId => url!.queryParameters['recording_id']!;

  void _done({required bool duplicate, int segments = 1}) => _out.add(jsonEncode({
        'type': 'Done',
        'recording_id': recordingId,
        'segments': segments,
        'audio_seconds': 1.0,
        'duplicate': duplicate
      }));

  void opened() {
    if (answerDoneAtOnce) {
      scheduleMicrotask(() {
        _done(duplicate: true);
        _out.close();
      });
    }
  }

  @override
  Stream<String> get messages => _out.stream;
  @override
  void addBytes(Uint8List data) => bytes.add(data);
  @override
  void addText(String text) {
    texts.add(text);
    if (jsonDecode(text)['type'] != 'CloseStream' || _out.isClosed) return;
    if (closeWithoutDone) {
      _out.close();
      return;
    }
    _out.add(jsonEncode({
      'type': 'Results',
      'segments': segments ??
          [
            {'text': 'A synthetic sentence.', 'speaker': 'SPEAKER_00', 'start': 0.2, 'end': 0.9}
          ]
    }));
    _done(duplicate: false);
    _out.close();
  }

  @override
  Future<void> close() async {
    closed = true;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('omi-custom-stt-backlog-test-');
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => directory.path);
  });
  tearDown(() async {
    AnalyticsManager.resetForTesting();
    OnDeviceRunnerGate.debugReset();
    DrainedAudioCustody.debugReset();
    SyncJobPoller.instance.resetForTesting();
    await directory.delete(recursive: true);
  });

  /// One second of silent PCM16 frames in the WAL's framed format.
  void recording(String name) {
    final builder = BytesBuilder();
    for (var i = 0; i < 100; i++) {
      builder.add((ByteData(4)..setUint32(0, 320, Endian.little)).buffer.asUint8List());
      builder.add(Uint8List(320));
    }
    File('${directory.path}/$name').writeAsBytesSync(builder.takeBytes());
  }

  Future<void> selectOwnServer({bool route = true}) async {
    await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(
      provider: SttProvider.customLive,
      url: 'wss://stt.example.invalid/stream',
      headers: {'Authorization': 'Bearer synthetic-token'},
      params: {'language': 'en'},
    ));
    SharedPreferencesUtil().savedRecordingsToCustomStt = route;
  }

  CustomSttBacklogRunner runnerFor(
    LocalWalSyncImpl sync,
    List<FakeServer> servers, {
    FakeServer Function()? server,
    List<ServerConversation>? published,
    ApiSend? send,
  }) =>
      CustomSttBacklogRunner(
        sync: sync,
        publish: (row) => published?.add(row),
        realTimeFactor: 0,
        confirmTimeout: const Duration(seconds: 2),
        send: send,
        cloudBaseUrl: 'http://127.0.0.1:1/',
        connect: (url, headers) async {
          final s = (server ?? FakeServer.new)()
            ..url = url
            ..headers = headers;
          servers.add(s);
          s.opened();
          return s;
        },
      );

  group('when the route applies', () {
    test('only with a live custom provider, the setting on, and not on-device STT', () async {
      expect(SharedPreferencesUtil().customSttBacklogActive, isFalse);
      await selectOwnServer(route: false);
      expect(SharedPreferencesUtil().customSttBacklogActive, isFalse, reason: 'setting off');
      SharedPreferencesUtil().savedRecordingsToCustomStt = true;
      expect(SharedPreferencesUtil().customSttBacklogActive, isTrue);
      await SharedPreferencesUtil()
          .saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.custom, url: 'https://x.invalid'));
      expect(SharedPreferencesUtil().customSttBacklogActive, isFalse, reason: 'not a live provider');
      await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.onDeviceWhisper));
      expect(SharedPreferencesUtil().customSttBacklogActive, isFalse, reason: 'on-device STT has its own lane');
    });

    test('never for Deepgram or Gemini Live: they are live but never confirm a recording', () async {
      for (final provider in [SttProvider.deepgramLive, SttProvider.geminiLive]) {
        await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig(provider: provider, apiKey: 'synthetic-key'));
        SharedPreferencesUtil().savedRecordingsToCustomStt = true;
        expect(SharedPreferencesUtil().customSttConfig.isLive, isTrue, reason: provider.name);
        expect(SharedPreferencesUtil().customSttBacklogAvailable, isFalse, reason: provider.name);
        expect(SharedPreferencesUtil().customSttBacklogActive, isFalse, reason: provider.name);
        expect(DrainedAudioCustody.phoneOnlyAtPersist(), isFalse, reason: provider.name);
      }
    });

    test('drained pendant audio is kept off the cloud only while the route applies', () async {
      await selectOwnServer(route: false);
      expect(DrainedAudioCustody.phoneOnlyAtPersist(), isFalse);
      SharedPreferencesUtil().savedRecordingsToCustomStt = true;
      expect(DrainedAudioCustody.phoneOnlyAtPersist(), isTrue);
      // A confirmed manual cloud Sync still wins for its window.
      DrainedAudioCustody.confirmCloudSync();
      expect(DrainedAudioCustody.phoneOnlyAtPersist(), isFalse);
    });
  });

  test('with the route off nothing is sent', () async {
    await selectOwnServer(route: false);
    recording('a.bin');
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [drained('a.bin', 1765000000)];
    final servers = <FakeServer>[];
    await runnerFor(sync, servers).run();
    expect(servers, isEmpty);
  });

  test('a drained recording is streamed with its real time and committed after Done', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final servers = <FakeServer>[];
    final published = <ServerConversation>[];
    await runnerFor(sync, servers, published: published).run();

    final server = servers.single;
    expect(server.url!.host, 'stt.example.invalid');
    expect(server.url!.queryParameters['language'], 'en', reason: 'the live provider params are kept');
    expect(server.url!.queryParameters['source'], 'offline');
    expect(server.url!.queryParameters['recorded_at'], '2025-12-06T05:46:40.000Z');
    expect(server.recordingId, matches(RegExp(r'^[A-Za-z0-9_-]{8,128}$')));
    expect(server.headers!['Authorization'], 'Bearer synthetic-token');
    expect(server.bytes.length, 32000, reason: 'one second of 16 kHz PCM16');
    expect(server.texts.map((t) => jsonDecode(t)['type']), ['CloseStream']);
    expect(server.closed, isTrue);

    expect(wal.onDeviceConversation, isNotNull);
    final row = ServerConversation.fromJson(wal.onDeviceConversation!);
    expect(row.transcriptSegments.single.text, 'A synthetic sentence.');
    expect(row.startedAt!.isAtSameMomentAs(DateTime.utc(2025, 12, 6, 5, 46, 40)), isTrue);
    expect(wal.status, WalStatus.miss, reason: 'audio stays on the phone: nothing reached Omi');
    expect(published.single.id, row.id);
  });

  test('distinct recordings never share an id, even with an unknown device clock', () {
    final a = backlogRecordingId([drained('a.bin', 0)]);
    final b = backlogRecordingId([drained('b.bin', 0)]);
    expect(a, isNot(b));
    expect(a, matches(RegExp(r'^[A-Za-z0-9_-]{8,128}$')));
    expect(backlogRecordingId([drained('a.bin', 0), drained('b.bin', 0)]), isNot(a));
  });

  test('the conversation is phone-only to the app, and deleting it removes its audio', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final runner = runnerFor(sync, []);
    final controller = OnDeviceTranscriptionController.instance;
    final previous = controller.deleteLocalConversation;
    controller.deleteLocalConversation = null;
    addTearDown(() => controller.deleteLocalConversation = previous);
    await runner.run();
    final id = wal.onDeviceConversation!['id'] as String;
    expect(id, startsWith('ondevice-'), reason: 'the prefix every phone-only check in the app uses');
    // Without the on-device runner, this runner provides the conversation list's delete.
    expect(controller.deleteLocalConversation, isNotNull);
    expect(await controller.deleteLocalConversation!(id), isTrue);
    expect(sync.testWals, isNot(contains(wal)));
    runner.dispose();
    expect(controller.deleteLocalConversation, isNull);
  });

  test('a malformed segment time does not break the run', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    await runnerFor(sync, [],
        server: () => FakeServer(segments: [
              {'text': 'A synthetic sentence.', 'start': 'soon', 'end': null}
            ])).run();
    final row = ServerConversation.fromJson(wal.onDeviceConversation!);
    expect(row.transcriptSegments.single.start, 0);
  });

  test('a transcript too long for Omi keeps the audio pending when transcripts go to Omi', () async {
    await selectOwnServer();
    SharedPreferencesUtil().savedRecordingsTranscriptsToOmi = true;
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    var posts = 0;
    final runner = runnerFor(sync, [],
        server: () => FakeServer(segments: [
              for (var i = 0; i <= maxOnDeviceSegments; i++) {'text': 'Synthetic $i.', 'start': i, 'end': i + 0.5}
            ]),
        send: (_) async {
          posts++;
          return http.Response('{}', 200);
        });
    await runner.run();
    expect(posts, 0);
    expect(wal.onDeviceConversation, isNull);
    expect(wal.processing, WalProcessing.phoneDrain);
    expect(runner.lastError, 'StateError');
  });

  test('after a restart a fresh runner lists confirmed recordings again, without streaming', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final servers = <FakeServer>[];
    await runnerFor(sync, servers).run();
    final id = wal.onDeviceConversation!['id'];
    expect(wal.onDeviceConversation!.containsKey('on_device_provenance'), isFalse,
        reason: 'made on the user\'s server, not on the phone');
    // A new process: a new runner, route switched off meanwhile.
    SharedPreferencesUtil().savedRecordingsToCustomStt = false;
    final published = <ServerConversation>[];
    final fresh = runnerFor(sync, servers, published: published);
    await fresh.run();
    await fresh.run();
    expect(published.map((r) => r.id), [id], reason: 'once per session');
    expect(servers, hasLength(1), reason: 'no new socket');
  });

  test('a 429 from Omi pauses the whole run for its Retry-After and keeps the audio', () async {
    await selectOwnServer();
    SharedPreferencesUtil().savedRecordingsTranscriptsToOmi = true;
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final servers = <FakeServer>[];
    final runner =
        runnerFor(sync, servers, send: (_) async => http.Response('{}', 429, headers: {'retry-after': '600'}));
    final start = DateTime.utc(2026, 1, 1);
    runner.now = () => start;
    await runner.run();
    expect(runner.lastError, 'rate_limited');
    expect(wal.onDeviceConversation, isNull);
    expect(wal.processing, WalProcessing.phoneDrain);
    runner.now = () => start.add(const Duration(minutes: 9));
    await runner.run();
    expect(servers, hasLength(1), reason: 'still inside Retry-After');
    runner.now = () => start.add(const Duration(minutes: 11));
    await runner.run();
    expect(servers, hasLength(2));
  });

  test('contiguous chunks are one stream, with the gap between them kept as silence', () async {
    await selectOwnServer();
    recording('a.bin');
    recording('b.bin');
    final a = drained('a.bin', 1765000000);
    final b = drained('b.bin', 1765000003); // 2 s gap after a's 1 s
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [a, b];
    final servers = <FakeServer>[];
    await runnerFor(sync, servers).run();
    expect(servers, hasLength(1));
    expect(servers.single.bytes.length, 32000 * 4);
    expect(a.onDeviceConversation, isNotNull);
    expect(b.onDeviceConversation?['id'], a.onDeviceConversation?['id']);
  });

  test('no Done: the audio stays pending and is retried later, not now', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final servers = <FakeServer>[];
    final runner = runnerFor(sync, servers, server: () => FakeServer(closeWithoutDone: true));
    await runner.run();
    expect(wal.onDeviceConversation, isNull);
    expect(wal.processing, WalProcessing.phoneDrain);
    expect(runner.lastError, 'BacklogNotConfirmed');
    await runner.run();
    expect(servers, hasLength(1), reason: 'backs off before the next attempt');
  });

  test('an unreachable server pauses the run and keeps the audio', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    var attempts = 0;
    final runner = CustomSttBacklogRunner(
      sync: sync,
      publish: (_) {},
      realTimeFactor: 0,
      connect: (_, __) async {
        attempts++;
        throw const SocketException('synthetic: unreachable');
      },
    );
    await runner.run();
    await runner.run();
    expect(attempts, 1);
    expect(wal.processing, WalProcessing.phoneDrain);
    expect(runner.lastError, 'SocketException');
  });

  test('a repeat the server already has is confirmed at once and committed', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final servers = <FakeServer>[];
    await runnerFor(sync, servers, server: () => FakeServer(answerDoneAtOnce: true)).run();
    expect(wal.onDeviceConversation, isNotNull);
    expect(servers.single.texts, isEmpty, reason: 'no CloseStream after the server confirmed');
  });

  test('transcripts go to Omi only when that switch is on, and then the audio is released', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final posts = <Map<String, dynamic>>[];
    SharedPreferencesUtil().savedRecordingsTranscriptsToOmi = true;
    await runnerFor(sync, [], send: (request) async {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      posts.add(body);
      return http.Response(jsonEncode({'id': 'cloud-1'}), 200);
    }).run();
    expect(posts.single['transcript_segments'], hasLength(1));
    expect(wal.onDeviceConversation?['id'], 'cloud-1');
    expect(wal.status, WalStatus.synced);
  });

  test('a conversation the user deleted in Omi finishes the recording and never comes back', () async {
    await selectOwnServer();
    SharedPreferencesUtil().savedRecordingsTranscriptsToOmi = true;
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final servers = <FakeServer>[];
    final runner = runnerFor(sync, servers,
        send: (_) async => http.Response(jsonEncode({'id': 'cloud-1', 'status': 'deleted'}), 200));
    await runner.run();
    expect(wal.onDeviceConversation, isNull);
    expect(wal.onDeviceUploadFailure, WalProcessingPolicy.conversationDeleted);
    expect(wal.processing, WalProcessing.settled);
    await runner.run();
    expect(servers, hasLength(1), reason: 'finished, not retried');
  });

  test('a drained chunk wakes the runner once the drain goes quiet, without polling', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final servers = <FakeServer>[];
    final runner = runnerFor(sync, servers);
    CustomSttBacklogRunner.drainSettle = const Duration(milliseconds: 50);
    addTearDown(() => CustomSttBacklogRunner.drainSettle = const Duration(seconds: 20));
    runner.start();
    addTearDown(runner.dispose);
    // start() runs once at once: let it finish, then reset the queue with a new chunk.
    for (var i = 0; i < 50 && wal.onDeviceConversation == null; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    expect(servers, hasLength(1));
    recording('b.bin');
    final later = drained('b.bin', 1765000600);
    sync.testWals = [wal, later];
    // Several chunks in a row: one run, after the last one.
    for (var i = 0; i < 3; i++) {
      CustomSttBacklogRunner.wakeForDrainedChunk();
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(servers, hasLength(1), reason: 'still settling');
    for (var i = 0; i < 50 && later.onDeviceConversation == null; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    expect(servers, hasLength(2));
    expect(later.onDeviceConversation, isNotNull);
  });

  test('the on-device runner leaves drained audio alone while the route applies', () async {
    await selectOwnServer();
    recording('a.bin');
    final wal = drained('a.bin', 1765000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [wal];
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
      ..debugActivate(settings: const OnDeviceSettings(enabled: true), storefront: false);
    var decoded = 0;
    final runner = OnDeviceRunner(
      sync: sync,
      controller: controller,
      publish: (_) {},
      cloudBaseUrl: 'http://127.0.0.1:1/',
      transcribeChunk: (_, __) async {
        decoded++;
        return const OnDeviceBatchResult(engine: 'synthetic', text: 'x', words: [OnDeviceWord('x', 0, 1)]);
      },
    );
    await runner.run(transcribeNow: true);
    expect(decoded, 0);
    expect(wal.onDeviceConversation, isNull);
    // Control: with the route off, the same runner does take it.
    SharedPreferencesUtil().savedRecordingsToCustomStt = false;
    await runner.run(transcribeNow: true);
    expect(decoded, greaterThan(0));
  });
}
