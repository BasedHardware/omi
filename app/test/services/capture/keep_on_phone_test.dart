// "Keep everything on this phone": while it is on no sound leaves by any route and no recording is lost.
// While it is off, or was never touched, recording and upload work as they always did.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/on_device/keep_on_phone.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/custody_test_helpers.dart';
import '../../support/on_device_fakes.dart';

const _key = OnDeviceSettingsStore.keepOnDeviceKey;

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

String _stt(String provider, {bool raw = true}) =>
    jsonEncode({'provider': provider, 'api_key': 'k', 'send_raw_audio_to_omi': raw});

/// A phone-only recording that is still going on.
Wal _now() => Wal(
    timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: WalStatus.miss,
    onDeviceOnly: true,
    capturedOnDeviceOnly: true);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() => Env.init(_Env()));

  Future<void> stored(Map<String, Object> values) async {
    SharedPreferences.setMockInitialValues({'uid': 'owner', ...values});
    await SharedPreferencesUtil.init();
  }

  Future<void> choose(bool keep) async {
    final controller = OnDeviceTranscriptionController.instance;
    await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: keep));
  }

  group('a recording', () {
    late Directory directory;
    late CaptureReplayWorld world;
    late ScriptedDeviceConnection link;

    Future<void> record(Map<String, Object> values, {Future<void> Function()? whileConnecting}) async {
      directory = await Directory.systemTemp.createTemp('keep_on_phone_');
      // As at launch: the stored choice, and a controller that has not loaded yet.
      OnDeviceTranscriptionController.instance = OnDeviceTranscriptionController(
          model: FakeOnDeviceModel(), power: FakePhonePowerSource(), manageNativeCustody: false);
      world = await CaptureReplayWorld.boot(
          tempDir: directory, pendantCodec: BleAudioCodec.opus, initialPrefs: {'uid': 'owner', ...values});
      link = ScriptedDeviceConnection();
      world.deviceConnection = link;
      world.beforeSocketConnect = whileConnecting;
      await world.controller
          .streamDeviceRecording(device: BtDevice(id: 'pendant', type: DeviceType.omi, name: 'Omi', rssi: -40));
      await world.settle();
    }

    tearDown(() async {
      await world.dispose();
      OnDeviceTranscriptionController.instance = OnDeviceTranscriptionController();
      SttModeResolver.debugResetInstance();
      await directory.delete(recursive: true);
    });

    int sent() => world.sockets.fold(0, (sum, socket) => sum + socket.transport.sentBinary.length);
    Future<int> speak(int packets) async {
      final before = sent();
      for (var i = 0; i < packets; i++) {
        link.emitAudio();
      }
      await world.settle();
      return sent() - before;
    }

    Future<List<Wal>> onPhone() async {
      final phone = world.wal.getSyncs().phone;
      await phone.finalizeCurrentSession();
      return phone.testWals;
    }

    final routes = <String, Map<String, Object>>{
      'Omi': {},
      'their own provider': {'customSttConfig': _stt('deepgram')},
      'this phone': {'customSttConfig': _stt('onDeviceWhisper')},
    };

    for (final MapEntry(key: route, value: values) in routes.entries) {
      test('transcribed by $route: nothing is sent, and it is kept here', () async {
        await record({...values, _key: true});

        expect(await speak(20), 0);
        expect(world.sockets, isEmpty, reason: 'no connection that could carry it');
        final kept = await onPhone();
        expect(kept, isNotEmpty);
        expect(kept.every((w) => w.onDeviceOnly && w.capturedOnDeviceOnly == true), isTrue);
        expect(kept.fold<int>(0, (n, w) => n + w.totalFrames), 20);
      });
    }

    for (final MapEntry(key: name, value: values) in <String, Map<String, Object>>{
      'never touched': {},
      'off': {_key: false},
    }.entries) {
      test('is sent as before while the switch is $name', () async {
        await record(values);
        expect(await speak(20), 20);
        expect((await onPhone()).any((w) => w.onDeviceOnly), isFalse);
      });
    }

    test('switched on in the middle stops sending at once, and off sends again', () async {
      await record({});
      expect(await speak(5), 5);

      await choose(true);
      expect(await speak(10), 0);
      await world.settle();
      expect(world.sockets.last.transport.wire.last, '<close>');
      expect((await onPhone()).where((w) => w.onDeviceOnly).fold<int>(0, (n, w) => n + w.totalFrames), 10);

      await choose(false);
      await world.elapse(const Duration(seconds: 45));
      expect(await speak(5), 5);
    });

    test('switched on while the connection is being opened: it closes with nothing sent', () async {
      await record({}, whileConnecting: () => choose(true));
      expect(await speak(10), 0);
      expect(world.sockets.last.transport.wire, ['<close>']);

      world.beforeSocketConnect = null;
      await choose(false);
      await world.elapse(const Duration(seconds: 45));
      expect(await speak(5), 5);
    });
  });

  group('a recording waiting to upload', () {
    late File file;
    late List<String> requests;
    late Future<void> Function() onRequest;

    setUp(() async {
      onRequest = () async {};
      final directory = await Directory.systemTemp.createTemp('keep_upload_');
      addTearDown(() => directory.delete(recursive: true));
      file = File('${directory.path}/audio_fixture_1790000000.bin')..writeAsBytesSync(List.filled(4096, 1));
      requests = [];
      PlatformManager.initializeForLocalHarness();
      final previous = HttpOverrides.current;
      HttpOverrides.global = null;
      addTearDown(() => HttpOverrides.global = previous);
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      server.listen((request) async {
        await request.drain<void>();
        requests.add(request.uri.path);
        await onRequest();
        request.response.statusCode = 400;
        await request.response.close();
      });
      Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
      addTearDown(Env.clearApiBaseUrlOverrideForTesting);
    });

    Future<void> upload() => uploadLocalFilesV2([file], conversationId: 'c', claimLiveCapture: true);
    final waits = throwsA(isA<SyncUploadHttpException>()
        .having((e) => isRecordingScopedSyncWaitReasonCode(e.reasonCode), 'the recording waits', true));

    test('is not sent, and stays waiting without a failure', () async {
      await stored({_key: true});
      await expectLater(upload(), waits);
      expect(requests, isEmpty, reason: 'not even a question about it');
      expect(file.existsSync(), isTrue);
    });

    test('is not sent when the switch goes on while its upload is prepared', () async {
      await stored({_key: false});
      onRequest = () => SharedPreferencesUtil().saveBool(_key, true);
      await expectLater(upload(), waits);
      expect(requests, ['/v2/sync-capture-manifest']);
    });

    test('is sent as before while the switch is off', () async {
      await stored({_key: false});
      await expectLater(upload(), throwsA(anything));
      expect(requests, contains('/v2/sync-local-files'));
    });

    for (final keep in [true, false]) {
      test('${keep ? 'is not' : 'is'} started by any wake, manual Sync included', () async {
        await stored({_key: keep});
        for (final trigger in WakeTrigger.values) {
          var drains = 0;
          Future<RecordingTransferDrainResult> drain() async {
            drains++;
            return const RecordingTransferDrainResult.skipped();
          }

          final coordinator = RecordingTransferCoordinator(
              reconcile: () async {},
              discover: () async {},
              refreshPending: () async {},
              drain: drain,
              drainLiveCapture: drain,
              autoUploadEnabled: () => autoUploadOff() == null);
          await coordinator.wake(trigger);
          coordinator.dispose();
          expect(drains, keep ? 0 : 1, reason: trigger.name);
        }
      });
    }

    for (final keep in [true, false]) {
      test('read from the pendant, manual Sync ${keep ? 'takes nothing' : 'takes them as before'}', () async {
        await stored({_key: keep});
        final wal = _now()
          ..storage = WalStorage.disk
          ..originalStorage = WalStorage.sdcard;
        final sync = LocalWalSyncImpl(CustodyListener(), persistWals: (_) async {})..testWals = [wal];
        expect(await sync.releaseDrainedDeviceAudioForUpload(), keep ? 0 : 1);
        expect(wal.onDeviceOnly, keep);
      });
    }

    test('stays where it is when one recording is sent by hand', () async {
      await stored({_key: true});
      final wal = Wal(
          timerStart: 1790000000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk)
        ..filePath = file.path;
      final sync = LocalWalSyncImpl(CustodyListener(), persistWals: (_) async {})..testWals = [wal];
      expect(await sync.syncWal(wal: wal), isNull);
      expect(wal.status, WalStatus.miss);
      expect(requests, isEmpty);
    });

    test('names the switch as the reason, ahead of the others', () async {
      await stored({_key: true, 'autoSyncOfflineRecordings': false, 'customSttConfig': _stt('deepgram')});
      expect(autoUploadOff(), AutoUploadOff.keptOnPhone);
    });
  });

  group('audio read from the pendant', () {
    test('is kept here while the switch is on, even in the window after a manual Sync', () async {
      await stored({_key: true});
      DrainedAudioCustody.confirmCloudSync();
      addTearDown(DrainedAudioCustody.debugReset);
      expect(DrainedAudioCustody.phoneOnlyAtPersist(), isTrue);
      await stored({});
      expect(DrainedAudioCustody.phoneOnlyAtPersist(), isFalse);
    });
  });

  group('the recorder that works while the app is closed', () {
    bool? closed() => SharedPreferencesUtil.rawPreferences!.getBool('onDeviceOverflowActive');
    bool? background() => SharedPreferencesUtil.rawPreferences!.getBool('onDeviceOverflowConfigured');
    OnDeviceTranscriptionController launch({bool runner = true}) {
      final controller = OnDeviceTranscriptionController(
          model: FakeOnDeviceModel(),
          power: FakePhonePowerSource(),
          readGate: () async => runner,
          readStorefrontGate: () async => false,
          readPhoneFirstGate: () async => false);
      addTearDown(controller.dispose);
      return controller;
    }

    test('is told at the first launch after an update, whatever the flags say', () async {
      for (final runner in [true, false]) {
        await stored({_key: true, 'nativeBleStreamingEnabled': true});
        final controller = launch(runner: runner);
        await controller.ensureLoaded();
        expect(closed(), isTrue, reason: 'runner $runner');
        expect(controller.isActive, runner, reason: 'its text shows as made on this phone');
        expect(background(), runner, reason: 'the job that transcribes while the app is closed');
        expect(KeepOnPhone.kept(_now()), runner, reason: 'and it knows what to take');
        await controller.deactivateForKill();
        expect(closed(), isTrue, reason: 'after a kill');
      }
    });

    test('follows the switch both ways', () async {
      await stored({'nativeBleStreamingEnabled': true});
      final controller = launch();
      await controller.ensureLoaded();
      expect(closed(), isFalse);
      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: true));
      expect(closed(), isTrue);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      expect(KeepOnPhone.kept(_now()), isTrue);
      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: false));
      expect(closed(), isFalse);
    });
  });

  test('a stored value that cannot be read counts as on; a missing one as off', () async {
    await stored({_key: 'yes'});
    expect(KeepOnPhone.on, isTrue);
    await stored({});
    expect(KeepOnPhone.on, isFalse);
  });

  group('transcribing here', () {
    late Directory directory;
    setUp(() async {
      directory = await Directory.systemTemp.createTemp('keep_run_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
          const MethodChannel('plugins.flutter.io/path_provider'), (_) async => directory.path);
      LiveWalReceipt.syncDirectoryForTesting = (_) async {};
      OnDeviceRunnerGate.debugForce = true;
    });
    tearDown(() async {
      OnDeviceRunnerGate.debugReset();
      LiveWalReceipt.syncDirectoryForTesting = null;
      await directory.delete(recursive: true);
    });

    Wal recording(String name, DateTime start) {
      final bytes = BytesBuilder();
      for (var i = 0; i < 200; i++) {
        bytes.add((ByteData(4)..setUint32(0, 320, Endian.little)).buffer.asUint8List());
        bytes.add(Uint8List(320));
      }
      File('${directory.path}/$name').writeAsBytesSync(bytes.takeBytes());
      return Wal(
          timerStart: start.millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.pcm16,
          seconds: 2,
          totalFrames: 200,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          filePath: name,
          onDeviceOnly: true,
          capturedOnDeviceOnly: true);
    }

    test('takes what was recorded while the switch was on, sends nothing, and leaves the rest', () async {
      // Signed out, so the run starts at its queue and not at the scan of native files.
      await stored({_key: true, 'uid': ''});
      final on = DateTime(2026, 5, 1, 10), off = DateTime(2026, 5, 1, 12);
      await KeepOnPhone.noteTime(on);
      await KeepOnPhone.noteTime(on.add(const Duration(minutes: 30))); // The app was started again.
      final before = recording('before.bin', on.subtract(const Duration(hours: 1)));
      final during = recording('during.bin', on.add(const Duration(hours: 1)));
      final sync = LocalWalSyncImpl(CustodyListener(), persistWals: (_) async {})..testWals = [before, during];
      final controller = OnDeviceTranscriptionController(
          model: FakeOnDeviceModel(), power: FakePhonePowerSource(), manageNativeCustody: false)
        ..debugActivate(settings: OnDeviceSettingsStore().load(), storefront: false);
      addTearDown(controller.dispose);
      var requests = 0;
      final runner = OnDeviceRunner(
          sync: sync,
          controller: controller,
          publish: (_) {},
          cloudBaseUrl: 'http://127.0.0.1:1/',
          transcribeChunk: (_, __) async => const OnDeviceBatchResult(
              engine: 'synthetic', text: 'Kept words.', words: [OnDeviceWord('Kept words.', 0, 1)]),
          send: (request) async {
            requests++;
            throw StateError('nothing may be sent');
          });
      addTearDown(runner.dispose);

      await runner.run(transcribeNow: true);

      expect(during.onDeviceConversation, isNotNull);
      expect(before.onDeviceConversation, isNull, reason: 'it may already have a live transcript');
      expect(requests, 0);

      await SharedPreferencesUtil().saveBool(_key, false);
      await KeepOnPhone.noteTime(off);
      expect(KeepOnPhone.kept(during), isTrue, reason: 'still waiting when the switch went off');
      expect(KeepOnPhone.kept(recording('after.bin', off.add(const Duration(hours: 1)))), isFalse);
    });
  });
}
