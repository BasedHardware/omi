import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../support/capture/capture_replay_world.dart';

class _Input implements MicrophoneInput {
  _Input({this.onStart});
  final Future<void> Function()? onStart;
  late void Function(WalFrame) emit;
  bool stopped = false;

  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
      {required bool Function() admits}) async {
    emit = consume;
    await onStart?.call();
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
    expect(first.micSampleStart, 0);
    expect(first.micEpoch, 'input');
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

  test('offline Start and an explicit Resume keep the same recording and source', () async {
    final directory = await Directory.systemTemp.createTemp('mic-offline-');
    final inputs = <_Input>[];
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initiallyConnected: false,
      initialPrefs: {'uid': 'owner'},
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
    final recording = world.controller.activeRecordingId;
    expect(world.sockets, isEmpty);
    inputs.single.frame(0);
    await world.controller.pauseCapture();
    expect(inputs.single.stopped, isTrue);
    world.setConnected(true);
    await world.settle();
    await world.controller.resumeCapture();
    expect(inputs, hasLength(2));
    expect(world.controller.activeRecordingId, recording);
    expect(world.sockets.last.source, 'phone');
    inputs.first.frame(160);
    inputs.last.frame(0);
    await world.controller.stopPhoneMic();
    final rows = await WalFileManager.loadIndexedWals();
    expect(rows.map((w) => w.recordingSessionId).toSet(), {recording});
    expect(rows.fold<int>(0, (n, w) => n + w.totalFrames), 2);
  });

  test('a call that begins and ends during recorder open still cancels the original Start', () async {
    final entered = Completer<void>();
    final release = Completer<void>();
    final input = _Input(onStart: () async {
      entered.complete();
      await release.future;
    });
    final directory = await Directory.systemTemp.createTemp('mic-call-');
    final world =
        await CaptureReplayWorld.boot(tempDir: directory, initialPrefs: {'uid': 'owner'}, microphoneInput: () => input);
    addTearDown(() async {
      await world.dispose();
      await directory.delete(recursive: true);
    });
    final start = world.controller.startPhoneMic();
    await entered.future;
    input.frame(0);
    world.omiCall.value = PhoneCallState.ringing;
    world.omiCall.value = PhoneCallState.ended;
    release.complete();
    await expectLater(start, throwsStateError);
    await world.controller.pendingSourceSwitch;
    expect(input.stopped, isTrue);
    expect(world.controller.liveCaptureSource, isNull);
    expect(world.sockets, isEmpty);
    final retiring = (await WalFileManager.loadIndexedWals()).single;
    expect(retiring.ownerUid, 'owner');
    expect(retiring.totalFrames, 1);
  });

  test('the persisted operator kill refuses an offline Start before opening the input', () async {
    final directory = await Directory.systemTemp.createTemp('mic-kill-');
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initiallyConnected: false,
      initialPrefs: {'uid': 'owner', 'mobile-phone-mic-disabled': true},
      microphoneInput: () => throw StateError('unexpected microphone open'),
    );
    addTearDown(() async {
      await world.dispose();
      await directory.delete(recursive: true);
    });
    expect(world.controller.canStartPhoneMic, isFalse);
    await expectLater(world.controller.startPhoneMic(), throwsStateError);
    expect(world.sockets, isEmpty);
    expect(world.controller.liveCaptureSource, isNull);
  });

  for (final revoked in [false, true]) {
    test('account cutover persists the retiring microphone tail before sync reset (revoked=$revoked)', () async {
      final directory = await Directory.systemTemp.createTemp('mic-cutover-');
      final input = _Input();
      final world = await CaptureReplayWorld.boot(
        tempDir: directory,
        initialPrefs: {'uid': 'retiring'},
        microphoneInput: () => input,
      );
      addTearDown(() async {
        await world.dispose();
        await directory.delete(recursive: true);
      });
      await world.controller.startPhoneMic();
      final retiringId = world.controller.activeRecordingId;
      input.frame(0);
      if (revoked) SharedPreferencesUtil().uid = '';
      await world.controller.clearUserData();
      expect(input.stopped, isTrue);
      world.wal.syncs.phone.clearUserData();
      SharedPreferencesUtil().uid = 'successor';
      input.frame(160);
      final wal = (await WalFileManager.loadIndexedWals()).single;
      expect(wal.ownerUid, 'retiring');
      expect(wal.recordingSessionId, retiringId);
      expect(wal.micSampleStart, 0);
      expect(wal.totalFrames, 1);
      expect(world.controller.liveCaptureSource, isNull);
    });
  }

  for (final failure in ['index', 'payload', 'deleted']) {
    test('failed $failure cutover keeps the old tail private until recovery or account deletion', () async {
      final directory = await Directory.systemTemp.createTemp('mic-retired-retry-');
      final input = _Input();
      var diskFull = false;
      final world = await CaptureReplayWorld.boot(
        tempDir: directory,
        initialPrefs: {'uid': 'retiring'},
        microphoneInput: () => input,
        phonePersistWals: (rows) async {
          if (diskFull && failure == 'index') throw const FileSystemException('disk full');
          await WalFileManager.saveWals(rows);
        },
      );
      addTearDown(() async {
        diskFull = false;
        await world.dispose();
        await directory.delete(recursive: true);
      });
      await world.controller.startPhoneMic();
      final recording = world.controller.activeRecordingId;
      input.frame(0);
      diskFull = true;
      if (failure != 'index') world.freeDiskBytes = 0;
      SharedPreferencesUtil().uid = '';
      expect(await world.controller.clearUserData(), isFalse);
      final sync = world.wal.syncs.phone;
      sync.clearUserData();
      SharedPreferencesUtil().uid = 'successor';
      await sync.rehydrateForCurrentUser();
      expect(sync.testWals, isEmpty);
      expect(sync.testRetiredWals.single.data, isNotEmpty);
      expect(await WalFileManager.loadIndexedWals(), isEmpty);
      if (failure == 'deleted') await sync.purgeAccountWals('retiring');
      diskFull = false;
      world.freeDiskBytes = 1 << 40;
      await world.elapse(const Duration(minutes: 2));
      final rows = await WalFileManager.loadIndexedWals();
      if (failure == 'deleted') {
        expect(rows, isEmpty);
        expect(sync.testRetiredWals, isEmpty);
        return;
      }
      final saved = rows.single;
      expect(saved.ownerUid, 'retiring');
      expect(saved.recordingSessionId, recording);
      expect(saved.totalFrames, 1);
      expect(sync.testRetiredWals.single.data, isEmpty);
      expect(sync.testWals, isEmpty);
    });
  }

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
    await expectLater(world.controller.stopPhoneMic(), throwsA(isA<MicrophoneCustodyUnconfirmed>()));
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
