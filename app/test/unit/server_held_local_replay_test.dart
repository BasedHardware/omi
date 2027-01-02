// Unit tests for server-held allowance audio replay client and OnDeviceRunner integration.
//
// Verifies grouping of standalone backend-sync and live-lane target-conversation rejoins,
// local WAV transcription + commit + Home publication, byte preservation on failure,
// idempotent re-runs, 404/503 graceful degradation, and 429 rate-limit backoff.

import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/held_local_replay.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_segment_upload.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/on_device/server_held_local_replay.dart';
import 'package:omi/services/on_device/sherpa_decode_guard.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../support/on_device_fakes.dart';

class _StubSyncListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

ServerConversation _fakeConversation(String id, String title) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026, 12, 12, 19, 10),
      startedAt: DateTime.utc(2026, 12, 12, 19, 10),
      finishedAt: DateTime.utc(2026, 12, 12, 19, 12),
      structured: Structured(title, 'Recovered locally'),
      transcriptSegments: [
        TranscriptSegment(
          id: '0',
          text: 'Recovered local transcript',
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          start: 0.0,
          end: 3.0,
          translations: const [],
          sttProvider: 'on_device:synthetic',
        ),
      ],
      source: ConversationSource.omi,
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory tempDir;

  setUp(() async {
    tempDir = await Directory.systemTemp.createTemp('omi-server-held-replay-');
    SharedPreferences.setMockInitialValues({'uid': 'owner-a', 'userPrimaryLanguage': 'en'});
    await SharedPreferencesUtil.init();
    FlutterSecureStorage.setMockInitialValues({});
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => tempDir.path);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('com.omi/on_device'), (call) async {
      if (call.method == 'isEnabled') return true;
      return null;
    });
  });

  tearDown(() async {
    await tempDir.delete(recursive: true);
  });

  test('groupServerHeldUnits separates live-lane targets, contiguous backend-sync, and skips active local jobs', () {
    final units = [
      const HeldLocalUnit(
        segmentId: 'sync-1',
        captureAt: 1000,
        durationSeconds: 30,
        sourceRole: 'backend-sync',
        recordOrigin: false,
        jobId: 'bp_active_on_phone',
      ),
      const HeldLocalUnit(
        segmentId: 'sync-2',
        captureAt: 2000,
        durationSeconds: 30,
        sourceRole: 'backend-sync',
        recordOrigin: false,
        jobId: 'bp_server_only_1',
      ),
      const HeldLocalUnit(
        segmentId: 'sync-3',
        captureAt: 2035,
        durationSeconds: 30,
        sourceRole: 'backend-sync',
        recordOrigin: false,
        jobId: 'bp_server_only_1',
      ),
      const HeldLocalUnit(
        segmentId: 'sync-far',
        captureAt: 5000,
        durationSeconds: 30,
        sourceRole: 'backend-sync',
        recordOrigin: false,
        jobId: 'bp_server_only_2',
      ),
      const HeldLocalUnit(
        segmentId: 'live-2',
        captureAt: 3100,
        durationSeconds: 20,
        sourceRole: 'admission',
        recordOrigin: true,
        targetConversationId: 'conv-17',
      ),
      const HeldLocalUnit(
        segmentId: 'live-1',
        captureAt: 3000,
        durationSeconds: 20,
        sourceRole: 'admission',
        recordOrigin: true,
        targetConversationId: 'conv-17',
      ),
    ];

    final groups = groupServerHeldUnits(units, activeLocalJobIds: {'bp_active_on_phone'});
    expect(groups, hasLength(3));
    // Newest first: sync-far (5000), live conv-17 (3000), sync-2+3 (2000)
    expect(groups[0].isLiveLaneRejoin, isFalse);
    expect(groups[0].units.map((u) => u.segmentId).toList(), ['sync-far']);

    expect(groups[1].isLiveLaneRejoin, isTrue);
    expect(groups[1].targetConversationId, 'conv-17');
    expect(groups[1].units.map((u) => u.segmentId).toList(), ['live-1', 'live-2']);

    expect(groups[2].isLiveLaneRejoin, isFalse);
    expect(groups[2].units.map((u) => u.segmentId).toList(), ['sync-2', 'sync-3']);
  });

  test('ServerHeldLocalReplay drains live-lane rejoin and standalone sync, publishes Home rows, and is idempotent',
      () async {
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      power: FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 90)),
    );
    controller.debugActivate(settings: const OnDeviceSettings(enabled: true));
    addTearDown(controller.dispose);

    final commits = <Map<String, dynamic>>[];
    final published = <ServerConversation>[];
    var pass = 0;

    Future<http.Response> fakeSend(req) async {
      if (req.method == 'GET' && req.url.contains('/v2/sync-local-files/held-audio?')) {
        return http.Response(
          jsonEncode({
            'units': [
              {
                'segment_id': 'live-1',
                'capture_at': 1797102750.0,
                'duration_seconds': 20.0,
                'source_role': 'admission',
                'record_origin': true,
                'target_conversation_id': 'conv-17',
                'language': 'en',
              },
              {
                'segment_id': 'sync-1',
                'capture_at': 1797100000.0,
                'duration_seconds': 30.0,
                'source_role': 'backend-sync',
                'record_origin': false,
                'job_id': 'bp_only_server',
                'language': 'de',
              },
            ],
            'next_cursor': null,
          }),
          200,
        );
      }
      if (req.method == 'GET' && req.url.endsWith('/audio')) {
        return http.Response.bytes(Uint8List.fromList([82, 73, 70, 70, 0, 0, 0, 0]), 200);
      }
      if (req.method == 'POST' && req.url.endsWith('/v2/sync-local-files/held-audio/commit')) {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        commits.add(body);
        final target = body['target_conversation_id'] as String?;
        final cid = target ?? 'conv-sync-1';
        return http.Response(
          jsonEncode({
            'conversation_id': cid,
            'status': pass == 0 ? 'committed' : 'already_committed',
            'committed_segment_ids': body['segment_ids'],
            'rejoined_existing': target != null,
            'home_visible': true,
            'segment_count': (body['segments'] as List).length,
          }),
          200,
        );
      }
      if (req.method == 'GET' && req.url.contains('/v1/conversations/')) {
        final cid = req.url.split('/v1/conversations/').last;
        return http.Response(jsonEncode(_fakeConversation(cid, 'Recovered $cid').toJson()), 200);
      }
      return http.Response('', 404);
    }

    final replay = ServerHeldLocalReplay(
      now: () => DateTime.utc(2026, 12, 18, pass + 1),
      api: HeldLocalReplayApi(baseUrl: 'http://127.0.0.1:1/', send: fakeSend),
      conversations: ConversationApi(baseUrl: 'http://127.0.0.1:1/', send: fakeSend),
    );

    final preparedLanguages = <String>[];
    final out1 = await replay.drain(
      controller: controller,
      prepareTranscription: (language) async {
        preparedLanguages.add(language);
        return true;
      },
      transcribeWav: (_, __) async => const OnDeviceBatchResult(
        engine: 'synthetic',
        text: 'Hello recovered world',
        words: [OnDeviceWord('Hello', 0, 0.5), OnDeviceWord('recovered', 0.6, 1.2), OnDeviceWord('world', 1.3, 1.8)],
      ),
      publish: published.add,
      shouldContinue: () => true,
      defaultLanguage: 'en',
      transcribeNow: true,
    );

    expect(preparedLanguages, ['en', 'de']);
    expect(out1.error, isNull);
    expect(out1.committedConversations, 2);
    expect(out1.committedUnits, 2);
    expect(commits, hasLength(2));
    expect(commits[0]['target_conversation_id'], 'conv-17');
    expect(commits[0]['segment_ids'], ['live-1']);
    expect(commits[1]['target_conversation_id'], isNull);
    expect(commits[1]['segment_ids'], ['sync-1']);
    expect(published.map((c) => c.id).toList(), ['conv-17', 'conv-sync-1']);

    // Repeat pass handles already_committed cleanly with identical deterministic client_session_id.
    pass = 1;
    final out2 = await replay.drain(
      controller: controller,
      transcribeWav: (_, __) async => const OnDeviceBatchResult(
        engine: 'synthetic',
        text: 'Hello recovered world',
        words: [OnDeviceWord('Hello', 0, 0.5), OnDeviceWord('recovered', 0.6, 1.2), OnDeviceWord('world', 1.3, 1.8)],
      ),
      publish: (_) {},
      shouldContinue: () => true,
      defaultLanguage: 'en',
      transcribeNow: true,
    );
    expect(out2.error, isNull);
    expect(commits[2]['client_session_id'], commits[0]['client_session_id']);
    expect(commits[3]['client_session_id'], commits[1]['client_session_id']);
  });

  test('an empty held listing does not open a recognizer', () async {
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      power: FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 90)),
    )..debugActivate(settings: const OnDeviceSettings(enabled: true));
    addTearDown(controller.dispose);
    final replay = ServerHeldLocalReplay(
      api: HeldLocalReplayApi(
        baseUrl: 'http://127.0.0.1:1/',
        send: (_) async => http.Response('{"units":[]}', 200),
      ),
      conversations: ConversationApi(baseUrl: 'http://127.0.0.1:1/'),
    );

    final outcome = await replay.drain(
      controller: controller,
      prepareTranscription: (_) async => fail('Opened a recognizer without replay work'),
      transcribeWav: (_, __) async => fail('Decoded without replay work'),
      publish: (_) => fail('Published without replay work'),
      shouldContinue: () => true,
      defaultLanguage: 'en',
      transcribeNow: true,
    );
    expect(outcome.committedUnits, 0);
    expect(outcome.error, isNull);
  });

  test('quarantined and malformed held audio stays uncommitted while healthy audio is replayed', () async {
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      power: FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 90)),
    );
    controller.debugActivate(settings: const OnDeviceSettings(enabled: true));
    addTearDown(controller.dispose);
    final committed = <String>[];
    final replay = ServerHeldLocalReplay(
      api: HeldLocalReplayApi(
        baseUrl: 'http://127.0.0.1:1/',
        send: (req) async {
          if (req.url.contains('/held-audio?')) {
            return http.Response(
                jsonEncode({
                  'units': [
                    for (final (id, captureAt) in [
                      ('poison', 1797100000.0),
                      ('malformed', 1797100030.0),
                      ('healthy', 1797100060.0)
                    ])
                      {
                        'segment_id': id,
                        'capture_at': captureAt,
                        'duration_seconds': 30.0,
                        'source_role': 'backend-sync',
                        'record_origin': false,
                      },
                  ],
                }),
                200);
          }
          if (req.url.endsWith('/audio')) {
            final unit = Uri.parse(req.url).pathSegments.reversed.elementAt(1);
            return http.Response.bytes(utf8.encode(unit), 200);
          }
          if (req.url.endsWith('/commit')) {
            final body = jsonDecode(req.body) as Map<String, dynamic>;
            committed.addAll((body['segment_ids'] as List).cast<String>());
            return http.Response(
                jsonEncode({
                  'conversation_id': 'conv-healthy',
                  'status': 'committed',
                  'committed_segment_ids': committed,
                  'home_visible': true,
                  'segment_count': 1,
                }),
                200);
          }
          return http.Response('', 404);
        },
      ),
      conversations: ConversationApi(
        baseUrl: 'http://127.0.0.1:1/',
        send: (_) async => http.Response(jsonEncode(_fakeConversation('conv-healthy', 'Recovered').toJson()), 200),
      ),
    );
    final outcome = await replay.drain(
      controller: controller,
      transcribeWav: (wav, _) async {
        final unit = utf8.decode(wav);
        if (unit == 'poison') throw const SherpaDecodeQuarantined(SherpaQuarantineScope.chunk);
        if (unit == 'malformed') throw const FormatException('Invalid mono PCM16 WAV');
        return const OnDeviceBatchResult(engine: 'synthetic', text: 'Recovered audio', words: []);
      },
      publish: (_) {},
      shouldContinue: () => true,
      defaultLanguage: 'en',
      activeLocalJobIds: {},
      transcribeNow: true,
    );
    expect(committed, ['healthy']);
    expect(outcome.committedUnits, 1);
    expect(outcome.error, 'held_audio_quarantined');
  });

  test('download failure aborts group before commit and preserves server bytes; 404 endpoint degrades quietly',
      () async {
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      power: FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 90)),
    );
    controller.debugActivate(settings: const OnDeviceSettings(enabled: true));
    addTearDown(controller.dispose);

    var commitCalls = 0;
    final replayErr = ServerHeldLocalReplay(
      api: HeldLocalReplayApi(
        baseUrl: 'http://127.0.0.1:1/',
        send: (req) async {
          if (req.url.contains('/v2/sync-local-files/held-audio?')) {
            return http.Response(
              jsonEncode({
                'units': [
                  {
                    'segment_id': 'sync-err',
                    'capture_at': 1797100000.0,
                    'duration_seconds': 30.0,
                    'source_role': 'backend-sync',
                    'record_origin': false,
                  },
                ],
                'next_cursor': null,
              }),
              200,
            );
          }
          if (req.url.endsWith('/audio')) return http.Response('', 503);
          if (req.url.endsWith('/commit')) commitCalls++;
          return http.Response('', 500);
        },
      ),
      conversations: ConversationApi(baseUrl: 'http://127.0.0.1:1/', send: (_) async => http.Response('', 500)),
    );

    final out = await replayErr.drain(
      controller: controller,
      transcribeWav: (_, __) async => const OnDeviceBatchResult(engine: 'synthetic', text: 'unused', words: []),
      publish: (_) {},
      shouldContinue: () => true,
      defaultLanguage: 'en',
      transcribeNow: true,
    );
    expect(out.error, 'held_audio_server');
    expect(commitCalls, 0);

    // Older backend returning 404 on /held-audio degrades without error.
    final replayOld = ServerHeldLocalReplay(
      api: HeldLocalReplayApi(baseUrl: 'http://127.0.0.1:1/', send: (_) async => http.Response('', 404)),
      conversations: ConversationApi(baseUrl: 'http://127.0.0.1:1/', send: (_) async => http.Response('', 404)),
    );
    final oldOut = await replayOld.drain(
      controller: controller,
      transcribeWav: (_, __) async => const OnDeviceBatchResult(engine: 'synthetic', text: 'unused', words: []),
      publish: (_) {},
      shouldContinue: () => true,
      defaultLanguage: 'en',
      transcribeNow: true,
    );
    expect(oldOut.error, isNull);
    expect(oldOut.committedUnits, 0);
  });

  test('OnDeviceRunner triggers server-held replay with zero local WALs when phone transcription is pinned', () async {
    await PhoneTranscriptionChoice.adopt(
      const CustomSttConfig(provider: SttProvider.onDeviceWhisper),
      SharedPreferencesUtil(),
    );
    final sync = LocalWalSyncImpl(_StubSyncListener());
    await sync.loadForOnDeviceWorker();
    sync.testWals = [];

    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      power: FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 90)),
    );
    controller.debugActivate(settings: const OnDeviceSettings(enabled: false));
    addTearDown(controller.dispose);

    final published = <ServerConversation>[];
    var listCalls = 0;
    final runner = OnDeviceRunner(
      sync: sync,
      controller: controller,
      publish: published.add,
      cloudBaseUrl: 'http://127.0.0.1:1/',
      transcribeChunk: (_, __) async => const OnDeviceBatchResult(
        engine: 'synthetic',
        text: 'Live lane recovered.',
        words: [OnDeviceWord('Live lane recovered.', 0, 1.5)],
      ),
      send: (req) async {
        if (req.url.contains('/v2/sync-local-files/held-audio?')) {
          listCalls++;
          return http.Response(
            jsonEncode({
              'units': [
                {
                  'segment_id': 'live-59',
                  'capture_at': 1797102750.0,
                  'duration_seconds': 20.0,
                  'source_role': 'admission',
                  'record_origin': true,
                  'target_conversation_id': 'conv-17',
                },
              ],
              'next_cursor': null,
            }),
            200,
          );
        }
        if (req.url.endsWith('/audio')) return http.Response.bytes(Uint8List.fromList([1, 2, 3, 4]), 200);
        if (req.url.endsWith('/commit')) {
          return http.Response(
            jsonEncode({
              'conversation_id': 'conv-17',
              'status': 'committed',
              'committed_segment_ids': ['live-59'],
              'rejoined_existing': true,
              'home_visible': true,
              'segment_count': 1,
            }),
            200,
          );
        }
        if (req.url.contains('/v1/conversations/conv-17')) {
          return http.Response(jsonEncode(_fakeConversation('conv-17', 'Live lane recovered.').toJson()), 200);
        }
        return http.Response('', 404);
      },
    );
    addTearDown(runner.dispose);

    await runner.run(transcribeNow: true);
    expect(listCalls, 1);
    expect(published, hasLength(1));
    expect(published.single.id, 'conv-17');
    expect(runner.lastError, isNull);
  });

  test('429 on held-audio list propagates OnDeviceUploadRateLimited backoff', () async {
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      power: FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 90)),
    );
    controller.debugActivate(settings: const OnDeviceSettings(enabled: true));
    addTearDown(controller.dispose);

    final replay = ServerHeldLocalReplay(
      api: HeldLocalReplayApi(
        baseUrl: 'http://127.0.0.1:1/',
        send: (_) async => http.Response('', 429, headers: {'retry-after': '120'}),
      ),
      conversations: ConversationApi(baseUrl: 'http://127.0.0.1:1/', send: (_) async => http.Response('', 404)),
    );

    await expectLater(
      () => replay.drain(
        controller: controller,
        transcribeWav: (_, __) async => const OnDeviceBatchResult(engine: 'synthetic', text: '', words: []),
        publish: (_) {},
        shouldContinue: () => true,
        defaultLanguage: 'en',
        transcribeNow: true,
      ),
      throwsA(isA<OnDeviceUploadRateLimited>()),
    );
  });
}
