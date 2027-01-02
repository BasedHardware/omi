import 'dart:io';
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'dart:typed_data';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_schedule_policy.dart';
import 'package:omi/services/on_device/on_device_projection.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/on_device/sherpa_batch_engine.dart';
import 'package:omi/services/on_device/sherpa_decode_guard.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';
import 'package:omi/services/wals/backlog_pacing.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import '../support/on_device_fakes.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// Reports charging; runs [onRead] first, so a test can act between the runner's model check and
/// the group's model open (the controller reads power in between).
class _PowerHook implements PhonePowerSource {
  _PowerHook(this.onRead, [this.state]);
  final void Function() onRead;
  final PhonePowerState Function()? state;
  @override
  Future<PhonePowerState> read() async {
    onRead();
    return state?.call() ?? const PhonePowerState(isCharging: true, batteryPercent: 90);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;
  setUp(() async {
    directory = await Directory.systemTemp.createTemp('omi-overflow-test-');
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => directory.path);
  });
  tearDown(() async {
    LiveWalReceipt.syncDirectoryForTesting = null;
    AnalyticsManager.resetForTesting();
    await directory.delete(recursive: true);
  });

  test('engine selection gates OS and language; Android stays whisper', () {
    OnDeviceEngine select(int version, {bool supported = true, bool english = true}) =>
        selectOnDeviceEngine(ios: true, iosMajor: version, appleLocaleSupported: supported, english: english);
    expect(select(26), OnDeviceEngine.speechAnalyzer);
    expect(select(25), OnDeviceEngine.parakeetV2);
    expect(select(17), OnDeviceEngine.parakeetV2);
    expect(select(16), OnDeviceEngine.sfSpeech);
    expect(select(26, supported: false, english: false), OnDeviceEngine.sfSpeech);
    expect(selectOnDeviceEngine(ios: false, iosMajor: 0, appleLocaleSupported: false, english: true),
        OnDeviceEngine.whisperTiny);
  });

  Future<File> recording({int frames = 6100, bool truncated = false, String name = 'synthetic.bin'}) async {
    final builder = BytesBuilder();
    for (var i = 0; i < frames; i++) {
      final header = ByteData(4)..setUint32(0, 320, Endian.little);
      builder.add(header.buffer.asUint8List());
      builder.add(Uint8List(320));
    }
    if (truncated) builder.add([5, 0]);
    return File('${directory.path}/$name')..writeAsBytesSync(builder.takeBytes());
  }

  test('WAL read is bounded at 30s and rejects truncated custody', () async {
    final file = await recording();
    final counts = await readOnDeviceChunks(file, 100).map((c) => c.length).toList();
    expect(counts, [3000, 3000, 100]);
    final broken = await recording(frames: 1, truncated: true);
    await expectLater(readOnDeviceChunks(broken, 100).toList(), throwsFormatException);
  });

  test('phone-only WALs cannot enter an automatic upload, including flag-off recovery', () {
    final wal = Wal(
        timerStart: 100,
        codec: BleAudioCodec.pcm16,
        seconds: 30,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        onDeviceOnly: true);
    expect(isAutoUploadEligible(wal), isFalse);
    final restored = Wal.fromJson(wal.toJson());
    expect(restored.onDeviceOnly, isTrue);
    expect(isAutoUploadEligible(restored), isFalse);
  });

  Wal savedRecording(int index, String id, OnDeviceProvenance origin) {
    final time = DateTime.utc(2026, 1, 1);
    final saved = ServerConversation(
      id: id,
      createdAt: time,
      startedAt: time,
      finishedAt: time.add(const Duration(minutes: 1)),
      source: ConversationSource.omi,
      structured: Structured('Synthetic $index', ''),
      transcriptSegments: [],
      onDeviceProvenance: {'engine': origin.engine, 'summary': origin.summary.name, 'reason': origin.reason.name},
    );
    return Wal(
      timerStart: 1700000000 + index * 60,
      codec: BleAudioCodec.pcm16,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      filePath: 'saved_$index.bin',
      onDeviceOnly: true,
      conversationId: id,
      onDeviceConversation: saved.toJson(),
    );
  }

  const phone = OnDeviceProvenance(
    summary: OnDeviceSummaryOrigin.phone,
    engine: 'apple',
    reason: OnDeviceReason.savingLiveHours,
  );
  const cloud = OnDeviceProvenance(
    summary: OnDeviceSummaryOrigin.cloud,
    engine: 'other',
    reason: OnDeviceReason.liveHoursUsed,
  );
  for (final (first, last) in [(phone, cloud), (cloud, phone)]) {
    test('cold start publishes saved IDs once and tracks ${first.summary.name} then ${last.summary.name}', () async {
      final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {});
      final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
        ..debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      addTearDown(controller.dispose);
      final published = <ServerConversation>[];
      final runner = OnDeviceRunner(sync: sync, controller: controller, publish: published.add);
      addTearDown(runner.dispose);
      final a = savedRecording(1, 'same', first);
      final b = savedRecording(2, 'same', last);
      sync.testWals = [a, b];
      await runner.run(transcribeNow: true);
      expect(runner.lastError, isNull);
      expect(published.map((row) => row.id), ['same']);
      expect(OnDeviceProvenance.fromConversation(published.single), first);
      expect(controller.provenanceFor('same'), last);
      // Keep an already published ID before a new ID in the same pass.
      sync.testWals = [b, savedRecording(3, 'new', first)];
      await runner.run(transcribeNow: true);
      expect(published.map((row) => row.id), ['same', 'new']);
      expect(controller.completedRecordingNames, containsAll(['saved_1.bin', 'saved_2.bin', 'saved_3.bin']));
      expect(controller.provenanceFor('new'), first);
    });
  }

  test('later saved edit updates provenance without a second publication', () async {
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {});
    final wal = savedRecording(1, 'same', phone);
    sync.testWals = [wal];
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
      ..debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
    addTearDown(controller.dispose);
    final ids = <String>[];
    final runner = OnDeviceRunner(sync: sync, controller: controller, publish: (row) => ids.add(row.id));
    addTearDown(runner.dispose);
    await runner.run(transcribeNow: true);
    expect(controller.provenanceFor('same'), phone);
    for (final origin in const [
      OnDeviceProvenance(summary: OnDeviceSummaryOrigin.cloud, engine: 'apple', reason: OnDeviceReason.savingLiveHours),
      OnDeviceProvenance(summary: OnDeviceSummaryOrigin.cloud, engine: 'other', reason: OnDeviceReason.savingLiveHours),
      cloud,
      phone,
    ]) {
      wal.onDeviceConversation = savedRecording(2, 'same', origin).onDeviceConversation;
      await runner.run(transcribeNow: true);
      expect(runner.lastError, isNull);
      expect(controller.provenanceFor('same'), origin);
      expect(ids, ['same']);
    }
  });

  test('runner commits a transcript-only conversation and retries safely across runs', () async {
    await recording();
    final wal = Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.pcm16,
        seconds: 61,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        filePath: 'synthetic.bin',
        onDeviceOnly: true);
    final persisted = <Map<String, dynamic>>[];
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (wals) async {
      persisted.add(wals.first.toJson());
    });
    sync.testWals = [wal];
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
    controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
    var calls = 0;
    final rows = <ServerConversation>[];
    final usage = <RegisteredEvent>[];
    final runner = OnDeviceRunner(
        sync: sync,
        controller: controller,
        publish: rows.add,
        emitUsage: usage.add,
        transcribeChunk: (bytes, language) async {
          calls++;
          final duration = (bytes.length - 44) / 32000;
          expect(duration, lessThanOrEqualTo(30));
          return OnDeviceBatchResult(
              engine: 'synthetic',
              text: 'A synthetic test sentence.',
              words: [OnDeviceWord('A synthetic test sentence.', 0, duration)]);
        });
    await runner.run();
    expect(calls, 0); // Charging is the default.
    await runner.run(transcribeNow: true);
    expect(calls, 3);
    expect(rows, hasLength(1));
    expect(persisted, isNotEmpty);
    expect(rows.single.transcriptSegments.map((s) => s.start), [0, 30, 60]);
    expect(OnDeviceProvenance.fromConversation(rows.single)?.summary, OnDeviceSummaryOrigin.none);
    expect(usage, hasLength(1));
    expect(usage.single.properties, {'route': 'offline_batch', 'audio_ms': 61000, 'segment_count': 3});
    // Matching provenance must not trigger another parse of the conversation.
    final sibling = Wal.fromJson(wal.toJson())
      ..filePath = 'sibling.bin'
      ..onDeviceConversation = {...wal.onDeviceConversation!, 'created_at': 'unparseable'};
    sync.testWals = [wal, sibling];
    await runner.run(transcribeNow: true);
    expect(calls, 3);
    expect(rows, hasLength(1));
    expect(runner.lastError, isNull);
    expect(controller.completedRecordingNames, contains('sibling.bin'));
    expect(usage, hasLength(1));
    runner.dispose();
    controller.dispose();
  });

  test('a valid 2.5 ms final packet joins the previous packet without losing the recording', () async {
    final file = await recording(frames: 3000);
    await file.writeAsBytes([80, 0, 0, 0, ...List.filled(80, 42)], mode: FileMode.append);
    final original = await file.readAsBytes();
    final chunks = await readOnDeviceChunks(file, 100, avoidSingleTail: true).toList();
    expect(chunks.map((c) => c.length), [2999, 2]);
    expect(chunks.last.last, List.filled(80, 42));
    expect(await file.readAsBytes(), original);
    expect(await readOnDeviceChunks(file, 100).map((c) => c.length).toList(), [3000, 1]);
    for (final count in [1, 3000, 3002, 6001]) {
      final input = await recording(frames: count);
      final sizes = await readOnDeviceChunks(input, 100, avoidSingleTail: true).map((c) => c.length).toList();
      expect(
          sizes,
          {
            1: [1],
            3000: [3000],
            3002: [3000, 2],
            6001: [3000, 2999, 2]
          }[count]);
    }
  });

  test('a standalone sub-frame WAL backs off without delaying newly joined audio', () async {
    final tiny = await recording(frames: 0);
    await tiny.writeAsBytes([80, 0, 0, 0, ...Uint8List(80)]);
    final original = await tiny.readAsBytes();
    Wal member(int offset, String filename) => Wal(
        timerStart: 1700000000 + offset,
        device: 'pendant',
        codec: BleAudioCodec.pcm16,
        seconds: 1,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        originalStorage: WalStorage.sdcard,
        filePath: filename,
        onDeviceOnly: true,
        capturedOnDeviceOnly: true);
    final first = member(0, 'synthetic.bin');
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [first];
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
      ..debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
    final rows = <ServerConversation>[];
    var calls = 0;
    final runner = OnDeviceRunner(
        sync: sync,
        controller: controller,
        publish: rows.add,
        transcribeChunk: (bytes, _) async {
          calls++;
          decodePcm16Wav(bytes);
          return const OnDeviceBatchResult(engine: 'synthetic', text: 'healthy', words: []);
        });
    addTearDown(runner.dispose);
    addTearDown(controller.dispose);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);
    expect(calls, 1);
    expect(rows, isEmpty);
    await recording(frames: 100, name: 'next.bin');
    sync.testWals = [first, member(1, 'next.bin')];
    await runner.run(transcribeNow: true);
    expect(rows.single.transcriptSegments.single.text, 'healthy');
    expect(first.onDeviceOnly, isTrue);
    expect(await tiny.readAsBytes(), original);
  });

  Future<void> verifyIsolatedTail({required bool shortTail}) async {
    const start = 1700000000;
    final wals = <Wal>[];
    for (final (name, offset, seconds) in [('before', 0, 1), ('poison', 1, 33), ('after', 34, 2)]) {
      final filename = '$name.bin';
      if (shortTail && name == 'poison') {
        final file = await recording(frames: 3000, name: filename);
        await file.writeAsBytes([80, 0, 0, 0, ...Uint8List(80)], mode: FileMode.append);
      } else {
        await recording(frames: seconds * 100, name: filename);
      }
      wals.add(Wal(
        timerStart: start + offset,
        device: 'pendant',
        codec: BleAudioCodec.pcm16,
        seconds: seconds,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        originalStorage: WalStorage.sdcard,
        filePath: filename,
        onDeviceOnly: true,
        capturedOnDeviceOnly: true,
      ));
    }
    final pending = File('${directory.path}/poison.bin');
    final original = await pending.readAsBytes();
    expect(groupOnDeviceWork(wals).single, wals);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {});
    sync.testWals = wals;
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
    controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
    final rows = <ServerConversation>[];
    final runner = OnDeviceRunner(
      sync: sync,
      controller: controller,
      publish: rows.add,
      transcribeChunk: (bytes, _) async {
        final seconds = (bytes.length - 44) / 32000;
        if (shortTail) decodePcm16Wav(bytes);
        if (seconds == 3) throw const SherpaDecodeQuarantined(SherpaQuarantineScope.chunk);
        return OnDeviceBatchResult(engine: 'synthetic', text: 'window $seconds', words: []);
      },
    );
    addTearDown(runner.dispose);
    addTearDown(controller.dispose);

    await runner.run(transcribeNow: true);
    expect(rows.map((row) => row.transcriptSegments.single.text), ['window 1.0', 'window 2.0']);
    expect(rows.map((row) => row.transcriptSegments.single.start), [0, 0]);
    expect(rows.last.startedAt?.millisecondsSinceEpoch, (start + 34) * 1000);
    final remaining = (await sync.getAllWals()).where((wal) => wal.onDeviceConversation == null);
    expect(remaining.map((wal) => wal.filePath), ['poison.bin']);
    expect(await pending.readAsBytes(), original);
    expect(wals[1].onDeviceOnly, isTrue);
    await runner.run(transcribeNow: true);
    expect(rows, hasLength(2));
  }

  test('a quarantined WAL keeps all its bytes while healthy siblings commit on both sides',
      () => verifyIsolatedTail(shortTail: false));
  test('a short tail keeps its WAL while healthy siblings commit on both sides',
      () => verifyIsolatedTail(shortTail: true));

  test('account change during inference cannot commit or publish', () async {
    await recording(frames: 100);
    final wal = Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.pcm16,
        seconds: 1,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        filePath: 'synthetic.bin',
        onDeviceOnly: true);
    var persists = 0;
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {
      persists++;
    });
    sync.testWals = [wal];
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
    controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
    final rows = <ServerConversation>[];
    final runner = OnDeviceRunner(
        sync: sync,
        controller: controller,
        publish: rows.add,
        transcribeChunk: (_, __) async {
          sync.clearUserData();
          return const OnDeviceBatchResult(engine: 'synthetic', text: 'Test.', words: [OnDeviceWord('Test.', 0, 1)]);
        });
    await runner.run(transcribeNow: true);
    expect(persists, 0);
    expect(rows, isEmpty);
    expect(wal.onDeviceConversation, isNull);
    runner.dispose();
    controller.dispose();
  });

  test('cloud summaries send transcript text, preserve provenance and retry failed ingestion', () async {
    await recording(frames: 100);
    final wal = Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.pcm16,
        seconds: 1,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        filePath: 'synthetic.bin',
        onDeviceOnly: true);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {});
    sync.testWals = [wal];
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
    controller.debugActivate();
    final rows = <ServerConversation>[];
    var unavailable = true;
    final requests = <String>[];
    final cloud = ServerConversation(
        id: 'cloud-synthetic',
        createdAt: DateTime.utc(2026),
        structured: Structured('Synthetic title', 'Synthetic cloud overview'),
        transcriptSegments: [
          TranscriptSegment(
              id: '1',
              text: 'A synthetic test.',
              speaker: 'SPEAKER_00',
              isUser: false,
              personId: null,
              start: 0,
              end: 1,
              translations: const [],
              sttProvider: 'on_device:synthetic')
        ]);
    final runner = OnDeviceRunner(
        sync: sync,
        controller: controller,
        publish: rows.add,
        cloudBaseUrl: 'http://127.0.0.1:1/',
        transcribeChunk: (_, __) async => const OnDeviceBatchResult(
            engine: 'synthetic', text: 'A synthetic test.', words: [OnDeviceWord('A synthetic test.', 0, 1)]),
        send: (request) async {
          requests.add(request.method);
          if (unavailable) return http.Response('', 503);
          if (request.method == 'POST') {
            final body = jsonDecode(request.body) as Map<String, dynamic>;
            expect(body['client_session_id'], startsWith('ondevice-'));
            expect(body['transcript_segments'][0]['stt_provider'], 'on_device:synthetic');
            expect(body.containsKey('audio'), isFalse);
            return http.Response(jsonEncode({'id': cloud.id}), 200);
          }
          return http.Response(jsonEncode(cloud.toJson()), 200);
        });
    await runner.run(transcribeNow: true);
    expect(wal.onDeviceConversation, isNull);
    expect(rows, isEmpty);
    expect(controller.lastRunFailed, isTrue);
    unavailable = false;
    await runner.run(transcribeNow: true);
    expect(requests, ['POST', 'POST', 'GET']);
    expect(rows, hasLength(1));
    expect(OnDeviceProvenance.fromConversation(rows.single)?.summary, OnDeviceSummaryOrigin.cloud);
    expect(controller.lastRunFailed, isFalse);
    runner.dispose();
    controller.dispose();
  });

  for (final count in [10, 501]) {
    test('a prepared continuation snapshot is terminalized once without speech or upload ($count)', () async {
      final file = await recording(frames: 100);
      // The shape the retired continuation export persisted in the WAL index.
      final prepared = {
        'segments': List.generate(
            count,
            (i) => TranscriptSegment(
                    id: '$i',
                    text: 'synthetic',
                    speaker: 'SPEAKER_00',
                    isUser: false,
                    personId: null,
                    translations: const [],
                    start: i.toDouble(),
                    end: i + .5)
                .toJson()),
        'duration': count.toDouble(),
        'language': 'en',
        'engine': 'synthetic',
      };
      final wal = Wal(
          timerStart: 1700000000,
          codec: BleAudioCodec.pcm16,
          seconds: 1,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          filePath: 'synthetic.bin',
          onDeviceOnly: true,
          onDevicePreparedUpload: prepared);
      var saves = 0;
      final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {
        saves++;
      })
        ..testWals = [wal];
      final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
        ..debugActivate();
      addTearDown(controller.dispose);
      await controller.model.remove();
      var modelCalls = 0, sends = 0;
      final runner = OnDeviceRunner(
          sync: sync,
          controller: controller,
          publish: (_) {},
          transcribeChunk: (_, __) async {
            modelCalls++;
            throw StateError('must not recognize');
          },
          send: (_) async {
            sends++;
            return http.Response('', 503);
          });
      addTearDown(runner.dispose);
      await runner.run(transcribeNow: true);
      expect(runner.lastError, 'continuation_disabled');
      expect(wal.status, WalStatus.uploadRejected);
      expect(wal.onDevicePreparedUpload, isNull);
      expect(wal.onDeviceUploadFailure, 'continuation_disabled');
      final restored = Wal.fromJson(jsonDecode(jsonEncode(wal.toJson())) as Map<String, dynamic>);
      expect(restored.onDeviceUploadFailure, 'continuation_disabled');
      expect(restored.status, WalStatus.uploadRejected);
      final saved = saves;
      await runner.run(transcribeNow: true);
      expect(saves, saved);
      expect(modelCalls, 0);
      expect(sends, 0);
      expect(await file.exists(), isTrue);
    });
  }
  test('local summaries survive refresh only with a bound digest and the feature on', () {
    final segments = [
      TranscriptSegment(
          id: '1',
          text: 'Synthetic speech.',
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          start: 0,
          end: 1,
          translations: const [],
          sttProvider: 'on_device:synthetic')
    ];
    final projection = {
      'transcript_sha256': onDeviceTranscriptHash(segments),
      'schema_version': 1,
      'action_items': [],
      'provenance': {
        'runtime': 'local',
        'device_class': 'iphone',
        'model_id': 'apple-foundation-models',
        'generated_at': '2026-10-14T00:00:00Z'
      },
      'structure': {'title': 'Local title', 'overview': 'Local overview'}
    };
    final row = ServerConversation(
        id: 'test',
        createdAt: DateTime.utc(2026),
        structured: Structured('Cloud title', ''),
        transcriptSegments: segments,
        clientProcessing: projection);
    expect(applyOnDeviceProjection(row, enabled: false), same(row));
    expect(applyOnDeviceProjection(row, enabled: true).structured.title, 'Local title');
    segments.first.text = 'Different speech.';
    expect(applyOnDeviceProjection(row, enabled: true), same(row));
  });

  test('v5 digest binds attribution and canonical UTF8 fields', () {
    TranscriptSegment segment(String text, {bool user = false}) => TranscriptSegment(
        id: '1',
        text: text,
        speaker: 'SPEAKER_00',
        isUser: user,
        personId: null,
        start: 0,
        end: 1,
        translations: const []);
    expect(onDeviceTranscriptHash([segment(' hello ')]), onDeviceTranscriptHash([segment('hello')]));
    expect(onDeviceTranscriptHash([segment('hello')]), isNot(onDeviceTranscriptHash([segment('hello', user: true)])));
    expect(onDeviceTranscriptHash([]), 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
  });

  test('scheduled processing respects the shared ledger hold after headless receipt replay', () async {
    SharedPreferencesUtil().uid = 'synthetic-owner';
    final bytes = await (await recording()).readAsBytes();
    final id = LiveWalReceipt.newId();
    final basename = LiveWalReceipt.uniqueName('audio_phone_pcm16_16000_1_1700000000.bin', id);
    final audio = File('${directory.path}/$basename');
    final captured = Wal(
      timerStart: 1700000000,
      codec: BleAudioCodec.pcm16,
      seconds: 61,
      totalFrames: 6100,
      status: WalStatus.miss,
      onDeviceOnly: true,
      ownerUid: 'synthetic-owner',
    );
    await LiveWalReceipt.prepare(audio, captured, id, bytes);
    await audio.writeAsBytes(bytes, flush: true);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (rows) async {
      expect(await WalFileManager.saveWals(rows), isTrue);
    });
    await sync.loadForOnDeviceWorker();
    final held = sync.testWals.single;
    expect(held.holdForUser, isTrue);
    expect(held.ownerUid, 'synthetic-owner');
    expect(held.onDeviceOnly, isTrue);
    expect(held.filePath, basename);
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      power: FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 100)),
    )..debugActivate();
    var cloudSends = 0;
    final runner = OnDeviceRunner(
      sync: sync,
      controller: controller,
      publish: (_) {},
      cloudBaseUrl: 'http://127.0.0.1:1/',
      transcribeChunk: (_, __) async => const OnDeviceBatchResult(
        engine: 'synthetic',
        text: 'Synthetic speech',
        words: [OnDeviceWord('Synthetic speech', 0, 1)],
      ),
      send: (request) async {
        if (request.method == 'POST') cloudSends++;
        return http.Response('', 503);
      },
    );
    addTearDown(runner.dispose);
    addTearDown(controller.dispose);
    await runner.run();
    expect(cloudSends, 0);
    expect(await audio.length(), bytes.length);
    final indexed = (await WalFileManager.loadIndexedWals()).single;
    expect(indexed.ownerUid, 'synthetic-owner');
    expect(indexed.filePath, basename);
    expect(indexed.holdForUser, isTrue);
    expect(indexed.onDeviceConversation, isNull);
    final receipt = File('${LiveWalReceipt.directory(directory).path}/$basename.json');
    expect(await receipt.exists(), isTrue);
    expect(await WalFileManager.saveWals([indexed]), isTrue);
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(await receipt.exists(), isFalse, reason: 'receipt retires only after both restart indexes cover this row');
    expect(await audio.length(), bytes.length);
  });
  group('Android model follows the transcription language', () {
    AsrModelSpec spec(AsrModelId id) => AsrModelSpec(
          id: id,
          engine: 'test_${id.name}',
          displayName: id.name,
          repo: 'repo-${id.name}',
          revision: '1111111111111111111111111111111111111111',
          files: const [AsrModelFile('tokens.txt', 8, '00')],
          languages: const {},
          needsLargeRam: false,
        );

    Future<({SherpaOnDeviceModel model, Directory root})> parakeetInstalled({int? sdk = 36}) async {
      final root = Directory('${directory.path}/models');
      final dir = Directory('${root.path}/parakeetV3')..createSync(recursive: true);
      File('${dir.path}/tokens.txt').writeAsBytesSync(List.filled(8, 65));
      File('${dir.path}/$installedMarker').writeAsStringSync('1111111111111111111111111111111111111111');
      final model = SherpaOnDeviceModel(
        readDevice: () async => AsrDevice(androidSdk: sdk, arm64: true, ramMiB: 8000),
        readSettings: () => const OnDeviceSettings(),
        root: () async => root,
        choose: ({required language, required picked, required device}) {
          final choice = chooseAsrModel(language: language, picked: picked, device: device);
          if (choice.spec == null) return choice;
          return AsrChoice(spec(choice.spec!.id), choice.reason, language: language);
        },
      );
      return (model: model, root: root);
    }

    Future<Wal> pendingWal() async {
      await recording(frames: 100);
      return Wal(
          timerStart: 1700000000,
          codec: BleAudioCodec.pcm16,
          seconds: 1,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          filePath: 'synthetic.bin',
          onDeviceOnly: true);
    }

    test('an unsupported phone keeps local-only audio and the installed model without opening Sherpa', () async {
      SharedPreferencesUtil().userPrimaryLanguage = 'en';
      final (model: blocked, :root) = await parakeetInstalled(sdk: null);
      final wal = await pendingWal();
      final audio = File('${directory.path}/synthetic.bin');
      final original = await audio.readAsBytes();
      final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async => fail('unexpected WAL write'));
      sync.testWals = [wal];
      final controller = OnDeviceTranscriptionController(model: blocked, power: FakePhonePowerSource());
      controller.debugActivate(
          phoneFirst: true, settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final runner = OnDeviceRunner(sync: sync, controller: controller, publish: (_) => fail('unexpected publish'));
      addTearDown(runner.dispose);
      addTearDown(controller.dispose);

      await runner.run(transcribeNow: true);
      expect(blocked.status.phase, OnDeviceModelPhase.unsupported);
      expect(blocked.engine, isNull);
      expect(controller.phoneFirstCapable, isFalse);
      expect(await blocked.openEngine(language: 'en'), isNull);
      await blocked.download(wifiOnly: false);
      await blocked.choiceChanged();
      expect(File('${root.path}/parakeetV3/$installedMarker').existsSync(), isTrue);
      expect(wal.onDeviceOnly, isTrue);
      expect(await audio.readAsBytes(), original);
      expect(runner.lastError, isNull);
    });

    test('a switch to a language whose model is missing keeps the audio and offers the download', () async {
      SharedPreferencesUtil().userPrimaryLanguage = 'en';
      final (:model, :root) = await parakeetInstalled();
      await model.refresh();
      expect(model.status.isInstalled, isTrue);
      final wal = await pendingWal();
      var persists = 0;
      final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async => persists++);
      sync.testWals = [wal];
      final controller = OnDeviceTranscriptionController(model: model, power: FakePhonePowerSource());
      controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final rows = <ServerConversation>[];
      final runner = OnDeviceRunner(sync: sync, controller: controller, publish: rows.add);
      addTearDown(runner.dispose);
      addTearDown(controller.dispose);

      SharedPreferencesUtil().userPrimaryLanguage = 'ja';
      await runner.run(transcribeNow: true);
      expect(model.engine, 'test_tinyAsr');
      expect(model.status.phase, OnDeviceModelPhase.notDownloaded);
      expect(runner.lastError, isNull);
      expect(persists, 0);
      expect(rows, isEmpty);
      expect(wal.onDeviceConversation, isNull);
      expect(File('${directory.path}/synthetic.bin').existsSync(), isTrue);
      expect(Directory('${root.path}/parakeetV3').existsSync(), isTrue);

      // Back to English: the installed model counts again on the next run's check.
      SharedPreferencesUtil().userPrimaryLanguage = 'en';
      await model.refresh();
      expect(model.status.isInstalled, isTrue);
    });

    test('a switch between the model check and the group skips the group without an error', () async {
      SharedPreferencesUtil().userPrimaryLanguage = 'en';
      final (:model, root: _) = await parakeetInstalled();
      await model.refresh();
      final wal = await pendingWal();
      final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {});
      sync.testWals = [wal];
      // The controller reads power after the runner's model check, just before the groups run.
      final controller = OnDeviceTranscriptionController(
          model: model, power: _PowerHook(() => SharedPreferencesUtil().userPrimaryLanguage = 'ja'));
      controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final rows = <ServerConversation>[];
      final runner = OnDeviceRunner(sync: sync, controller: controller, publish: rows.add);
      addTearDown(runner.dispose);
      addTearDown(controller.dispose);

      await runner.run(transcribeNow: true);
      expect(runner.lastError, isNull);
      expect(controller.isTranscribing, isFalse);
      expect(model.status.phase, OnDeviceModelPhase.notDownloaded);
      expect(rows, isEmpty);
      expect(wal.onDeviceConversation, isNull);
      expect(sync.testWals.single.status, WalStatus.miss);
    });

    test('a hot phone leaves the queue alone on a charger, and a run stops once the phone gets hot', () async {
      SharedPreferencesUtil().userPrimaryLanguage = 'en';
      final (:model, root: _) = await parakeetInstalled();
      await model.refresh();
      final wal = await pendingWal();
      final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {});
      sync.testWals = [wal];
      const cool = PhonePowerState(isCharging: true, batteryPercent: 90);
      const hot = PhonePowerState(isCharging: true, batteryPercent: 90, thermal: PhoneThermalLevel.serious);
      final power = FakePhonePowerSource(hot);
      final controller = OnDeviceTranscriptionController(model: model, power: power);
      controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final rows = <ServerConversation>[];
      final runner = OnDeviceRunner(sync: sync, controller: controller, publish: rows.add);
      addTearDown(runner.dispose);
      addTearDown(controller.dispose);

      await runner.run();
      expect(controller.decision?.reason, OnDeviceRunReason.phoneTooHot);
      expect(controller.isTranscribing, isFalse);

      // Cool when the schedule is checked, hot by the time the first recording would be opened.
      var reads = 0;
      final warming =
          OnDeviceTranscriptionController(model: model, power: _PowerHook(() => reads++, () => reads > 1 ? hot : cool));
      warming.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final second = OnDeviceRunner(sync: sync, controller: warming, publish: rows.add);
      addTearDown(second.dispose);
      addTearDown(warming.dispose);

      await second.run();
      expect(reads, 2, reason: 'the run asks again before each recording');
      expect(second.lastError, isNull);
      expect(warming.isTranscribing, isFalse);
      expect(rows, isEmpty);
      expect(wal.onDeviceConversation, isNull);
      expect(sync.testWals.single.status, WalStatus.miss);
      expect(File('${directory.path}/synthetic.bin').existsSync(), isTrue);
    });
  });
}
