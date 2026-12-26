// Reopen Home from each acknowledged preference write, including interrupted repairs and deletes.
// The platform store is separate from the plugin's optimistic in-memory values.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/conversation_delete_receipt.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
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
  Future<void> Function(String key)? beforeWrite;

  final cuts = <(String, Map<String, Object>)>[];
  Future<void> tail = Future.value();
  Future<bool> _write(String key, Future<bool> Function() op) {
    final next = tail.then((_) async {
      await beforeWrite?.call(key);
      if (reject.contains(key)) return false;
      final saved = await op();
      cuts.add((key, await super.getAll()));
      return saved;
    });
    tail = next.then<void>((_) {}, onError: (_) {});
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

  for (final uncertain in [true, false]) {
    test('Undo on Home wins after an older Day swipe and a late reply, uncertain=$uncertain', () async {
      final day = provider();
      final entered = Completer<void>(), reply = Completer<bool>();
      day.conversationDeleteFetcherOverride = (_) {
        entered.complete();
        return reply.future;
      };
      final edited = _row('old')..structured.title = 'New title';
      var page = [edited, keep];
      final home = ConversationProvider(
        isSignedIn: () => true,
        dailySummariesChecker: () async => false,
        conversationListFetcher: () async => (items: page, ok: true),
      );
      await home.fetchConversations();
      await day.deleteConversationLocally(old);
      final sending = day.deleteConversationOnServer(old.id);
      await entered.future;
      day.dispose();
      await home.deleteConversationLocally(home.conversations.singleWhere((r) => r.id == old.id));
      page = [keep];
      await home.fetchConversations();
      await Future<void>.delayed(Duration.zero);
      if (uncertain) disk.reject.add(_rows);
      await home.undoDeletedConversation(edited);
      expect(home.displayedConversations.singleWhere((r) => r.id == old.id).structured.title, 'New title');
      if (uncertain) {
        reply.completeError(const ConversationDeleteUncertain());
      } else {
        reply.complete(false);
      }
      await sending;
      home.dispose();
      expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
      expect(prefs.cachedConversations.singleWhere((r) => r.id == old.id).structured.title, 'New title');
    });
  }

  test('an earlier detail read cannot reverse Undo, even if clearing its pending ID fails', () async {
    final started = Completer<void>(), read = Completer<ServerConversation?>();
    final day = provider()
      ..conversationDeleteFetcherOverride = (_) async {
        throw const ConversationDeleteUncertain();
      }
      ..conversationDetailsFetcherOverride = (_) {
        started.complete();
        return read.future;
      };
    await day.deleteConversationLocally(old);
    final deleting = day.deleteConversationOnServer(old.id);
    await started.future;
    final home = provider();
    await home.deleteConversationLocally(old);
    disk.reject.add(_pending);
    await home.undoDeletedConversation(old);
    read.complete(null);
    await deleting;
    home.dispose();
    day.dispose();
    expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
  });

  test('a failed detail check retries with backoff without replaying DELETE or polling every page', () async {
    await disk.setValue('StringList', _pending, ['old', 'attempt:fixture:old']);
    await _restart(await disk.getAll());
    fakeAsync((time) {
      var reads = 0, sends = 0;
      final home = ConversationProvider(
        foreground: () => true,
        isSignedIn: () => true,
        dailySummariesChecker: () async => false,
        conversationListFetcher: () async => (items: [keep], ok: true),
      )
        ..conversationDeleteFetcherOverride = (_) async {
          sends++;
          return true;
        }
        ..conversationDetailsFetcherOverride = (_) async {
          if (++reads < 3) throw const SocketException('offline');
          return old;
        };
      for (var i = 0; i < 12; i++) {
        home.fetchConversations();
        time.flushMicrotasks();
      }
      expect(reads, 1);
      time.elapse(const Duration(seconds: 2));
      expect(reads, 2);
      time.elapse(const Duration(seconds: 3));
      expect(reads, 2);
      time.elapse(const Duration(seconds: 1));
      expect(home.displayedConversations.map((r) => r.id), unorderedEquals(['old', 'keep']));
      time.elapse(const Duration(minutes: 2));
      expect([reads, sends], [3, 0]);
      home.dispose();
    });
    expect(await _restart(await SharedPreferencesStorePlatform.instance.getAll()), unorderedEquals(['old', 'keep']));
  });

  for (final background in [false, true]) {
    for (final undo in [false, true]) {
      test('an older page cannot undo the edit made before a swipe, background=$background undo=$undo', () async {
        final entered = Completer<void>(), reply = Completer<void>();
        final home = ConversationProvider(
          isSignedIn: () => true,
          dailySummariesChecker: () async => false,
          conversationListFetcher: () async {
            entered.complete();
            await reply.future;
            return (items: [_row('old'), keep], ok: true);
          },
        )..conversationDeleteFetcherOverride = (_) async => false;
        await home.showCachedConversations();
        final fetch = background ? home.forceRefreshConversations() : home.fetchConversations();
        await entered.future;
        final edited = _row('old')..structured.title = 'Edited';
        if (background) {
          home.updateConversationInSortedList(edited);
        } else {
          home.updateConversation(edited);
        }
        await home.deleteConversationLocally(edited);
        reply.complete();
        await fetch;
        await Future<void>.delayed(Duration.zero);
        if (undo) {
          await home.undoDeletedConversation(edited);
        } else {
          await home.deleteConversationOnServer(old.id);
        }
        expect(home.displayedConversations.singleWhere((r) => r.id == old.id).structured.title, 'Edited');
        home.dispose();
        expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
        if (!background) {
          expect(prefs.cachedConversations.singleWhere((r) => r.id == old.id).structured.title, 'Edited');
        }
      });
    }
  }

  for (final undo in [false, true]) {
    test('Day swipes its old row only after Home hid the edit, Undo=$undo', () async {
      final day = provider();
      final fresh = _row('old')..structured.title = 'Edited';
      final home = ConversationProvider(
        isSignedIn: () => true,
        dailySummariesChecker: () async => false,
        conversationListFetcher: () async => (items: [fresh, keep], ok: true),
      )..conversationDeleteFetcherOverride = (_) async => false;
      await home.fetchConversations();
      await home.deleteConversationLocally(fresh);
      await home.fetchConversations();
      await Future<void>.delayed(Duration.zero);
      await disk.tail;
      await day.deleteConversationLocally(old);
      await day.undoDeletedConversation(old);
      day.dispose();
      if (undo) {
        await home.undoDeletedConversation(fresh);
      } else {
        await home.deleteConversationOnServer(old.id);
      }
      home.dispose();
      expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
      expect(prefs.cachedConversations.singleWhere((r) => r.id == old.id).structured.title, 'Edited');
    });
  }

  test('a newer page during DELETE updates the rollback after refusal', () async {
    final entered = Completer<void>(), reply = Completer<bool>();
    final fresh = _row('old')..structured.title = 'During request';
    final home = ConversationProvider(
      isSignedIn: () => true,
      dailySummariesChecker: () async => false,
      conversationListFetcher: () async => (items: [fresh, keep], ok: true),
    )..conversationDeleteFetcherOverride = (_) {
        entered.complete();
        return reply.future;
      };
    await home.deleteConversationLocally(old);
    final op = home.deleteConversationOnServer(old.id);
    await entered.future;
    await home.fetchConversations();
    reply.complete(false);
    await op;
    home.dispose();
    await _restart(await disk.getAll());
    expect(prefs.cachedConversations.singleWhere((r) => r.id == old.id).structured.title, 'During request');
  });

  for (final failure in ['timeout', 'null', '503']) {
    for (final deleteOther in [false, true]) {
      test('lost reply after refresh never restores the deleted row, failure=$failure deleteOther=$deleteOther',
          () async {
        final entered = Completer<void>(), reply = Completer<void>();
        final server = [old, keep];
        var sends = 0, reads = 0;
        final home = ConversationProvider(
          isSignedIn: () => true,
          dailySummariesChecker: () async => false,
          conversationListFetcher: () async => (items: server.toList(), ok: true),
        )
          ..conversationDetailsFetcherOverride = (id) async {
            expect(id, old.id);
            reads++;
            return server.where((r) => r.id == id).firstOrNull;
          }
          ..conversationDeleteFetcherOverride = (id) async {
            if (id == keep.id) {
              server.clear();
              return true;
            }
            return deleteConversationServer(id, send: () async {
              sends++;
              server.removeWhere((r) => r.id == id);
              entered.complete();
              await reply.future;
              if (failure == 'timeout') throw TimeoutException('lost');
              if (failure == '503') return http.Response('', 503);
              return null;
            });
          };
        await home.showCachedConversations();
        await home.deleteConversationLocally(old);
        // The two-row case refreshes before sending. The other refreshes
        // after the server has removed the row, while the reply is pending.
        if (deleteOther) await home.fetchConversations();
        final deletion = home.deleteConversationOnServer(old.id);
        await entered.future;
        if (!deleteOther) await home.fetchConversations();
        reply.complete();
        await deletion;
        expect([sends, reads], [1, 1]);
        if (deleteOther) {
          await home.deleteConversationLocally(keep);
          await home.deleteConversationOnServer(keep.id);
          await home.fetchConversations();
          await home.fetchConversations();
        }
        expect(home.displayedConversations.map((r) => r.id), isNot(contains(old.id)));
        home.dispose();
        expect(await _restart(await disk.getAll()), deleteOther ? isEmpty : equals(['keep']));
        expect(sends, 1);
      });
    }
  }

  for (final switchAccount in [false, true]) {
    test('only the original session can verify a lost reply, switch=$switchAccount', () async {
      final home = provider()
        ..conversationDeleteFetcherOverride = (_) async {
          throw const ConversationDeleteUncertain();
        }
        ..conversationDetailsFetcherOverride = (_) async {
          if (switchAccount) {
            await prefs.saveString('uid', 'B');
            await prefs.saveString('uid', 'A');
          }
          return _row('old')..structured.title = 'Verified';
        };
      await home.deleteConversationLocally(old);
      await home.fetchConversations();
      await home.deleteConversationOnServer(old.id);
      home.dispose();
      await _restart(await disk.getAll());
      expect(prefs.cachedConversations.map((r) => r.structured.title),
          switchAccount ? equals(['keep']) : unorderedEquals(['Verified', 'keep']));
    });
  }

  test('unavailable receipt storage stops a delete before the pending ID can hide a row', () async {
    final temp = await Directory.systemTemp.createTemp('delete-test');
    addTearDown(() => temp.delete(recursive: true));
    await IOOverrides.runZoned(() async {
      var sends = 0, failures = 0;
      final home = provider()
        ..conversationDeleteFetcherOverride = (_) async {
          sends++;
          return false;
        };
      disk.beforeWrite = (key) async {
        if (key == _pending && disk.cuts.isNotEmpty) disk.reject.addAll([_pending, _rows]);
      };
      await home.deleteConversationLocally(old, onFailure: () => failures++);
      await home.deleteConversationOnServer(old.id);
      home.dispose();
      expect([sends, failures], [0, 1]);
      expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
    }, getSystemTempDirectory: () => Directory('${temp.path}/missing'));
  });

  for (final blocked in [true, false]) {
    test('refusal after losing receipt storage recovers without replay, blocked=$blocked', () async {
      final temp = await Directory.systemTemp.createTemp('delete-test');
      addTearDown(() async {
        if (await temp.exists()) await temp.delete(recursive: true);
        if (await File(temp.path).exists()) await File(temp.path).delete();
      });
      await IOOverrides.runZoned(() async {
        var sends = 0;
        final home = provider()
          ..conversationDeleteFetcherOverride = (_) async {
            sends++;
            disk.reject.addAll([_pending, _rows, _confirmed]);
            await temp.delete(recursive: true);
            if (blocked) await File(temp.path).create();
            return false;
          };
        await home.deleteConversationLocally(old);
        await home.deleteConversationOnServer(old.id);
        home.dispose();
        if (!blocked) {
          expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
          return;
        }
        expect(await _restart(await disk.getAll()), ['keep']);
        final reads = <String>[];
        final reopened = ConversationProvider(
          isSignedIn: () => true,
          dailySummariesChecker: () async => false,
          conversationListFetcher: () async => (items: [keep], ok: true),
        )..conversationDetailsFetcherOverride = (id) async {
            reads.add(id);
            return _row(id)..structured.title = 'Verified';
          };
        await reopened.showCachedConversations();
        await reopened.fetchConversations();
        await Future<void>.delayed(Duration.zero);
        expect(reads, [old.id]);
        expect(sends, 1);
        expect(reopened.displayedConversations.map((r) => r.id), unorderedEquals(['old', 'keep']));
        reopened.dispose();
        expect(
            await _restart(await SharedPreferencesStorePlatform.instance.getAll()), unorderedEquals(['old', 'keep']));
      }, getSystemTempDirectory: () => temp);
    });
  }

  test('clearing preferences removes a prior refusal file for a different account after restart', () async {
    final home = provider()
      ..conversationDeleteFetcherOverride = (_) async {
        disk.reject.add(_pending);
        return false;
      };
    await home.deleteConversationLocally(old);
    await home.deleteConversationOnServer(old.id);
    home.dispose();
    final state = await disk.getAll();
    final attempt = (state[_pending] as List).singleWhere((entry) => entry != old.id);
    final receipt = ConversationDeleteReceipt('A', old.id, attempt);
    state['flutter.uid'] = 'B';
    await _restart(state);
    expect(await receipt.exists(), isTrue);
    await prefs.clear();
    expect(await receipt.exists(), isFalse);
  });

  test('failed staging retains the refusal attempt even when saving the list succeeds', () async {
    final home = provider()
      ..conversationDeleteFetcherOverride = (_) async {
        disk.reject.add(_pending);
        return false;
      };
    await home.deleteConversationLocally(old);
    await home.fetchConversations();
    await home.deleteConversationOnServer(old.id);
    home.dispose();
    final state = await disk.getAll();
    expect(state[_pending], contains(old.id));
    expect(state[_rows], hasLength(2));
    expect(await _restart(state), unorderedEquals(['old', 'keep']));
  });

  for (final undo in [true, false]) {
    for (final overlap in [false, true]) {
      test('a server edit while hidden survives restore, Undo=$undo, Day also hidden=$overlap', () async {
        final fresh = _row('old')..structured.title = 'Edited';
        final home = ConversationProvider(
          isSignedIn: () => true,
          conversationListFetcher: () async => (items: [fresh, keep, _row('new')], ok: true),
          dailySummariesChecker: () async => false,
        )..conversationDeleteFetcherOverride = (_) async => false;
        final day = provider();
        if (overlap) {
          await day.deleteConversationLocally(old);
          await home.fetchConversations();
          await Future<void>.delayed(Duration.zero);
        }
        final swipe = overlap ? fresh : old;
        await home.deleteConversationLocally(swipe);
        await home.fetchConversations();
        await Future<void>.delayed(Duration.zero);
        await disk.tail;
        expect(home.conversations.map((r) => r.id), unorderedEquals(['keep', 'new']));
        if (overlap) await day.undoDeletedConversation(old);
        day.dispose();
        if (undo) {
          await home.undoDeletedConversation(swipe);
        } else {
          await home.deleteConversationOnServer(old.id);
        }
        expect(home.displayedConversations.singleWhere((r) => r.id == 'old').structured.title, 'Edited');
        home.dispose();
        expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep', 'new']));
        expect(prefs.cachedConversations.singleWhere((r) => r.id == 'old').structured.title, 'Edited');
      });
    }
  }

  for (final restart in [true, false]) {
    test('stale Day Undo keeps the edited temporary copy, restart=$restart', () async {
      final edited = _row('old')..structured.title = 'Edited';
      await prefs.cacheConversations([edited, keep]);
      final home = ConversationProvider(
        isSignedIn: () => true,
        conversationListFetcher: () async => (items: [edited, keep], ok: true),
        dailySummariesChecker: () async => false,
      )..conversationDeleteFetcherOverride = (_) async => false;
      await home.deleteConversationLocally(edited);
      await home.fetchConversations();
      await Future<void>.delayed(Duration.zero);
      await disk.tail;
      disk.reject.add(_rows);
      await home.deleteConversationOnServer(edited.id);
      home.dispose();
      disk.reject.clear();
      if (restart) await _restart(await disk.getAll());
      final day = provider();
      await day.deleteConversationLocally(old);
      await day.undoDeletedConversation(old);
      day.dispose();
      final state = await SharedPreferencesStorePlatform.instance.getAll();
      expect(state[_pending], isEmpty);
      final saved = (state[_rows] as List).map((value) => ServerConversation.fromJson(jsonDecode(value)));
      expect(saved.singleWhere((row) => row.id == old.id).structured.title, 'Edited');
      expect(await _restart(state), unorderedEquals(['old', 'keep']));
      expect(prefs.cachedConversations.singleWhere((r) => r.id == 'old').structured.title, 'Edited');
    });
  }

  test('a newer saved row and a temporary copy yield exactly one row', () async {
    final state = await disk.getAll();
    state[_pending] = [
      'restore:${encodeConversationCacheSnapshot([old]).single}'
    ];
    state[_rows] = encodeConversationCacheSnapshot([_row('old')..structured.title = 'Newest', keep]);
    await _restart(state);
    final rows = await prefs.loadCachedConversations(expectedOwnerUid: 'A');
    expect(rows.map((r) => r.id), unorderedEquals(['old', 'keep']));
    expect(rows.singleWhere((r) => r.id == 'old').structured.title, 'Newest');
  });

  for (final delayed in [true, false]) {
    test('Day Undo preserves edits and additions from Home, delayed save=$delayed', () async {
      await prefs.cacheConversations([keep]);
      final day = provider();
      final home = ConversationProvider(
        isSignedIn: () => true,
        conversationListFetcher: () async =>
            (items: [_row('old')..structured.title = 'Edited', keep, _row('new')], ok: true),
        dailySummariesChecker: () async => false,
      );
      await day.deleteConversationLocally(old);
      final entered = Completer<void>();
      final release = Completer<void>();
      disk.beforeWrite = (key) async {
        if (key == _rows && !entered.isCompleted) {
          entered.complete();
          await release.future;
        }
      };
      await home.fetchConversations();
      await entered.future;
      if (!delayed) {
        release.complete();
        await disk.tail;
      }
      final undo = day.undoDeletedConversation(old);
      await Future<void>.delayed(Duration.zero);
      if (delayed) release.complete();
      await undo;
      await disk.tail;
      home.dispose();
      day.dispose();
      expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep', 'new']));
      expect(prefs.cachedConversations.singleWhere((row) => row.id == old.id).structured.title, 'Edited');
    });
  }

  for (final undo in [true, false]) {
    test('repair an owned empty list after deleting the last other row, Undo=$undo', () async {
      final home = provider()..conversationDeleteFetcherOverride = (id) async => id == keep.id;
      await home.deleteConversationLocally(old);
      await home.fetchConversations();
      await Future<void>.delayed(Duration.zero);
      await home.deleteConversationLocally(keep);
      await home.deleteConversationOnServer(keep.id);
      expect((await disk.getAll())[_rows], isEmpty);
      if (undo) {
        await home.undoDeletedConversation(old);
      } else {
        await home.deleteConversationOnServer(old.id);
      }
      home.dispose();
      expect(await _restart(await disk.getAll()), ['old']);
    });
  }

  for (final failure in ['reject', 'throw', 'until refresh']) {
    test('retry failed refusal cleanup without repeating DELETE ($failure)', () async {
      var sends = 0, failures = 0, attempts = 0;
      final home = provider();
      home.conversationDeleteFetcherOverride = (_) async {
        sends++;
        disk.beforeWrite = (key) async {
          if (key != _pending) return;
          attempts++;
          if (failure == 'throw' && attempts == 1) throw StateError('storage unavailable');
          if (failure == 'until refresh' || attempts == 1) {
            disk.reject.add(key);
          } else {
            disk.reject.remove(key);
          }
        };
        return false;
      };
      await home.deleteConversationLocally(old, onFailure: () => failures++);
      await home.deleteConversationOnServer(old.id);
      expect(home.conversations.map((row) => row.id), contains('old'));
      if (failure == 'until refresh') {
        disk.beforeWrite = null;
        disk.reject.clear();
        for (var i = 0; i < 2; i++) {
          await home.fetchConversations();
          await Future<void>.delayed(Duration.zero);
          await disk.tail;
        }
      }
      home.dispose();
      expect([sends, failures], [1, 1]);
      expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
    });
  }

  test('a successful cleanup retry removes the refusal receipt before restart', () async {
    expect(await prefs.beginConversationDelete(old.id), isTrue);
    final entries = (await disk.getAll())[_pending] as List;
    final receipt = ConversationDeleteReceipt('A', old.id, entries.singleWhere((entry) => entry != old.id));
    disk.reject.add(_pending);
    await prefs.finishConversationDelete('A', old.id, refused: true);
    expect(await receipt.exists(), isTrue);
    disk.reject.clear();
    await prefs.finishConversationDelete('A', old.id);
    expect(await receipt.exists(), isFalse);
    expect((await disk.getAll())[_pending], isEmpty);
  });

  test('an offline restart distinguishes refusal from success when all later preference writes fail', () async {
    final home = provider();
    var calls = 0;
    home.conversationDeleteFetcherOverride = (_) async {
      calls++;
      disk.reject.addAll([_pending, _confirmed, _rows]);
      return false;
    };
    await home.deleteConversationLocally(old);
    await home.deleteConversationOnServer(old.id);
    home.dispose();
    final state = await disk.getAll();
    expect(state[_pending], contains('old'));
    expect(calls, 1);
    final attempt = (state[_pending] as List).singleWhere((entry) => entry != old.id);
    final receipt = ConversationDeleteReceipt('A', old.id, attempt);
    expect(await receipt.exists(), isTrue);
    disk.reject.clear();
    final retry = provider()
      ..conversationDeleteFetcherOverride = (_) async {
        disk.reject.addAll([_pending, _confirmed, _rows]);
        return true;
      };
    await retry.deleteConversationLocally(old);
    await retry.deleteConversationOnServer(old.id);
    retry.dispose();
    final confirmed = await disk.getAll();
    expect(confirmed[_pending], contains('old'));
    // Simulate a leftover receipt if deleting the old file failed.
    await receipt.record();
    expect(await _restart(confirmed), ['keep']);
    expect(await _restart(state), unorderedEquals(['old', 'keep']));
    expect(await _restart(await SharedPreferencesStorePlatform.instance.getAll()), unorderedEquals(['old', 'keep']));
  });

  test('matching pages retry a cleanup rejected after a restart', () async {
    await disk.setValue('StringList', _pending, ['old']);
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = disk;
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    final home = provider()..conversations = [];
    await home.showCachedConversations();
    expect(home.conversations.map((row) => row.id), ['keep']);
    disk.reject.add(_pending);
    for (var i = 0; i < 3; i++) {
      await home.fetchConversations();
      await Future<void>.delayed(Duration.zero);
      await disk.tail;
      disk.reject.clear();
    }
    home.dispose();
    expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
  });

  test('the session check also protects local-only deletes before commit', () async {
    final controller = OnDeviceTranscriptionController.instance;
    final previous = controller.deleteLocalConversation;
    addTearDown(() => controller.deleteLocalConversation = previous);
    var calls = 0;
    controller.deleteLocalConversation = (_) async {
      calls++;
      return true;
    };
    final home = provider();
    final local = _row('ondevice-old');
    await home.deleteConversationLocally(local);
    prefs.uid = 'B';
    await home.deleteConversationOnServer(local.id);
    home.dispose();
    expect(calls, 0);
  });

  test('a UID changed outside the session setter also supersedes a save', () async {
    final plugin = await SharedPreferences.getInstance();
    final session = prefs.accountSession;
    final saving = prefs.cacheConversations([_row('wrong')]);
    await plugin.setString('uid', 'B');
    expect(prefs.accountSession, session);
    expect(await saving, isFalse);
    expect(jsonDecode(((await disk.getAll())[_rows] as List).first)['id'], 'old');
  });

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
          expect(await _restart(state), unorderedEquals(['old', 'keep']), reason: 'stopped after $key');
        }
        expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
      });
    }
  }

  for (final outcome in ['edit', 'delete again', 'sign out']) {
    test('a temporary refusal copy retires after $outcome', () async {
      final home = provider()..conversationDeleteFetcherOverride = (_) async => false;
      await home.deleteConversationLocally(old);
      await home.fetchConversations();
      await Future<void>.delayed(Duration.zero);
      await disk.tail;
      disk.reject.add(_rows);
      await home.deleteConversationOnServer(old.id);
      expect((await disk.getAll())[_pending], hasLength(1));
      expect(prefs.cachedConversations.map((c) => c.id), unorderedEquals(['old', 'keep']));
      disk.reject.clear();
      if (outcome == 'delete again') {
        home.conversationDeleteFetcherOverride = (_) async => true;
        await home.deleteConversationLocally(old);
        await home.deleteConversationOnServer(old.id);
      } else if (outcome == 'sign out') {
        prefs.clearUserDisplayCache();
      } else {
        await prefs.cacheConversations([_row('old')..structured.title = 'New edit', keep]);
      }
      await disk.tail;
      home.dispose();
      final state = await disk.getAll();
      expect(state[_pending], isEmpty);
      final restored = await _restart(state);
      if (outcome == 'edit') {
        expect(restored, unorderedEquals(['old', 'keep']));
        expect(prefs.cachedConversations.singleWhere((c) => c.id == old.id).structured.title, 'New edit');
      } else {
        expect(restored, outcome == 'sign out' ? isEmpty : ['keep']);
      }
    });
  }

  test('a deferred cleanup cannot drop another pending delete or cross accounts', () async {
    expect(await prefs.beginConversationDelete('old'), isTrue);
    expect(await prefs.beginConversationDelete('keep'), isTrue);
    disk.reject.add(_pending);
    await prefs.finishConversationDelete('A', 'old');
    disk.reject.clear();
    await prefs.saveString('uid', 'B');
    prefs.reconcileConversationDeletes([old, keep]);
    await disk.tail;
    expect((await disk.getAll())[_pending], containsAll(['old', 'keep']));
    await prefs.saveString('uid', 'A');
    prefs.reconcileConversationDeletes([old]);
    await disk.tail;
    expect((await disk.getAll())[_pending], allOf(contains('keep'), isNot(contains('old'))));
  });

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
