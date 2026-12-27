import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/utils/conversation_cache_encode.dart';

/// A row as Home's list holds it once its detail page was opened: titled, and carrying its transcript.
ServerConversation _row(String id, {String? sttProvider, Map<String, dynamic>? provenance}) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026, 11, 16, 9),
      structured: Structured('Standup', 'What the team said', emoji: '💬', category: 'work'),
      transcriptSegments: [
        for (var i = 0; i < 60; i++)
          TranscriptSegment(
              id: '$id-$i',
              text: 'Synthetic transcript $i',
              speaker: 'SPEAKER_00',
              isUser: true,
              personId: null,
              translations: [],
              start: i * 5.0,
              end: i * 5.0 + 4,
              sttProvider: sttProvider),
      ],
      onDeviceProvenance: provenance,
    );

ServerConversation _stored(Map<String, Object> disk, [int index = 0]) => ServerConversation.fromJson(
    jsonDecode((disk['flutter.cachedConversations']! as List<String>)[index]) as Map<String, dynamic>);

/// A store that refuses the rows of a cache write, as a full disk would.
class _RejectingStore extends InMemorySharedPreferencesStore {
  _RejectingStore(super.data) : super.withData();

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    if (key == 'flutter.cachedConversations') return false;
    return super.setValue(valueType, key, value);
  }
}

Future<SharedPreferencesUtil> _prefs(Map<String, Object> values) async {
  SharedPreferences.setMockInitialValues({'uid': 'owner-1', ...values});
  await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
  return SharedPreferencesUtil();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('the cache keeps what Home draws of a row, and drops its transcript', () {
    final stored = _stored({
      'flutter.cachedConversations': encodeConversationCacheSnapshot([_row('opened')])
    });

    expect(stored.id, 'opened');
    expect(stored.structured.title, 'Standup');
    expect(stored.structured.emoji, '💬');
    expect(stored.structured.category, 'work');
    expect(stored.transcriptSegments, isEmpty);
    expect(stored.transcriptSegmentsLoaded, isFalse);
    expect(stored.hasOwnerSpeech, isTrue);
    expect(stored.getDurationInSeconds(), _row('opened').getDurationInSeconds());
  });

  test('a row the phone transcribed keeps its segments when they are its only record of it', () {
    final phone = _row('phone', sttProvider: 'on_device:fixture-engine');
    final stamped = _row('stamped', provenance: {'summary': 'phone', 'engine': 'fixture-engine'});
    expect(OnDeviceProvenance.needsTranscriptForProvenance(phone), isTrue);
    expect(OnDeviceProvenance.needsTranscriptForProvenance(stamped), isFalse,
        reason: 'the provenance map says it; the segments are not needed');

    final encoded = encodeConversationCacheSnapshot([phone, stamped]);
    final kept = ServerConversation.fromJson(jsonDecode(encoded[0]) as Map<String, dynamic>);
    final dropped = ServerConversation.fromJson(jsonDecode(encoded[1]) as Map<String, dynamic>);

    expect(kept.transcriptSegments, hasLength(60));
    expect(kept.transcriptSegmentsLoaded, isTrue);
    expect(OnDeviceProvenance.fromConversation(kept)?.engine, 'fixture-engine');
    expect(dropped.transcriptSegments, isEmpty);
    expect(dropped.transcriptSegmentsLoaded, isFalse);
    expect(OnDeviceProvenance.fromConversation(dropped)?.engine, 'fixture-engine');
  });

  test('each writer stamps the account their rows belong to', () async {
    // Each writer starts from an unstamped store, so neither can pass on the other's stamp.
    var prefs = await _prefs({});
    await prefs.cacheConversations([_row('async')]);
    expect(prefs.cachedConversationsOwner, 'owner-1');
    expect(prefs.hasCachedConversationsFor('owner-1'), isTrue);
    expect(_stored(await _disk()).id, 'async');
    expect(_stored(await _disk()).transcriptSegments, isEmpty);

    prefs = await _prefs({});
    prefs.cachedConversations = [_row('sync')];
    expect(prefs.cachedConversationsOwner, 'owner-1');
    expect(prefs.hasCachedConversationsFor('owner-1'), isTrue);
    expect(_stored(await _disk()).id, 'sync');
    expect(_stored(await _disk()).transcriptSegments, isEmpty, reason: 'the synchronous writer trims too');
  });

  test('only the account that wrote the cache can count on its rows', () async {
    final prefs = await _prefs({
      // Written before accounts were stamped: not known whose they are.
      'cachedConversations': [jsonEncode(_row('old').toJson())],
    });
    expect(prefs.hasCachedConversationsFor('owner-1'), isFalse);

    await prefs.cacheConversations([_row('mine')]);
    expect(prefs.hasCachedConversationsFor(''), isFalse, reason: 'signed out');
    expect(prefs.hasCachedConversationsFor('owner-2'), isFalse, reason: 'another account');

    await prefs.cacheConversations([]);
    expect(prefs.hasCachedConversationsFor('owner-1'), isFalse, reason: 'nothing cached');
  });

  test('a cache write the disk refused leaves no stamp', () async {
    final store = _RejectingStore({'flutter.uid': 'owner-1'});
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    final prefs = SharedPreferencesUtil();

    await prefs.cacheConversations([_row('refused')]);

    final disk = await store.getAll();
    expect(disk['flutter.cachedConversations'], isNull);
    expect(disk['flutter.cachedConversationsOwner'], isNull);
    expect(prefs.hasCachedConversationsFor('owner-1'), isFalse);
  });

  test('the stamp never outlives the rows: a display clear removes both', () async {
    final prefs = await _prefs({});
    await prefs.cacheConversations([_row('mine')]);

    prefs.clearUserDisplayCache();

    final disk = await _disk();
    expect(disk['flutter.cachedConversations'], isEmpty);
    expect(disk['flutter.cachedConversationsOwner'], isNull);
  });
}

Future<Map<String, Object>> _disk() async => Map.of(await SharedPreferencesStorePlatform.instance.getAll());
