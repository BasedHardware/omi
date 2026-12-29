import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../support/capture/capture_replay_world.dart';

class _Microphone implements MicrophoneInput {
  late void Function(WalFrame) emit;
  int starts = 0, stops = 0;

  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
      {required bool Function() admits}) async {
    starts++;
    emit = consume;
  }

  void frame(int n) => emit(WalFrame(
        payload: [0x55, n],
        syncKey: FrameSyncKey.fromIndex(n),
        micSampleStart: n * 160,
        micEpoch: 'voice',
      ));

  @override
  Future<void> stop() async => stops++;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const reserve = minFreeDiskReserveBytes;
  for (final sqlite in [false, true]) {
    group('recording volume, sqlite=$sqlite', () {
      late Directory dir;
      late CaptureReplayWorld world;
      late _Microphone input;
      late List<(MicStorageNotice, bool)> notices;
      late int cleared;

      void listen() {
        world.controller.installMicStorageNotices(
          present: (event, background) async => notices.add((event, background)),
          clear: () {
            cleared++;
          },
        );
      }

      setUp(() async {
        walSqliteStoreOverride = sqlite;
        await WalFileManager.resetIndexStoreForTesting();
        dir = await Directory.systemTemp.createTemp('mic-free-space-');
        input = _Microphone();
        notices = [];
        cleared = 0;
        world = await CaptureReplayWorld.boot(
          tempDir: dir,
          initialPrefs: {'uid': 'owner'},
          initiallyConnected: false,
          microphoneInput: () => input,
        );
        listen();
        expect(WalFileManager.sqliteIndexActive, sqlite);
      });

      tearDown(() async {
        world.freeDiskBytes = 1 << 40;
        await world.dispose();
        await WalFileManager.resetIndexStoreForTesting();
        walSqliteStoreOverride = false;
        await dir.delete(recursive: true);
      });

      Future<void> restart() async {
        world.killProcess();
        await world.reconstructProcess();
        listen();
      }

      for (final free in [0, reserve - (128 << 10)]) {
        test('an unverified old file gives no imaginary space at $free bytes', () async {
          SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
          final epoch = world.clock.now().millisecondsSinceEpoch ~/ 1000;
          final old = Wal(
              timerStart: epoch - 90 * 86400,
              codec: BleAudioCodec.opus,
              seconds: 41,
              device: 'phone',
              ownerUid: 'owner',
              filePath: 'audio_previous.bin',
              storage: WalStorage.disk,
              status: WalStatus.synced,
              syncedAt: epoch - 89 * 86400,
              audioEvidence: WalAudioEvidence.serverAudio,
              storageTotalBytes: 262144,
              totalFrames: 4096);
          final file = File('${dir.path}/${old.filePath}');
          final original = encodeWalFrames(List.generate(4096, (i) => List.filled(60, i % 256)));
          await file.writeAsBytes(original, flush: true);
          final first = world.wal.syncs.phone;
          await first.addExternalWal(old, admittedGeneration: first.sessionGeneration);
          world.freeDiskBytes = free;
          await restart();
          await world.wal.syncs.phone.applySyncedCopyRetention();
          world.freeDiskBytes = free + (file.existsSync() ? 0 : original.length);
          expect(await file.readAsBytes(), original);
          await expectLater(world.controller.startPhoneMic(), throwsA(isA<MicrophoneStorageDenied>()));
          expect(input.starts, 0);
          expect(input.stops, 0);
          expect(world.controller.canStartPhoneMic, isTrue);
          expect((await WalFileManager.loadIndexedWals()).single.filePath, old.filePath);
          world.freeDiskBytes = reserve + (64 << 20);
          await world.controller.startPhoneMic();
          input.frame(0);
          input.frame(1);
          await world.controller.stopPhoneMic();
          await restart();
          final rows = await WalFileManager.loadIndexedWals();
          final saved = rows.singleWhere((w) => w.filePath != old.filePath);
          expect(saved.totalFrames, 2);
          final bytes = await File('${dir.path}/${saved.filePath}').readAsBytes();
          expect(
              bytes,
              encodeWalFrames([
                [0x55, 0],
                [0x55, 1]
              ]));
          expect(await file.readAsBytes(), original);
        });
      }

      for (final background in [false, true]) {
        test('warn once, stop and confirm both frames, background=$background', () async {
          await world.controller.startPhoneMic();
          if (background) world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
          input.frame(0);
          world.freeDiskBytes = reserve + (8 << 20);
          await world.elapse(const Duration(seconds: 2));
          expect(notices, [(MicStorageNotice.low, background)]);
          await world.elapse(const Duration(seconds: 2));
          expect(notices, hasLength(1));
          input.frame(1);
          world.freeDiskBytes = reserve + (128 << 10);
          await world.elapse(const Duration(seconds: 2));
          await world.controller.pendingSourceSwitch;
          await world.settle();
          expect(input.stops, 1);
          expect(notices, [(MicStorageNotice.low, background), (MicStorageNotice.stopped, background)]);
          expect(world.controller.canStartPhoneMic, isTrue);
          final saved = (await WalFileManager.loadIndexedWals()).single;
          expect(saved.totalFrames, 2);
          final bytes = await File('${dir.path}/${saved.filePath}').readAsBytes();
          expect(
              bytes,
              encodeWalFrames([
                [0x55, 0],
                [0x55, 1]
              ]));
          if (background) {
            world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
            await world.settle();
            expect(cleared, greaterThan(0));
            expect(notices.last, (MicStorageNotice.stopped, false));
            expect(notices, hasLength(3));
            world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
            await world.settle();
            expect(notices, hasLength(3));
          }
          await restart();
          expect((await WalFileManager.loadIndexedWals()).single.totalFrames, 2);
        });
      }

      for (final background in [false, true]) {
        test('transfer that could not be saved reports once, background=$background', () async {
          if (background) world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
          final ring = world.wal.syncs.ring;
          expect(ring.onTransferSaveFailed, isNotNull);
          ring.onTransferSaveFailed!();
          await world.settle();
          expect(notices, [(MicStorageNotice.unconfirmed, background)]);
          expect(input.starts, 0);
          final lifetime = world.controller.lifetime;
          world.disposeController();
          await lifetime.close();
          expect(ring.onTransferSaveFailed, isNull);
        });
      }

      test('a repeated Start while permission is pending opens one input', () async {
        final first = world.controller.startPhoneMic();
        await expectLater(world.controller.startPhoneMic(), throwsStateError);
        await first;
        expect(input.starts, 1);
        input.frame(0);
        await world.controller.stopPhoneMic();
        expect(input.stops, 1);
        expect((await WalFileManager.loadIndexedWals()).single.totalFrames, 1);
      });

      test('locked screen stop remains visible once after unlock and still refuses a full disk', () async {
        await world.controller.startPhoneMic();
        input.frame(0);
        world.controller.onAppLifecycleChanged(AppLifecycleState.inactive);
        world.controller.onAppLifecycleChanged(AppLifecycleState.hidden);
        world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
        await world.settle();
        world.freeDiskBytes = reserve + (128 << 10);
        await world.elapse(const Duration(seconds: 2));
        await world.controller.pendingSourceSwitch;
        await world.settle();
        expect(input.stops, 1);
        expect(notices, [(MicStorageNotice.stopped, true)]);
        expect(world.controller.canStartPhoneMic, isTrue);
        world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
        await world.settle();
        expect(notices, [(MicStorageNotice.stopped, true), (MicStorageNotice.stopped, false)]);
        expect(cleared, greaterThan(0));
        await expectLater(world.controller.startPhoneMic(), throwsA(isA<MicrophoneStorageDenied>()));
        expect(input.starts, 1);
        expect((await WalFileManager.loadIndexedWals()).single.totalFrames, 1);
      });

      test('failed transfer cannot stop a healthy phone microphone', () async {
        await world.controller.startPhoneMic();
        input.frame(0);
        final phone = world.wal.syncs.phone;
        expect(await phone.reserveStorageSpool(1 << 42, admittedGeneration: phone.sessionGeneration), isNull);
        await world.elapse(const Duration(seconds: 2));
        expect(notices, isEmpty);
        expect(input.stops, 0);
        input.frame(1);
        await world.controller.stopPhoneMic();
        expect((await WalFileManager.loadIndexedWals()).single.totalFrames, 2);
      });

      test('a sudden full volume reports an unconfirmed end and recovers the tail', () async {
        await world.controller.startPhoneMic();
        input.frame(0);
        input.frame(1);
        world.freeDiskBytes = 0;
        await world.elapse(const Duration(seconds: 2));
        await world.controller.pendingSourceSwitch;
        await world.settle();
        expect(input.stops, 1);
        expect(notices, [(MicStorageNotice.unconfirmed, false)]);
        expect(await WalFileManager.loadIndexedWals(), isEmpty);
        world.freeDiskBytes = 1 << 40;
        await world.elapse(const Duration(minutes: 2));
        final saved = (await WalFileManager.loadIndexedWals()).single;
        expect(saved.totalFrames, 2);
        final bytes = await File('${dir.path}/${saved.filePath}').readAsBytes();
        expect(
            bytes,
            encodeWalFrames([
              [0x55, 0],
              [0x55, 1]
            ]));
      });
    });
  }
}
