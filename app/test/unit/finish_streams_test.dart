import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/providers/finish_streams.dart';

void main() {
  final tap = DateTime.utc(2026, 12, 16);
  ServerConversation row(String id, {bool locked = false}) => ServerConversation.fromJson({
        'id': id,
        'source': 'omi',
        'created_at': tap.toIso8601String(),
        'started_at': tap.toIso8601String(),
        'finished_at': tap.toIso8601String(),
        'kind': 'conversation',
        'status': 'completed',
        'tile_state': 'done',
        'is_locked': locked,
        'v3_recording_ids': ['raw'],
        'structured': {'title': 'Test', 'overview': 'Notes', 'emoji': ''},
        'transcript_segments': <Object>[],
      });

  test('only the committed successor is applied and its first paint counts once', () async {
    final events = StreamController<SummaryStreamEvent>();
    final saved = row('window');
    final shown = <String>[];
    final runs = FinishStreams(
        active: () => true,
        changed: () {},
        open: (_, __, ___, ____) => events.stream,
        read: (id) async => (item: saved, ok: true, inaccessible: false));
    expect(
        runs.start('raw', tap, (id, result) async {
          shown.add(id);
        }),
        isTrue);
    expect(runs.start('raw', tap, (_, __) async {}), isFalse);
    events.add(parseSummaryFrame('section: {"id":"window","markdown":"partial"}')!);
    await Future<void>.delayed(Duration.zero);
    expect(runs.preview('raw'), isNull);
    expect(runs.preview('window'), 'partial');
    expect(shown, isEmpty);
    events.add(SummaryDone(saved.structured, tap, conversationId: 'window', route: 'native'));
    await events.close();
    await Future<void>.delayed(Duration.zero);
    expect(shown, ['window']);
    expect(runs.preview('window'), isNull);
    expect(runs.observes(row('window', locked: true)), isFalse);
    expect(runs.observes(row('other')), isFalse);
    expect(runs.painted(saved, tap.add(const Duration(milliseconds: 4900))),
        {'finish_tap_ms': tap.millisecondsSinceEpoch, 'elapsed_ms': 4900, 'route': 'native'});
    expect(runs.painted(saved, tap), isNull);
  });

  test('disconnect clears partial text and account teardown cancels a pending stream', () async {
    final events = StreamController<SummaryStreamEvent>();
    final closed = Completer<void>();
    final runs = FinishStreams(
        active: () => true,
        changed: () {},
        open: (_, __, cancel, ___) {
          cancel.then((_) => closed.complete());
          return events.stream;
        });
    runs.start('raw', tap, (_, __) async => fail('unexpected apply'));
    events.add(const SummarySection('partial'));
    events.add(const SummaryFailed('stream_ended'));
    await events.close();
    await Future<void>.delayed(Duration.zero);
    expect(runs.preview('raw'), isNull);
    runs.clear();
    await closed.future;
    expect(runs.observes(row('window')), isFalse);
  });
}
