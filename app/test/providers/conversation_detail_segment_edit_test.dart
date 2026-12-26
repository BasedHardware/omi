import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart' show SegmentTextEditResult;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/providers/conversation_provider.dart';

class _Provider extends ConversationDetailProvider {
  final sent = <(String, String, String)>[];
  final errors = <String>[];
  Completer<SegmentTextEditResult> answer = Completer();

  @override
  Future<SegmentTextEditResult> persistSegmentEdit(String conversationId, String segmentId, String text) {
    sent.add((conversationId, segmentId, text));
    return answer.future;
  }

  @override
  void notifyError(dynamic message) => errors.add('$message');
}

TranscriptSegment _line(String id) => TranscriptSegment(
    id: id,
    text: 'words $id',
    speaker: 'SPEAKER_00',
    isUser: false,
    personId: null,
    start: 0,
    end: 1,
    translations: []);

ServerConversation _conversation(List<String> lines) => ServerConversation(
    id: 'conv-1',
    createdAt: DateTime.utc(2026, 7, 1, 9),
    structured: Structured('Sync', ''),
    transcriptSegments: [for (final id in lines) _line(id)]);

/// The transcript can be read again while the edit sheet is open.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  _Provider open(List<String> lines) {
    final provider = _Provider();
    addTearDown(provider.dispose);
    final conversation = _conversation(lines);
    provider.selectedDate = conversationLocalDayKey(conversation.createdAt);
    provider.setCachedConversation(conversation);
    return provider;
  }

  String text(_Provider p, String id) => p.conversation.transcriptSegments.firstWhere((s) => s.id == id).text;

  test('a correction lands on its own line after earlier audio joined', () async {
    final provider = open(['a', 'b']);
    provider.setCachedConversation(_conversation(['earlier', 'a', 'b']));

    final save = provider.saveEditingSegmentText('a', 'corrected');
    expect(provider.sent, [('conv-1', 'a', 'corrected')]);
    expect(text(provider, 'earlier'), 'words earlier');

    // The transcript is read once more before the save fails.
    provider.setCachedConversation(_conversation(['earliest', 'earlier', 'a', 'b']));
    provider.conversation.transcriptSegments[2].text = 'corrected';
    provider.answer.complete(SegmentTextEditResult.failed);
    await save;
    expect(provider.conversation.transcriptSegments.map((s) => s.text),
        ['words earliest', 'words earlier', 'words a', 'words b']);
    expect(provider.errors, ['SEGMENT_EDIT_FAILED']);
  });

  test('a line that no longer exists is reported, and nothing is sent', () async {
    final provider = open(['a']);
    provider.setCachedConversation(_conversation(['c']));
    await provider.saveEditingSegmentText('a', 'corrected');
    expect(provider.sent, isEmpty);
    expect(text(provider, 'c'), 'words c');
    expect(provider.errors, ['SEGMENT_EDIT_GONE']);
  });
}
