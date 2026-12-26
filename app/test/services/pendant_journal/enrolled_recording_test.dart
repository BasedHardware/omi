import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/pendant_journal/journal_fixture.dart';
import '../../support/pendant_journal/ring_pendant.dart';

/// A live pendant recording through the real controller, socket service and local recordings.
void main() {
  final pendant = BtDevice(id: 'journal-pendant', name: 'Omi', type: DeviceType.omi, rssi: -40);
  late Directory dir;
  late CaptureReplayWorld world;
  late ScriptedDeviceConnection link;
  late FakeJournalHost host;
  late PendantJournal real;

  Future<void> boot(
      {BleAudioCodec codec = BleAudioCodec.opusFS320,
      Map<String, Object> prefs = const {},
      bool connect = true,
      ScriptedDeviceConnection? pendantLink}) async {
    world = await CaptureReplayWorld.boot(
        tempDir: dir, pendantCodec: codec, initialPrefs: {'uid': 'owner-a', ...prefs}, initiallyConnected: connect);
    link = world.deviceConnection = pendantLink ?? ScriptedDeviceConnection();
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
    expect(PendantJournal.instance.evidence('owner-a', root, epoch, 0, 200), isNotNull);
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

  test('a recording that starts before its socket and outlives it reaches the server whole and once', () async {
    const connected = 250, lost = 1250, end = 3250; // 5 s before the socket, 20 s on it, 40 s after it.
    final uploaded = <List<int>>[];
    await boot(connect: false);
    world.uploads.onUploadFiles = (files) async => uploaded.addAll([for (final file in files) file.readAsBytesSync()]);
    host.wal = world.wal.syncs.phone;
    void say(int first, int end) {
      for (var frame = first; frame < end; frame++) {
        speak(frame, frame + 1);
        host.clock += 20;
      }
    }

    Future<List<Wal>> rounds() async {
      for (var i = 0; i < 3; i++) {
        host.clock += 61000;
        await PendantJournal.instance.drain();
      }
      await world.settle();
      return (await world.wal.syncs.phone.getAllWals()).where((wal) => !wal.playbackCopy).toList();
    }

    say(0, connected);
    await world.settle();
    expect(world.socket?.sentBinary ?? const [], isEmpty);

    world.setConnected(true);
    await world.elapse(const Duration(seconds: 30)); // The app's own reconnect.
    say(connected, lost);
    await world.settle();
    final live = world.socket!, service = world.socketService!;
    expect(live.sentBinary, journalAudio(connected, lost));
    final at = positions().first;
    final source = journalSource(root: at['capture_root'], epoch: at['clock_epoch']);
    world.controller.onCustodyReceipt(service, journalEvent([(connected, lost)], source: source),
        owner: 'owner-a', recordingSessionId: service.clientConversationId);
    expect(await rounds(), isEmpty, reason: 'the start is held while the recording runs');

    world.setConnected(false);
    live.emitClose(1006);
    await world.settle();
    say(lost, end);
    await world.settle();
    expect(await rounds(), isEmpty);
    final recording = world.controller.activeRecordingId;

    PendantJournal.instance.disconnect(world.controller, keepSending: true); // The pendant leaves: the recording ends.
    final copies = await rounds();
    expect({for (final wal in copies) wal.recordingSessionId}, {recording});
    expect({for (final wal in copies) (wal.sourceFrameStart, wal.totalFrames)}, {(0, connected), (lost, end - lost)});
    world.setConnected(true);
    await world.settle();
    await world.wal.syncs.phone.syncAll();

    expect(framesReceived(uploaded, live.sentBinary), journalAudio(0, end));
    expect(await saved(), 0, reason: 'nothing stays behind in the budget');
    expect(await PendantJournal.instance.hasReplayWork('owner-a'), isFalse);
  });

  group('a pendant that leaves before it hears that its ring may go', () {
    const lost = 960, end = 2976; // 19 s on the socket, then 40 s without it.
    late RingPendant ring;
    late List<List<int>> uploaded, live;

    /// Records, loses the socket and then the pendant. The rest of the recording is an offline one afterwards.
    Future<void> leaveWithTail() async {
      ring = RingPendant(pendant.id, PendantRingCustody.shared);
      uploaded = [];
      await boot(pendantLink: ring);
      await ring.arrive();
      host.wal = world.wal.syncs.phone;
      world.uploads.onUploadFiles =
          (files) async => uploaded.addAll([for (final file in files) file.readAsBytesSync()]);
      ring.hears = false;
      void say(int first, int end) {
        for (var frame = first; frame < end; frame++) {
          ring.say(frame);
          host.clock += 20;
        }
      }

      say(0, lost);
      await world.settle();
      live = world.socket!.sentBinary;
      final at = positions().first, service = world.socketService!;
      final source = journalSource(root: at['capture_root'], epoch: at['clock_epoch']);
      world.controller.onCustodyReceipt(service, journalEvent([(0, lost)], source: source),
          owner: 'owner-a', recordingSessionId: service.clientConversationId);
      world.setConnected(false);
      world.socket!.emitClose(1006);
      await world.settle();
      say(lost, end);
      await world.settle();

      ring.leave();
      PendantJournal.instance.disconnect(world.controller, keepSending: true);
      await world.wal.syncs.phone.finalizeCurrentSession();
      for (var i = 0; i < 3; i++) {
        host.clock += 61000;
        await PendantJournal.instance.drain();
      }
      await world.settle();
      expect(await saved(), 0, reason: 'the offline queue has the tail');
      expect(ring.unread, end ~/ RingPendant.framesPerRecord, reason: 'the pendant still has all of it');
    }

    Future<List<Wal>> handedOver() async =>
        (await world.wal.syncs.phone.getAllWals()).where((wal) => !wal.playbackCopy).toList();

    Future<void> comeBackAndDrain() async {
      await ring.arrive();
      final row = Wal(
          timerStart: 1000,
          seconds: 60,
          codec: BleAudioCodec.opusFS320,
          storage: WalStorage.sdcard,
          device: pendant.id,
          storageTotalBytes: 1);
      final reader = world.wal.syncs.ring
        ..testConnection = ring
        ..setDevice(pendant)
        ..testWals = [row];
      await reader.syncWal(wal: row);
      await world.settle();
    }

    tearDown(() async {
      ring.leave();
      await PendantRingCustody.shared.flush();
    });

    for (final (moment, before) in <(String, Future<void> Function())>[
      ('before the upload', () async {}),
      ('after the upload', () async => world.wal.syncs.phone.syncAll()),
      ('to an app that was started again', () async => PendantJournal.instance = PendantJournal(host: host)),
    ]) {
      test('and comes back $moment sends no frame a second time', () async {
        await leaveWithTail();
        world.setConnected(true);
        await world.settle();
        await before();
        await comeBackAndDrain();
        await world.wal.syncs.phone.syncAll();

        expect(ring.unread, 0, reason: 'the pendant may let go');
        expect(framesReceived(uploaded, live), journalAudio(0, end));
      });
    }

    for (final (what, lose) in <(String, Future<void> Function())>[
      ('the offline recording is deleted', () async => world.wal.syncs.phone.deleteWal((await handedOver()).single)),
      (
        'its file changed',
        () async {
          final file = File('${dir.path}/${(await handedOver()).single.filePath}');
          file.writeAsBytesSync(file.readAsBytesSync().sublist(1));
        }
      ),
      (
        'the account erased its audio',
        () async => PendantJournal.instance.erase('owner-a', accountDeleted: false, authorized: () => true)
      ),
      ('another account is signed in', () async => SharedPreferencesUtil().saveString('uid', 'owner-b')),
    ]) {
      test('keeps its copy when $what', () async {
        await leaveWithTail();
        await lose();
        await ring.arrive();
        expect(ring.unread, end ~/ RingPendant.framesPerRecord);
      });
    }
  });

  test('a frame the journal cannot take moves the rest to the ordinary copy without a gap or a repeat', () async {
    await boot();
    speak(0, 100);
    speak(100, 101, fragment: 1); // The pendant split a packet: 99 was only its first part.
    speak(101, 200);
    await world.settle();

    expect(world.socket!.sentBinary, [for (var frame = 0; frame < 200; frame++) journalPacket(frame)]);
    expect([for (final at in positions()) at['source_frame']], List.generate(200, (frame) => frame));
    final copies = await recordings();
    expect((copies.single.sourceFrameStart, copies.single.totalFrames), (99, 101), reason: 'both parts in one copy');
    expect(await saved(), 99);
    final at = positions().first;
    expect(PendantJournal.instance.evidence('owner-a', at['capture_root'], at['clock_epoch'], 0, 99), isNotNull);
  });

  test('a lone second part leaves the whole packet before it in the journal', () async {
    await boot();
    speak(0, 100);
    speak(101, 102, fragment: 1); // The notification with its first part was lost on the way.
    await world.settle();
    expect((await recordings()).single.totalFrames, 1);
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
    expect(PendantJournal.instance.evidence('owner-b', journalRoot, 0, 0, 1), isNull);
  });
}
