import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/providers/finish_streams.dart';
import 'package:omi/services/conversation_summary_stream.dart';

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
        open: (_, __, ___, ____) => events.stream,
        read: (id) async => (item: saved, ok: true, inaccessible: false));
    expect(
        runs.start('raw', tap, (id, result, {required settled}) async {
          expect(settled, isTrue);
          shown.add(id);
        }),
        isTrue);
    expect(runs.start('raw', tap, (_, __, {required settled}) async {}), isFalse);
    events.add(parseSummaryFrame('section: {"id":"window","markdown":"partial"}')!);
    await Future<void>.delayed(Duration.zero);
    expect(FinishFeed.follow('raw'), isNull);
    final reader = streamConversationSummary('window').toList();
    await Future<void>.delayed(Duration.zero);
    expect(shown, isEmpty);
    events.add(SummaryDone(saved.structured, tap, conversationId: 'window', route: 'native'));
    await events.close();
    await Future<void>.delayed(Duration.zero);
    expect(shown, ['window']);
    final seen = await reader;
    expect((seen.first as SummarySection).markdown, 'partial');
    expect(seen.last, isA<SummaryDone>());
    expect(FinishFeed.follow('window'), isNull);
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
        open: (_, __, cancel, ___) {
          cancel.then((_) => closed.complete());
          return events.stream;
        });
    runs.start('raw', tap, (_, __, {required settled}) async => fail('unexpected apply'));
    final reader = streamConversationSummary('raw').toList();
    await Future<void>.delayed(Duration.zero);
    events.add(const SummaryFailed('stream_ended'));
    await events.close();
    await Future<void>.delayed(Duration.zero);
    expect((await reader).single, isA<SummaryFailed>());
    expect(FinishFeed.follow('raw'), isNull);
    runs.clear();
    await closed.future;
    expect(runs.observes(row('window')), isFalse);
  });

  test('a failed writing read takes the existing renderer failure path', () async {
    final events = StreamController<SummaryStreamEvent>();
    final runs = FinishStreams(
      active: () => true,
      open: (_, __, ___, ____) => events.stream,
      read: (_) async => throw StateError('read failed'),
    );
    runs.start('window', tap, (_, __, {required settled}) async => fail('unexpected apply'));
    final reader = streamConversationSummary('window').toList();
    await Future<void>.delayed(Duration.zero);
    events.add(const SummarySection('private', conversationId: 'window'));
    await events.close();
    expect(((await reader).single as SummaryFailed).detail, 'finish_unavailable');
    expect(FinishFeed.follow('window'), isNull);
  });

  test('a locked detail read suppresses the first provisional section', () async {
    final events = StreamController<SummaryStreamEvent>();
    final runs = FinishStreams(
      active: () => true,
      open: (_, __, ___, ____) => events.stream,
      read: (id) async => (item: row(id, locked: true), ok: true, inaccessible: false),
    );
    runs.start('window', tap, (_, __, {required settled}) async => fail('unexpected apply'));
    final reader = streamConversationSummary('window').toList();
    await Future<void>.delayed(Duration.zero);
    events.add(const SummarySection('private', conversationId: 'window'));
    await events.close();
    expect((await reader).single, isA<SummaryFailed>());
    expect(FinishFeed.follow('window'), isNull);
  });

  test('switching accounts prevents preview replay and detaches a pending reader', () async {
    final events = StreamController<SummaryStreamEvent>();
    var signedIn = true;
    final runs = FinishStreams(
      active: () => signedIn,
      open: (_, __, ___, ____) => events.stream,
      read: (id) async => (item: row(id), ok: true, inaccessible: false),
    );
    runs.start('window', tap, (_, __, {required settled}) async => fail('unexpected apply'));
    final reader = streamConversationSummary('window').toList();
    await Future<void>.delayed(Duration.zero);
    signedIn = false;
    expect(FinishFeed.follow('window'), isNull);
    events.add(const SummarySection('private', conversationId: 'window'));
    runs.clear();
    await events.close();
    expect((await reader).single, isA<SummaryFailed>());
  });
}
