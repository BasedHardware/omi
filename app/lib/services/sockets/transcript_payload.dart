// Decode untrusted transcript items independently on the live and native BLE paths.
// Keep malformed payload contents out of logs while retaining valid siblings.
import 'dart:convert';

import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/utils/logger.dart';

List<TranscriptSegment> parseTranscriptSegments(List<dynamic> items) {
  final segments = <TranscriptSegment>[];
  for (final item in items) {
    try {
      segments.add(TranscriptSegment.fromJson(item));
    } catch (error) {
      Logger.debug('Skipping malformed transcript segment (${error.runtimeType})');
    }
  }
  return segments;
}

MessageEvent? parseTranscriptEvent(Map<String, dynamic> payload) {
  try {
    return MessageEvent.fromJson(payload);
  } catch (error) {
    Logger.debug('Skipping malformed transcript event (${error.runtimeType})');
    return null;
  }
}

/// Native has already removed the entire batch from its queue. Keep draining
/// even when processing one message fails.
Future<void> processNativeTranscriptMessages(
  List<String> messages,
  Future<void> Function(List<TranscriptSegment>) onSegments,
  void Function(MessageEvent) onEvent,
) async {
  for (final message in messages) {
    try {
      final payload = jsonDecode(message);
      if (payload is List) {
        final segments = parseTranscriptSegments(payload);
        if (segments.isNotEmpty) await onSegments(segments);
      } else if (payload is Map<String, dynamic> && payload.containsKey('type')) {
        final event = parseTranscriptEvent(payload);
        if (event != null) onEvent(event);
      }
    } catch (error) {
      Logger.debug('Skipping native BLE transcript message (${error.runtimeType})');
    }
  }
}
