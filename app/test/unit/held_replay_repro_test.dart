import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/held_local_replay.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/on_device/held_replay_queue.dart';
import 'package:omi/services/on_device/on_device_segment_upload.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/server_held_local_replay.dart';
import 'package:omi/services/on_device/sherpa_decode_guard.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../support/on_device_fakes.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late OnDeviceTranscriptionController controller;
  late Directory dir;
  const base = 'http://127.0.0.1:1/';
  late List<String> held;
  late List<String> downloads;
  late List<Map<String, dynamic>> commits;
  late DateTime time;
  late bool rateLimited;
  late bool recover;
  late bool conflict;
  late bool ready;
  late bool ownedLocally;
  late bool active;
  int clock() => time.millisecondsSinceEpoch;
  void advance([int minutes = 66]) => time = time.add(Duration(minutes: minutes));
  Future<HeldReplayQueue> reopen() => HeldReplayQueue.open('owner-a');
  late bool loseAck;
  late bool partial;
  late bool abort;
  late int detailReads;
  late bool changeSession;
  late List<String> published;

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('held-replay-test-');
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    FlutterSecureStorage.setMockInitialValues({});
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
      ..debugActivate();
    held = ['speech'];
    time = DateTime.utc(2026, 12, 18);
    rateLimited = recover = conflict = false;
    downloads = [];
    commits = [];
    detailReads = 0;
    published = [];
    changeSession = false;
    ready = true;
    ownedLocally = false;
    active = true;
    loseAck = partial = abort = false;
  });

  tearDown(() async {
    controller.dispose();
    await dir.delete(recursive: true);
  });

  Future<http.Response> send(ApiRequest req) async {
    if (req.url.contains('/held-audio?')) {
      return http.Response(
          jsonEncode({
            'units': [
              for (final (i, id) in held.indexed)
                {'segment_id': id, 'capture_at': 1000 + 30 * i, 'duration_seconds': 30},
            ],
          }),
          200);
    }
    if (req.url.endsWith('/audio')) {
      final id = Uri.parse(req.url).pathSegments.reversed.elementAt(1);
      downloads.add(id);
      if (rateLimited) return http.Response('', 429, headers: {'retry-after': '7200'});
      if (id == 'unavailable') return http.Response('', 503);
      return http.Response.bytes(utf8.encode(id), 200);
    }
    if (req.url.endsWith('/commit')) {
      final body = jsonDecode(req.body) as Map<String, dynamic>;
      commits.add(body);
      if (conflict) return http.Response('', 409);
      if (loseAck) throw TimeoutException('synthetic lost response');
      final ids = (body['segment_ids'] as List).cast<String>();
      return http.Response(
          jsonEncode({
            'conversation_id': 'synthetic',
            'status': 'committed',
            'committed_segment_ids': partial ? [ids.first] : ids,
            'segment_count': partial ? 1 : (body['segments'] as List).length,
            'home_visible': true,
          }),
          200);
    }
    if (req.url.contains('/v1/conversations/')) {
      detailReads++;
      if (changeSession) {
        active = false;
        SharedPreferencesUtil().uid = 'owner-b';
        final row = ServerConversation(
          id: 'synthetic',
          createdAt: DateTime.utc(2026, 12, 18),
          startedAt: DateTime.utc(2026, 12, 18),
          finishedAt: DateTime.utc(2026, 12, 18, 0, 1),
          structured: Structured('Synthetic', 'Synthetic'),
          transcriptSegments: [],
          source: ConversationSource.omi,
        );
        return http.Response(jsonEncode(row.toJson()), 200);
      }
    }
    return http.Response('', 404);
  }

  Future<ServerHeldReplayOutcome> drain({bool rollback = false}) => ServerHeldLocalReplay(
        now: () => time,
        rollback: rollback,
        api: HeldLocalReplayApi(baseUrl: base, send: send, canSend: () => active),
        conversations: ConversationApi(baseUrl: base, send: send),
      ).drain(
        controller: controller,
        prepareTranscription: () async => ready,
        hasLocalClaim: (_) async => ownedLocally,
        transcribeWav: (bytes, _) async {
          final unit = utf8.decode(bytes);
          if (unit == 'invalid') throw const FormatException('synthetic');
          if (unit == 'model') throw const SherpaDecodeQuarantined(SherpaQuarantineScope.model);
          if (unit == 'chunk') throw const SherpaDecodeQuarantined(SherpaQuarantineScope.chunk);
          if (unit == 'empty' && !recover) return const OnDeviceBatchResult(engine: 'fake', text: '', words: []);
          if (unit == 'large') {
            return OnDeviceBatchResult(engine: 'fake', text: '', words: [
              for (var i = 0; i <= 15000; i++) OnDeviceWord(i == 15000 ? 'tail' : 'word', i / 1000, (i + 1) / 1000),
            ]);
          }
          if (abort) active = false;
          return const OnDeviceBatchResult(engine: 'fake', text: 'speech', words: []);
        },
        shouldContinue: () => active,
        defaultLanguage: 'en',
        publish: (row) => published.add(row.id),
        transcribeNow: true,
      );

  test('35 drains download once per unit, one jittered retry then local receipts', () async {
    held = ['empty', 'invalid', 'chunk'];
    for (var i = 0; i < 35; i++) {
      expect((await drain()).committedUnits, 0);
    }
    expect(downloads, held);
    advance(60);
    await drain();
    expect(downloads, held);
    advance(6);
    await drain();
    advance(1440);
    await drain();
    expect(downloads, [...held, ...held]);
    final queue = await reopen();
    expect((await queue.receipts(clock())).map((r) => r.reason), unorderedEquals(['empty', 'invalid', 'quarantined']));
    expect(commits, isEmpty);
  });

  test('a middle 503 preserves sibling progress and offsets', () async {
    held = ['speech', 'unavailable', 'sibling'];
    await drain();
    expect(downloads, held);
    expect(commits.single['segment_ids'], ['speech', 'sibling']);
    expect(commits.single['segments'][1]['start'], 60);
    held = ['unavailable'];
    await drain();
    expect(downloads, hasLength(3));
  });

  test('an interrupted claim survives restart and expires only once', () async {
    abort = true;
    await drain();
    active = true;
    abort = false;
    await drain();
    expect(downloads, ['speech']);
    expect(commits, isEmpty);
    advance();
    expect((await drain()).committedUnits, 1);
    expect(downloads, ['speech', 'speech']);
  });

  test('a lost response freezes membership and session even if a sibling arrives', () async {
    loseAck = true;
    await drain();
    loseAck = false;
    held.add('sibling');
    advance();
    await drain();
    expect(downloads, ['speech', 'sibling']);
    expect(commits, hasLength(3));
    expect(commits[1], commits.first);
    expect(commits.last['segment_ids'], ['sibling']);
    expect(commits.last['segments'].first['start'], 0);
  });

  test('a staged second attempt is ready to commit, not a failure receipt', () async {
    held = ['empty'];
    await drain();
    advance();
    recover = true;
    held.add('model');
    await expectLater(drain(), throwsA(isA<SherpaDecodeQuarantined>()));
    final queue = await reopen();
    expect(await queue.receipts(clock()), isEmpty);
    expect(await queue.requestRetry(heldKey('empty'), clock()), isFalse);
    expect((await drain()).committedUnits, 1);
    expect(downloads, ['empty', 'empty', 'model']);
  });

  test('a lost acknowledgement is reconciled without the manifest or a second GET', () async {
    loseAck = true;
    await drain();
    loseAck = false;
    held.clear();
    await drain();
    expect(commits, hasLength(1));
    advance();
    expect((await drain()).committedUnits, 1);
    expect(commits.last, commits.first);
    expect(detailReads, 1);
    expect(downloads, ['speech']);
  });

  test('501 segments never send a truncated unit', () async {
    held = ['large'];
    await drain();
    advance();
    expect((await drain()).committedUnits, 0);
    expect(commits, isEmpty);
    expect((await (await reopen()).receipts(clock())).single.reason, 'oversized');
  });

  test('partial acknowledgement and conflict do not release custody or publish', () async {
    held.add('sibling');
    partial = true;
    expect((await drain()).committedUnits, 0);
    expect(detailReads, 0);
    advance();
    partial = false;
    conflict = true;
    expect((await drain()).committedUnits, 0);
    final queue = await reopen();
    final receipt = (await queue.receipts(clock())).single;
    expect(receipt.reason, 'commit_failed');
    expect(await queue.requestRetry(receipt.key, clock()), isTrue);
    conflict = false;
    expect((await drain()).committedUnits, 2);
    expect(commits, [commits.first, commits.first, commits.first]);
    expect(downloads, held);
    expect(await queue.receipts(clock()), isEmpty);
  });

  test('local Retry only unlocks the selected unit once', () async {
    held = ['empty', 'invalid'];
    await drain();
    advance();
    await drain();
    final queue = await reopen();
    final key = (await queue.receipts(clock())).firstWhere((r) => r.reason == 'empty').key;
    expect(await queue.requestRetry(key, clock()), isTrue);
    expect(await queue.requestRetry(key, clock()), isFalse);
    recover = true;
    await drain();
    expect(downloads, [...held, ...held, 'empty']);
    expect(commits.single['segment_ids'], ['empty']);
    expect((await queue.receipts(clock())).single.reason, 'invalid');
  });

  test('an account switch during detail loading suppresses the old callback', () async {
    changeSession = true;
    await drain();
    expect(active, isFalse);
    expect(published, isEmpty);
  });

  test('overlapping drains cannot both claim a job', () async {
    await Future.wait([drain(), drain()]);
    expect(downloads, ['speech']);
    expect(commits, hasLength(1));
  });

  test('model quarantine aborts and a prepared prefix survives reopening', () async {
    held = ['speech', 'model'];
    await expectLater(drain(), throwsA(isA<SherpaDecodeQuarantined>()));
    expect(commits, isEmpty);
    expect((await drain()).committedUnits, 1);
    expect(downloads, held);
    expect(commits.single['segment_ids'], ['speech']);
  });

  test('long server delays survive restart and rollback', () async {
    rateLimited = true;
    await expectLater(drain(), throwsA(isA<OnDeviceUploadRateLimited>()));
    rateLimited = false;
    advance();
    await drain(rollback: true);
    expect(downloads, ['speech']);
    advance();
    expect((await drain()).committedUnits, 1);
  });

  test('rollback restores download cadence but retains receipts and frozen requests', () async {
    held = ['empty', 'speech'];
    loseAck = true;
    await drain();
    await drain(rollback: true);
    await drain(rollback: true);
    expect(downloads, ['empty', 'speech', 'empty', 'empty']);
    expect(commits, hasLength(1));
    expect((await (await reopen()).receipts(clock())).single.reason, 'empty');
    advance();
    loseAck = false;
    await drain();
    expect(commits.last, commits.first);
  });

  test('owner isolation, encrypted disk payload and deletion', () async {
    loseAck = true;
    await drain();
    final queue = await reopen();
    final other = await HeldReplayQueue.open('owner-b');
    advance();
    final row = (await queue.batches(clock())).single;
    expect(await other.batches(clock()), isEmpty);
    await expectLater(other.read(row), throwsA(isA<Exception>()));
    for (final f in dir.listSync().whereType<File>()) {
      expect(latin1.decode(await f.readAsBytes()), isNot(contains('speech')));
    }
    await HeldReplayQueue.purge('owner-a');
    expect(await HeldReplayQueue.exists('owner-a'), isFalse);
    expect(await HeldReplayQueue.exists('owner-b'), isTrue);
  });

  test('missing key preserves frozen work without another download', () async {
    loseAck = true;
    await drain();
    FlutterSecureStorage.setMockInitialValues({});
    await expectLater(drain(), throwsStateError);
    expect(await HeldReplayQueue.exists('owner-a'), isTrue);
    expect(downloads, ['speech']);
  });

  test('an expired writer cannot replace the next attempt', () async {
    final queue = await reopen();
    final key = heldKey('speech');
    final first = await queue.claim(key, 1000, clock(), rollback: false);
    advance();
    final second = await queue.claim(key, 1000, clock(), rollback: false);
    expect(await queue.finish(first!, 'empty', clock()), isFalse);
    expect(await queue.finish(second!, 'invalid', clock()), isTrue);
    expect((await queue.receipts(clock())).single.reason, 'invalid');
  });

  test('unavailable recognizer does not spend a GET or consume the first attempt', () async {
    ready = false;
    await drain();
    expect(downloads, isEmpty);
    ready = true;
    expect((await drain()).committedUnits, 1);
  });

  test('a local claim blocks lost-ack replay until the competing work clears', () async {
    loseAck = true;
    await drain();
    advance();
    held.clear();
    loseAck = false;
    ownedLocally = true;
    await drain();
    expect(commits, hasLength(1));
    ownedLocally = false;
    expect((await drain()).committedUnits, 1);
    expect(commits, hasLength(2));
  });

  test('a missing manifest and 409 are never an acknowledgement', () async {
    conflict = true;
    await drain();
    held.clear();
    advance();
    expect((await drain()).committedUnits, 0);
    expect(commits, hasLength(1));
    expect((await (await reopen()).receipts(clock())).single.reason, 'commit_ineligible');
  });
}
