import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';

class _TestEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.example.test/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

http.Response retryableProcessingFailure({String retryAfter = '2'}) => http.Response(
      jsonEncode({
        'detail': {'code': 'conversation_processing_retryable', 'message': 'retry'},
      }),
      503,
      headers: {'retry-after': retryAfter},
    );

/// Regression test for #9241: processInProgressConversation() used to
/// crash-report every non-200 response from POST /v1/conversations. A benign
/// 404 — raised when the WS auto-finalize path already consumed the
/// in-progress conversation and cleared its Redis pointer before this
/// client-initiated create ran — flooded crash reporting for a race with no
/// user-visible impact (the conversation was already finalized).
///
/// The production code branches on isBenignInProgressConversationCreateStatus,
/// so exercising that predicate covers the crash-vs-skip decision without the
/// non-injectable makeApiCall / crashReporter singletons.
void main() {
  setUpAll(() => Env.init(_TestEnv()));

  group('finish a detached recording', () {
    http.Response reply(String id, ConversationStatus status) {
      final saved = ServerConversation(
          id: id, createdAt: DateTime.utc(2026, 12, 26), structured: Structured('Saved', ''), status: status);
      return http.Response(jsonEncode({'conversation': saved.toJson(), 'messages': []}), 200);
    }

    test('a large Finish reply crosses the isolate boundary once without capturing the sender', () async {
      final previous = conversationListBackgroundParseBytes;
      addTearDown(() => conversationListBackgroundParseBytes = previous);
      conversationListBackgroundParseBytes = 0;
      final completed = offUiIsolateWorkerCompletions;
      final fallbacks = offUiIsolateFallbacks;
      final result = await processInProgressConversationOutcome(
        finalizeId: 'old',
        sendRequest: (_) async => reply('old', ConversationStatus.processing),
      );
      expect(result.response?.conversation?.id, 'old');
      expect(offUiIsolateWorkerCompletions, completed + 1);
      expect(offUiIsolateFallbacks, fallbacks);
    });

    for (final code in [503, 200, 404, 409]) {
      test('HTTP $code stays on the same ID and never sends a current-recording cut', () async {
        final urls = <String>[];
        final outcome = await processInProgressConversationOutcome(
            finalizeId: 'old',
            liveConversationId: 'new',
            endedAt: DateTime.utc(2026, 12, 26),
            waitBeforeRetry: (_) async {},
            reportUnexpectedResponse: (_) {},
            sendRequest: (request) async {
              urls.add(request.url);
              expect(jsonDecode(request.body), isEmpty);
              expect(request.headers.containsKey('X-Omi-Ended-At'), isFalse);
              if (urls.length > 1) return reply('old', ConversationStatus.processing);
              return code == 200 ? reply('old', ConversationStatus.in_progress) : http.Response('{}', code);
            });
        final retried = code == 200 || code == 503;
        expect(urls, List.filled(retried ? 2 : 1, 'https://api.example.test/v1/conversations/old/finalize'));
        expect(outcome.response?.conversation?.id, retried ? 'old' : null);
      });
    }

    test('account change cancels a retry and a mismatched response never binds', () async {
      var issued = 0;
      var owns = true;
      final cancelled = await processInProgressConversationOutcome(
          finalizeId: 'old',
          canSend: () => owns,
          waitBeforeRetry: (_) async {
            owns = false;
          },
          sendRequest: (_) async {
            issued++;
            return http.Response('{}', 503);
          });
      expect(issued, 1);
      expect(cancelled.response, isNull);
      final wrong = await processInProgressConversationOutcome(
          finalizeId: 'old', sendRequest: (_) async => reply('new', ConversationStatus.processing));
      expect(wrong.response, isNull);
    });
  });

  group('isBenignInProgressConversationCreateStatus', () {
    test('404 is benign (WS already finalized the conversation) — no crash', () {
      expect(isBenignInProgressConversationCreateStatus(404), isTrue);
    });

    test('genuine failures still report a crash', () {
      for (final status in [304, 400, 401, 409, 429, 500, 502, 503]) {
        expect(
          isBenignInProgressConversationCreateStatus(status),
          isFalse,
          reason: 'status $status should not be treated as benign',
        );
      }
    });
  });

  group('processInProgressConversationOutcome', () {
    test('conversation contents reach the caller without entering diagnostics', () async {
      const privateText = 'A private conversation with Alex Example';
      final recording = ServerConversation(
        id: 'example-recording',
        createdAt: DateTime.utc(2026, 11, 24),
        structured: Structured(privateText, ''),
        status: ConversationStatus.in_progress,
      );
      final talker = Logger.instance.talker;
      talker.cleanHistory();
      addTearDown(talker.cleanHistory);
      final outcome = await processInProgressConversationOutcome(
        sendRequest: (_) async => http.Response(jsonEncode({'conversation': recording.toJson(), 'messages': []}), 200),
      );
      expect(outcome.response?.conversation?.structured.title, privateText);
      final logs = talker.history.map((entry) => entry.message).join('\n');
      expect(logs, isNot(contains(privateText)));
      expect(logs, contains('createConversationServer: 200'));
    });

    test('sends the known live window ID and preserves a benign 404 answer', () async {
      final outcome = await processInProgressConversationOutcome(
        liveConversationId: 'live-1',
        sendRequest: (request) async {
          expect(request.method, 'POST');
          expect(jsonDecode(request.body), {'live_conversation_id': 'live-1'});
          return http.Response('', 404);
        },
      );

      expect(outcome.absence, ProcessAbsence.notFound);
      expect(outcome.response, isNull);
    });

    test('end_open_conversation: a stored End with no conversation yet is "result to come", not "not received"',
        () async {
      final recording = ServerConversation(
        id: 'listening-recording',
        createdAt: DateTime.utc(2026, 11, 24),
        structured: Structured('', ''),
        status: ConversationStatus.in_progress,
      );
      http.Response answer(String? accepted) => http.Response(
            jsonEncode({'conversation': recording.toJson(), 'messages': []}),
            200,
            headers: {'content-type': 'application/json', if (accepted != null) endAcceptedHeader: accepted},
          );
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));

      // Off (the baseline): the header is not read; the recording still in progress is the answer.
      ReliabilityExperiments.overrideForTesting(const {});
      var outcome = await processInProgressConversationOutcome(sendRequest: (_) async => answer('pending'));
      expect(outcome.absence, isNull);
      expect(outcome.response?.conversation?.status, ConversationStatus.in_progress);

      ReliabilityExperiments.overrideForTesting({'end_open_conversation'});
      outcome = await processInProgressConversationOutcome(sendRequest: (_) async => answer('pending'));
      expect(outcome.absence, ProcessAbsence.notFound);
      expect(outcome.response, isNull);

      // It names the End time it was stored for, so Home can find the conversation that End closes.
      final endedAt = DateTime.utc(2026, 11, 26, 0, 36, 48, 954);
      outcome =
          await processInProgressConversationOutcome(endedAt: endedAt, sendRequest: (_) async => answer('pending'));
      expect(outcome.endStoredAt, endedAt);
      outcome = await processInProgressConversationOutcome(
          endedAt: endedAt, sendRequest: (_) async => answer('conversation'));
      expect(outcome.endStoredAt, isNull);

      // The End was not stored (no header): the baseline answer, so the app can still say so.
      outcome = await processInProgressConversationOutcome(sendRequest: (_) async => answer(null));
      expect(outcome.absence, isNull);
      expect(outcome.response?.conversation?.status, ConversationStatus.in_progress);

      // The body is the conversation the End closed: used as it is.
      outcome = await processInProgressConversationOutcome(sendRequest: (_) async => answer('conversation'));
      expect(outcome.absence, isNull);
      expect(outcome.response?.conversation?.id, 'listening-recording');
    });

    test('retries the identical in-progress request after the typed 503 and returns its summary', () async {
      final requests = <ApiRequest>[];
      final waits = <Duration>[];
      final row = ServerConversation(
        id: 'conv-retry',
        createdAt: DateTime.utc(2026, 11, 16),
        structured: Structured('Budget Review', 'The team agreed on the Q2 budget.'),
      );

      final outcome = await processInProgressConversationOutcome(
        sendRequest: (request) async {
          requests.add(request);
          if (requests.length == 1) return retryableProcessingFailure();
          return http.Response(
            jsonEncode({'conversation': row.toJson(), 'messages': []}),
            200,
            headers: {'content-type': 'application/json'},
          );
        },
        waitBeforeRetry: (delay) async => waits.add(delay),
      );

      expect(requests, hasLength(2));
      expect(requests[1].url, requests[0].url);
      expect(requests[1].method, requests[0].method);
      expect(requests[1].headers, requests[0].headers);
      expect(requests[1].body, requests[0].body);
      expect(requests[0].method, 'POST');
      expect(requests[0].body, '{}');
      expect(waits, [const Duration(seconds: 2)]);
      expect(outcome.response?.conversation?.id, 'conv-retry');
      expect(outcome.response?.conversation?.structured.title, 'Budget Review');
      expect(outcome.absence, isNull);
    });

    test('stops after one retry when the typed failure repeats', () async {
      final requests = <ApiRequest>[];
      final waits = <Duration>[];

      final outcome = await processInProgressConversationOutcome(
        sendRequest: (request) async {
          requests.add(request);
          return retryableProcessingFailure(retryAfter: '3');
        },
        waitBeforeRetry: (delay) async => waits.add(delay),
      );

      expect(requests, hasLength(2));
      expect(requests[1].body, requests[0].body);
      expect(waits, [const Duration(seconds: 3)]);
      expect(outcome.absence, ProcessAbsence.transport);
      expect(outcome.response, isNull);
    });

    test('does not retry other 503 responses', () async {
      var requests = 0;
      final reported = <http.Response>[];

      final outcome = await processInProgressConversationOutcome(
        sendRequest: (_) async {
          requests++;
          return http.Response('server unavailable', 503);
        },
        waitBeforeRetry: (_) async => fail('unexpected retry'),
        reportUnexpectedResponse: reported.add,
      );

      expect(requests, 1);
      expect(reported, hasLength(1));
      expect(outcome.absence, ProcessAbsence.transport);
    });
  });
}
