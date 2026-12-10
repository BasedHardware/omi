import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_speakers.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/conversations/background_conversations.dart';
import 'package:omi/pages/conversations/day_conversations_page.dart';

ServerConversation _conversation(String title,
    {String? salience, int minutes = 5, bool starred = false, List<TranscriptSegment> segments = const []}) {
  final start = DateTime.utc(2026, 10, 21, 13);
  return ServerConversation(
    id: title,
    speakerResolution: const ConversationSpeakers(status: 'resolved', participantSpeakerIds: [0]),
    createdAt: start,
    structured: Structured(title, '', salience: salience),
    startedAt: start,
    finishedAt: start.add(Duration(minutes: minutes)),
    starred: starred,
    transcriptSegments: segments,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('only completed, unstarred background notes are left to the daily recap', () {
    expect(leftToDailyRecap(_conversation('TV', salience: 'background')), isTrue);
    expect(leftToDailyRecap(_conversation('Lunch', salience: 'highlight')), isFalse);
    expect(leftToDailyRecap(_conversation('Legacy')), isFalse);
    expect(leftToDailyRecap(_conversation('Kept', salience: 'background', starred: true)), isFalse);
    final processing = _conversation('Still going', salience: 'background')..status = ConversationStatus.processing;
    expect(leftToDailyRecap(processing), isFalse);
  });

  test('unavailable and legacy speaker resolution keep model background visible', () {
    final row = _conversation('At home', salience: 'background');
    final json = row.toJson();
    json['speaker_resolution'] = {'status': 'unavailable', 'participant_speaker_ids': <int>[]};
    expect(leftToDailyRecap(ServerConversation.fromJson(json)), isFalse);
    json.remove('speaker_resolution');
    expect(leftToDailyRecap(ServerConversation.fromJson(json)), isFalse);
  });

  test('owner dialogue stays on Home regardless of the notes topic or model vote', () {
    final row = _conversation('Laundry', salience: 'background', minutes: 29, segments: [
      for (var i = 0; i < 6; i++)
        TranscriptSegment(
            id: 's$i',
            text: 'Synthetic turn',
            speaker: 'SPEAKER_${i % 2}',
            speakerId: i % 2,
            isUser: i.isEven,
            personId: null,
            start: i * 2.0,
            end: i * 2.0 + 1,
            translations: []),
    ]);
    expect(leftToDailyRecap(row), isFalse);
  });

  test('the recap negotiates compact evidence and the day drill-in keeps full rows', () async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-recap'});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    final json = _conversation('TV', salience: 'background').toJson()..remove('transcript_segments');
    final requests = <Map<String, String>>[];
    final api = ConversationApi(
      baseUrl: 'http://127.0.0.1:1/',
      send: (request) async {
        requests.add(request.headers);
        if (request.headers['X-Omi-Home-List-Transcript'] != '1') {
          return http.Response(jsonEncode([_conversation('TV', salience: 'background').toJson()]), 200);
        }
        return http.Response(
            jsonEncode([
              {...json, 'id': 'unknown'},
              for (final ownerSpoke in [true, false])
                {
                  ...json,
                  'id': ownerSpoke ? 'owner' : 'background',
                  'home_list_transcript_evidence': {'has_owner_speech': ownerSpoke, 'duration_seconds': 8},
                },
            ]),
            200);
      },
    );
    final (start, end) = dayDateBounds(DateTime(2026, 10, 21));

    final recap = await fetchRecapBackgroundConversations(api)(startDate: start, endDate: end);
    expect(recap.ok, isTrue);
    expect(requests.single['X-Omi-Home-List-Transcript'], '1');
    expect(recap.items.where(leftToDailyRecap).map((row) => row.id), ['background']);
    final [unknown, owner, background] = recap.items;
    expect(unknown.hasOwnerSpeech, isNull);
    expect(unknown.toJson().containsKey('transcript_segments'), isFalse);
    expect(owner.hasOwnerSpeech, isTrue);
    expect(background.hasOwnerSpeech, isFalse);
    expect(owner.getDurationInSeconds(), 8);

    final day = await fetchDayConversations(api)(startDate: start, endDate: end);
    expect(day.ok, isTrue);
    expect(requests.last, isNot(contains('X-Omi-Home-List-Transcript')));
    expect(day.items.single.transcriptSegmentsLoaded, isTrue);
  });

  test('locked and discarded rows are never moved to the recap', () {
    final json = _conversation('TV', salience: 'background').toJson();
    json['is_locked'] = true;
    expect(leftToDailyRecap(ServerConversation.fromJson(json)), isFalse);
    json['is_locked'] = false;
    json['discarded'] = true;
    expect(leftToDailyRecap(ServerConversation.fromJson(json)), isFalse);
  });

  test('salience survives the wire and the cache, and legacy notes have none', () {
    final fromWire = Structured.fromJson({'title': 't', 'overview': 'o', 'salience': 'background'});
    expect(fromWire.isBackground, isTrue);
    expect(Structured.fromJson(fromWire.toJson()).salience, 'background');
    expect(Structured.fromGenerated(fromWire.toGenerated()).salience, 'background');
    final legacy = Structured.fromJson({'title': 't', 'overview': 'o'});
    expect(legacy.salience, isNull);
    expect(legacy.toJson().containsKey('salience'), isFalse);
  });
}
