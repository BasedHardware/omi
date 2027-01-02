// Verify that malformed wire items cannot discard neighboring transcript data.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcript_payload.dart';
import 'package:omi/services/sockets/transcription_service.dart';

class _Connected implements IPureSocket {
  @override
  PureSocketStatus get status => PureSocketStatus.connected;
  @override
  void setListener(IPureSocketListener listener) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Listener implements ITransctiptSegmentSocketServiceListener {
  final texts = <String>[];
  final events = <String>[];
  @override
  void onSegmentReceived(List<TranscriptSegment> segments) => texts.addAll(segments.map((item) => item.text));
  @override
  void onMessageEventReceived(MessageEvent event) => events.add(event.eventType);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const missingText = {'start': 0, 'end': 1, 'is_user': false};
  final mixed = jsonEncode([
    missingText,
    {...missingText, 'text': 'hello'}
  ]);
  const badEvent = '{"type":42}';
  const goodEvent = '{"type":"later"}';

  test('live socket delivers valid siblings and later events after malformed data', () {
    final service = TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.opus, 'en', _Connected());
    final listener = _Listener();
    service.subscribe(listener, listener);
    service.onMessage(mixed);
    service.onMessage(badEvent);
    service.onMessage(goodEvent);
    expect(listener.texts, ['hello']);
    expect(listener.events, ['later']);
    expect(service.state, SocketServiceState.connected);
  });

  test('native drain continues after broken JSON, malformed items and a failed handler', () async {
    final listener = _Listener();
    await processNativeTranscriptMessages(
      ['{', badEvent, mixed, '{"type":"fail"}', goodEvent],
      (segments) async => listener.onSegmentReceived(segments),
      (event) {
        if (event.eventType == 'fail') throw StateError('handler failed');
        listener.onMessageEventReceived(event);
      },
    );
    expect(listener.texts, ['hello']);
    expect(listener.events, ['later']);
  });
}
