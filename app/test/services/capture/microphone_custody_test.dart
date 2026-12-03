import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../support/capture/capture_replay_world.dart';

class _Input implements MicrophoneInput {
  late void Function(WalFrame) emit;
  bool stopped = false;

  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
      {required bool Function() admits}) async {
    emit = consume;
  }

  void frame(int sample) => emit(WalFrame(
        payload: [0x55, sample & 255],
        syncKey: FrameSyncKey.fromIndex(sample ~/ 160),
        micSampleStart: sample,
        micEpoch: 'input',
      ));

  @override
  Future<void> stop() async => stopped = true;
}

void main() {
  test('real controller attributes phone socket, seals tail and rejects callbacks after restart', () async {
    final directory = await Directory.systemTemp.createTemp('mic-custody-');
    final inputs = <_Input>[];
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'microphone-test'},
      microphoneInput: () {
        final input = _Input();
        inputs.add(input);
        return input;
      },
    );
    addTearDown(() async {
      await world.dispose();
      await directory.delete(recursive: true);
    });
    await world.controller.startPhoneMic();
    expect(world.controller.liveCaptureSource, 'phone');
    expect(world.sockets.single.source, 'phone');
    inputs.single.frame(0);
    await world.controller.stopPhoneMic();
    expect(inputs.single.stopped, isTrue);
    final first = (await WalFileManager.loadIndexedWals()).single;
    expect(first.device, 'phone-mic');
    expect(first.totalFrames, 1);
    world.killProcess();
    await world.reconstructProcess();
    expect(world.controller.liveCaptureSource, isNull);
    await world.controller.startPhoneMic();
    inputs.first.frame(160);
    inputs.last.frame(0);
    await world.controller.stopPhoneMic();
    final wals = await WalFileManager.loadIndexedWals();
    expect(wals.map((wal) => wal.totalFrames), everyElement(1));
    expect(wals.map((wal) => wal.recordingSessionId).toSet(), hasLength(2));
  });

  test('failed Stop leaves only the durable prefix after process death and fences the old input', () async {
    final directory = await Directory.systemTemp.createTemp('mic-prefix-');
    final inputs = <_Input>[];
    var diskFull = false;
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner'},
      microphoneInput: () {
        final input = _Input();
        inputs.add(input);
        return input;
      },
      phonePersistWals: (rows) async {
        if (diskFull) throw const FileSystemException('disk full');
        await WalFileManager.saveWals(rows);
      },
    );
    addTearDown(() async {
      diskFull = false;
      await world.dispose();
      await directory.delete(recursive: true);
    });
    await world.controller.startPhoneMic();
    final original = world.controller.activeRecordingId!;
    inputs.first.frame(0);
    await world.wal.syncs.phone.finishRecording(original, 'owner');
    diskFull = true;
    inputs.first.frame(160);
    await expectLater(world.controller.stopPhoneMic(), throwsA(anything));
    expect(inputs.first.stopped, isTrue);
    expect(world.controller.liveCaptureSource, isNull);
    final prefix = await WalFileManager.loadIndexedWals();
    expect(prefix.single.recordingSessionId, original);
    expect(prefix.single.totalFrames, 1);

    world.killProcess();
    diskFull = false;
    await world.reconstructProcess();
    expect(world.controller.liveCaptureSource, isNull);
    expect(inputs, hasLength(1), reason: 'a restart cannot reopen the mic');
    await world.controller.startPhoneMic();
    final successor = world.controller.activeRecordingId;
    inputs.first.frame(320);
    inputs.last.frame(0);
    await world.controller.stopPhoneMic();
    final newRows = (await WalFileManager.loadIndexedWals()).where((wal) => wal.recordingSessionId == successor);
    expect(newRows.single.totalFrames, 1);
  });
}
