// Synthetic pendant audio, the receipts the server issues for it, and a journal host without the app around it.
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:omi/backend/schema/audio_custody_event.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/wals/local_wal_sync.dart';

const journalRoot = '11111111-2222-4333-8444-555555555555';

JournalSource journalSource(
        {String owner = 'owner-a', String root = journalRoot, int epoch = 0, String recording = 'recording'}) =>
    (owner: owner, captureRoot: root, clockEpoch: epoch, recording: recording, device: 'pendant', deviceModel: 'Omi');

/// One 20 ms mono Opus packet whose bytes name its frame.
Uint8List journalPacket(int frame, {int length = 8}) =>
    Uint8List(length)..setAll(0, [0xb8, frame >> 16 & 255, frame >> 8 & 255, frame & 255]);

/// The frames [first] to [end], as the phone captured them.
List<List<int>> journalAudio(int first, int end) => [
      for (var frame = first; frame < end; frame++) journalPacket(frame),
    ];

int _position(List<int> frame) => frame[1] << 16 | frame[2] << 8 | frame[3];

/// Every frame of the uploaded WAL [files] and of [live] by position, repeats included.
List<List<int>> framesReceived(List<List<int>> files, [List<List<int>> live = const []]) {
  final frames = [...live];
  for (final file in files) {
    final data = ByteData.sublistView(Uint8List.fromList(file));
    for (var at = 0; at < file.length;) {
      final end = at + 4 + data.getUint32(at, Endian.little);
      frames.add(file.sublist(at + 4, end));
      at = end;
    }
  }
  return frames..sort((a, b) => _position(a).compareTo(_position(b)));
}

/// Capture time of [frame] in seconds.
double journalStart(int frame) => 1000 + frame * 0.02;

/// The receipt of one pack: consecutive frames per `(first, end)` range, in one conversation.
Map<String, dynamic> journalReceipt(
  List<(int, int)> ranges, {
  JournalSource? source,
  String conversation = 'conversation',
  String? wrongShaAt,
  String generation = '17',
  Uint8List Function(int)? packet,
}) {
  final of = source ?? journalSource();
  final digest = sha256.convert('$ranges'.codeUnits).toString(), archive = 'b' * 32;
  final folders = '${of.owner}/$conversation/0/0/$archive/0';
  final frames = [
    for (final (first, end) in ranges)
      for (var frame = first; frame < end; frame++) frame
  ];
  return {
    'type': 'audio_custody',
    'recording_session_id': 'recording',
    'client_session_id': 'client',
    'capture_root': archive,
    'channel': '0',
    'frames': [
      for (final (i, frame) in frames.indexed)
        {
          'sequence': i,
          'byte_offset': i * 640,
          'bytes': 640,
          'start': journalStart(frame),
          'samples': 320,
          'gap_before': false,
          'sha256': '$frame' == wrongShaAt ? '0' * 64 : sha256.convert((packet ?? journalPacket)(frame)).toString(),
          'source': {'capture_root': of.captureRoot, 'clock_epoch': of.clockEpoch, 'source_frame': frame},
        }
    ],
    'receipt': {
      'bucket': 'bucket',
      'path': 'raw-live/$folders/$digest.bin',
      'generation': generation,
      'sha256': digest,
      'manifest_path': 'audio-outbox/$folders/$digest.bin',
      'manifest_generation': generation,
      'manifest_sha256': digest,
      'pcm_sha256': digest,
      'conversation_id': conversation,
      'start': journalStart(frames.first),
      'samples': frames.length * 320,
      'sample_rate': 16000,
    },
  };
}

AudioCustodyEvent journalEvent(List<(int, int)> ranges,
        {JournalSource? source, String conversation = 'conversation', String? wrongShaAt}) =>
    AudioCustodyEvent.parse(
        journalReceipt(ranges, source: source, conversation: conversation, wrongShaAt: wrongShaAt))!;

class FakeJournalHost extends PendantJournalHost {
  FakeJournalHost(this.path);

  final String path;
  Uri? url = Uri.parse('http://127.0.0.1:1/');
  LocalWalSyncImpl? wal;
  bool flag = true;
  bool? repairs = true;
  bool? cloud = true;
  bool sending = true;
  String signedIn = 'owner-a';
  int clock = DateTime.now().millisecondsSinceEpoch - 3600000;

  @override
  bool enrolled() => flag;
  @override
  bool? repairsGaps() => repairs;
  @override
  bool? cloudStorageOn() => cloud;
  @override
  bool Function()? session(String owner) => signedIn == owner ? () => signedIn == owner : null;
  @override
  bool sendsAudio() => sending;
  @override
  Uri? endpoint() => url;
  @override
  Future<String?> token() async => 'token-of-$signedIn';
  @override
  LocalWalSyncImpl? phone() => wal;
  @override
  Future<String> directory() async => path;
  @override
  int now() => clock;
}
