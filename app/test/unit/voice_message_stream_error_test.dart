import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/schema/agent_delivery.dart';
import 'package:omi/backend/schema/message.dart';

String _frame(String name, Map<String, dynamic> body) => '$name: ${base64Encode(utf8.encode(jsonEncode(body)))}';

const _routedMessage = {
  'id': 'm1',
  'created_at': '2026-12-22T10:00:00Z',
  'text': 'Book the flight',
  'sender': 'human',
  'type': 'text',
  'plugin_id': null,
  'from_external_integration': false,
  'files': [],
  'files_id': [],
  'memories': [],
  'memories_id': [],
  'ask_for_nps': false,
  'routed_to_agent_key_id': 'key-1',
  'routed_to_agent_name': 'OpenClaw',
  'delivery_status': 'delivered',
  'delivered_at': '2026-12-22T10:00:05Z',
};

void main() {
  group('a question routed to the Lead Agent', () {
    test('the routed frame carries the agent and message, and is not an error', () {
      final chunk = parseVoiceMessageStreamChunk(
        _frame('routed', {
          'agent_key_id': 'key-1',
          'agent_name': 'OpenClaw',
          'message_id': 'm1',
          'delivery_status': 'pending',
        }),
        '1000',
      )!;
      expect(chunk.type, MessageChunkType.routedToAgent);
      expect(chunk.text, 'OpenClaw');
      expect(chunk.messageId, 'm1');
      expect(chunk.errorCode, isNull);
    });

    test('the routed frame carries what became of it and the line about it', () {
      Map<String, dynamic> frame(Object? reply) => {
            'agent_key_id': 'agent:chatgpt',
            'agent_name': 'ChatGPT',
            'message_id': 'm1',
            'delivery_status': 'pending',
            'delivery_error': 'limit',
            'reply': reply,
          };
      final line = {..._routedMessage, 'id': 'line', 'sender': 'ai', 'text': 'ChatGPT is at its limit'};
      final chunk = parseVoiceMessageStreamChunk(_frame('routed', frame(line)), '1000')!;
      expect(chunk.delivery?.agentId, 'agent:chatgpt');
      expect(chunk.delivery?.state, AgentDeliveryState.atLimit);
      expect((chunk.message?.id, chunk.message?.text), ('line', 'ChatGPT is at its limit'));
      final odd = parseVoiceMessageStreamChunk(_frame('routed', frame({'id': 7})), '1000')!;
      expect((odd.type, odd.message), (MessageChunkType.routedToAgent, null));
    });

    test('unreadable details still end the question as sent', () {
      for (final line in ['routed: %%%', 'routed: ${base64Encode(utf8.encode('[]'))}']) {
        expect(parseVoiceMessageStreamChunk(line, '1000')!.type, MessageChunkType.routedToAgent, reason: line);
      }
    });

    test('the message frame and history both carry the routing, and it survives a round trip', () {
      final streamed = parseVoiceMessageStreamChunk(_frame('message', _routedMessage), '1000')!.message!;
      final stored = ServerMessage.fromJson(_routedMessage);
      for (final message in [streamed, stored, ServerMessage.fromJson(stored.toJson())]) {
        expect(message.routedToAgentKeyId, 'key-1');
        expect(message.routedToAgentName, 'OpenClaw');
        expect(message.deliveryStatus, 'delivered');
        expect(message.deliveredAt, DateTime.utc(2026, 12, 22, 10, 0, 5));
        expect(message.delivery?.state, AgentDeliveryState.delivered);
      }
      final failed =
          ServerMessage.fromJson({..._routedMessage, 'delivery_status': 'pending', 'delivery_error': 'something new'});
      expect(ServerMessage.fromJson(failed.toJson()).delivery?.state, AgentDeliveryState.failed);
    });

    test('a message without routing, or with malformed routing, still parses', () {
      final plain = {..._routedMessage}..removeWhere((key, _) => key.startsWith('routed') || key.startsWith('deliver'));
      final message = ServerMessage.fromJson(plain);
      expect(message.routedToAgentName, isNull);
      expect(message.toJson().keys.where((key) => key.startsWith('routed') || key.startsWith('deliver')), isEmpty);
      final odd = ServerMessage.fromJson({..._routedMessage, 'delivery_status': 3, 'delivered_at': 'soon'});
      expect(odd.text, 'Book the flight');
      expect(odd.deliveryStatus, isNull);
      expect(odd.deliveredAt, isNull);
    });
  });

  group('parseVoiceMessageStreamChunk', () {
    test('uses the public message from a typed transcription error frame', () {
      final chunk = parseVoiceMessageStreamChunk(
        'error: {"error":"stt_upstream_error","outcome":"upstream_error","provider":"deepgram",'
            '"retryable":true,"message":"Transcription is temporarily unavailable. Please try again."}',
        'voice-message-id',
      );

      expect(chunk, isNotNull);
      expect(chunk!.messageId, 'voice-message-id');
      expect(chunk.type, MessageChunkType.error);
      expect(chunk.text, 'Transcription is temporarily unavailable. Please try again.');
      expect(chunk.errorCode, 'stt_upstream_error');
    });

    test('retains the no-speech code for localized client recovery', () {
      final chunk = parseVoiceMessageStreamChunk(
        'error: {"error":"no_speech","outcome":"expected_silence","provider":"parakeet",'
            '"retryable":true,"message":"No speech was detected."}',
        'voice-message-id',
      );

      expect(chunk, isNotNull);
      expect(chunk!.type, MessageChunkType.error);
      expect(chunk.errorCode, 'no_speech');
      expect(chunk.text, 'No speech was detected.');
    });

    test('preserves the legacy quota error payload', () {
      final chunk = parseVoiceMessageStreamChunk('error:402:{"detail":{"error":"quota_exceeded"}}', 'voice-message-id');

      expect(chunk, isNotNull);
      expect(chunk!.messageId, 'voice-message-id');
      expect(chunk.type, MessageChunkType.error);
      expect(chunk.text, '{"detail":{"error":"quota_exceeded"}}');
    });

    test('uses the safe generic error for malformed or incomplete typed frames', () {
      final safeMessage = ServerMessageChunk.failedMessage().text;

      for (final line in ['error: not-json', 'error: []', 'error: {"message":42}', 'error: {"message":"   "}']) {
        final chunk = parseVoiceMessageStreamChunk(line, 'voice-message-id');

        expect(chunk, isNotNull, reason: line);
        expect(chunk!.type, MessageChunkType.error, reason: line);
        expect(chunk.text, safeMessage, reason: line);
      }
    });
  });
}
