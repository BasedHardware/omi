// Reopen Home from each acknowledged preference write, including interrupted repairs and deletes.
// The platform store is separate from the plugin's optimistic in-memory values.
import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/utils/conversation_cache_encode.dart';

const _rows = 'flutter.cachedConversations';
const _owner = 'flutter.cachedConversationsOwner';
const _pending = 'flutter.pendingConversationDeletes:A';
const _confirmed = 'flutter.pendingConversationCacheEvictions:A';

ServerConversation _row(String id, [int day = 20]) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026, 10, day),
      structured: Structured(id, 'Summary'),
      status: ConversationStatus.completed,
    );

class _Disk extends InMemorySharedPreferencesStore {
  _Disk()
      : super.withData({
          'flutter.uid': 'A',
          _owner: 'A',
          _rows: encodeConversationCacheSnapshot([_row('old'), _row('keep')])
        });
  final reject = <String>{};
  void Function()? onRows;

  final cuts = <(String, Map<String, Object>)>[];
  Future<void> tail = Future.value();
  Future<bool> _write(String key, Future<bool> Function() op) {
    final next = tail.then((_) async {
      if (reject.contains(key)) return false;
      final saved = await op();
      cuts.add((key, await super.getAll()));
      return saved;
    });
    tail = next.then((_) {});
    return next;
  }

  @override
  Future<bool> setValue(String type, String key, Object value) {
    if (key == _rows) onRows?.call();
    return _write(key, () => super.setValue(type, key, value));
  }

  @override
  Future<bool> remove(String key) => _write('remove $key', () => super.remove(key));
}

Future<List<String>> _restart(Map<String, Object> disk) async {
  SharedPreferences.setMockInitialValues(disk);
  await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
  final home = ConversationProvider(isSignedIn: () => true);
  try {
    await home.showCachedConversations();
    return home.conversations.map((row) => row.id).toList();
  } finally {
    home.dispose();
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Disk disk;
  late SharedPreferencesUtil prefs;
  final old = _row('old');
  final keep = _row('keep');
  setUp(() async {
    disk = _Disk();
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = disk;
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    await disk.tail;
    disk.cuts.clear();
    prefs = SharedPreferencesUtil();
  });

  ConversationProvider provider() => ConversationProvider(
      isSignedIn: () => true,
      conversationListFetcher: () async => (items: [old, keep], ok: true),
      dailySummariesChecker: () async => false)
    ..conversations = [old, keep]
    ..groupConversationsByDate();

  for (final undo in [true, false]) {
    for (final failure in ['none', _rows, _owner, 'remove $_owner']) {
      test('restart after each write during ${undo ? "Undo" : "refusal and late Undo"}, rejected $failure', () async {
        final home = provider();
        final answer = Completer<bool>();
        final sent = Completer<void>();
        home.conversationDeleteFetcherOverride = (_) {
          sent.complete();
          return answer.future;
        };
        var failures = 0;
        await home.deleteConversationLocally(old, onFailure: () => failures++);
        final deletion = undo ? null : home.deleteConversationOnServer(old.id);
        if (!undo) await sent.future;
        await home.fetchConversations();
        await Future<void>.delayed(Duration.zero);
        await disk.tail;
        final before = await disk.getAll();
        expect(before[_owner], 'A');
        expect(jsonDecode((before[_rows] as List).single)['id'], 'keep');
        disk.cuts.clear();
        disk.reject.add(failure);
        if (!undo) {
          answer.complete(false);
          await deletion;
        }
        await home.undoDeletedConversation(old);
        await disk.tail;
        expect(failures, undo ? 0 : 1);
        expect(sent.isCompleted, !undo);
        expect(home.conversations.map((r) => r.id), unorderedEquals(['old', 'keep']));
        home.dispose();
        for (final (key, state) in disk.cuts) {
          expect(await _restart(state), contains('keep'), reason: 'stopped after $key');
        }
        expect(await _restart(await disk.getAll()), unorderedEquals(failure == _rows ? ['keep'] : ['old', 'keep']));
      });
    }
  }

  test('Undo restores five rows with one replacement of a large saved list', () async {
    final home = provider();
    final extra = [for (var i = 0; i < 5; i++) _row('extra-$i', 21)];
    for (final row in extra) {
      await home.deleteConversationLocally(row);
    }
    await prefs.cacheConversations([for (var i = 0; i < 6800; i++) _row('row-$i')]);
    disk.cuts.clear();
    await Future.wait(extra.map(home.undoDeletedConversation));
    await disk.tail;
    home.dispose();
    expect(disk.cuts.where((cut) => cut.$1 == _rows).map((cut) => (cut.$2[_rows] as List).length), [6805]);
  });

  test('a refused preflight write cancels the request and restores the row', () async {
    final home = provider();
    var sends = 0, failures = 0;
    home.conversationDeleteFetcherOverride = (_) async {
      sends++;
      return true;
    };
    disk.reject.add(_pending);
    await home.deleteConversationLocally(old, onFailure: () => failures++);
    await home.deleteConversationOnServer(old.id);
    expect(sends, 0);
    expect(failures, 1);
    expect(home.conversations.map((r) => r.id), contains('old'));
    home.dispose();
    expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
  });

  for (final failWrites in [false, true]) {
    test('restart at acknowledgement and every later cut, marker and eviction refused=$failWrites', () async {
      final home = provider();
      late Map<String, Object> atRequest;
      home.conversationDeleteFetcherOverride = (_) async {
        atRequest = await disk.getAll();
        if (failWrites) disk.reject.addAll([_confirmed, _rows]);
        return true;
      };
      await home.deleteConversationLocally(old);
      await home.deleteConversationOnServer(old.id);
      await disk.tail;
      home.dispose();
      expect(await _restart(atRequest), ['keep']);
      for (final (key, state) in disk.cuts) {
        expect(await _restart(state), ['keep'], reason: 'stopped after $key');
      }
      if (!failWrites) expect((await disk.getAll())[_pending], isNot(contains('old')));

      await _restart(atRequest);
      var items = <ServerConversation>[];
      var ok = false;
      final reopened = ConversationProvider(
          isSignedIn: () => true,
          dailySummariesChecker: () async => false,
          conversationListFetcher: () async => (items: items, ok: ok));
      await reopened.showCachedConversations();
      for (final step in ['offline', 'empty', 'newer', 'boundary']) {
        ok = step != 'offline';
        items = switch (step) { 'newer' => [_row('new', 21)], 'boundary' => [keep], _ => [] };
        await reopened.fetchConversations();
        await Future<void>.delayed(Duration.zero);
        expect(reopened.conversations.map((r) => r.id), isNot(contains('old')), reason: step);
        expect(prefs.cachedConversations.map((r) => r.id), isNot(contains('old')), reason: step);
      }
      reopened.dispose();
    });
  }

  test('an interrupted request is reconciled by a fresh server row, never replayed', () async {
    final state = await disk.getAll();
    state[_pending] = ['old'];
    expect(await _restart(state), ['keep']);
    final home = provider()..conversations = [];
    await home.fetchConversations();
    await Future<void>.delayed(Duration.zero);
    home.dispose();
    expect(await _restart(await SharedPreferencesStorePlatform.instance.getAll()), unorderedEquals(['old', 'keep']));
  });
  test('a rejected replacement cannot feed a later successful eviction', () async {
    disk.reject.add(_rows);
    expect(await prefs.cacheConversations([_row('rejected')]), isFalse);
    expect(prefs.cachedConversations.map((row) => row.id), unorderedEquals(['old', 'keep']));
    expect((await prefs.loadCachedConversations(expectedOwnerUid: 'A')).map((row) => row.id),
        unorderedEquals(['old', 'keep']));
    disk.reject.clear();
    final home = provider()..conversationDeleteFetcherOverride = (_) async => true;
    await home.deleteConversationLocally(old);
    await home.deleteConversationOnServer(old.id);
    home.dispose();
    expect(await _restart(await disk.getAll()), ['keep']);
  });

  test('a refused first stamp is retried on the next save', () async {
    prefs.uid = 'B';
    disk.reject.add(_owner);
    expect(await prefs.cacheConversations([_row('first-B')]), isFalse);
    expect(prefs.hasCachedConversationsFor('B'), isFalse);
    disk.reject.clear();
    expect(await prefs.cacheConversations([_row('next-B')]), isTrue);
    expect(await _restart(await disk.getAll()), ['next-B']);
  });

  test('switching accounts during the pending write cancels the send', () async {
    final home = provider();
    var sends = 0;
    home.conversationDeleteFetcherOverride = (_) async {
      sends++;
      return true;
    };
    await home.deleteConversationLocally(old);
    final result = home.deleteConversationOnServer(old.id);
    prefs.uid = 'B';
    await result;
    expect(sends, 0);
    home.dispose();
    await prefs.cacheConversations([old]);
    expect(await _restart(await disk.getAll()), ['old']);
  });

  test('a refresh while a delete is in flight cannot clear the pending ID', () async {
    final home = provider();
    final sent = Completer<void>();
    final answer = Completer<bool>();
    home.conversationDeleteFetcherOverride = (_) {
      sent.complete();
      return answer.future;
    };
    await home.deleteConversationLocally(old);
    final deletion = home.deleteConversationOnServer(old.id);
    await sent.future;
    await home.fetchConversations();
    await Future<void>.delayed(Duration.zero);
    await disk.tail;
    expect((await disk.getAll())[_pending], contains('old'));
    answer.complete(false);
    await deletion;
    home.dispose();
    expect((await disk.getAll())[_pending], isNot(contains('old')));
    expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
  });

  test('two refused replacements leave the original rows available for a later repair', () async {
    final home = provider();
    final restore = _row('restore', 21);
    await home.deleteConversationLocally(restore);
    disk.reject.add(_rows);
    final firstAttempt = Completer<void>();
    disk.onRows = () {
      disk.onRows = null;
      firstAttempt.complete();
    };
    final first = prefs.cacheConversations([_row('first')]);
    await firstAttempt.future;
    final second = prefs.cacheConversations([_row('second')]);
    expect(await first, isFalse);
    expect(await second, isFalse);
    disk.reject.clear();
    await home.undoDeletedConversation(restore);
    home.dispose();
    expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep', 'restore']));
  });
}
