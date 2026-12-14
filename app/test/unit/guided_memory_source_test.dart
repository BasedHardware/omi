import 'dart:async';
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

/// Listening started at 9:00:00 in these tests; [second] counts from there.
final _since = DateTime.utc(2026, 12, 12, 9);

Memory _memory(String id, String? conversationId,
        {int second = 0, int? savedSecond, bool deleted = false, String? supersededBy}) =>
    Memory(
      id: id,
      uid: 'reader',
      content: 'memory $id',
      category: MemoryCategory.interesting,
      createdAt: _since.add(Duration(seconds: second)),
      updatedAt: _since.add(Duration(seconds: savedSecond ?? second)),
      conversationId: conversationId,
      visibility: MemoryVisibility.private,
      deleted: deleted,
      supersededBy: supersededBy,
    );

Map<String, dynamic> _row(String id, String? conversationId,
        {int second = 0, int? savedSecond, bool deleted = false, String? supersededBy}) =>
    _memory(id, conversationId, second: second, savedSecond: savedSecond, deleted: deleted, supersededBy: supersededBy)
        .toJson();

/// Answers each ask with the next scripted list of memories; the last one repeats.
class _Source implements GuidedMemorySource {
  _Source(this.script);

  final List<List<Memory>> script;
  int asks = 0;
  DateTime? lastSince;
  String? lastConversationId;

  @override
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId}) async {
    final next = script[asks < script.length ? asks : script.length - 1];
    asks++;
    lastSince = since;
    lastConversationId = conversationId;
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

  ServerGuidedMemorySource serverWith(List<Map<String, dynamic>> rows) =>
      ServerGuidedMemorySource(send: (url, headers) async => http.Response(jsonEncode(rows), 200));

  test('finds the memories by time when the server saved the talk under a new conversation id', () async {
    // The phone holds the live recording's id; the server wrote the finished talk as conv-new.
    final source = serverWith([
      _row('late', 'conv-new', second: 95),
      _row('early', 'conv-new', second: 40),
    ]);
    final lookup = await source.memoriesFor(since: _since, conversationId: 'conv-live');
    expect(lookup.ok, isTrue);
    expect(lookup.memories.map((m) => m.id), ['early', 'late']);
  });

  test('keeps only memories from a conversation made after listening began, without deleted or replaced ones',
      () async {
    final source = serverWith([
      _row('kept', 'conv-new', second: 5),
      _row('before', 'conv-old', second: -120),
      _row('typed', null, second: 10),
      _row('gone', 'conv-new', second: 6, deleted: true),
      _row('old-text', 'conv-new', second: 7, supersededBy: 'kept'),
    ]);
    final lookup = await source.memoriesFor(since: _since);
    expect(lookup.memories.map((m) => m.id), ['kept']);
  });

  test('a small clock difference between phone and server still counts', () async {
    final source = serverWith([_row('skewed', 'conv-new', second: -20)]);
    final lookup = await source.memoriesFor(since: _since);
    expect(lookup.memories.map((m) => m.id), ['skewed']);
  });

  test('the Omi began recording on an earlier screen: memories saved after listening still show', () async {
    // The server dates a memory by its recording's start; a quiet reader's recording began at connect.
    final source = serverWith([
      _row('this-talk', 'conv-new', second: -300, savedSecond: 40),
      _row('saved-before', 'conv-old', second: -300, savedSecond: -200),
      _row('old-touched', 'conv-older', second: -7200, savedSecond: 40),
    ]);
    final lookup = await source.memoriesFor(since: _since);
    expect(lookup.memories.map((m) => m.id), ['this-talk'],
        reason: 'older memories never show, even when the server touched them again');
  });

  test('the conversation id still matches when it is known, as an extra way in', () async {
    final source = serverWith([_row('by-id', 'conv-1', second: -300)]);
    final lookup = await source.memoriesFor(since: _since, conversationId: 'conv-1');
    expect(lookup.memories.map((m) => m.id), ['by-id']);
  });

  test('a failed load is a failure, never an empty list', () async {
    final source = ServerGuidedMemorySource(send: (url, headers) async => http.Response('', 404));
    final lookup = await source.memoriesFor(since: _since, conversationId: 'conv-1');
    expect(lookup.ok, isFalse);
  });

  group('GuidedSaveWatcher', () {
    final m1 = _memory('m1', 'conv-1');
    final m2 = _memory('m2', 'conv-1', second: 1);
    final m1Edited = _memory('m1-edited', 'conv-1');

    GuidedSaveWatcher found(FakeAsync clock, List<List<Memory>> script) {
      final watcher = GuidedSaveWatcher(source: _Source(script));
      watcher.start(Future.value(const ActivationResult(transcript: 'hi', conversationId: 'conv-1')), since: _since);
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

    group('after an edit, the row shows the words the reader saved, never the ones from before', () {
      test('edit saved as a new row; the server still sends the old row and not the new one yet', () {
        fakeAsync((clock) {
          final watcher = found(clock, [
            [m1, m2],
            [m1, m2], // the server has not caught up
          ]);
          final saved = _memory('m1-new', null, second: 5)..content = 'saved words';
          watcher.recordEdit(m1, replacement: saved);
          expect(watcher.memories.map((m) => m.content), contains('saved words'));
          watcher.refresh();
          clock.flushMicrotasks();
          expect(watcher.memories.map((m) => m.id), unorderedEquals(['m1-new', 'm2']));
          expect(watcher.memories.map((m) => m.content), isNot(contains('memory m1')));
          watcher.dispose();
        });
      });

      test('edit saved in place; the server still sends the old words for that row', () {
        fakeAsync((clock) {
          final stale = _memory('m1', 'conv-1'); // same id, old words
          final watcher = found(clock, [
            [m1, m2],
            [stale, m2],
          ]);
          final shown = watcher.memories.firstWhere((m) => m.id == 'm1')..content = 'saved words';
          watcher.recordEdit(shown);
          watcher.refresh();
          clock.flushMicrotasks();
          expect(watcher.memories.firstWhere((m) => m.id == 'm1').content, 'saved words');
          watcher.dispose();
        });
      });

      test('the ask after the edit fails: the saved words still show, and the screen is told at once', () {
        fakeAsync((clock) {
          var told = 0;
          final watcher = found(clock, [
            [m1, m2],
          ]);
          watcher.addListener(() => told++);
          final saved = _memory('m1-new', 'conv-1')..content = 'saved words';
          watcher.recordEdit(watcher.memories.first, replacement: saved);
          expect(told, 1);
          expect(watcher.memories.map((m) => m.id), unorderedEquals(['m1-new', 'm2']));
          watcher.dispose();
        });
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

    test('no conversation id: it still asks by time and shows the memories', () {
      fakeAsync((clock) {
        final source = _Source([
          [],
          [m1],
        ]);
        final watcher = GuidedSaveWatcher(source: source);
        watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
        clock.flushMicrotasks();
        expect(watcher.state, GuidedSaveState.saving);
        expect(watcher.stillChecking, isTrue);
        clock.elapse(const Duration(seconds: 3));
        expect(watcher.state, GuidedSaveState.found);
        expect(source.lastSince, _since);
        expect(source.lastConversationId, isNull);
        watcher.dispose();
      });
    });

    test('a recording that closes after the 45 s window keeps being asked about until the 2 minute end', () {
      fakeAsync((clock) {
        final source = _Source([
          [],
          [],
          [m1],
        ]);
        final finishing = Completer<ActivationResult>();
        final watcher = GuidedSaveWatcher(source: source);
        watcher.start(finishing.future, since: _since);
        clock.elapse(const Duration(seconds: 50));
        expect(watcher.state, GuidedSaveState.stillWriting);
        // finish() gave up without an id; the memories still arrive and show.
        finishing.complete(const ActivationResult(transcript: 'hi'));
        clock.flushMicrotasks();
        expect(watcher.stillChecking, isTrue);
        clock.elapse(const Duration(seconds: 25));
        expect(watcher.state, GuidedSaveState.found);
        expect(watcher.memories.map((m) => m.id), ['m1']);
        watcher.dispose();
      });
    });

    test('after 2 minutes the asks stop and the screen is told', () {
      fakeAsync((clock) {
        final watcher = GuidedSaveWatcher(source: _Source([[]]));
        var notified = 0;
        watcher.addListener(() => notified++);
        watcher.start(Future.value(const ActivationResult(transcript: 'hi', conversationId: 'conv-1')), since: _since);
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
