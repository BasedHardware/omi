import 'dart:convert';

import 'package:fake_async/fake_async.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/onboarding/guided_first_memory/first_memory_results.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';

class _Env extends Fake implements EnvFields {
  @override
  String get apiBaseUrl => 'https://example.test/';
}

Memory _memory(String id, String conversationId, {int second = 0, bool deleted = false, String? supersededBy}) =>
    Memory(
      id: id,
      uid: 'reader',
      content: 'memory $id',
      category: MemoryCategory.interesting,
      createdAt: DateTime.utc(2026, 12, 12, 9, 0, second),
      updatedAt: DateTime.utc(2026, 12, 12, 9, 0, second),
      conversationId: conversationId,
      visibility: MemoryVisibility.private,
      deleted: deleted,
      supersededBy: supersededBy,
    );

Map<String, dynamic> _row(String id, String conversationId,
        {int second = 0, bool deleted = false, String? supersededBy}) =>
    _memory(id, conversationId, second: second, deleted: deleted, supersededBy: supersededBy).toJson();

/// Answers each ask with the next scripted list of memories; the last one repeats.
class _Source implements GuidedMemorySource {
  _Source(this.script);

  final List<List<Memory>> script;
  int asks = 0;

  @override
  Future<GuidedMemoryLookup> memoriesFor(String conversationId) async {
    final next = script[asks < script.length ? asks : script.length - 1];
    asks++;
    return GuidedMemoryLookup(ok: true, memories: next);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() => Env.init(_Env()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('keeps only this conversation’s memories, oldest first, without deleted or replaced ones', () async {
    final source = ServerGuidedMemorySource(
      send: (url, headers) async => http.Response(
        jsonEncode([
          _row('late', 'conv-1', second: 5),
          _row('other', 'conv-2'),
          _row('gone', 'conv-1', deleted: true),
          _row('old-text', 'conv-1', supersededBy: 'late'),
          _row('early', 'conv-1', second: 1),
        ]),
        200,
      ),
    );
    final lookup = await source.memoriesFor('conv-1');
    expect(lookup.ok, isTrue);
    expect(lookup.memories.map((m) => m.id), ['early', 'late']);
  });

  test('a failed load is a failure, never an empty list', () async {
    final source = ServerGuidedMemorySource(send: (url, headers) async => http.Response('', 404));
    final lookup = await source.memoriesFor('conv-1');
    expect(lookup.ok, isFalse);
  });

  group('GuidedSaveWatcher', () {
    final m1 = _memory('m1', 'conv-1');
    final m2 = _memory('m2', 'conv-1', second: 1);
    final m1Edited = _memory('m1-edited', 'conv-1');

    GuidedSaveWatcher found(FakeAsync clock, List<List<Memory>> script) {
      final watcher = GuidedSaveWatcher(source: _Source(script));
      watcher.start(Future.value(const ActivationResult(transcript: 'hi', conversationId: 'conv-1')));
      clock.flushMicrotasks();
      expect(watcher.state, GuidedSaveState.found);
      return watcher;
    }

    test('an edit that gives a memory a new id replaces its row, never shows it twice', () {
      fakeAsync((clock) {
        final watcher = found(clock, [
          [m1, m2],
          [m1Edited, m2],
        ]);
        watcher.refresh();
        clock.flushMicrotasks();
        expect(watcher.memories.map((m) => m.id), unorderedEquals(['m1-edited', 'm2']));
        watcher.dispose();
      });
    });

    test('a row the server has not caught up on is kept, not dropped', () {
      fakeAsync((clock) {
        final watcher = found(clock, [
          [m1, m2],
          [m2],
        ]);
        watcher.refresh();
        clock.flushMicrotasks();
        expect(watcher.memories.map((m) => m.id), ['m1', 'm2']);
        watcher.dispose();
      });
    });

    test('no conversation id: still writing at once, no asks, and no "show up here" promise', () {
      fakeAsync((clock) {
        final source = _Source([
          [m1],
        ]);
        final watcher = GuidedSaveWatcher(source: source);
        watcher.start(Future.value(const ActivationResult(transcript: 'hi')));
        clock.flushMicrotasks();
        expect(watcher.state, GuidedSaveState.stillWriting);
        expect(watcher.stillChecking, isFalse);
        clock.elapse(const Duration(minutes: 3));
        expect(source.asks, 0);
        watcher.dispose();
      });
    });

    test('after 2 minutes the asks stop and the screen is told', () {
      fakeAsync((clock) {
        final watcher = GuidedSaveWatcher(source: _Source([[]]));
        var notified = 0;
        watcher.addListener(() => notified++);
        watcher.start(Future.value(const ActivationResult(transcript: 'hi', conversationId: 'conv-1')));
        clock.elapse(const Duration(seconds: 50));
        expect(watcher.state, GuidedSaveState.stillWriting);
        expect(watcher.stillChecking, isTrue);
        final before = notified;
        clock.elapse(const Duration(minutes: 2));
        expect(watcher.stillChecking, isFalse);
        expect(notified, greaterThan(before));
        watcher.dispose();
      });
    });
  });
}
