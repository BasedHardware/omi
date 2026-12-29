import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/experiments/first_hour_audio.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/off_ui_isolate.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final assigned = DateTime.utc(2026, 12, 29);
  final tomorrow = assigned.add(const Duration(days: 1));
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const channel = MethodChannel('plugins.flutter.io/path_provider');
  late Directory dir;
  late WalSqliteStore store;
  var n = 0;
  setUp(() async {
    dir = await Directory.systemTemp.createTemp('first_hour_');
    messenger.setMockMethodCallHandler(channel, (call) async => dir.path);
    store = WalSqliteStore.open('${dir.path}/${WalSqliteStore.fileName}');
  });
  tearDown(() async {
    messenger.setMockMethodCallHandler(channel, null);
    store.dispose();
    await dir.delete(recursive: true);
  });

  Map<String, dynamic> row(DateTime at, {String? session, String? conversation}) => Wal(
          timerStart: at.millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          totalFrames: 3000,
          status: WalStatus.synced,
          storage: WalStorage.disk,
          device: 'pendant',
          deviceType: DeviceType.omi,
          deviceModel: 'Omi',
          ownerUid: 'user',
          filePath: 'audio_${n++}.bin',
          conversationId: conversation,
          recordingSessionId: session)
      .toJson();

  ServerConversation speech(DateTime at, {ConversationSource source = ConversationSource.omi}) => ServerConversation(
      id: 'c',
      createdAt: at.add(const Duration(days: 4)),
      startedAt: at,
      structured: Structured('', ''),
      source: source,
      transcriptSegmentsLoaded: false,
      homeListTranscriptEvidence: const HomeListTranscriptEvidence(true, 20, null));

  Future<FirstHourMeasurement?> read({List<ServerConversation> conversations = const [], bool started = true}) =>
      FirstHourAudio.read(
          uid: 'user',
          deviceId: 'pendant',
          assignedAt: assigned,
          startedAt: started ? assigned : null,
          now: assigned.add(const Duration(days: 6)),
          conversations: conversations);

  test('never reads a retired or uninitialized ledger', () async {
    expect(await read(), isNull);
  });

  test('live, backfill and duplicate WALs count once, only from the assigned account and pendant', () async {
    final later = assigned.add(const Duration(minutes: 4));
    store.migrateFromJson([
      row(assigned),
      row(assigned),
      row(assigned.add(const Duration(seconds: 30))),
      row(later)..['owner_uid'] = 'other',
      row(later)..['device'] = 'phone-mic',
      row(later)..['device_type'] = 'appleWatch',
      row(later)..['playback_copy'] = true,
      row(later)..['clock_run'] = 'estimated',
      row(later)..['recovered_orphan'] = true,
      row(later)..['storage'] = 'sdcard',
      row(later)..['total_frames'] = 0,
    ]);
    final generation = store.generation;
    final runs = offUiIsolateWorkerCompletions;
    final fallbacks = offUiIsolateFallbacks;
    expect((await read())?.progress, const Duration(seconds: 90));
    expect(offUiIsolateWorkerCompletions, greaterThan(runs));
    expect(offUiIsolateFallbacks, fallbacks);
    expect(store.generation, generation);
  });

  test('late speech maps to the original session even without Start or an invitation', () async {
    store.migrateFromJson(
        [row(tomorrow, session: 's', conversation: 'c'), row(tomorrow, session: 's', conversation: 'c')]);
    expect((await read())?.returnedAt, isNull);
    expect((await read(conversations: [speech(tomorrow, source: ConversationSource.phone)]))?.returnedAt, isNull);
    expect((await read(conversations: [speech(tomorrow)], started: false))?.returnedAt, tomorrow);
    expect((await read(conversations: [speech(assigned)]))?.returnedAt, isNull);
  });

  test('a reconnect after midnight remains part of the old session', () async {
    store.migrateFromJson([row(tomorrow, session: 's', conversation: 'c'), row(assigned, session: 's')]);
    expect((await read(conversations: [speech(tomorrow)]))?.returnedAt, isNull);
  });
}
