import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/audio_timeline_mapper.dart';

final _start = DateTime.utc(2026, 11, 28, 15);
final _startSeconds = _start.millisecondsSinceEpoch ~/ 1000;
const _owner = 'uid-1';

Wal _wal(
  int offsetSeconds,
  int seconds, {
  String? conversationId,
  String owner = _owner,
  String device = 'omi-1',
  WalStatus status = WalStatus.synced,
  WalStorage storage = WalStorage.disk,
  String? clockRun,
  BleAudioCodec codec = BleAudioCodec.opus,
}) =>
    Wal(
      timerStart: _startSeconds + offsetSeconds,
      codec: codec,
      seconds: seconds,
      status: status,
      storage: storage,
      device: device,
      filePath: 'audio_${device}_$offsetSeconds.bin',
      conversationId: conversationId,
      ownerUid: owner,
      clockRun: clockRun,
      syncedAt: status == WalStatus.synced ? _startSeconds + 3600 : 0,
    );

TranscriptSegment _segment(double start, double end) => TranscriptSegment(
      id: 's$start',
      translations: const [],
      text: 'hello',
      speaker: 'SPEAKER_00',
      isUser: false,
      personId: null,
      start: start,
      end: end,
    );

ServerConversation _conversation({List<TranscriptSegment>? segments, int minutes = 3}) => ServerConversation(
      id: 'conv-1',
      createdAt: _start,
      startedAt: _start,
      finishedAt: _start.add(Duration(minutes: minutes)),
      structured: Structured('t', ''),
      transcriptSegments: segments ?? [_segment(2, 50), _segment(70, 170)],
    );

void main() {
  test('stamped files of the conversation play locally, placed like the server spans', () {
    final audio = LocalConversationAudio.match(
      _conversation(),
      [
        _wal(0, 60, conversationId: 'conv-1'),
        _wal(60, 60, conversationId: 'conv-1'),
        _wal(120, 60, conversationId: 'conv-1')
      ],
      ownerUid: _owner,
    );
    expect(audio.coverage, LocalAudioCoverage.full);
    expect(audio.parts.map((p) => p.wallOffset), [0, 60, 120]);
    final mapper = AudioTimelineMapper(audio.spans);
    expect(mapper.wallToArtifactStrict(70), 70);
    expect(audio.seconds, 180);
  });

  test('a gap between files collapses exactly as the server artifact does', () {
    final audio = LocalConversationAudio.match(
      _conversation(segments: [_segment(5, 50), _segment(130, 170)]),
      [_wal(0, 60, conversationId: 'conv-1'), _wal(120, 60, conversationId: 'conv-1')],
      ownerUid: _owner,
    );
    expect(audio.coverage, LocalAudioCoverage.full);
    final mapper = AudioTimelineMapper(audio.spans);
    expect(mapper.wallToArtifactStrict(130), 70, reason: '10 s into the second file, which starts at 60 s');
    expect(mapper.wallToArtifactStrict(90), isNull, reason: 'nothing was recorded between the files');
  });

  test('a transcript line outside local audio means the server plays it', () {
    final audio = LocalConversationAudio.match(
      _conversation(),
      [_wal(0, 60, conversationId: 'conv-1')],
      ownerUid: _owner,
    );
    expect(audio.coverage, LocalAudioCoverage.partial);
    expect(audio.parts, isEmpty);
  });

  test('another account’s audio is never played', () {
    final audio = LocalConversationAudio.match(
      _conversation(),
      [_wal(0, 180, conversationId: 'conv-1', owner: 'someone-else')],
      ownerUid: _owner,
    );
    expect(audio.coverage, LocalAudioCoverage.none);
    expect(LocalConversationAudio.match(_conversation(), [_wal(0, 180)], ownerUid: null).coverage,
        LocalAudioCoverage.none);
  });

  test('unstamped audio is placed by a trusted clock, never an estimated one', () {
    expect(LocalConversationAudio.match(_conversation(), [_wal(-2, 185)], ownerUid: _owner).coverage,
        LocalAudioCoverage.full);
    expect(LocalConversationAudio.match(_conversation(), [_wal(-2, 185, clockRun: 'run-7')], ownerUid: _owner).coverage,
        LocalAudioCoverage.none);
  });

  test('a stamped custody file and an unstamped playback copy of the same pendant play together', () {
    final copy = Wal(
      timerStart: _startSeconds + 60,
      codec: BleAudioCodec.opus,
      seconds: 120,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'omi-1',
      filePath: '$walPlaybackCopyDirectory/audio_playback_omi-1.bin',
      ownerUid: _owner,
      playbackCopy: true,
    );
    final audio = LocalConversationAudio.match(
      _conversation(),
      [_wal(0, 60, conversationId: 'conv-1', status: WalStatus.miss), copy],
      ownerUid: _owner,
    );
    expect(audio.coverage, LocalAudioCoverage.full);
    expect(audio.parts.map((p) => p.wal.playbackCopy), [false, true]);
  });

  test('an overlap under one second is trimmed, never played twice', () {
    final first = _wal(0, 90, conversationId: 'conv-1');
    final second = Wal(
      timerStart: _startSeconds + 89, // 89.0 s, overlapping the first file's last second
      codec: BleAudioCodec.opus,
      seconds: 91,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'omi-1',
      filePath: 'audio_omi-1_second.bin',
      conversationId: 'conv-1',
      ownerUid: _owner,
    );
    final audio = LocalConversationAudio.match(_conversation(), [first, second], ownerUid: _owner);
    expect(audio.coverage, LocalAudioCoverage.full);
    expect(audio.parts[1].wallOffset, 90);
    expect(audio.parts[1].skipSeconds, 1);
    expect(audio.parts[1].seconds, 90);
    expect(audio.seconds, 180, reason: 'the overlapped second plays once');
    expect(AudioTimelineMapper(audio.spans).wallToArtifactStrict(120), 120);
  });

  test('a file reaching outside the conversation is clipped to it', () {
    final audio = LocalConversationAudio.match(_conversation(), [_wal(-100, 400)], ownerUid: _owner);
    expect(audio.coverage, LocalAudioCoverage.full);
    expect(audio.parts.single.skipSeconds, 100);
    expect(audio.parts.single.wallOffset, 0);
    expect(audio.parts.single.seconds, 180);
  });

  group('drift guard', () {
    ServerConversation withCaptured(double captured) => ServerConversation(
          id: 'conv-1',
          createdAt: _start,
          startedAt: _start,
          finishedAt: _start.add(const Duration(minutes: 3)),
          structured: Structured('t', ''),
          transcriptSegments: [_segment(2, 50), _segment(70, 170)],
          conversationAudio: ConversationAudioInfo(duration: 180, capturedDuration: captured),
        );

    test('the server length decides when there is one: within 2% plays locally', () {
      final wals = [_wal(0, 180, conversationId: 'conv-1')];
      expect(LocalConversationAudio.match(withCaptured(177), wals, ownerUid: _owner).coverage, LocalAudioCoverage.full);
      expect(
          LocalConversationAudio.match(withCaptured(150), wals, ownerUid: _owner).coverage, LocalAudioCoverage.partial);
    });

    test('without one, local audio must start and end within 2 s of the conversation', () {
      final lateStart = _conversation(segments: [_segment(6, 50), _segment(70, 170)]);
      expect(
          LocalConversationAudio.match(lateStart, [_wal(4, 176, conversationId: 'conv-1')], ownerUid: _owner).coverage,
          LocalAudioCoverage.partial);
      expect(
          LocalConversationAudio.match(lateStart, [_wal(1, 179, conversationId: 'conv-1')], ownerUid: _owner).coverage,
          LocalAudioCoverage.full);
      final earlyEnd = _conversation(segments: [_segment(2, 50), _segment(70, 170)]);
      expect(
          LocalConversationAudio.match(earlyEnd, [_wal(0, 172, conversationId: 'conv-1')], ownerUid: _owner).coverage,
          LocalAudioCoverage.partial);
    });
  });

  test('a file stamped to another conversation is never borrowed by time', () {
    final audio = LocalConversationAudio.match(
      _conversation(),
      [_wal(0, 180, conversationId: 'other-conversation')],
      ownerUid: _owner,
    );
    expect(audio.coverage, LocalAudioCoverage.none);
  });

  test('one device per conversation, and an overlapping retry copy plays once', () {
    final audio = LocalConversationAudio.match(
      _conversation(),
      [
        _wal(0, 90, conversationId: 'conv-1'),
        _wal(90, 90, conversationId: 'conv-1'),
        _wal(30, 60, conversationId: 'conv-1'),
        _wal(0, 20, conversationId: 'conv-1', device: 'phone-mic'),
      ],
      ownerUid: _owner,
    );
    expect(audio.coverage, LocalAudioCoverage.full);
    expect(audio.parts.map((p) => (p.wal.device, p.wallOffset)), [('omi-1', 0.0), ('omi-1', 90.0)]);
  });

  test('pendant-resident, unreadable and unsupported files never count', () {
    for (final wal in [
      _wal(0, 180, conversationId: 'conv-1', storage: WalStorage.sdcard),
      _wal(0, 180, conversationId: 'conv-1', status: WalStatus.corrupted),
      _wal(0, 180, conversationId: 'conv-1', codec: BleAudioCodec.aac),
    ]) {
      expect(LocalConversationAudio.match(_conversation(), [wal], ownerUid: _owner).coverage, LocalAudioCoverage.none);
    }
  });

  test('custody audio still waiting to upload is read for playback, never changed', () {
    final waiting = _wal(0, 180, conversationId: 'conv-1', status: WalStatus.miss);
    final audio = LocalConversationAudio.match(_conversation(), [waiting], ownerUid: _owner);
    expect(audio.coverage, LocalAudioCoverage.full);
    expect(waiting.status, WalStatus.miss);
  });

  test('an on-device conversation, which has no server audio, plays from the phone', () {
    final wal = _wal(0, 180)..onDeviceConversation = {'id': 'conv-1'};
    final audio = LocalConversationAudio.match(_conversation(), [wal], ownerUid: _owner);
    expect(audio.coverage, LocalAudioCoverage.full);
  });

  test('without a transcript, the files must cover the conversation window', () {
    final empty = _conversation(segments: const []);
    expect(LocalConversationAudio.match(empty, [_wal(0, 180, conversationId: 'conv-1')], ownerUid: _owner).coverage,
        LocalAudioCoverage.full);
    expect(LocalConversationAudio.match(empty, [_wal(0, 90, conversationId: 'conv-1')], ownerUid: _owner).coverage,
        LocalAudioCoverage.partial);
  });

  test('a 6,800-row ledger matches the same as its 20-row slice, in one pass', () {
    final own = [_wal(0, 90, conversationId: 'conv-1'), _wal(90, 90)];
    // Other days, other accounts and other conversations: everything a full phone ledger holds.
    List<Wal> filler(int n) => [
          for (var i = 0; i < n; i++)
            i % 3 == 0
                ? _wal(-86400 - i * 60, 60)
                : i % 3 == 1
                    ? _wal(0, 180, owner: 'uid-other')
                    : _wal(-100, 400, conversationId: 'conv-$i'),
        ];
    final small = [...filler(18), ...own];
    final large = [...filler(6798), ...own];
    expect(LocalConversationAudio.candidates(_conversation(), large, ownerUid: _owner), own);
    final expected = LocalConversationAudio.match(_conversation(), small, ownerUid: _owner);
    final watch = Stopwatch()..start();
    final audio = LocalConversationAudio.match(_conversation(), large, ownerUid: _owner);
    watch.stop();
    expect(audio.coverage, LocalAudioCoverage.full);
    expect(audio.spans.map((s) => (s.fileId, s.wallOffset, s.len)),
        expected.spans.map((s) => (s.fileId, s.wallOffset, s.len)));
    // Generous for loaded CI hosts; a regression to repeated full-ledger copies or scans shows far above it.
    expect(watch.elapsedMilliseconds, lessThan(100));
  });
}
