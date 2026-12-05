import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/on_device/on_device_segment_upload.dart';

void main() {
  List<TranscriptSegment> synthetic(int count) => List.generate(
      count,
      (i) => TranscriptSegment(
          id: '$i',
          text: 'synthetic',
          speaker: 'SPEAKER_${i % 2}',
          isUser: i.isEven,
          personId: i.isEven ? null : 'person',
          start: i.toDouble(),
          end: i + .5,
          translations: []));
  test('one request keeps every segment under the stable session and carries no continuation fields', () async {
    final segments = synthetic(500);
    final sent = <Map<String, dynamic>>[];
    expect(
        await uploadOnDeviceSegments(
            baseUrl: 'http://localhost/',
            sessionId: 'session',
            segments: segments,
            metadata: {'started_at': '2026-01-01T00:00:00Z', 'finished_at': '2026-01-01T01:00:00Z'},
            canSend: () => true,
            send: (request) async {
              sent.add(jsonDecode(request.body) as Map<String, dynamic>);
              return http.Response('{"id":"conversation"}', 200);
            }),
        'conversation');
    expect(sent, hasLength(1));
    expect(sent.single['client_session_id'], 'session');
    expect(sent.single.containsKey('chunk_index'), isFalse);
    expect(sent.single.containsKey('chunk_count'), isFalse);
    expect(sent.single['transcript_segments'], segments.map((s) => s.toJson()).toList());
  });
  test('over 500 segments is refused before any send, and failure never returns a completion', () async {
    var calls = 0;
    Future<http.Response> fail(ApiRequest _) async {
      calls++;
      return http.Response('{}', 409);
    }

    await expectLater(
        uploadOnDeviceSegments(
            baseUrl: 'http://localhost/',
            sessionId: 's',
            segments: synthetic(501),
            metadata: {},
            canSend: () => true,
            send: fail),
        throwsStateError);
    expect(calls, 0);
    await expectLater(
        uploadOnDeviceSegments(
            baseUrl: 'http://localhost/',
            sessionId: 's',
            segments: synthetic(10),
            metadata: {},
            canSend: () => true,
            send: fail),
        throwsStateError);
    expect(calls, 1);
  });
  test('account cancellation after the send never returns a completion', () async {
    var current = true, calls = 0;
    await expectLater(
        uploadOnDeviceSegments(
            baseUrl: 'http://localhost/',
            sessionId: 's',
            segments: synthetic(10),
            metadata: {},
            canSend: () => current,
            send: (_) async {
              calls++;
              current = false;
              return http.Response('{"id":"c"}', 200);
            }),
        throwsStateError);
    expect(calls, 1);
  });
}
