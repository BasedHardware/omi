import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../support/pendant_journal/journal_fixture.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _Pendant implements DeviceConnection {
  final advances = <int>[];
  @override
  int get ringCustodyEpoch => 1;
  @override
  int get ringEffectiveCaps => 0x0F;
  @override
  RingInfo? get lastRingInfo => _ring;
  @override
  Future<RingInfo?> getRingInfo() async => _ring;
  @override
  Future<RingCommandAck?> advanceRingCustody(int newReadSeq,
      {required int expectedEpoch, required int? expectedRingId}) async {
    advances.add(newReadSeq);
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

final _ring = RingInfo(
  readSeq: 0,
  writeSeq: 100,
  capacityPackets: 1024,
  droppedPackets: 0,
  packetSize: 444,
  advertisedCaps: 0x0F,
  contractVersion: 1,
  ringId: 42,
  infoBytes: 41,
);

/// A pendant that keeps live audio lets go of it only when the phone proves it holds the same frames.
void main() {
  late Directory dir;
  late PendantJournal real;
  final controller = Object();

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    dir = await Directory.systemTemp.createTemp('omi-journal-ring-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    await WalFileManager.init();
    real = PendantJournal.instance;
    PendantJournal.instance = PendantJournal(host: FakeJournalHost(dir.path));
  });
  tearDown(() {
    PendantJournal.instance = real;
    dir.deleteSync(recursive: true);
  });

  for (final erased in [false, true]) {
    test('the pendant ${erased ? 'keeps its copy of journaled frames that are gone' : 'lets journaled frames go'}',
        () async {
      final custody = PendantRingCustody(
          store: PendantCustodyStore(directoryProvider: () async => dir), walValidator: walFileManagerCustodyValidator);
      final pendant = _Pendant();
      final phone = LocalWalSyncImpl(_Listener(),
          custody: custody, connectionResolver: (_) async => pendant, freeDiskBytes: () async => 1 << 40);
      phone.setDeviceInfo('dev', 'Omi');
      phone.start();
      await phone.walReady;
      await custody.beginConnection('dev', 1, _ring,
          effectiveCaps: 0x0F,
          onAdvanceReady: (seq) async =>
              (await pendant.advanceRingCustody(seq, expectedEpoch: 1, expectedRingId: 42))?.status);
      custody.setLivePersistEnabled('dev', 1, true);

      final journal = PendantJournal.instance;
      await journal.prepare();
      for (var frame = 0; frame < 20; frame++) {
        expect(journal.admits(controller, 'recording', () => true), isTrue);
        phone.onJournalFrame(
          WalFrame(payload: journalPacket(frame), syncKey: FrameSyncKey([frame, 0, 0])),
          captureRoot: journalRoot,
          commit: (at) => journal.keep(journalSource(), at.sourceFramePosition!, at.payload, fragment: 0, live: true),
        );
      }
      expect(phone.testFrames, isEmpty);
      custody.observeLiveMark('dev', 1, const LiveMarkNotification(ringId: 42, ringSeq: 0, liveIndex: 0));
      custody.observeLiveMark('dev', 1, const LiveMarkNotification(ringId: 42, ringSeq: 8, liveIndex: 19));
      await pumpEventQueue();
      expect(pendant.advances, isEmpty, reason: 'nothing is proven yet');

      if (erased) await journal.erase('owner-a', accountDeleted: false, authorized: () => true);
      await phone.stop();
      await Future<void>.delayed(const Duration(milliseconds: 100));
      await custody.flush();
      expect(pendant.advances, erased ? isEmpty : [8]);
      journal.disconnect(controller);
    });
  }
}
