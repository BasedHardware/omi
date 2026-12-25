import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/wals/wal.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/pendant_journal/journal_fixture.dart';

/// A live pendant recording through the real controller, socket service and local recordings.
void main() {
  final pendant = BtDevice(id: 'journal-pendant', name: 'Omi', type: DeviceType.omi, rssi: -40);
  late Directory dir;
  late CaptureReplayWorld world;
  late ScriptedDeviceConnection link;
  late FakeJournalHost host;
  late PendantJournal real;

  Future<void> boot({BleAudioCodec codec = BleAudioCodec.opusFS320, Map<String, Object> prefs = const {}}) async {
    world =
        await CaptureReplayWorld.boot(tempDir: dir, pendantCodec: codec, initialPrefs: {'uid': 'owner-a', ...prefs});
    link = world.deviceConnection = ScriptedDeviceConnection();
    await PendantJournal.instance.prepare();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  }

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    dir = await Directory.systemTemp.createTemp('omi-journal-capture-');
    real = PendantJournal.instance;
    host = FakeJournalHost(dir.path);
    PendantJournal.instance = PendantJournal(host: host);
  });
  tearDown(() async {
    await world.dispose();
    PendantJournal.instance = real;
    if (dir.existsSync()) dir.deleteSync(recursive: true);
  });

  void speak(int first, int end, {int fragment = 0}) {
    for (var frame = first; frame < end; frame++) {
      link.emitRawAudio([frame & 255, frame >> 8 & 255, fragment, ...journalPacket(frame)]);
    }
  }

  List<Map<String, dynamic>> positions() => [
        for (final text in world.socket!.sentText)
          if (jsonDecode(text) case final Map<String, dynamic> message when message['type'] == 'capture_evidence_frame')
            message
      ];

  Future<int> saved() async {
    final store = PendantJournalStore.open('${dir.path}/omi-pendant-v1.sqlite');
    final frames = store.pendingFrames('owner-a');
    store.dispose();
    return frames;
  }

  Future<List<Wal>> recordings() async {
    await world.wal.syncs.phone.finalizeCurrentSession();
    await world.settle();
    return world.wal.syncs.phone.getAllWals();
  }

  test('commits each frame, sends it once at that position and keeps no second copy', () async {
    await boot();
    speak(0, 200);
    await world.settle();

    expect(world.socket!.sentBinary, [for (var frame = 0; frame < 200; frame++) journalPacket(frame)]);
    final sent = positions();
    expect([for (final at in sent) at['source_frame']], List.generate(200, (frame) => frame));
    final root = sent.first['capture_root'] as String, epoch = sent.first['clock_epoch'] as int;
    expect(sent.every((at) => at['capture_root'] == root && at['clock_epoch'] == epoch), isTrue);
    expect(await PendantJournal.instance.evidence('owner-a', root, epoch, 0, 200), isNotNull);
    expect(await recordings(), isEmpty);
    expect(await saved(), 200);
  });

  test('a receipt on the live socket confirms exactly the frames it names', () async {
    await boot();
    speak(0, 200);
    await world.settle();
    final sent = positions().first;
    final service = world.socketService!;
    final source = journalSource(root: sent['capture_root'], epoch: sent['clock_epoch']);
    void receive(String owner) => world.controller.onCustodyReceipt(service, journalEvent([(0, 120)], source: source),
        owner: owner, recordingSessionId: service.clientConversationId);

    receive('owner-b');
    expect(await saved(), 200);
    receive('owner-a');
    expect(await saved(), 80);
  });

  for (final (name, prepare) in <(String, Future<void> Function())>[
    (
      'without the flag',
      () async {
        host.flag = false;
        await boot();
      }
    ),
    (
      'with cloud storage off',
      () async {
        host.cloud = false;
        await boot();
      }
    ),
    ('with another codec', () => boot(codec: BleAudioCodec.opus)),
    ('without a signed-in account', () => boot(prefs: {'uid': ''})),
  ]) {
    test('$name the ordinary safety copy keeps the audio and the socket still gets it', () async {
      await prepare();
      speak(0, 200);
      await world.settle();
      expect(world.socket!.sentBinary, hasLength(200));
      expect((await recordings()).fold<int>(0, (sum, wal) => sum + wal.totalFrames), 200);
      expect(File('${dir.path}/omi-pendant-v1.sqlite').existsSync() ? await saved() : 0, 0);
    });
  }

  test('a frame the journal cannot take moves the rest to the ordinary copy without a gap or a repeat', () async {
    await boot();
    speak(0, 100);
    speak(100, 101, fragment: 1);
    speak(101, 200);
    await world.settle();

    expect(world.socket!.sentBinary, [for (var frame = 0; frame < 200; frame++) journalPacket(frame)]);
    expect([for (final at in positions()) at['source_frame']], List.generate(200, (frame) => frame));
    final copies = await recordings();
    expect(copies.fold<int>(0, (sum, wal) => sum + wal.totalFrames), 100);
    expect(copies.first.sourceFrameStart, 100);
    expect(await saved(), 100);
  });

  test('a lost socket leaves the frames in the journal, and a pause closes the source', () async {
    await boot();
    speak(0, 50);
    world.setConnected(false);
    world.socket!.emitClose(1006);
    await world.settle();
    speak(50, 150);
    await world.settle();
    expect(await recordings(), isEmpty);

    await world.controller.pauseDeviceRecording();
    expect(await PendantJournal.instance.hasReplayWork('owner-a'), isTrue, reason: 'the recording ended');
    expect(await saved(), 150);
  });

  test('sign-out stops the account\'s recording there', () async {
    await boot();
    speak(0, 50);
    await world.controller.clearUserData();
    await SharedPreferencesUtil().saveString('uid', 'owner-b');
    speak(50, 100);
    await world.settle();
    expect(await saved(), 50);
    expect(await PendantJournal.instance.evidence('owner-b', journalRoot, 0, 0, 1), isNull);
  });
}
