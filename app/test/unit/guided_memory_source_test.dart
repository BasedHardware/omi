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

/// Answers from a function on each ask, so a test can change what the server holds over time.
class _Script implements GuidedMemorySource {
  _Script(this.next);

  final List<Memory> Function() next;

  @override
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId}) async =>
      GuidedMemoryLookup(ok: true, memories: next());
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

    test('an edit saved as a new row keeps its place: also after the next ask, a later memory and a second edit', () {
      fakeAsync((clock) {
        // Omi dates the new row when it is saved, so by date alone it would go to the end of the list.
        final saved = _memory('m1-new', 'conv-1', second: 60)..content = 'saved words';
        final again = _memory('m1-again', 'conv-1', second: 90)..content = 'saved again';
        final late = _memory('m3', 'conv-2', second: 2);
        var held = [m1, m2];
        final watcher = GuidedSaveWatcher(source: _Script(() => held));
        watcher.start(Future.value(const ActivationResult(transcript: 'hi', conversationId: 'conv-1')), since: _since);
        clock.flushMicrotasks();
        List<String> ids() => [for (final m in watcher.memories) m.id];
        expect(ids(), ['m1', 'm2']);

        watcher.recordEdit(m1, replacement: saved);
        expect(ids(), ['m1-new', 'm2']);
        held = [m2, late, saved];
        watcher.refresh();
        clock.flushMicrotasks();
        expect(ids(), ['m1-new', 'm2', 'm3']);

        watcher.recordEdit(saved, replacement: again);
        held = [m2, late, again];
        watcher.refresh();
        clock.flushMicrotasks();
        expect(ids(), ['m1-again', 'm2', 'm3']);
        watcher.dispose();
      });
    });

    test('an edited row keeps its place also when all memories of the talk carry the same date', () {
      fakeAsync((clock) {
        final a = _memory('a', 'conv-1');
        final b = _memory('b', 'conv-1');
        final saved = _memory('a-new', 'conv-1', second: 60)..content = 'saved words';
        var held = [a, b];
        final watcher = GuidedSaveWatcher(source: _Script(() => held));
        watcher.start(Future.value(const ActivationResult(transcript: 'hi', conversationId: 'conv-1')), since: _since);
        clock.flushMicrotasks();
        watcher.recordEdit(a, replacement: saved);
        held = [b, saved];
        watcher.refresh();
        clock.flushMicrotasks();
        expect([for (final m in watcher.memories) m.id], ['a-new', 'b']);
        watcher.dispose();
      });
    });

    group('memories that arrive after the first ones', () {
      final m3 = _memory('m3', 'conv-2', second: 2);

      test('join the list: memories of a closed conversation never hide the ones still being written', () {
        fakeAsync((clock) {
          // A long quiet closed the first conversation: its memory is ready first, the to-do after.
          final source = _Source([
            [m1],
            [m1, m3],
          ]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          expect(watcher.memories.map((m) => m.id), ['m1']);
          clock.elapse(watcher.checkEvery);
          expect(watcher.memories.map((m) => m.id), ['m1', 'm3']);
          expect(watcher.state, GuidedSaveState.found);
          watcher.dispose();
        });
      });

      test('a memory the server writes a minute later still joins the list', () {
        fakeAsync((clock) {
          var ready = false;
          final source = _Script(() => ready ? [m1, m3] : [m1]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          clock.elapse(const Duration(seconds: 60));
          ready = true; // the second conversation took a minute on the server
          clock.elapse(watcher.quietEvery);
          expect(watcher.memories.map((m) => m.id), ['m1', 'm3']);
          watcher.dispose();
        });
      });

      test('after the first 20 s it asks less often, and stops for good at the time limit', () {
        fakeAsync((clock) {
          final source = _Source([
            [m1],
          ]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          clock.elapse(watcher.keepLookingAfterFound);
          final fast = source.asks;
          expect(fast, lessThanOrEqualTo(1 + 7), reason: 'every 3 s for 20 s');
          clock.elapse(const Duration(seconds: 30));
          expect(source.asks - fast, lessThanOrEqualTo(3), reason: 'then every 10 s');
          clock.elapse(watcher.giveUpAfter);
          final asked = source.asks;
          clock.elapse(const Duration(minutes: 5));
          expect(source.asks, asked, reason: 'nothing asks forever');
          expect(watcher.stillChecking, isFalse);
          expect(watcher.memories.map((m) => m.id), ['m1'], reason: 'what was found stays on screen');
          watcher.dispose();
        });
      });

      test('first memory at 115 s: the next ask is at 118 s, and the limit is still 120 s', () {
        fakeAsync((clock) {
          final askedAt = <int>[];
          final source = _Script(() {
            final now = clock.elapsed.inSeconds;
            askedAt.add(now);
            return [if (now >= 115) m1, if (now >= 117) m3];
          });
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          clock.elapse(const Duration(seconds: 115));
          expect(watcher.memories.map((m) => m.id), ['m1']);
          clock.elapse(const Duration(seconds: 3));
          expect(watcher.memories.map((m) => m.id), ['m1', 'm3'], reason: 'asked again at 118 s');
          clock.elapse(const Duration(minutes: 5));
          expect(askedAt.skipWhile((t) => t < 115), [115, 118], reason: 'no ask after 120 s');
          expect(watcher.stillChecking, isFalse);
          watcher.dispose();
        });
      });

      test('whenever the first memory shows, one ready up to 15 s after it was shows within 3 s', () {
        var checked = 0;
        for (var first = 0; first < 120; first++) {
          for (var gap = 1; gap <= 15; gap++) {
            final second = first + gap;
            fakeAsync((clock) {
              final source = _Script(() {
                final now = clock.elapsed.inSeconds;
                return [if (now >= first) m1, if (now >= second) m3];
              });
              final watcher = GuidedSaveWatcher(source: source);
              watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
              clock.flushMicrotasks();
              while (watcher.state != GuidedSaveState.found && watcher.stillChecking) {
                clock.elapse(const Duration(seconds: 1));
              }
              // 3 s from when both are true: the first shows, and the second is ready.
              final shown = clock.elapsed.inSeconds;
              final due = (shown > second ? shown : second) + 3;
              if (due < watcher.giveUpAfter.inSeconds) {
                checked++;
                clock.elapse(Duration(seconds: due - shown));
                expect(watcher.memories.map((m) => m.id), ['m1', 'm3'], reason: 'first $first s, second $second s');
              }
              watcher.dispose();
            });
          }
        }
        expect(checked, greaterThan(1500), reason: 'only the last seconds before the limit are left out');
      });

      test('the last part was not kept but an earlier part was: it keeps asking until those memories come', () {
        fakeAsync((clock) {
          final source = _Script(() => [if (clock.elapsed.inSeconds >= 10) m1]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'ok', discarded: true)),
              since: _since, hasEarlierPart: true);
          clock.elapse(const Duration(seconds: 9));
          expect(watcher.state, GuidedSaveState.saving);
          clock.elapse(const Duration(seconds: 3));
          expect(watcher.state, GuidedSaveState.found);
          expect(watcher.memories.map((m) => m.id), ['m1']);
          watcher.dispose();
        });
      });

      test('an earlier part whose memories never come: the asks still end', () {
        fakeAsync((clock) {
          final watcher = GuidedSaveWatcher(source: _Script(() => []));
          watcher.start(Future.value(const ActivationResult(transcript: 'ok', discarded: true)),
              since: _since, hasEarlierPart: true);
          clock.elapse(watcher.giveUpAfter);
          expect(watcher.state, GuidedSaveState.stillWriting);
          expect(watcher.stillChecking, isFalse);
          watcher.dispose();
        });
      });

      test('a failed ask after the first memories keeps them on screen and tries again', () {
        fakeAsync((clock) {
          var calls = 0;
          final source = _Script(() {
            calls++;
            if (calls == 2) throw Exception('offline');
            return calls == 1 ? [m1] : [m1, m3];
          });
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          clock.elapse(watcher.checkEvery);
          expect(watcher.memories.map((m) => m.id), ['m1'], reason: 'a failed ask never empties the list');
          expect(watcher.state, GuidedSaveState.found);
          clock.elapse(watcher.checkEvery);
          expect(watcher.memories.map((m) => m.id), ['m1', 'm3']);
          watcher.dispose();
        });
      });

      test('opening a memory to edit stops the asks, so none races the edit', () {
        fakeAsync((clock) {
          final source = _Source([
            [m1],
            [m1, m3],
          ]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          watcher.stopLooking();
          clock.elapse(const Duration(minutes: 1));
          expect(source.asks, 1);
          expect(watcher.memories.map((m) => m.id), ['m1']);
          watcher.dispose();
        });
      });

      test('Edit opened and closed without saving: the asks go on and a later memory still joins', () {
        fakeAsync((clock) {
          var ready = false;
          final source = _Script(() => ready ? [m1, m3] : [m1]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          watcher.stopLooking(); // the sheet opens
          ready = true;
          clock.elapse(const Duration(seconds: 30));
          expect(watcher.memories.map((m) => m.id), ['m1'], reason: 'no ask while the sheet is open');
          watcher.resumeLooking(); // closed without saving
          clock.elapse(watcher.quietEvery);
          expect(watcher.memories.map((m) => m.id), ['m1', 'm3']);
          watcher.dispose();
        });
      });

      test('resuming never asks past the time limit', () {
        fakeAsync((clock) {
          final source = _Source([
            [m1],
          ]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          watcher.stopLooking();
          clock.elapse(watcher.giveUpAfter);
          watcher.resumeLooking();
          final asked = source.asks;
          clock.elapse(const Duration(minutes: 5));
          expect(source.asks, asked);
          watcher.dispose();
        });
      });

      test('a later ask never brings back old words for a row the reader edited', () {
        fakeAsync((clock) {
          final first = _memory('m1', 'conv-1');
          final stale = _memory('m1', 'conv-1');
          final source = _Source([
            [first],
            [stale, m3],
          ]);
          final watcher = GuidedSaveWatcher(source: source);
          watcher.start(Future.value(const ActivationResult(transcript: 'hi')), since: _since);
          clock.flushMicrotasks();
          final shown = watcher.memories.first..content = 'saved words';
          watcher.recordEdit(shown);
          watcher.refresh();
          clock.flushMicrotasks();
          expect(watcher.memories.firstWhere((m) => m.id == 'm1').content, 'saved words');
          expect(watcher.memories.map((m) => m.id), ['m1', 'm3']);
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
