import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/recording_analytics.dart';
import '../../support/live_preview_fakes.dart';

class _Input implements MicrophoneInput {
  _Input({this.onStart});
  final Future<void> Function()? onStart;
  late void Function(WalFrame) emit;
  late bool Function() admitted;
  bool stopped = false;
  late void Function() interrupt;
  Future<void> Function()? onStop;

  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
      {required bool Function() admits}) async {
    emit = consume;
    interrupt = interrupted;
    admitted = admits;
    await onStart?.call();
  }

  void frame(int sample) => emit(WalFrame(
        payload: [0x55, sample & 255],
        syncKey: FrameSyncKey.fromIndex(sample ~/ 160),
        micSampleStart: sample,
        micEpoch: 'input',
      ));

  @override
  Future<void> stop() async {
    if (onStop != null) await onStop!();
    stopped = true;
  }
}

class _Vad implements MobileBatchVad {
  @override
  Future<double> probability(List<int> opus) async => 1;
  @override
  Future<void> close() async {}
}

void main() {
  const phone = CustomSttConfig(provider: SttProvider.onDeviceWhisper, sendRawAudioToOmi: false);

  group('phone first recording', () {
    late Directory directory;
    late CaptureReplayWorld world;
    late List<_Input> inputs;
    late int interruptions;
    late bool indexFailure;

    Future<void> boot({bool local = false, Future<void> Function()? onStart}) async {
      directory = await Directory.systemTemp.createTemp('phone-first-');
      inputs = [];
      interruptions = 0;
      indexFailure = false;
      world = await CaptureReplayWorld.boot(
        tempDir: directory,
        initialPrefs: {'uid': 'owner', if (local) 'customSttConfig': jsonEncode(phone.toJson())},
        microphoneInput: () {
          final input = _Input(onStart: onStart);
          inputs.add(input);
          return input;
        },
        phonePersistWals: (rows) async {
          if (indexFailure) throw const FileSystemException('disk full');
          await WalFileManager.saveWals(rows);
        },
      );
      addTearDown(() async {
        indexFailure = false;
        await world.dispose();
        await directory.delete(recursive: true);
      });
    }

    start({bool Function()? admits}) => world.controller
        .startPhoneDraft(admits: admits ?? () => true, onLevel: (_) {}, onStopped: () => interruptions++);

    Future<void> expectPrivate() async {
      await world.settle();
      expect(world.sockets, isEmpty);
      expect(world.processCalls, 0);
      expect(world.uploads.attempts, isEmpty);
      expect(await WalFileManager.loadIndexedWals(), isEmpty);
      expect(await world.wal.syncs.phone.getAllWals(), isEmpty);
      expect(directory.listSync().where((f) => f.path.endsWith('.bin')), isEmpty);
    }

    test('stopping for a decision and discarding leave no live or durable audio', () async {
      await boot();
      final draft = await start();
      for (var i = 0; i < 1200; i++) {
        inputs.single.frame(i * 160);
      }
      await expectPrivate();
      expect(await draft.pause(), isTrue);
      expect(inputs.single.stopped, isTrue);
      expect(interruptions, 0);
      await expectPrivate();
      await draft.discard();
      expect(await draft.save(), isFalse);
      await expectPrivate();
    });

    for (final decision in ['save', 'discard', 'empty', 'account change']) {
      test('an interrupted draft waits for microphone shutdown before review: $decision', () async {
        await boot(local: true);
        final draft = await start();
        final input = inputs.single;
        final stopping = Completer<void>();
        final release = Completer<void>();
        var stopCalls = 0;
        input.onStop = () {
          stopCalls++;
          stopping.complete();
          return release.future;
        };
        if (decision != 'empty') input.frame(0);
        input.interrupt();
        await stopping.future;

        // Skip, Back or backgrounding can ask for a decision during the native stop.
        bool? ready;
        final paused = draft.pause().then((bool value) => ready = value);
        await Future<void>.delayed(Duration.zero);
        final beforeDrain = ready;
        if (decision == 'account change') SharedPreferencesUtil().uid = 'next-owner';
        if (decision != 'empty') input.frame(160);
        release.complete();
        await paused;
        await world.controller.pendingSourceSwitch;

        expect(beforeDrain, isNull);
        expect(input.stopped, isTrue);
        expect(stopCalls, 1);
        expect(interruptions, 0, reason: 'the pending review already handles the stop');
        expect(ready, decision == 'save' || decision == 'discard');
        await expectPrivate();
        if (decision == 'save') {
          expect(await draft.save(), isTrue);
          final saved = (await WalFileManager.loadIndexedWals()).single;
          expect(saved.totalFrames, 2);
          expect(saved.ownerUid, 'owner');
        } else {
          if (decision != 'discard') expect(await draft.save(), isFalse);
          await draft.discard();
          await expectPrivate();
        }
      });
    }

    test('empty or abandoned takes stop the microphone and create nothing', () async {
      await boot();
      final empty = await start();
      expect(await empty.pause(), isFalse);
      expect(await empty.save(), isFalse);
      final active = await start();
      inputs.last.frame(0);
      await active.discard();
      expect(inputs.every((input) => input.stopped), isTrue);
      await expectPrivate();
    });

    for (final local in [false, true]) {
      test('one durable owner-bound take on retried Save, local only = $local', () async {
        await boot(local: local);
        final draft = await start();
        final recording = world.controller.activeRecordingId!;
        inputs.single.frame(0);
        inputs.single.frame(160);
        expect(await draft.pause(), isTrue);
        inputs.single.frame(320);
        indexFailure = true;
        expect(await draft.save(), isFalse);
        await expectPrivate();
        indexFailure = false;
        expect(await Future.wait([draft.save(), draft.save()]), [true, true]);
        expect(await draft.save(), isTrue);
        await draft.discard();
        final wal = (await WalFileManager.loadIndexedWals()).single;
        expect(wal.recordingSessionId, recording);
        expect(wal.ownerUid, 'owner');
        expect(wal.totalFrames, 2);
        expect(wal.syncedFrameOffset, 0);
        expect(wal.canReviewPhoneAudio, local);
        expect(wal.onDeviceOnly, local);
        expect(wal.capturedOnDeviceOnly, local);
        expect(wal.device, 'phone-mic');
        expect(directory.listSync().where((f) => f.path.endsWith('.bin')), hasLength(1));
        expect(world.sockets, isEmpty);
        expect(world.processCalls, 0);
      });
    }

    test('leaving during permission checks prevents native microphone admission', () async {
      await boot();
      var active = true;
      final pending = start(admits: () => active);
      active = false;
      await expectLater(pending, throwsStateError);
      expect(inputs, isEmpty);
      await expectPrivate();
    });

    test('leaving during native start rejects late capture and closes input', () async {
      final entered = Completer<void>();
      final resume = Completer<void>();
      await boot(onStart: () {
        entered.complete();
        return resume.future;
      });
      var active = true;
      final pending = start(admits: () => active);
      await entered.future;
      expect(inputs.single.admitted(), isTrue);
      active = false;
      expect(inputs.single.admitted(), isFalse);
      inputs.single.frame(0);
      resume.complete();
      await expectLater(pending, throwsA(anything));
      expect(inputs.single.stopped, isTrue);
      await expectPrivate();
    });

    test('a temporary local route without a preference write protects the entire take', () async {
      await boot();
      final revision = SharedPreferencesUtil().sttRevision;
      final draft = await start();
      inputs.single.frame(0);
      try {
        LocalSttCustody.selectedLocalRoute = true;
        inputs.single.frame(160);
      } finally {
        LocalSttCustody.selectedLocalRoute = false;
      }
      inputs.single.frame(320);
      expect(SharedPreferencesUtil().sttRevision, revision);
      expect(await draft.save(), isTrue);
      final saved = (await WalFileManager.loadIndexedWals()).single;
      expect(saved.capturedOnDeviceOnly, isTrue);
      expect(saved.canReviewPhoneAudio, isTrue);
      addTearDown(TranscriptionAllowanceCache.clear);
      TranscriptionAllowanceCache.replace(
        const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'support_credit', remainingSeconds: 3600),
        now: world.clock.now(),
      );
      expect(world.wal.syncs.phone.phoneReviewCandidates.single.id, saved.id);
      await world.wal.syncs.phone.syncAll();
      expect(world.uploads.attempts, isEmpty);
    });

    test('a saved take honors disabled automatic uploads', () async {
      await boot();
      await SharedPreferencesUtil().saveBool('autoSyncOfflineRecordings', false);
      final draft = await start();
      inputs.single.frame(0);
      expect(await draft.save(), isTrue);
      final saved = (await WalFileManager.loadIndexedWals()).single;
      expect(saved.holdForUser, isTrue);
      await world.wal.syncs.phone.syncAll();
      expect(world.uploads.attempts, isEmpty);
    });

    test('Finish on a system card stops the take without processing or saving it', () async {
      await boot();
      final draft = await start();
      inputs.single.frame(0);
      await world.controller.performSystemSurfaceAction(
        'finish',
        recordingId: world.controller.activeRecordingId!,
        conversationRevision: world.controller.systemSurfaceConversationRevision,
      );
      await expectPrivate();
      expect(inputs.single.stopped, isTrue);
      expect(interruptions, 1);
      expect(await draft.pause(), isTrue);
      await draft.discard();
    });

    test('only an explicitly saved take enters normal cloud sync', () async {
      await boot();
      final draft = await start();
      for (var i = 0; i < 1200; i++) {
        inputs.single.frame(i * 160);
      }
      expect(await draft.pause(), isTrue);
      world.setConnected(true);
      await world.wal.syncs.phone.syncAll();
      await expectPrivate();
      expect(await draft.save(), isTrue);
      await world.wal.syncs.phone.syncAll();
      await world.wal.syncs.phone.syncAll();
      expect(world.uploads.attempts, hasLength(1));
    });

    test('a pending take is retired on sign-out even if the same account returns', () async {
      await boot();
      final draft = await start();
      inputs.single.frame(0);
      expect(await draft.pause(), isTrue);
      await expectLater(start(), throwsStateError);
      await world.controller.clearUserData();
      expect(await draft.save(), isFalse);
      await expectPrivate();
    });

    test('a replacement input is untouched by stale draft teardown', () async {
      await boot();
      final draft = await start();
      inputs.single.frame(0);
      await world.controller.stopPhoneMic();
      await world.controller.startPhoneMic();
      final replacement = world.controller.activeRecordingId!;
      inputs.last.frame(0);
      await draft.discard();
      expect(inputs.last.stopped, isFalse);
      expect(world.controller.activeRecordingId, replacement);
      await world.controller.stopPhoneMic();
      expect((await WalFileManager.loadIndexedWals()).single.recordingSessionId, replacement);
    });

    test('a paused take cannot be saved by a later account', () async {
      await boot();
      final draft = await start();
      inputs.single.frame(0);
      expect(await draft.pause(), isTrue);
      await world.controller.clearUserData();
      world.wal.syncs.phone.clearUserData();
      SharedPreferencesUtil().uid = 'next-owner';
      expect(await draft.save(), isFalse);
      await draft.discard();
      await expectPrivate();
    });

    test('a call stops the private microphone and offers a decision', () async {
      await boot();
      final draft = await start();
      inputs.single.frame(0);
      world.omiCall.value = PhoneCallState.ringing;
      await world.controller.pendingSourceSwitch;
      await world.settle();
      expect(inputs.single.stopped, isTrue);
      expect(interruptions, 1);
      expect(await draft.pause(), isTrue);
      await draft.discard();
      await expectPrivate();
    });

    test('the two minute bound freezes exactly one take', () async {
      await boot();
      final draft = await start();
      for (var i = 0; i < 12003; i++) {
        inputs.single.frame(i * 160);
      }
      await world.controller.pendingSourceSwitch;
      await world.settle();
      expect(inputs.single.stopped, isTrue);
      expect(interruptions, 1);
      await expectPrivate();
      expect(await draft.save(), isTrue);
      final saved = (await WalFileManager.loadIndexedWals()).single;
      expect(saved.totalFrames, 12000);
      expect(saved.seconds, 120);
    });
  });

  test('offline mic protects the first frame and separates local audio across rapid switches', () async {
    final directory = await Directory.systemTemp.createTemp('mic-offline-route-');
    final input = _Input();
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner', 'customSttConfig': jsonEncode(phone.toJson())},
      initiallyConnected: false,
      microphoneInput: () => input,
    );
    addTearDown(() async {
      await world.dispose();
      await directory.delete(recursive: true);
    });
    await world.controller.startPhoneMic();
    input.frame(0);
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await world.controller.onTranscriptionSettingsChanged();
    input.frame(160);
    await SharedPreferencesUtil().saveCustomSttConfig(phone);
    input.frame(320);
    await world.controller.onTranscriptionSettingsChanged();
    await world.controller.stopPhoneMic();
    final rows = await WalFileManager.loadIndexedWals();
    expect(rows.map((w) => (w.micSampleStart, w.totalFrames, w.capturedOnDeviceOnly)),
        unorderedEquals([(0, 1, true), (160, 1, false), (320, 1, true)]));
    expect(world.sockets, isEmpty);
  });

  test('a failed live index seal keeps the mic local and retry preserves audio arriving during the cut', () async {
    final directory = await Directory.systemTemp.createTemp('mic-route-retry-');
    final input = _Input();
    final indexing = Completer<void>();
    final release = Completer<void>();
    var failWrite = false;
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner', 'customSttConfig': jsonEncode(phone.toJson())},
      microphoneInput: () => input,
      phonePersistWals: (rows) async {
        if (failWrite) {
          if (!indexing.isCompleted) indexing.complete();
          await release.future;
          throw const FileSystemException('disk full');
        }
        await WalFileManager.saveWals(rows);
      },
    );
    addTearDown(() async {
      failWrite = false;
      if (!release.isCompleted) release.complete();
      await world.dispose();
      await directory.delete(recursive: true);
    });
    await world.controller.startPhoneMic();
    input.frame(0);
    failWrite = true;
    final prefs = SharedPreferencesUtil();
    final saving =
        expectLater(prefs.saveCustomSttConfig(CustomSttConfig.defaultConfig), throwsA(isA<FileSystemException>()));
    await indexing.future.timeout(const Duration(seconds: 5));
    expect(prefs.onDeviceSttSelected, isTrue);
    input.frame(160);
    release.complete();
    await saving;
    expect(prefs.onDeviceSttSelected, isTrue);
    expect(world.sockets, hasLength(1));
    expect(world.socket!.sentBinary, hasLength(2));

    failWrite = false;
    await prefs.saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await world.controller.onTranscriptionSettingsChanged();
    expect(world.socket!.sentBinary, isEmpty);
    input.frame(320);
    expect(world.socket!.sentBinary, hasLength(1));
    await world.controller.stopPhoneMic();
    final rows = await WalFileManager.loadIndexedWals();
    expect(rows.map((w) => (w.micSampleStart, w.totalFrames, w.capturedOnDeviceOnly)),
        unorderedEquals([(0, 1, true), (160, 1, true), (320, 1, false)]));
  });

  test('the old cloud socket and Standard batch cannot take frames after a phone choice', () async {
    final directory = await Directory.systemTemp.createTemp('mic-live-route-');
    final input = _Input();
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner'},
      microphoneInput: () => input,
    );
    addTearDown(() async {
      await world.dispose();
      await directory.delete(recursive: true);
    });
    final buffer = MobileBatchBuffer(directory: directory, publish: (_) async {});
    final lane = MobileStandardBatch(
        buffer: buffer,
        loadVad: () async => _Vad(),
        freeDiskBytes: () async => 1 << 40,
        visibility: ListenClientState.instance..resetForTest(),
        ownerUid: () => SharedPreferencesUtil().uid,
        now: DateTime.now);
    world.controller.installMobileStandardBatch(lane);
    await world.controller.startPhoneMic();
    final cloud = world.socket!;
    cloud.emitServerMessage('{"type":"service_status","status":"ready","mobile_standard_batch":true}');
    await lane.pendingInitialization;
    expect(lane.eligible, isFalse);
    input.frame(0);
    expect(cloud.sentBinary, hasLength(1));
    await SharedPreferencesUtil().saveCustomSttConfig(phone);
    input.frame(160);
    expect(cloud.sentBinary, hasLength(1));
    cloud.emitServerMessage('{"type":"service_status","status":"mobile_batch_admission","mobile_standard_batch":true}');
    expect(lane.eligible, isFalse);
    input.frame(320);
    expect(buffer.hasFrames, isFalse);
    await world.controller.onTranscriptionSettingsChanged();
    input.frame(480);
    expect(world.socket!.sentBinary, hasLength(1));
    expect(world.controller.transcribingOnPhone, isTrue);
    await world.controller.stopPhoneMic();
    final rows = await WalFileManager.loadIndexedWals();
    expect(rows.map((w) => (w.micSampleStart, w.totalFrames, w.capturedOnDeviceOnly)),
        unorderedEquals([(0, 1, false), (160, 3, true)]));
  });

  for (final restart in [false, true]) {
    test('accepted deletion removes the open phone batch and preserves other owners (restart: $restart)', () async {
      final directory = await Directory.systemTemp.createTemp('mic-deletion-');
      final input = _Input();
      final world = await CaptureReplayWorld.boot(
          tempDir: directory, initialPrefs: {'uid': 'deleted'}, microphoneInput: () => input);
      final published = <String?>[];
      final buffer = MobileBatchBuffer(directory: directory, publish: (wal) async => published.add(wal.ownerUid));
      final visibility = ListenClientState.instance..resetForTest();
      final lane = MobileStandardBatch(
          buffer: buffer,
          loadVad: () async => _Vad(),
          freeDiskBytes: () async => 1 << 40,
          visibility: visibility,
          ownerUid: () => SharedPreferencesUtil().uid,
          now: DateTime.now);
      world.controller.installMobileStandardBatch(lane);
      addTearDown(() async {
        await world.dispose();
        await directory.delete(recursive: true);
      });
      world.controller.installLivePreview(fakeLocalPreview());
      await world.controller.startPhoneMic();
      expect(world.localPreviewRequests.last, isTrue);
      world.socket!.emitServerMessage(
          '{"type":"service_status","status":"ready","mobile_standard_batch":true,"local_preview":true}');
      await lane.pendingInitialization;
      input.frame(0);
      expect(buffer.hasFrames, isTrue);
      final journal = (await directory.list().where((e) => e.path.endsWith('.batch-journal')).single) as File;
      final metadata = jsonDecode(await journal.readAsString()) as Map<String, dynamic>;
      final name = metadata['file_path'] as String;
      final audio = File('${directory.path}/$name');
      expect(await audio.exists(), isTrue);
      final device = metadata['device'] as String;
      const otherDevice = 'omimobilebatchphonemic1234567890abcdef1234567890abcdef';
      final otherName = name.replaceFirst(device, otherDevice);
      final otherAudio = await audio.copy('${directory.path}/$otherName');
      final otherJournal = File('${otherAudio.path}.batch-journal');
      await otherJournal.writeAsString(
          jsonEncode({...metadata, 'owner_uid': 'other', 'file_path': otherName, 'device': otherDevice}));
      final torn = await audio.copy('${audio.path}.torn');
      await saveDeletedAccountUids(['deleted']);
      expect(await world.controller.clearUserData(accountDeleted: true), isTrue);
      expect(input.stopped, isTrue);
      expect(world.controller.canStartPhoneMic, isFalse);
      world.controller.accountRestored('other');
      expect(world.controller.canStartPhoneMic, isFalse);
      expect(published, isEmpty);
      if (restart) {
        world.killProcess();
        await world.reconstructProcess();
      } else {
        await world.wal.syncs.phone.purgeAccountWals('deleted');
      }
      expect(await audio.exists(), isFalse);
      expect(await torn.exists(), isFalse);
      expect(await journal.exists(), isFalse);
      expect(await otherAudio.exists(), isTrue);
      expect(await otherJournal.exists(), isTrue);
      expect(world.wal.syncs.phone.testWals.where((w) => w.ownerUid == 'deleted'), isEmpty);
      if (!restart) {
        world.controller.accountRestored('deleted');
        expect(world.controller.canStartPhoneMic, isTrue);
      }
    });
  }

  test('a stale onboarding key cannot finish or stop the next phone recording', () async {
    final directory = await Directory.systemTemp.createTemp('mic-ownership-');
    final inputs = <_Input>[];
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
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

    final controller = world.controller;
    final first = await controller.startPhoneMicSession();
    expect(controller.ownsPhoneMicSession(first), isTrue);
    await controller.stopPhoneMicSession(first);
    final next = await controller.startPhoneMicSession();
    expect(next, isNot(first));
    expect(controller.ownsPhoneMicSession(first), isFalse);
    await expectLater(controller.finishPhoneMicSession(first), throwsA(isA<FinishMadeNoRequest>()));
    await controller.stopPhoneMicSession(first);
    expect(controller.ownsPhoneMicSession(next), isTrue);
    expect(inputs.last.stopped, isFalse);
    await controller.stopPhoneMicSession(next);
    expect(inputs.last.stopped, isTrue);
  });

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
    AnalyticsManager.resetForTesting();
    addTearDown(AnalyticsManager.resetForTesting);
    final analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
    await world.controller.startPhoneMic();
    final recording = world.controller.activeRecordingId;
    expect(world.sockets, isEmpty);
    inputs.single.frame(0);
    await world.controller.pauseCapture(source: CaptureMuteSource.livePage);
    expect(inputs.single.stopped, isTrue);
    world.setConnected(true);
    await world.settle();
    await world.controller.resumeCapture(source: CaptureMuteSource.livePage);
    // A paused phone recording is not a muted pendant: the event says which one it was.
    await AnalyticsManager.flushPending(force: true);
    expect(analytics.propertiesOf('Recording Mute Toggled').map((e) => (e['is_muted'], e['recording_type'])), [
      (true, 'phone'),
      (false, 'phone'),
    ]);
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

  test('first transcript prompts for denied location during phone capture but not pendant capture', () async {
    final phoneDir = await Directory.systemTemp.createTemp('mic-location-phone-');
    var phoneRequests = 0;
    final phoneWorld = await CaptureReplayWorld.boot(
      tempDir: phoneDir,
      initialPrefs: {'uid': 'owner'},
      microphoneInput: _Input.new,
      conversationLocationCapture: ConversationLocationCapture(
        isLocationServiceEnabled: () async => true,
        checkPermission: () async => LocationPermission.denied,
        requestPermission: () async {
          phoneRequests++;
          return LocationPermission.denied;
        },
      ),
    );
    addTearDown(() async {
      await phoneWorld.dispose();
      await phoneDir.delete(recursive: true);
    });
    await phoneWorld.controller.startPhoneMic();
    await phoneWorld.settle();
    expect(phoneRequests, 0);
    phoneWorld.controller.onSegmentReceived([
      TranscriptSegment(
          id: 'seg-phone',
          text: 'hello',
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          start: 0,
          end: 1,
          translations: const []),
    ]);
    await phoneWorld.settle();
    expect(phoneRequests, 1);

    final pendantDir = await Directory.systemTemp.createTemp('mic-location-pendant-');
    var pendantRequests = 0;
    final pendantWorld = await CaptureReplayWorld.boot(
      tempDir: pendantDir,
      initialPrefs: {'uid': 'owner'},
      pendantCodec: BleAudioCodec.opus,
      conversationLocationCapture: ConversationLocationCapture(
        isLocationServiceEnabled: () async => true,
        checkPermission: () async => LocationPermission.denied,
        requestPermission: () async {
          pendantRequests++;
          return LocationPermission.denied;
        },
      ),
    );
    addTearDown(() async {
      await pendantWorld.dispose();
      await pendantDir.delete(recursive: true);
    });
    pendantWorld.deviceConnection = ScriptedDeviceConnection();
    await pendantWorld.controller.streamDeviceRecording(
      device: BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40),
    );
    await pendantWorld.settle();
    pendantWorld.controller.onSegmentReceived([
      TranscriptSegment(
          id: 'seg-pendant',
          text: 'hello',
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          start: 0,
          end: 1,
          translations: const []),
    ]);
    await pendantWorld.settle();
    expect(pendantRequests, 0);
  });
}
