import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/audio_download_service.dart';

void main() {
  final now = DateTime.utc(2026, 12, 3);

  test('no audio links means export exits without requesting URLs', () async {
    final conversation = ServerConversation(id: 'c', createdAt: now, structured: Structured('Recording', ''));
    final stages = <AudioDownloadStage>[];
    var fetches = 0;
    final service = AudioDownloadService(fetchAudioUrls: (_) async {
      fetches++;
      return ApiSuccess(AudioUrlsResponse.fromJson(const {'audio_files': []}));
    });
    addTearDown(service.dispose);

    expect(await service.downloadAndCombineAudio(conversation, onStageChange: stages.add), isNull);
    expect(fetches, 0);
    expect(stages, isEmpty);
  });

  testWidgets('export stays in preparation until the empty reply no longer requests a poll', (tester) async {
    final conversation = ServerConversation(
      id: 'c',
      createdAt: now,
      structured: Structured('Recording', ''),
      audioFiles: [
        AudioFile(id: 'a', uid: 'u', conversationId: 'c', chunkTimestamps: [], duration: 42),
      ],
    );
    final stages = <AudioDownloadStage>[];
    final requestedIds = <String>[];
    var finished = false;
    final service = AudioDownloadService(fetchAudioUrls: (id) async {
      requestedIds.add(id);
      return ApiSuccess(AudioUrlsResponse.fromJson(
        requestedIds.length == 1 ? const {'audio_files': [], 'poll_after_ms': 5000} : const {'audio_files': []},
      ));
    });
    addTearDown(service.dispose);

    final export = service.downloadAndCombineAudio(conversation, onStageChange: stages.add).whenComplete(() {
      finished = true;
    });
    await tester.pump();
    await tester.pump(const Duration(seconds: 4));
    expect(requestedIds, [conversation.id]);
    expect(finished, isFalse);
    expect(stages, [AudioDownloadStage.preparing]);

    await tester.pump(const Duration(seconds: 1));
    expect(requestedIds, [conversation.id, conversation.id]);
    expect(finished, isTrue);
    expect(stages, [AudioDownloadStage.preparing]);
    expect(await export, isNull);
  });
}
