// Reopen Home from acknowledged writes after a delete overlaps a refresh.
// The platform store is separate from the plugin's optimistic in-memory values.
import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/utils/conversation_cache_encode.dart';

class _AuthStub implements AuthService {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

const _rows = 'flutter.cachedConversations';
const _owner = 'flutter.cachedConversationsOwner';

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
  @override
  Future<bool> setValue(String type, String key, Object value) async {
    if (reject.contains(key)) return false;
    return super.setValue(type, key, value);
  }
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
    prefs = SharedPreferencesUtil();
  });

  ConversationProvider provider() => ConversationProvider(
      isSignedIn: () => true,
      conversationListFetcher: () async => (items: [old, keep], ok: true),
      dailySummariesChecker: () async => false)
    ..conversations = [old, keep]
    ..groupConversationsByDate();

  test('Undo keeps the server row when another delete interrupts the background save', () async {
    final entered = Completer<void>(), reply = Completer<bool>();
    final others = [for (var i = 0; i < 30; i++) _row('item$i')];
    final server = _row('old', 23);
    final page = [server, keep, ...others, _row('fresh')];
    await prefs.cacheConversations([old, keep, ...others]);
    final sends = <String>[];
    final home = ConversationProvider(
      isSignedIn: () => true,
      conversationListFetcher: () async => (items: page, ok: true),
      dailySummariesChecker: () async => false,
    )
      ..conversations = [old, keep, ...others]
      ..conversationDeleteFetcherOverride = (id) {
        sends.add(id);
        entered.complete();
        return reply.future;
      };
    addTearDown(home.dispose);
    await home.deleteConversationLocally(keep);
    final deleting = home.deleteConversationOnServer(keep.id);
    await entered.future;
    await home.deleteConversationLocally(old);
    final revision = prefs.cachedConversationsRevision;
    expect(await home.fetchConversations(), isTrue);
    for (var i = 0; i < 30 && revision == prefs.cachedConversationsRevision; i++) {
      await Future<void>.value();
    }
    expect(prefs.cachedConversationsRevision, isNot(revision));
    expect(home.conversations.map((r) => r.id), isNot(contains(old.id)));
    reply.complete(true);
    await deleting;
    await home.undoDeletedConversation(old);
    expect(sends, [keep.id]);
    expect(prefs.cachedConversations.first.createdAt.toUtc(), server.createdAt);
    final saved = await disk.getAll();
    for (var boot = 0; boot < 2; boot++) {
      expect(await _restart(saved), unorderedEquals(['old', 'fresh', ...others.map((r) => r.id)]));
    }
  });

  for (final detail in [404, 402, 200, 503]) {
    test('a lost DELETE reply uses one fresh detail read before restart (GET $detail)', () async {
      Env.overrideApiBaseUrl('https://example.test/');
      addTearDown(Env.clearApiBaseUrlOverride);
      final calls = <String>[];
      final home = provider()
        ..conversationDeleteFetcherOverride = (id) => deleteConversationServer(id,
            execution: ApiExecutionSeams(
                auth: _AuthStub(),
                headers: (req) async => req.headers,
                transport: (req) async {
                  calls.add('${req.method} ${Uri.parse(req.url).path}');
                  if (req.method == 'DELETE') throw TimeoutException('reply lost');
                  return http.Response('{}', detail);
                }));
      await home.deleteConversationLocally(old);
      await home.deleteConversationOnServer(old.id);
      expect(calls, ['DELETE /v1/conversations/old', 'GET /v1/conversations/old']);
      final expected = unorderedEquals([if (detail != 404) 'old', 'keep']);
      expect(home.conversations.map((r) => r.id), expected);
      home.dispose();
      expect(await _restart(await disk.getAll()), expected);
    });
  }

  test('a queued delete cannot leave the original account session', () async {
    final entered = Completer<void>(), reply = Completer<bool>();
    final sends = <String>[];
    final home = provider()
      ..conversationDeleteFetcherOverride = (id) {
        sends.add(id);
        if (id == old.id) entered.complete();
        return reply.future;
      };
    addTearDown(home.dispose);
    await home.deleteConversationLocally(old);
    final first = home.deleteConversationOnServer(old.id);
    await entered.future;
    await home.deleteConversationLocally(keep);
    final second = home.deleteConversationOnServer(keep.id);
    await prefs.saveString('uid', 'B');
    await prefs.saveString('uid', 'A');
    reply.complete(false);
    await Future.wait([first, second]);
    expect(sends, [old.id]);
  });

  test('Undo cannot add the previous account’s row to Home', () async {
    final home = provider();
    addTearDown(home.dispose);
    await home.deleteConversationLocally(old);
    await prefs.saveString('uid', 'B');
    await home.undoDeletedConversation(old);
    expect(home.conversations.map((row) => row.id), [keep.id]);
  });

  test('a same-owner save needs no second owner write', () async {
    disk.reject.add(_owner);
    expect(await prefs.cacheConversations([keep]), isTrue);
    expect(await _restart(await disk.getAll()), [keep.id]);
  });

  test('an accepted save releases the optimistic copy and reads directly from the plugin', () async {
    final plugin = await SharedPreferences.getInstance();
    expect(await prefs.cacheConversations([keep]), isTrue);
    expect(prefs.getStringList('cachedConversations'), same(plugin.get('cachedConversations')));
  });

  for (final fromDay in [false, true]) {
    test('a lost reply cannot write a swipe over the refreshed list, Day and Home: $fromDay', () async {
      final sent = Completer<void>(), reply = Completer<void>();
      final home = provider();
      final deleting = fromDay ? provider() : home;
      var sends = 0;
      deleting.conversationDeleteFetcherOverride = (id) => deleteConversationServer(id, send: () async {
            sends++;
            sent.complete();
            await reply.future;
            if (fromDay) return http.Response('', 503);
            throw TimeoutException('reply lost');
          });
      // The row is still readable while the server finishes the delete.
      deleting.conversationDetailsFetcherOverride = (_) async => old;
      await deleting.deleteConversationLocally(old);
      final action = deleting.deleteConversationOnServer(old.id);
      await sent.future;
      if (fromDay) {
        deleting.dispose();
        await home.deleteConversationLocally(old);
      }
      await home.fetchConversations();
      await Future<void>.delayed(Duration.zero);
      expect(prefs.cachedConversations.map((r) => r.id), ['keep']);
      if (fromDay) await home.undoDeletedConversation(old);
      reply.complete();
      await action;
      home.dispose();
      expect(sends, 1);
      expect(await _restart(await disk.getAll()), ['keep']);
    });
  }

  test('a refusal after leaving and returning to the account leaves its saved rows alone', () async {
    final sent = Completer<void>(), reply = Completer<bool>();
    final home = provider()
      ..conversationDeleteFetcherOverride = (_) {
        sent.complete();
        return reply.future;
      };
    await home.deleteConversationLocally(old);
    final action = home.deleteConversationOnServer(old.id);
    await sent.future;
    await prefs.saveString('uid', 'B');
    await prefs.saveString('uid', 'A');
    reply.complete(false);
    await action;
    home.dispose();
    expect(await _restart(await disk.getAll()), unorderedEquals(['old', 'keep']));
  });

  test('three interrupted deletes cannot hide saved rows that were never confirmed deleted', () async {
    final rows = [_row('one'), _row('two'), _row('three'), keep];
    await prefs.cacheConversations(rows);
    final home = provider()
      ..conversations = [...rows]
      ..conversationDeleteFetcherOverride = (id) => deleteConversationServer(id, send: () async => null);
    for (final row in rows.take(3)) {
      await home.deleteConversationLocally(row);
      await home.deleteConversationOnServer(row.id);
    }
    home.dispose();
    expect(await _restart(await disk.getAll()), unorderedEquals(rows.map((r) => r.id)));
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
}
