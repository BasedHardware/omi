import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/structured.dart';

const _unreadable = ['not-json', '[]', '{"id": 42}'];

Person _person(String id) => Person(id: id, name: 'Alex', createdAt: DateTime.utc(2026), updatedAt: DateTime.utc(2026));

Memory _memory(String id) => Memory(
      id: id,
      uid: 'user-1',
      content: 'unsynced',
      category: MemoryCategory.manual,
      createdAt: DateTime.utc(2026),
      updatedAt: DateTime.utc(2026),
      visibility: MemoryVisibility.private,
    );

ServerConversation _conversation(String id) =>
    ServerConversation(id: id, createdAt: DateTime.utc(2026), structured: Structured('Title', 'Overview'));

ServerMessage _message(String id) => ServerMessage(
      id,
      DateTime.utc(2026),
      'hello',
      MessageSender.ai,
      MessageType.text,
      null,
      false,
      const [],
      const [],
      const [],
    );

App _app(String id) => App.fromJson({
      'id': id,
      'uid': 'user-1',
      'name': 'Test App',
      'author': 'Author',
      'description': 'Desc',
      'image': 'https://example.com/icon.png',
      'capabilities': ['chat'],
      'status': 'approved',
      'approved': true,
      'rating_count': 0,
      'enabled': true,
      'deleted': false,
      'is_paid': false,
      'category': 'productivity-and-organization',
    });

Future<SharedPreferencesUtil> _prefs([Map<String, Object> values = const {}]) async {
  SharedPreferences.setMockInitialValues(values);
  await SharedPreferencesUtil.init();
  return SharedPreferencesUtil();
}

Future<void> _appendUnreadable(SharedPreferencesUtil prefs, String key) =>
    prefs.saveStringList(key, [...prefs.getStringList(key), ..._unreadable]);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('cached list getters skip unreadable entries', () {
    test('cachedPeople', () async {
      final prefs = await _prefs();
      prefs.cachedPeople = [_person('p1')];
      await _appendUnreadable(prefs, 'cachedPeople');
      expect(prefs.cachedPeople.map((p) => p.id), ['p1']);
      expect(prefs.getPersonById('p1')?.name, 'Alex');
    });

    test('getPersonById decodes the people once per write', () async {
      final prefs = await _prefs();
      expect(prefs.getPersonById('p1'), isNull);
      prefs.cachedPeople = [_person('p1'), _person('p2')];
      final first = prefs.getPersonById('p1');
      expect(first?.name, 'Alex');
      expect(prefs.getPersonById('p1'), same(first), reason: 'a header asks once per line');
      prefs.addCachedPerson(_person('p3'));
      expect(prefs.getPersonById('p3'), isNotNull);
      prefs.removeCachedPerson('p1');
      expect(prefs.getPersonById('p1'), isNull);
      prefs.clearAccountDisplayData('user-1');
      expect(prefs.getPersonById('p2'), isNull);
      // A new process, or a new account's preferences, never answers from the last one's people.
      final restored = await _prefs({
        'cachedPeople': [jsonEncode(_person('p2').toJson())]
      });
      expect(restored.getPersonById('p2')?.name, 'Alex');
      expect(restored.getPersonById('p1'), isNull);
    });

    test('signing out forgets who had the pendant button, for that account alone', () async {
      final prefs = await _prefs({'uid': 'u1', 'leadAgent/v1/keyId/u1': 'k1', 'leadAgent/v1/keyId/u2': 'k2'});
      prefs.clearUserDisplayCache();
      expect(prefs.getString('leadAgent/v1/keyId/u1'), isEmpty);
      expect(prefs.getString('leadAgent/v1/keyId/u2'), 'k2');
      prefs.clearAccountDisplayData('u2');
      expect(prefs.getString('leadAgent/v1/keyId/u2'), isEmpty);
    });

    test('cachedConversations', () async {
      final prefs = await _prefs({'uid': 'fixture-owner'});
      prefs.cachedConversations = [_conversation('c1')];
      await _appendUnreadable(prefs, 'cachedConversations');
      expect(prefs.cachedConversations.map((c) => c.id), ['c1']);
    });

    test('cachedMessages', () async {
      final prefs = await _prefs();
      prefs.cachedMessages = [_message('m1')];
      await _appendUnreadable(prefs, 'cachedMessages');
      expect(prefs.cachedMessages.map((m) => m.id), ['m1']);
    });

    test('appsList', () async {
      final prefs = await _prefs();
      prefs.appsList = [_app('app-1')];
      await _appendUnreadable(prefs, 'appsList');
      expect(prefs.appsList.map((a) => a.id), ['app-1']);
    });

    test('pendingMemories', () async {
      final prefs = await _prefs({'uid': 'user-1'});
      prefs.pendingMemories = [_memory('pending-1')];
      await _appendUnreadable(prefs, 'pendingMemories:user-1');
      expect(prefs.pendingMemories.map((m) => m.id), ['pending-1']);
    });

    test('cachedMemories ignores retired temporal assessment fields', () async {
      final prefs = await _prefs({'uid': 'user-1'});
      final legacy = _memory('cached-1').toJson()
        ..['as_of'] = DateTime.utc(2026, 9, 12).toIso8601String()
        ..['currency'] = 0.7
        ..['currency_band'] = 'fading'
        ..['belief_computed_at'] = DateTime.utc(2026, 9, 13).toIso8601String();
      await prefs.saveStringList('cachedMemories:user-1', [jsonEncode(legacy)]);

      final cached = prefs.cachedMemories.single;
      expect(cached.id, 'cached-1');
      expect(cached.content, 'unsynced');
      expect(cached.toJson().containsKey('as_of'), isFalse);
      expect(cached.toJson().containsKey('currency'), isFalse);
    });
  });

  test('addCachedPerson still works after a bad entry and rewrites the cache clean', () async {
    final prefs = await _prefs({'cachedPeople': _unreadable});
    prefs.addCachedPerson(_person('p1'));
    expect(prefs.cachedPeople.map((p) => p.id), ['p1']);
    expect(prefs.getStringList('cachedPeople'), hasLength(1));
  });

  test('addPendingMemory works after a bad entry and keeps it', () async {
    final prefs = await _prefs({'uid': 'user-1', 'pendingMemories:user-1': _unreadable});
    prefs.addPendingMemory(_memory('pending-1'));
    expect(prefs.pendingMemories.map((m) => m.id), ['pending-1']);
    expect(prefs.getStringList('pendingMemories:user-1'), hasLength(_unreadable.length + 1));
    expect(prefs.getStringList('pendingMemories:user-1'), containsAll(_unreadable));
  });

  test('removePendingMemory removes only the target and keeps unreadable entries', () async {
    final prefs = await _prefs({'uid': 'user-1'});
    prefs.pendingMemories = [_memory('pending-1'), _memory('pending-2')];
    await _appendUnreadable(prefs, 'pendingMemories:user-1');
    prefs.removePendingMemory('pending-1');
    expect(prefs.pendingMemories.map((m) => m.id), ['pending-2']);
    expect(prefs.getStringList('pendingMemories:user-1'), containsAll(_unreadable));
  });

  group('modifiedConversationDetails', () {
    test('returns null for an unreadable value', () async {
      for (final value in _unreadable) {
        final prefs = await _prefs({'modifiedConversationDetails': value});
        expect(prefs.modifiedConversationDetails, isNull, reason: value);
      }
    });

    test('still returns a readable value', () async {
      final prefs = await _prefs({'modifiedConversationDetails': jsonEncode(_conversation('c1').toJson())});
      expect(prefs.modifiedConversationDetails?.id, 'c1');
    });
  });
}
