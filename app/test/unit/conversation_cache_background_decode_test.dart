import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/utils/off_ui_isolate.dart';

ServerConversation _conversation(String id, {int segments = 0}) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026, 10, 20),
      structured: Structured('Synthetic $id', 'Synthetic summary'),
      transcriptSegments: [
        for (var i = 0; i < segments; i++)
          TranscriptSegment(
              id: '$id-$i',
              text: 'Synthetic transcript $i',
              speaker: 'SPEAKER_00',
              isUser: true,
              personId: null,
              translations: [],
              start: i * 5.0,
              end: i * 5.0 + 4),
      ],
    );

Future<SharedPreferencesUtil> _prefs(Map<String, Object> values) async {
  SharedPreferences.setMockInitialValues({'uid': 'fixture-owner', ...values});
  await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
  return SharedPreferencesUtil();
}

class _RejectingConversationCache extends InMemorySharedPreferencesStore {
  _RejectingConversationCache(super.data, {required this.throwOnLegacyWrite}) : super.withData();

  final bool throwOnLegacyWrite;

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    if (key == 'flutter.cachedConversations') return false;
    if (key == 'flutter.cachedMemories') {
      if (throwOnLegacyWrite) throw StateError('Legacy cache write failed');
      return false;
    }
    return super.setValue(valueType, key, value);
  }
}

// Replay the persisted state after each operation, independent of the plugin's optimistic map.
class _SwitchStore extends InMemorySharedPreferencesStore {
  _SwitchStore(this.reject)
      : super.withData({
          'flutter.uid': 'A',
          owner: 'A',
          rows: [jsonEncode(_conversation('A-old').toJson())],
        });

  static const owner = 'flutter.cachedConversationsOwner';
  static const rows = 'flutter.cachedConversations';
  final Set<String> reject;
  final states = <(String, Map<String, Object>)>[];
  Future<void> tail = Future.value();

  Future<bool> _write(String key, Future<bool> Function() write) {
    final next = tail.then((_) async {
      final saved = !reject.contains(key) && await write();
      states.add((key, await getAll()));
      return saved;
    });
    tail = next.then((_) {});
    return next;
  }

  @override
  Future<bool> remove(String key) => key == owner ? _write(key, () => super.remove(key)) : super.remove(key);

  @override
  Future<bool> setValue(String type, String key, Object value) => key == owner || key == rows
      ? _write(key, () => super.setValue(type, key, value))
      : super.setValue(type, key, value);
}

class _DelayedConversationCache extends InMemorySharedPreferencesStore {
  _DelayedConversationCache(super.data) : super.withData();

  final started = Completer<void>();
  final release = Completer<void>();

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    if (key == 'flutter.cachedConversations' && !started.isCompleted) {
      started.complete();
      await release.future;
    }
    return super.setValue(valueType, key, value);
  }
}

/// Runs [during] once, right after one step of saving the list reached the disk: storage keeps the
/// order writes were sent in.
class _InterruptedConversationCache extends InMemorySharedPreferencesStore {
  _InterruptedConversationCache(super.data, {required this.step, required this.during}) : super.withData();

  final String step;
  final Future<void> Function() during;
  bool _ran = false;

  Future<void> _at(String reached) async {
    if (_ran || reached != step) return;
    _ran = true;
    await during();
  }

  @override
  Future<bool> remove(String key) async {
    final removed = await super.remove(key);
    if (key == 'flutter.cachedConversationsOwner') await _at('owner mark removed');
    return removed;
  }

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    final saved = await super.setValue(valueType, key, value);
    if (key == 'flutter.cachedConversations') await _at('list written');
    return saved;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() {
    offUiIsolateFallbacks = 0;
    SharedPreferencesUtil.cachedConversationsBackgroundDecodeThreshold = 1;
    SharedPreferencesUtil.cachedConversationsBackgroundEncodeThreshold = 1;
  });
  tearDown(() {
    SharedPreferencesUtil.cachedConversationsBackgroundDecodeThreshold = 64 * 1024;
    SharedPreferencesUtil.cachedConversationsBackgroundEncodeThreshold = 20;
  });

  test('2000 conversations with 60 segments cross the worker without inline fallback', () async {
    final encoded = [for (var i = 0; i < 2000; i++) jsonEncode(_conversation('fixture-$i', segments: 60).toJson())];
    final prefs = await _prefs({'cachedConversations': encoded});
    final restored = await prefs.loadCachedConversations();
    expect(restored, hasLength(2000));
    expect(restored.first.id, 'fixture-0');
    expect(restored.last.id, 'fixture-1999');
    expect(restored.every((conversation) => conversation.transcriptSegments.length == 60), isTrue);
    expect(offUiIsolateFallbacks, 0);
    expect(prefs.getStringList('cachedConversations'), encoded);
  });

  // Home's battery pill, the Settings dot and the pendant reconnect listen for as long as they are on
  // screen. The cache work once carried those listeners along and silently ran on the UI isolate.
  test('the cache is saved, read and evicted off the UI isolate while Home listens for the saved Omi', () async {
    SharedPreferencesUtil.cachedConversationsBackgroundEncodeThreshold = 20;
    final prefs = await _prefs({});
    final listeners = [prefs.accountBtDeviceChanges.listen((_) {}), prefs.deviceChanges.listen((_) {})];
    addTearDown(() => Future.wait([for (final listener in listeners) listener.cancel()]));
    var done = offUiIsolateWorkerCompletions;

    await prefs.cacheConversations([for (var i = 0; i < 20; i++) _conversation('fixture-$i')]);
    expect(offUiIsolateWorkerCompletions, ++done);
    expect(await prefs.loadCachedConversations(), hasLength(20));
    expect(offUiIsolateWorkerCompletions, ++done);
    expect(await prefs.evictCachedConversation('fixture-0'), isTrue);
    expect(offUiIsolateWorkerCompletions, ++done);
    expect(prefs.getStringList('cachedConversations'), hasLength(19));
    expect(offUiIsolateFallbacks, 0);
  });

  test('corrupt rows are skipped in order without rewriting the source cache', () async {
    final encoded = [
      jsonEncode(_conversation('a').toJson()),
      'not-json',
      '[]',
      '{"id":42}',
      jsonEncode(_conversation('b').toJson())
    ];
    final prefs = await _prefs({'cachedConversations': encoded});
    expect((await prefs.loadCachedConversations()).map((row) => row.id), ['a', 'b']);
    expect(prefs.getStringList('cachedConversations'), encoded);
    expect(offUiIsolateFallbacks, 0);
  });

  test('a racing cache write retries the new snapshot', () async {
    final prefs = await _prefs({
      'cachedConversations': [jsonEncode(_conversation('old').toJson())]
    });
    final pending = prefs.loadCachedConversations();
    prefs.cachedConversations = [_conversation('new')];
    expect((await pending).map((row) => row.id), ['new']);
  });

  for (final rejected in [
    <String>{},
    {_SwitchStore.owner},
    {_SwitchStore.rows},
    {_SwitchStore.owner, _SwitchStore.rows}
  ]) {
    test('switch never assigns the previous list to the new account, refused: $rejected', () async {
      final store = _SwitchStore(rejected);
      SharedPreferences.setMockInitialValues({});
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
      final prefs = SharedPreferencesUtil();
      final saving = prefs.cacheConversations([_conversation('A-new')]);
      prefs.uid = 'B';
      prefs.clearAccountDisplayData('A');
      await saving;
      await store.tail;

      expect(store.states.map((s) => s.$1), [_SwitchStore.owner, _SwitchStore.rows]);
      for (final (_, disk) in store.states) {
        expect(disk[_SwitchStore.owner], isNot('B'));
        SharedPreferences.setMockInitialValues(disk);
        await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
        expect(prefs.uid, 'B');
        final home = ConversationProvider(isSignedIn: () => true);
        addTearDown(home.dispose);
        expect(await home.showCachedConversations(), isFalse);
        expect(home.conversations, isEmpty);
      }
      final last = store.states.last.$2;
      expect(last[_SwitchStore.owner], rejected.contains(_SwitchStore.owner) ? 'A' : null);
      expect(last[_SwitchStore.rows], rejected.contains(_SwitchStore.rows) ? hasLength(1) : isEmpty);
    });
  }

  test('a refused stamp removal still blocks the next account from writing under the old stamp', () async {
    final store = _SwitchStore({_SwitchStore.owner});
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    final prefs = SharedPreferencesUtil()..uid = 'B';
    prefs.clearAccountDisplayData('A');
    await store.tail;
    await prefs.cacheConversations([_conversation('B-new')]);
    final disk = await store.getAll();
    expect(disk[_SwitchStore.owner], 'A');
    expect(disk[_SwitchStore.rows], isEmpty);
  });

  test('a rejected replacement cannot publish the incoming owner over old rows', () async {
    final store = _SwitchStore({_SwitchStore.rows});
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    final prefs = SharedPreferencesUtil()..uid = 'B';
    await prefs.cacheConversations([_conversation('B-new')]);
    final disk = await store.getAll();
    expect(disk[_SwitchStore.owner], isNull);
    expect(jsonDecode((disk[_SwitchStore.rows] as List).single)['id'], 'A-old');
  });

  test('display clear invalidates an admitted decode', () async {
    final prefs = await _prefs({
      'cachedConversations': [jsonEncode(_conversation('old').toJson())]
    });
    final pending = prefs.loadCachedConversations();
    prefs.clearUserDisplayCache();
    expect(await pending, isEmpty);
    expect(prefs.uid, isEmpty);
  });

  test('full clear invalidates decode before its asynchronous cleanup completes', () async {
    final prefs = await _prefs({
      'cachedConversations': [jsonEncode(_conversation('old').toJson())]
    });
    final pending = prefs.loadCachedConversations();
    await prefs.clear();
    expect(await pending, isEmpty);
  });

  test('owner replacement and reinitialization reject old reads', () async {
    final prefs = await _prefs({
      'cachedConversations': [jsonEncode(_conversation('old').toJson())]
    });
    final ownerChange = prefs.loadCachedConversations();
    prefs.uid = 'another-fixture-owner';
    expect(await ownerChange, isEmpty);
    final oldInstance = prefs.loadCachedConversations();
    await _prefs({
      'cachedConversations': [jsonEncode(_conversation('replacement').toJson())]
    });
    expect(await oldInstance, isEmpty);
  });

  test('legacy migration matches the synchronous getter wire normalization', () async {
    final legacy = _conversation('legacy').toJson()
      ..['plugins_results'] = [
        {'appId': 'fixture-plugin', 'content': 'Synthetic result'}
      ]
      ..['siri_visibility_valid'] = false;
    final prefs = await _prefs({
      'migratedMemories': true,
      'cachedMemories': [jsonEncode(legacy), 'not-json']
    });
    final listener = prefs.accountBtDeviceChanges.listen((_) {});
    addTearDown(listener.cancel);
    final restored = await prefs.loadCachedConversations();
    expect(restored.map((row) => row.toJson()).toList(), prefs.cachedConversations.map((row) => row.toJson()).toList());
    expect(restored.single.siriVisibilityValid, prefs.cachedConversations.single.siriVisibilityValid);
    expect(restored.single.appResults.single.appId, 'fixture-plugin');
    expect(offUiIsolateFallbacks, 0);
  });

  test('eviction removes the selected row from both cache formats off the UI isolate', () async {
    final removed = jsonEncode(_conversation('deleted', segments: 60).toJson());
    final kept = jsonEncode(_conversation('keep').toJson());
    final prefs = await _prefs({
      'migratedMemories': true,
      'cachedMemories': [removed, kept],
      'cachedConversations': [kept, removed],
    });
    final completedBefore = offUiIsolateWorkerCompletions;

    await prefs.evictCachedConversation('deleted');

    expect(prefs.getStringList('cachedConversations'), [kept]);
    expect(prefs.getStringList('cachedMemories'), [kept]);
    expect((await prefs.loadCachedConversations()).map((row) => row.id), ['keep']);
    expect(offUiIsolateWorkerCompletions, greaterThan(completedBefore));
    expect(offUiIsolateFallbacks, 0);
  });

  test('a confirmed delete survives a restart before cache eviction finishes', () async {
    final deleted = jsonEncode(_conversation('deleted').toJson());
    final kept = jsonEncode(_conversation('keep').toJson());
    final store = _DelayedConversationCache({
      'flutter.uid': 'fixture-owner',
      'flutter.cachedConversations': [deleted, kept],
    });
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    final prefs = SharedPreferencesUtil();
    await prefs.recordConfirmedConversationDelete('deleted');
    final eviction = prefs.evictCachedConversation('deleted');
    await store.started.future;
    final interruptedDisk = await store.getAll();
    store.release.complete();
    expect(await eviction, isTrue);
    expect((await store.getAll())['flutter.pendingConversationCacheEvictions:fixture-owner'], isEmpty);

    expect(interruptedDisk['flutter.cachedConversations'], [deleted, kept]);
    SharedPreferences.setMockInitialValues(interruptedDisk);
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    expect((await prefs.loadCachedConversations()).map((row) => row.id), ['keep']);
  });

  for (final throwOnLegacyWrite in [false, true]) {
    test('failed cache writes cannot bring a confirmed deletion back on restart (throw: $throwOnLegacyWrite)',
        () async {
      final removed = jsonEncode(_conversation('deleted').toJson());
      final kept = jsonEncode(_conversation('keep').toJson());
      final cache = [removed, kept];
      final store = _RejectingConversationCache({
        'flutter.uid': 'fixture-owner',
        'flutter.migratedMemories': true,
        'flutter.cachedMemories': cache,
        'flutter.cachedConversations': cache,
      }, throwOnLegacyWrite: throwOnLegacyWrite);
      SharedPreferences.setMockInitialValues({});
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
      final prefs = SharedPreferencesUtil();

      expect(await prefs.evictCachedConversation('deleted'), isFalse);

      final disk = await store.getAll();
      expect(disk['flutter.cachedConversations'], cache);
      expect(disk['flutter.cachedMemories'], cache);
      SharedPreferences.setMockInitialValues(disk);
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);

      expect((await prefs.loadCachedConversations()).map((row) => row.id), ['keep']);
      expect(prefs.cachedConversations.map((row) => row.id), ['keep']);
      await prefs.saveBool('migratedMemories', false);
      await prefs.saveStringList('cachedConversations', cache);
      expect((await prefs.loadCachedConversations()).map((row) => row.id), ['keep']);

      prefs.uid = 'different-owner';
      expect((await prefs.loadCachedConversations()).map((row) => row.id), ['deleted', 'keep']);
    });
  }

  test('an old legacy read cannot migrate over a newer cache writer', () async {
    final prefs = await _prefs({
      'migratedMemories': true,
      'cachedMemories': [jsonEncode(_conversation('legacy').toJson())]
    });
    final pending = prefs.loadCachedConversations();
    prefs.cachedConversations = [_conversation('fresh')];
    expect(await pending, isEmpty);
    final persisted =
        prefs.getStringList('cachedConversations').map((value) => ServerConversation.fromJson(jsonDecode(value)));
    expect(persisted.map((row) => row.id), ['fresh']);
  });

  for (final step in ['encoding', 'owner mark removed', 'list written']) {
    Future<(SharedPreferencesUtil, _InterruptedConversationCache)> open(
      Future<void> Function(SharedPreferencesUtil prefs) during,
    ) async {
      final store = _InterruptedConversationCache(
        {
          'flutter.uid': 'fixture-owner',
          'flutter.cachedConversationsOwner': step == 'owner mark removed' ? 'previous-owner' : 'fixture-owner',
          'flutter.cachedConversations': [
            for (final id in ['deleted', 'old']) jsonEncode(_conversation(id).toJson()),
          ],
        },
        step: step,
        during: () => during(SharedPreferencesUtil()),
      );
      SharedPreferences.setMockInitialValues({});
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
      return (SharedPreferencesUtil(), store);
    }

    Future<List<String>> afterRestart(_InterruptedConversationCache store) async {
      SharedPreferences.setMockInitialValues(await store.getAll());
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
      final rows = await SharedPreferencesUtil().loadCachedConversations(expectedOwnerUid: 'fixture-owner');
      return [for (final row in rows) row.id];
    }

    final fetched = [
      for (final id in ['new', 'deleted', 'old']) _conversation(id),
    ];

    test('a delete confirmed during a save keeps the saved list for the next start ($step)', () async {
      Future<void> delete(SharedPreferencesUtil prefs) => prefs.recordConfirmedConversationDelete('deleted');
      final (prefs, store) = await open(delete);
      final save = prefs.cacheConversations(fetched);
      if (step == 'encoding') await delete(prefs);
      await save;
      // The reader hides a deleted row too: look at what is stored.
      expect(prefs.getStringList('cachedConversations').map((row) => jsonDecode(row)['id']), ['new', 'old']);
      expect(await afterRestart(store), ['new', 'old']);
    });

    test('a second asynchronous save wins during the first save ($step)', () async {
      Future<void> replace(SharedPreferencesUtil prefs) =>
          prefs.cacheConversations([_conversation('newest'), _conversation('deleted')]);
      final (prefs, store) = await open(replace);
      final first = prefs.cacheConversations(fetched);
      if (step == 'encoding') await replace(prefs);
      await first;
      expect(await afterRestart(store), ['newest', 'deleted']);
    });

    test('a newer save or a sign-out still ends a save that met a delete ($step)', () async {
      Future<void> replace(SharedPreferencesUtil prefs) async {
        unawaited(prefs.recordConfirmedConversationDelete('deleted'));
        prefs.cachedConversations = [_conversation('newest')];
      }

      var (prefs, store) = await open(replace);
      var save = prefs.cacheConversations(fetched);
      if (step == 'encoding') await replace(prefs);
      await save;
      expect(await afterRestart(store), ['newest']);

      Future<void> signOut(SharedPreferencesUtil prefs) async {
        unawaited(prefs.recordConfirmedConversationDelete('deleted'));
        prefs.clearUserDisplayCache();
      }

      (prefs, store) = await open(signOut);
      save = prefs.cacheConversations(fetched);
      if (step == 'encoding') await signOut(prefs);
      await save;
      final disk = await store.getAll();
      expect(disk['flutter.cachedConversations'], isEmpty);
      expect(disk['flutter.cachedConversationsOwner'], isNull);
      expect(await afterRestart(store), isEmpty);
    });
  }

  test('removing a row while a save runs loses neither the save nor the removal', () async {
    final prefs = await _prefs({
      'cachedConversations': [jsonEncode(_conversation('deleted').toJson())],
    });
    final save = prefs.cacheConversations([_conversation('new'), _conversation('deleted')]);
    await prefs.recordConfirmedConversationDelete('deleted');
    final removal = prefs.evictCachedConversation('deleted');
    await Future.wait([save, removal]);
    expect(prefs.cachedConversations.map((row) => row.id), ['new']);
  });

  test('background cache writes cannot cross preference reinitialization or owner change', () async {
    var prefs = await _prefs({});
    final oldWrite = prefs.cacheConversations([_conversation('old')]);
    prefs = await _prefs({
      'cachedConversationsOwner': 'fixture-owner',
      'cachedConversations': [jsonEncode(_conversation('replacement').toJson())]
    });
    await oldWrite;
    expect(prefs.cachedConversations.map((row) => row.id), ['replacement']);
    final ownerWrite = prefs.cacheConversations([_conversation('old-owner')]);
    prefs.uid = 'another-fixture-owner';
    await ownerWrite;
    expect(prefs.cachedConversations, isEmpty);
    expect(prefs.cachedConversationsOwner, 'fixture-owner');
    prefs.uid = 'fixture-owner';
    expect(prefs.cachedConversations.map((row) => row.id), ['replacement']);
  });
}
