import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/transcript_hash.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';

import '../spine/c1_persistence_test.dart' show HeldStore;

TranscriptSegment _seg(String id, String text, {String speaker = 'Alice'}) {
  return TranscriptSegment(
    id: id,
    text: text,
    speaker: speaker,
    isUser: false,
    personId: null,
    start: 0,
    end: 1,
    translations: const [],
  );
}

void main() {
  late Directory dir;

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('s21-segments-');
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  tearDown(() async {
    if (await dir.exists()) {
      await dir.delete(recursive: true);
    }
  });

  test('disabled store writes nothing', () async {
    final store = LocalSegmentStore.disabled();
    await store.replaceSession('live-1', [_seg('a', 'hello')]);
    expect(await store.loadSession('live-1'), isEmpty);
    expect(dir.listSync(), isEmpty);
  });

  test('replace + new store instance reloads the exact hash payload', () async {
    const sessionId = 'live-1700000000';
    final first = LocalSegmentStore.at(dir);
    final segments = [_seg('a', 'I agree', speaker: 'Alice'), _seg('b', 'I refuse', speaker: 'Bob')];
    await first.replaceSession(sessionId, segments);

    final killed = LocalSegmentStore.at(dir);
    final loaded = await killed.loadSession(sessionId);
    expect(loaded, hasLength(2));
    expect(transcriptSha256(loaded), '6698e08ad93c92100b75e3ab279d15bfa3a70288b1693377841759a26e588d40');
    expect(await killed.loadDigest(sessionId), transcriptSha256(loaded));
  });

  test('the background-encoded digest matches the inline digest for messy segments', () async {
    final messy = [
      for (var i = 0; i < 40; i++)
        TranscriptSegment(
          id: 'm$i',
          text: i.isEven ? '  padded text $i  ' : '',
          speaker: i % 3 == 0 ? '  SPEAKER_0${i % 4}  ' : 'SPEAKER_01',
          speakerId: i % 5 == 0 ? 7 : null,
          isUser: i.isOdd,
          personId: i % 4 == 0 ? '   ' : 'person-$i',
          start: i.toDouble(),
          end: i + 0.5,
          translations: const [],
        ),
    ];
    final previous = LocalSegmentStore.backgroundEncodeThreshold;
    addTearDown(() => LocalSegmentStore.backgroundEncodeThreshold = previous);
    final store = LocalSegmentStore.at(dir);

    LocalSegmentStore.backgroundEncodeThreshold = 1 << 30;
    await store.replaceSession('inline', messy);
    LocalSegmentStore.backgroundEncodeThreshold = 1;
    offUiIsolateFallbacks = 0;
    await store.replaceSession('isolate', messy);
    expect(offUiIsolateFallbacks, 0);

    expect(await store.loadDigest('inline'), transcriptSha256(messy));
    expect(await store.loadDigest('isolate'), transcriptSha256(messy));
    expect(transcriptSha256(await store.loadSession('isolate')), transcriptSha256(messy));
  });

  test('reload preserves an explicit speaker_id that the label does not name', () async {
    const sessionId = 'live-7';
    final original = _seg('a', 'I approved the transfer', speaker: 'SPEAKER_00');
    original.speakerId = 7;
    await LocalSegmentStore.at(dir).replaceSession(sessionId, [original]);

    final loaded = await LocalSegmentStore.at(dir).loadSession(sessionId);
    expect(loaded.single.speakerId, 7);
    expect(transcriptSha256(loaded), 'd7dfcd646cda9e7d068693db981c82e11d144d376c800ba0640b611d3768ecdf');
  });

  test('release deletes the session file after projection acceptance', () async {
    const sessionId = 'live-done';
    final store = LocalSegmentStore.at(dir);
    await store.replaceSession(sessionId, [_seg('a', 'hello')]);
    expect(await store.loadSession(sessionId), isNotEmpty);
    await store.release(sessionId);
    expect(await store.loadSession(sessionId), isEmpty);
    expect(await store.loadDigest(sessionId), isNull);
  });

  test('CaptureProvider listener persists when a live session is active', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    final store = LocalSegmentStore.at(dir);
    final provider = CaptureProvider(localSegmentStore: store);
    addTearDown(provider.dispose);
    provider.testSessionStartSeconds = 1700000000;
    provider.segments = [_seg('a', 'I agree', speaker: 'Alice'), _seg('b', 'I refuse', speaker: 'Bob')];
    provider.notifyListeners();
    await provider.pendingLiveSegmentWrite;

    final loaded = await LocalSegmentStore.at(dir).loadSession(provider.activeCaptureSessionId!);
    expect(transcriptSha256(loaded), '6698e08ad93c92100b75e3ab279d15bfa3a70288b1693377841759a26e588d40');
  });

  test('the live segment write can be awaited and lands the last update', () async {
    final store = LocalSegmentStore.at(dir);
    final provider = CaptureProvider(localSegmentStore: store);
    addTearDown(provider.dispose);
    provider.testSessionStartSeconds = 1700000001;

    provider.segments = [_seg('a', 'first')];
    provider.notifyListeners();
    provider.segments = [_seg('a', 'second')];
    provider.notifyListeners();
    await provider.pendingLiveSegmentWrite;

    final loaded = await LocalSegmentStore.at(dir).loadSession(provider.activeCaptureSessionId!);

    expect(loaded.map((s) => s.text), ['second']);
  });

  test('in-flight writes preserve the latest queued snapshot for each session', () async {
    final store = HeldStore();
    final provider = CaptureProvider(localSegmentStore: store);
    addTearDown(provider.dispose);
    void publish(String text) {
      provider.segments = [_seg('a', text)];
      provider.notifyListeners();
    }

    provider.testSessionStartSeconds = 101;
    final first = provider.activeCaptureSessionId;
    publish('issued');
    await pumpEventQueue();
    expect(store.calls, ['issued']);
    publish('intermediate');
    publish('latest');
    provider.segments.clear();
    provider.testSessionStartSeconds = 102;
    final second = provider.activeCaptureSessionId;
    publish('next');
    provider.segments.clear();
    store.gate.complete();
    await provider.pendingLiveSegmentWrite;
    expect(store.writes, ['$first:issued', '$first:latest', '$second:next']);
  });

  test('a failed write is retried on the next identical update', () async {
    final blocked = File('${dir.path}/blocked');
    await blocked.writeAsString('not a directory');
    final store = LocalSegmentStore.at(Directory(blocked.path));
    final provider = CaptureProvider(localSegmentStore: store);
    addTearDown(provider.dispose);
    provider.testSessionStartSeconds = 1700000002;

    provider.segments = [_seg('a', 'only')];
    provider.notifyListeners();
    await provider.pendingLiveSegmentWrite;

    expect(await LocalSegmentStore.at(Directory(blocked.path)).loadSession(provider.activeCaptureSessionId!), isEmpty);

    await blocked.delete();
    provider.notifyListeners();
    await provider.pendingLiveSegmentWrite;

    final loaded = await LocalSegmentStore.at(Directory(blocked.path)).loadSession(provider.activeCaptureSessionId!);

    expect(loaded.map((s) => s.text), ['only']);
  });
}
