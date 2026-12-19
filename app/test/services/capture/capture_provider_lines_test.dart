// With custom STT the provider's final text reaches the phone before Omi echoes it back. The live
// screen shows it at once as a provisional line kept out of `segments`, and Omi's echo retires it.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/capture/provider_line_store.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

void main() {
  late Directory directory;
  CaptureReplayWorld? booted;
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  const deepgram = CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'synthetic-key');

  Future<CaptureReplayWorld> boot() async {
    final world = booted = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {'customSttConfig': jsonEncode(deepgram.toJson())},
    );
    world.customSttComposite = true;
    world.deviceConnection = ScriptedDeviceConnection();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    expect(world.providerSocket, isNotNull, reason: 'the controller opened a custom STT composite');
    return world;
  }

  void emitProvider(CaptureReplayWorld world, String text) => world.providerSocket!.emitServerMessage(jsonEncode([
        {'text': text, 'speaker': 'SPEAKER_0', 'speaker_id': 0, 'is_user': false, 'start': 0.4, 'end': 2.0}
      ]));

  void emitOmiEcho(CaptureReplayWorld world, String id, String text) => world.socket!.emitServerMessage(jsonEncode([
        {'id': id, 'text': text, 'speaker': 'SPEAKER_0', 'speaker_id': 0, 'is_user': false, 'start': 12.0, 'end': 13.6}
      ]));

  setUp(() async {
    booted = null;
    directory = await Directory.systemTemp.createTemp('capture_provider_lines_');
  });

  tearDown(() async {
    await booted?.dispose();
    if (directory.existsSync()) directory.deleteSync(recursive: true);
  });

  group('Capture with custom STT', () {
    test('a final provider segment shows on the live screen before Omi echoes it', () async {
      final world = await boot();
      emitProvider(world, 'Turn on the kitchen lights.');
      await world.settle();

      final shown = world.controller.liveDisplaySegments;
      expect(shown.map((line) => line.text), ['Turn on the kitchen lights.']);
      expect(ProviderLineStore.isProvisional(shown.single.id), isTrue);
      expect(world.controller.segments, isEmpty, reason: 'provisional lines stay out of the server-facing list');
      final suggested = world.socket!.sentText.where((text) => text.contains('suggested_transcript'));
      expect(suggested, hasLength(1), reason: 'Omi still gets the provider text once, unchanged');
    });

    test("Omi's echo retires the provisional line, so the words show once", () async {
      final world = await boot();
      emitProvider(world, 'Turn on the kitchen lights.');
      await world.settle();
      emitOmiEcho(world, 'omi-seg-1', 'Turn on the kitchen lights.');
      await world.settle();

      expect(world.controller.liveDisplaySegments.map((line) => (line.id, line.text)),
          [('omi-seg-1', 'Turn on the kitchen lights.')]);
      expect(world.controller.segments.map((line) => line.id), ['omi-seg-1']);
    });

    test('a provider line Omi never echoes stays beside unrelated echoes', () async {
      final world = await boot();
      emitProvider(world, 'Remind me to call the dentist.');
      await world.settle();
      emitOmiEcho(world, 'omi-seg-2', 'What a lovely afternoon outside.');
      await world.settle();

      expect(world.controller.liveDisplaySegments.map((line) => line.text),
          ['Remind me to call the dentist.', 'What a lovely afternoon outside.']);
      expect(world.controller.segments.map((line) => line.id), ['omi-seg-2']);
    });

    test('a provider line does not bump the persisted transcript version', () async {
      final world = await boot();
      final version = world.controller.segmentsPhotosVersion;
      emitProvider(world, 'Turn on the kitchen lights.');
      await world.settle();

      expect(world.controller.liveDisplaySegments, hasLength(1));
      expect(world.controller.segmentsPhotosVersion, version, reason: 'live segment persistence keys on it');
    });

    test('a secret-shaped provider segment never reaches the live screen', () async {
      final world = await boot();
      world.providerSocket!.emitServerMessage(jsonEncode([
        {'text': 'Turn on the kitchen lights.', 'speaker': 'SPEAKER_0', 'start': 0.4, 'end': 2.0},
        {'text': 'my api key sk-1234567890abcdefghijklmnop', 'speaker': 'SPEAKER_0', 'start': 2.0, 'end': 3.0},
      ]));
      await world.settle();

      expect(world.controller.liveDisplaySegments.map((line) => line.text), ['Turn on the kitchen lights.']);
    });

    test('an echo that arrives only through an in-progress refresh retires the line', () async {
      final world = await boot();
      emitProvider(world, 'Turn on the kitchen lights.');
      await world.settle();
      world.controller.applyInProgressConversation(ServerConversation(
        id: 'c1',
        createdAt: DateTime(2026, 12, 18),
        structured: Structured('', ''),
        status: ConversationStatus.in_progress,
        transcriptSegments: [
          TranscriptSegment(
              id: 'omi-seg-1',
              text: 'Turn on the kitchen lights.',
              speaker: 'SPEAKER_0',
              isUser: false,
              personId: null,
              start: 12,
              end: 13.6,
              translations: []),
        ],
      ));

      expect(world.controller.liveDisplaySegments.map((line) => line.id), ['omi-seg-1']);
    });

    test('signing out drops provisional lines', () async {
      final world = await boot();
      emitProvider(world, 'Turn on the kitchen lights.');
      await world.settle();
      await world.controller.clearUserData();

      expect(world.controller.liveDisplaySegments, isEmpty);
    });

    test('clearing the transcript drops provisional lines too', () async {
      final world = await boot();
      emitProvider(world, 'Turn on the kitchen lights.');
      await world.settle();
      world.controller.clearTranscripts();

      expect(world.controller.liveDisplaySegments, isEmpty);
    });
  });

  group('ProviderLineStore', () {
    TranscriptSegment server(String id, String text, double start) => TranscriptSegment(
        id: id,
        text: text,
        speaker: 'SPEAKER_0',
        isUser: false,
        personId: null,
        start: start,
        end: start + 1,
        translations: []);

    ProviderLineStore storeWith(String text, {int now = 100, double after = 5}) => ProviderLineStore()
      ..add([
        {'text': text, 'start': 0.0, 'end': 1.0}
      ], now: now, after: after);

    test('an echo carrying 80% of the words retires the line', () {
      final store = storeWith('one two three four five');
      expect(store.retireEchoed([server('s', 'one two three four', 6)], (_) => 100), isTrue);
      expect(store.isEmpty, isTrue);
    });

    test('an echo carrying under 80% of the words keeps the line', () {
      final store = storeWith('one two three four five');
      expect(store.retireEchoed([server('s', 'one two three', 6)], (_) => 100), isFalse);
      expect(store.lines, hasLength(1));
    });

    test('words spread across several echoed segments count together', () {
      final store = storeWith('one two three four five');
      final echoes = [server('a', 'one two', 6), server('b', 'three four five', 7)];
      expect(store.retireEchoed(echoes, (_) => 100), isTrue);
    });

    test('a server segment that arrived before the line cannot retire it', () {
      final store = storeWith('Yeah.', now: 100);
      final arrivals = {'old': 99, 'new': 100};

      expect(store.retireEchoed([server('old', 'Yeah, sure.', 1)], (id) => arrivals[id]), isFalse);
      expect(store.lines, hasLength(1));
      expect(store.retireEchoed([server('new', 'Yeah.', 6)], (id) => arrivals[id]), isTrue);
    });

    test("a lagging echo of an earlier line does not also retire a later line sharing its words", () {
      final store = ProviderLineStore()
        ..add([
          {'text': 'do you want it yes or no', 'start': 0.0, 'end': 1.0}
        ], now: 10, after: 5)
        ..add([
          {'text': 'yes', 'start': 0.0, 'end': 0.3}
        ], now: 11, after: 5);

      expect(store.retireEchoed([server('a', 'do you want it, yes or no?', 6)], (_) => 12), isTrue);
      expect(store.lines.map((line) => line.text), ['yes']);
    });

    test('lines still waiting move below the echo that retired the line before them', () {
      final store = ProviderLineStore()
        ..add([
          {'text': 'first line here', 'start': 0.0, 'end': 2.0},
          {'text': 'second line here', 'start': 2.0, 'end': 3.0},
        ], now: 10, after: 10);

      store.retireEchoed([server('a', 'first line here', 13)], (_) => 11);
      final serverLines = [server('a', 'first line here', 13)];
      expect(store.merge(serverLines, 1).map((line) => line.text), ['first line here', 'second line here']);
      expect(store.lines.single.start, greaterThan(14));
    });

    test('a segment with no recorded arrival never retires a line', () {
      final store = storeWith('Yeah.');
      expect(store.retireEchoed([server('s', 'Yeah.', 6)], (_) => null), isFalse);
    });

    test('lines merge after the server segments shown when they arrived, without entering them', () {
      final store = storeWith('second', after: 3);
      final serverLines = [server('a', 'first', 1), server('c', 'third', 9)];
      final merged = store.merge(serverLines, 0);

      expect(merged.map((line) => line.text), ['first', 'second', 'third']);
      expect(serverLines.map((line) => line.id), ['a', 'c']);
      expect(identical(store.merge(serverLines, 0), merged), isTrue, reason: 'unchanged inputs reuse the list');
    });

    test('blank provider text adds no line', () {
      final store = storeWith('  ...  ');
      expect(store.isEmpty, isTrue);
    });
  });
}
