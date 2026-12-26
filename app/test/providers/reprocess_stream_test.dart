// The streamed reprocess: its frames, how each server answer maps to a result, when it may fall back
// to the blocking request, and what the detail provider shows meanwhile.
import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/summary_fixtures.dart';

String _done(Object payload) => 'done: ${base64.encode(utf8.encode(jsonEncode(payload)))}';

/// Answers each request with the next of [responses] and records the requests.
class _Server {
  _Server(this.responses);

  final List<(int, String, Map<String, String>)> responses;
  final List<http.BaseRequest> requests = [];

  ApiStreamingSeams get seams => ApiStreamingSeams(
        headers: (_) async => {},
        transport: (request) async {
          requests.add(request);
          final (status, body, headers) = responses[requests.length - 1];
          return http.StreamedResponse(Stream.value(utf8.encode(body)), status, headers: headers);
        },
      );
}

void main() {
  setUpAll(() => Env.init(HomeFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TranscriptionPendingConversations.reset();
  });
  tearDown(TranscriptionPendingConversations.reset);

  group('frames', () {
    test('stage, title and chunk decode', () {
      expect((parseSummaryFrame('stage: writing') as SummaryStage).stage, 'writing');
      expect((parseSummaryFrame('title: Q4 Roadmap') as SummaryTitle).title, 'Q4 Roadmap');
      expect((parseSummaryFrame('chunk: ## Plan__CRLF__- ship') as SummaryChunk).delta, '## Plan\n- ship');
    });

    test('a chunk keeps the spaces at both ends', () {
      expect((parseSummaryFrame('chunk:  the launch ') as SummaryChunk).delta, ' the launch ');
    });

    test('done: is a conversation on the reprocess stream and a summary on the summary stream', () {
      final reprocess = _done({'conversation': summaryConversation(overview: 'Café.').toJson()});
      final summary = _done({
        'structured': {'title': 'Planning', 'overview': 'We planned.', 'emoji': '🚀', 'category': 'work'},
      });
      expect((parseReprocessFrame(reprocess) as ReprocessStreamDone).conversation.structured.overview, 'Café.');
      expect((parseSummaryFrame(summary) as SummaryDone).structured.overview, 'We planned.');
      expect(parseReprocessFrame(summary), isA<SummaryFailed>());
      expect(parseSummaryFrame(reprocess), isA<SummaryFailed>());
    });

    test('an error frame keeps its status and typed detail', () {
      final failed = parseReprocessFrame('error: {"status_code": 409, "detail": {"code": "x"}}') as SummaryFailed;
      expect(failed.statusCode, 409);
      expect(jsonDecode(failed.body!)['detail'], {'code': 'x'});
    });
  });

  group('streamReprocessConversation', () {
    Future<(ReprocessResult?, List<SummaryStreamEvent>, _Server)> run(
      List<(int, String, Map<String, String>)> responses, {
      String? appId,
      bool forceOmi = false,
    }) async {
      final server = _Server(responses);
      final events = <SummaryStreamEvent>[];
      final result = await streamReprocessConversation(
        'conv-summary',
        appId: appId,
        forceOmi: forceOmi,
        onEvent: events.add,
        seams: server.seams,
        waitBeforeRetry: (_) async {},
      );
      return (result, events, server);
    }

    test('posts the blocking call\'s query and reports progress, then the conversation', () async {
      final done = _done({'conversation': summaryConversation(overview: 'Done').toJson()});
      final (result, events, server) = await run(
          [(200, 'stage: reading\n\n: heartbeat\n\ntitle: Roadmap\n\nchunk: Hi\n\n$done\n\n', {})],
          appId: 'pg');
      expect(server.requests.single.method, 'POST');
      expect(server.requests.single.url.path, endsWith('/v1/conversations/conv-summary/reprocess/stream'));
      expect(server.requests.single.url.query, 'app_id=pg');
      expect(events.map((e) => e.runtimeType), [SummaryStage, SummaryTitle, SummaryChunk]);
      expect(result, isA<ReprocessSuccess>());
      expect(result!.conversation!.structured.overview, 'Done');
    });

    test('forceOmi asks for Omi only', () async {
      final (_, _, server) = await run([(200, '', {})], forceOmi: true);
      expect(server.requests.single.url.query, 'source=omi');
    });

    test('a 200 JSON answer is the conversation still waiting for its transcript', () async {
      final body = jsonEncode({...summaryConversation().toJson(), 'home_step': 'transcribing'});
      final (result, events, _) = await run([
        (200, body, {'content-type': 'application/json'}),
      ]);
      expect(result, isA<ReprocessTranscriptionPending>());
      expect(result!.conversation!.id, 'conv-summary');
      expect(events, isEmpty);
    });

    test('only a missing route falls back', () async {
      expect((await run([(405, '{"detail":"Method Not Allowed"}', {})])).$1, isNull);
      expect((await run([(404, '{"detail":"Not Found"}', {})])).$1, isNull);
      expect((await run([(404, '', {})])).$1, isNull);

      for (final (status, body) in [
        (404, '{"detail":"Conversation not found"}'),
        (404, '{"detail":"App not found"}'),
        (500, '{"detail":"Internal Server Error"}'),
      ]) {
        final (result, _, server) = await run([(status, body, {})]);
        expect((result as ReprocessFailed).statusCode, status, reason: body);
        expect(server.requests, hasLength(1));
      }
    });

    test('nothing after the stream opened falls back, not even a 404 that looks like a missing route', () async {
      for (final tail in [
        'error: {"status_code": 404, "detail": "Not Found"}\n\n',
        'error: {"status_code": 405, "detail": "Method Not Allowed"}\n\n',
        '',
      ]) {
        final (result, _, server) = await run([(200, 'stage: writing\n\n$tail', {})]);
        expect(result, isA<ReprocessFailed>(), reason: tail);
        expect(server.requests, hasLength(1));
      }
    });

    test('a refusal means the same as an HTTP answer and as an error frame', () async {
      final refusals = <(int, Object, TypeMatcher<ReprocessResult>)>[
        (409, {'code': 'conversation_processing_in_progress'}, isA<ReprocessBusy>()),
        (409, {'code': 'transcription_pending'}, isA<ReprocessTranscriptionPending>()),
        (409, 'App is currently unavailable', isA<ReprocessFailed>()),
        (429, 'Too many requests', isA<ReprocessRateLimited>()),
        (429, {'code': 'byok_quota'}, isA<ReprocessProviderAccountFailure>()),
        (429, {'message': 'Clé épuisée — “quota”'}, isA<ReprocessProviderAccountFailure>()),
        (502, {'code': 'app_result_failed'}, isA<ReprocessFailed>()),
      ];
      for (final (status, detail, expected) in refusals) {
        final http = await run([
          (status, jsonEncode({'detail': detail}), {'content-type': 'application/json; charset=utf-8'}),
        ]);
        expect(http.$1, expected, reason: 'HTTP $status $detail');
        final frame = jsonEncode({'status_code': status, 'detail': detail});
        final streamed = await run([(200, 'stage: reading\n\nerror: $frame\n\n', {})]);
        expect(streamed.$1, expected, reason: 'frame $status $detail');
      }
      expect(TranscriptionPendingConversations.ids.value, contains('conv-summary'));
    });

    test('the typed retryable refusal is sent once more, as the blocking call does', () async {
      final done = _done({'conversation': summaryConversation(overview: 'Done').toJson()});
      final (result, _, server) = await run([
        (503, '{"detail":{"code":"conversation_processing_retryable"}}', {'retry-after': '1'}),
        (200, '$done\n\n', {}),
      ]);
      expect(server.requests, hasLength(2));
      expect(result, isA<ReprocessSuccess>());
    });
  });

  group('the provider', () {
    late int blocking;
    ConversationDetailProvider provider(ConversationReprocessStreamCall stream, {ReprocessResult? blockingResult}) {
      final conversation = summaryConversation();
      return ConversationDetailProvider(
        reprocess: (id, {appId, requireSpeakerReceipt = false, forceOmi = false}) async {
          blocking++;
          return blockingResult ?? const ReprocessFailed();
        },
        reprocessStream: stream,
        fetchConversation: (_) async => conversation,
      )
        ..selectedDate = conversationLocalDayKey(conversation.startedAt!)
        ..setCachedConversation(conversation);
    }

    setUp(() => blocking = 0);

    test('gathers sections and chunks, coalesces their repaints, and clears when done', () async {
      final answer = Completer<ReprocessResult?>();
      late void Function(SummaryStreamEvent) emit;
      final detail = provider((id, {appId, forceOmi = false, required onEvent}) {
        emit = onEvent;
        return answer.future;
      });
      addTearDown(detail.dispose);
      final running = detail.reprocessConversation();
      emit(const SummaryStage('writing'));
      emit(const SummaryTitle(' Roadmap '));
      emit(const SummarySection('## One'));
      emit(const SummarySection('## Two'));
      emit(const SummaryChunk(' and'));
      emit(const SummaryChunk(' more'));
      expect(detail.reprocessStreamStage, 'writing');
      expect(detail.reprocessStreamTitle, 'Roadmap');
      expect(detail.reprocessStreamMarkdown, '## One\n\n## Two and more');
      var repaints = 0;
      detail.addListener(() => repaints++);
      await Future<void>.delayed(const Duration(milliseconds: 150));
      expect(repaints, 1);

      // Another conversation never shows this one's stream.
      detail.setCachedConversation(summaryConversation(id: 'other'));
      expect(detail.reprocessStreamMarkdown, isEmpty);
      expect(detail.generatingTitle, isNull);
      detail.setCachedConversation(summaryConversation());
      expect(detail.reprocessStreamTitle, 'Roadmap');

      answer.complete(ReprocessSuccess(summaryConversation(overview: 'Done')));
      expect(await running, isTrue);
      expect(blocking, 0);
      expect(detail.reprocessStreamStage, isNull);
      expect(detail.reprocessStreamTitle, isNull);
      expect(detail.reprocessStreamMarkdown, isEmpty);
      emit(const SummaryTitle('Late'));
      expect(detail.generatingTitle, isNull);
    });

    test('a failed stream is the failure; the blocking request is not sent', () async {
      final detail = provider((id, {appId, forceOmi = false, required onEvent}) async => const ReprocessBusy());
      addTearDown(detail.dispose);
      expect(await detail.reprocessConversation(), isFalse);
      expect(detail.summaryFailure?.kind, SummaryFailureKind.busy);
      expect(blocking, 0);
    });

    test('the switch sends the blocking request alone', () async {
      ConversationDetailProvider.streamReprocess = false;
      addTearDown(() => ConversationDetailProvider.streamReprocess = true);
      var streams = 0;
      final detail = provider((id, {appId, forceOmi = false, required onEvent}) async {
        streams++;
        return null;
      }, blockingResult: ReprocessSuccess(summaryConversation(overview: 'Done')));
      addTearDown(detail.dispose);
      expect(await detail.reprocessConversation(), isTrue);
      expect((streams, blocking), (0, 1));
    });
  });
}
