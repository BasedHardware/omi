import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/users.dart';

void main() {
  Map<String, String> sent(String path) => Uri.parse('https://api.test/$path').queryParameters;

  const texts = ['Q&A with Bob', 'Meeting #3', 'C++ review', '100% done', 'Plan: a=b?'];

  test('a conversation title reaches the server unchanged', () {
    for (final title in texts) {
      final query = sent(conversationTitlePath('conversation-1', title));
      expect(query, {'title': title});
    }
  });

  test('only the reason code is sent for a legacy thumbs down with a comment', () {
    for (final comment in texts) {
      final query = sent(chatMessageRatingPath('message-1', -1, reason: 'incorrect_or_hallucination: $comment'));
      expect(query, {'message_id': 'message-1', 'value': '-1', 'reason': 'incorrect_or_hallucination'});
    }
  });

  test('all five chat rating codes are accepted only for thumbs down', () {
    const codes = [
      'too_verbose',
      'incorrect_or_hallucination',
      'not_helpful_or_irrelevant',
      'didnt_follow_instructions',
      'other'
    ];
    for (final code in codes) {
      expect(sent(chatMessageRatingPath('m', -1, reason: code)), {'message_id': 'm', 'value': '-1', 'reason': code});
      for (final value in [0, 1]) {
        expect(sent(chatMessageRatingPath('m', value, reason: code)), {'message_id': 'm', 'value': '$value'});
      }
    }
  });

  test('unrecognized chat feedback never becomes a query parameter', () {
    for (final reason in [...texts, 'other&extra=words', 'unknown: more', '', null]) {
      expect(sent(chatMessageRatingPath('m', -1, reason: reason)), {'message_id': 'm', 'value': '-1'});
    }
  });

  test('a rating without a reason sends no reason', () {
    expect(sent(chatMessageRatingPath('message-1', 1)), {'message_id': 'message-1', 'value': '1'});
  });

  test('a summary rating reason reaches the server unchanged', () {
    for (final reason in texts) {
      final query = sent(conversationSummaryRatingPath('conversation-1', -1, reason: reason));
      expect(query, {'memory_id': 'conversation-1', 'value': '-1', 'reason': reason});
    }
  });

  test('a summary rating without a reason sends no reason', () {
    expect(sent(conversationSummaryRatingPath('conversation-1', 1)), {'memory_id': 'conversation-1', 'value': '1'});
  });
}
