// "Keep everything on this phone": while it is on no sound leaves by any route and no recording is lost.
// While it is off, or was never touched, recording and upload work as they always did.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:path/path.dart' as path;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/devices/connectors/apple_watch_connection.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/devices/connectors/plaud_connection.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/on_device/keep_on_phone.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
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

class _PlaudLink extends ScriptedDeviceConnection implements PlaudDeviceConnection {}

class _WatchLink extends ScriptedDeviceConnection implements AppleWatchDeviceConnection {}

class _LimitlessLink extends ScriptedDeviceConnection implements LimitlessDeviceConnection {
  @override
  dynamic noSuchMethod(Invocation invocation) =>
      invocation.memberName == #supportsCustomLiveRecovery ? false : super.noSuchMethod(invocation);
}

String _stt(String provider, {bool raw = true}) =>
    jsonEncode({'provider': provider, 'api_key': 'k', 'send_raw_audio_to_omi': raw});

/// A phone-only recording that is still going on.
Wal _now({int ago = 0}) => Wal(
    timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - ago,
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

    Future<void> record(Map<String, Object> values,
        {Future<void> Function()? whileConnecting,
        DeviceType type = DeviceType.omi,
        BleAudioCodec codec = BleAudioCodec.opus}) async {
      directory = await Directory.systemTemp.createTemp('keep_on_phone_');
      // As at launch: the stored choice, and a controller that has not loaded yet.
      OnDeviceTranscriptionController.instance = OnDeviceTranscriptionController(
          model: FakeOnDeviceModel(), power: FakePhonePowerSource(), manageNativeCustody: false);
      world = await CaptureReplayWorld.boot(
          tempDir: directory, pendantCodec: codec, initialPrefs: {'uid': 'owner', ...values});
      link = switch (type) {
        DeviceType.plaud => _PlaudLink(),
        DeviceType.limitless => _LimitlessLink(),
        DeviceType.appleWatch => _WatchLink(),
        _ => ScriptedDeviceConnection(),
      };
      world.deviceConnection = link;
      world.beforeSocketConnect = whileConnecting;
      await world.controller.streamDeviceRecording(device: BtDevice(id: 'pendant', type: type, name: 'Omi', rssi: -40));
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

    for (final (type, codec) in [
      (DeviceType.omi, BleAudioCodec.pcm8),
      (DeviceType.fieldy, BleAudioCodec.opusFS320),
      (DeviceType.plaud, BleAudioCodec.opusFS320),
      (DeviceType.limitless, BleAudioCodec.opusFS320),
      (DeviceType.friendPendant, BleAudioCodec.lc3FS1030),
      (DeviceType.bee, BleAudioCodec.aac),
      (DeviceType.raybanMeta, BleAudioCodec.pcm16),
    ]) {
      test('from ${type.name} in ${codec.name}, which only streams live, is kept here instead', () async {
        await record({_key: true}, type: type, codec: codec);
        expect(await speak(20), 0);
        final kept = await onPhone();
        expect(kept.fold<int>(0, (n, w) => n + w.totalFrames), 20);
        expect(kept.every((w) => w.codec == codec && w.onDeviceOnly && w.capturedOnDeviceOnly == true), isTrue);
      });

      test('from ${type.name} in ${codec.name} is sent as before while it is off', () async {
        await record({_key: false}, type: type, codec: codec);
        expect(await speak(20), 20);
        expect(await onPhone(), isEmpty);
      });
    }

    test('from an Apple Watch is not saved twice: the Watch hands over its own copy', () async {
      await record({_key: true}, type: DeviceType.appleWatch, codec: BleAudioCodec.pcm16);
      expect(await speak(20), 0);
      expect(await onPhone(), isEmpty);
    });

    test('switched on in the middle stops sending at once, and off sends again', () async {
      await record({});
      expect(await speak(5), 5);

      await choose(true);
      expect(await speak(10), 0);
      await world.settle();
      expect(world.sockets.last.transport.wire.last, '<close>');
      final kept = (await onPhone()).where((w) => w.onDeviceOnly);
      expect(kept.fold<int>(0, (n, w) => n + w.totalFrames), 10);
      expect(kept.every((w) => w.conversationId == null), isTrue, reason: 'linked, it could not be transcribed here');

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

    test('is not sent after a value that cannot be read was loaded, and the value is put right', () async {
      await stored({_key: 'yes'});
      final controller = OnDeviceTranscriptionController(
          model: FakeOnDeviceModel(),
          power: FakePhonePowerSource(),
          manageNativeCustody: false,
          readGate: () async => true,
          readStorefrontGate: () async => false,
          readPhoneFirstGate: () async => false);
      addTearDown(controller.dispose);
      await controller.ensureLoaded();
      expect(controller.settings.keepEverythingOnDevice, isTrue);
      expect(SharedPreferencesUtil.rawPreferences!.get(_key), isTrue);
      await expectLater(upload(), waits);
      expect(requests, isEmpty);

      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: false));
      expect(KeepOnPhone.on, isFalse, reason: 'a person can still turn it off');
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
        expect(KeepOnPhone.kept(_now()), isTrue, reason: 'and it knows what to take');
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
    final aside = '$_key.corrupt-${DateTime.now().microsecondsSinceEpoch}';
    await stored({aside: 'yes'});
    expect(KeepOnPhone.on, isTrue, reason: 'an earlier version had set it aside');
    await stored({_key: false, aside: 'yes'});
    expect(KeepOnPhone.on, isFalse, reason: 'turned off by hand since');
    await stored({});
    expect(KeepOnPhone.on, isFalse);
  });

  group('the choice belongs to the account', () {
    late OnDeviceTranscriptionController controller;
    bool closed() => SharedPreferencesUtil.rawPreferences!.getBool('onDeviceOverflowActive') ?? false;

    setUp(() async {
      await stored({'uid': 'first', 'nativeBleStreamingEnabled': true});
      controller = OnDeviceTranscriptionController(
          model: FakeOnDeviceModel(),
          power: FakePhonePowerSource(),
          readGate: () async => true,
          readStorefrontGate: () async => false,
          readPhoneFirstGate: () async => false);
      addTearDown(controller.dispose);
      await controller.ensureLoaded();
      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: true));
      expect(closed(), isTrue);
    });

    Future<void> signIn(String uid) async {
      await SharedPreferencesUtil().clear();
      expect(KeepOnPhone.on, isTrue, reason: 'nobody signed in: nothing leaves');
      SharedPreferencesUtil().uid = uid;
      await controller.ensureLoaded();
    }

    test('the same person comes back to it, with everything that depends on it', () async {
      final before = _now();
      await signIn('first');
      expect(KeepOnPhone.on, isTrue);
      expect(controller.settings.keepEverythingOnDevice, isTrue);
      expect(closed(), isTrue, reason: 'the recorder that works while the app is closed');
      expect(KeepOnPhone.kept(before), isTrue, reason: 'what was recorded before can still be transcribed here');
    });

    for (final (name, times) in [('it was noted', null), ('its times could be read', '{')]) {
      for (final signsOut in [true, false]) {
        test('an account that leaves before $name keeps it (sign-out: $signsOut)', () async {
          await stored({'uid': 'first', _key: true, if (times != null) KeepOnPhone.timesKey: times});
          final prefs = SharedPreferencesUtil();
          if (signsOut) await prefs.clear();
          prefs.uid = 'second';
          expect(KeepOnPhone.on, isFalse);
          if (signsOut) await prefs.clear();
          prefs.uid = 'first';
          expect(KeepOnPhone.on, isTrue);
          final older = _now(ago: 3600);
          expect(KeepOnPhone.staysHere(older), isTrue, reason: 'nobody knows since when it was on');
          expect(KeepOnPhone.kept(older), isFalse, reason: 'it may already have a transcript');
        });
      }
    }

    test('another account does not get it, and cannot change it', () async {
      final before = _now();
      await signIn('second');
      expect(KeepOnPhone.on, isFalse);
      expect(controller.settings.keepEverythingOnDevice, isFalse);
      expect(closed(), isFalse);
      expect(KeepOnPhone.kept(before), isFalse, reason: 'the times are not theirs either');

      await controller.updateSettings(controller.settings.copyWith(wifiOnlyDownload: false));
      expect(KeepOnPhone.on, isFalse, reason: 'saving another setting');
      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: true));
      expect(KeepOnPhone.on, isTrue);
      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: false));
      expect(KeepOnPhone.on, isFalse);

      await signIn('first');
      expect(KeepOnPhone.on, isTrue);
      expect(controller.settings.keepEverythingOnDevice, isTrue);
    });

    test('turned off, it stays off for the same person', () async {
      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: false));
      await SharedPreferencesUtil().clear();
      expect(KeepOnPhone.on, isFalse);
      SharedPreferencesUtil().uid = 'first';
      await controller.ensureLoaded();
      expect(KeepOnPhone.on, isFalse);
    });

    test('its row can be opened while it is on, whatever the flags say', () async {
      await controller.deactivateForKill();
      expect(controller.settingsEntryVisible, isTrue);
      await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: false));
      expect(controller.settingsEntryVisible, isFalse);
    });
  });

  test('plain sound is saved in pieces of 10 ms, other formats packet by packet', () {
    final packet = Uint8List.fromList(List.generate(700, (i) => i & 255));
    final pieces = KeepOnPhone.framesOf(packet, BleAudioCodec.pcm16);
    expect(pieces.map((f) => f.payload.length), [320, 320, 60]);
    expect(pieces.expand((f) => f.payload), packet);
    expect(KeepOnPhone.framesOf(packet, BleAudioCodec.aac).single.payload, packet);
    expect(KeepOnPhone.framesOf(Uint8List(0), BleAudioCodec.pcm16), isEmpty);
    expect(BleAudioCodec.aac.getFramesPerSecond() * 1024, closeTo(16000, 500), reason: 'so its length is right');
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

    Wal recording(String name, DateTime start, {BleAudioCodec codec = BleAudioCodec.pcm16}) {
      final bytes = BytesBuilder();
      for (var i = 0; i < 200; i++) {
        bytes.add((ByteData(4)..setUint32(0, 320, Endian.little)).buffer.asUint8List());
        bytes.add(Uint8List(320));
      }
      File('${directory.path}/$name').writeAsBytesSync(bytes.takeBytes());
      return Wal(
          timerStart: start.millisecondsSinceEpoch ~/ 1000,
          codec: codec,
          seconds: 2,
          totalFrames: 200,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          filePath: name,
          onDeviceOnly: true,
          capturedOnDeviceOnly: true);
    }

    test('takes what was recorded while the switch was on, sends nothing, and leaves the rest', () async {
      await stored({_key: true});
      final on = DateTime(2026, 5, 1, 10), off = DateTime(2026, 5, 1, 12);
      await KeepOnPhone.note(true, on);
      await KeepOnPhone.note(true, on.add(const Duration(minutes: 30))); // The app was started again.
      final before = recording('before.bin', on.subtract(const Duration(hours: 1)));
      final during = recording('during.bin', on.add(const Duration(hours: 1)));
      final sync = LocalWalSyncImpl(CustodyListener(), persistWals: (_) async {});
      await sync.loadForOnDeviceWorker();
      sync.testWals = [before, during];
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
      await KeepOnPhone.note(false, off);
      expect(KeepOnPhone.kept(during), isTrue, reason: 'still waiting when the switch went off');
      expect(KeepOnPhone.kept(recording('after.bin', off.add(const Duration(hours: 1)))), isFalse);
      expect(KeepOnPhone.kept(during..capturedOnDeviceOnly = false), isFalse, reason: 'it had a live transcript');
    });

    group('once the switch is off again', () {
      final on = DateTime(2026, 5, 1, 10), off = DateTime(2026, 5, 1, 12);
      late LocalWalSyncImpl sync;
      late OnDeviceTranscriptionController controller;
      late OnDeviceRunner runner;
      late List<ApiRequest> requests;
      late List<ServerConversation> published;

      Future<void> wait(List<Wal> wals, {SyncUploadGate? uploads}) async {
        await stored({OnDeviceSettingsStore.enabledKey: true});
        await KeepOnPhone.note(true, on);
        await KeepOnPhone.note(false, off);
        await SharedPreferencesUtil().saveBool(_key, false);
        sync = LocalWalSyncImpl(CustodyListener(), persistWals: (_) async {}, uploadGate: uploads);
        await sync.loadForOnDeviceWorker();
        sync.testWals = wals;
        controller = OnDeviceTranscriptionController(
            model: FakeOnDeviceModel(), power: FakePhonePowerSource(), manageNativeCustody: false)
          ..debugActivate(settings: OnDeviceSettingsStore().load());
        addTearDown(controller.dispose);
        requests = [];
        published = [];
        runner = OnDeviceRunner(
            sync: sync,
            controller: controller,
            publish: published.add,
            cloudBaseUrl: 'http://127.0.0.1:1/',
            transcribeChunk: (_, __) async => const OnDeviceBatchResult(
                engine: 'synthetic', text: 'Kept words.', words: [OnDeviceWord('Kept words.', 0, 1)]),
            send: (request) async {
              requests.add(request);
              return http.Response('{}', 500);
            });
        addTearDown(runner.dispose);
      }

      for (final late in [false, true]) {
        test('a recording made while it was on${late ? ', here only now,' : ''} becomes text here, and only here',
            () async {
          final kept = recording('kept.bin', on.add(const Duration(hours: 1)));
          if (late) {
            kept
              ..onDeviceOnly = false
              ..capturedOnDeviceOnly = null;
          }
          await wait([kept]);
          await runner.run(transcribeNow: true);

          expect(requests, isEmpty);
          expect(published.single.id, startsWith('ondevice-'));
          expect(published.single.transcriptSegments.single.text, 'Kept words.');
          expect(controller.provenanceFor(published.single.id)?.summary, OnDeviceSummaryOrigin.none);
          expect(kept.onDeviceConversation?['id'], published.single.id);
          expect(controller.pendingSeconds, 0);
        });
      }

      test('one recorded with it off is sent as before', () async {
        await wait([recording('after.bin', off.add(const Duration(hours: 1)))]);
        await runner.run(transcribeNow: true);
        expect(requests.single.url, endsWith('v1/conversations/from-segments'));
      });

      test('a format this phone cannot turn into text waits, and holds nothing up', () async {
        final waits = recording('kept.aac', on.add(const Duration(hours: 1)), codec: BleAudioCodec.aac);
        final next = recording('next.bin', on.add(const Duration(minutes: 5)));
        await wait([waits, next]);
        await runner.run(transcribeNow: true);
        expect(waits.onDeviceConversation, isNull);
        expect(waits.onDeviceOnly, isTrue);
        expect(next.onDeviceConversation, isNotNull);
      });

      test('a recording that reaches the phone only now is not uploaded by itself', () async {
        Wal late(String name, DateTime start) => recording(name, start)
          ..onDeviceOnly = false
          ..capturedOnDeviceOnly = null
          ..originalStorage = WalStorage.sdcard;
        final during = late('during.bin', on.add(const Duration(hours: 1)));
        final after = late('after.bin', off.add(const Duration(hours: 1)));
        final live = late('live.bin', on.add(const Duration(minutes: 1)))..capturedOnDeviceOnly = false;
        final there = late('there.bin', on.add(const Duration(minutes: 5)))
          ..status = WalStatus.uploaded
          ..jobId = 'job';
        final uploaded = <String>[];
        await wait([during, after, live, there],
            uploads: SyncUploadGate(
                limiter: SyncRateLimiter.instance,
                fairUseStatusLoader: () async => {'stage': 'none'},
                uploader: (files,
                    {onUploadProgress,
                    conversationId,
                    captureEvidence,
                    recordingSessionId,
                    audioStartSeconds,
                    audioEndSeconds,
                    claimLiveCapture = false,
                    geolocation}) async {
                  uploaded.addAll(files.map((file) => path.basename(file.path)));
                  throw const SyncUploadHttpException(503, 'later');
                }));
        final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        expect(isAutoUploadEligible(during, nowSeconds: now), isFalse, reason: 'before anything has marked it');
        expect(isAutoUploadEligible(after, nowSeconds: now), isTrue);

        await sync.syncAll();
        expect(uploaded, unorderedEquals(['after.bin', 'live.bin']), reason: 'live: the switch went on at its end');
        expect(during.onDeviceOnly, isTrue);
        expect(there.onDeviceOnly, isFalse, reason: 'the server already has it');

        expect(await sync.releaseDrainedDeviceAudioForUpload(), 1, reason: 'a person can still send it');
        expect(during.onDeviceOnly, isFalse);
        await sync.stop();
      });

      group('and it was on before the app had this rule', () {
        final now = DateTime.now(), day = now.subtract(const Duration(days: 1));
        late Wal phone, drained, live, linked, allowance;
        late List<String> uploaded;

        /// The switch was on, the app was updated and started, the switch went off.
        setUp(() async {
          phone = recording('phone.bin', day);
          drained = recording('drained.bin', day.add(const Duration(hours: 1)))
            ..onDeviceOnly = false
            ..capturedOnDeviceOnly = null
            ..originalStorage = WalStorage.sdcard;
          live = recording('live.bin', day.add(const Duration(hours: 2)))
            ..onDeviceOnly = false
            ..capturedOnDeviceOnly = false;
          linked = recording('linked.bin', day.add(const Duration(hours: 3)))
            ..onDeviceOnly = false
            ..capturedOnDeviceOnly = false
            ..conversationId = 'cloud';
          allowance = recording('allowance.bin', day.add(const Duration(hours: 4)))
            ..capturedOnDeviceOnly = false
            ..keptForAllowance = true;
          uploaded = [];
          await wait([phone, drained, live, linked, allowance],
              uploads: SyncUploadGate(
                  limiter: SyncRateLimiter.instance,
                  fairUseStatusLoader: () async => {'stage': 'none'},
                  uploader: (files,
                      {onUploadProgress,
                      conversationId,
                      captureEvidence,
                      recordingSessionId,
                      audioStartSeconds,
                      audioEndSeconds,
                      claimLiveCapture = false,
                      geolocation}) async {
                    uploaded.addAll(files.map((file) => path.basename(file.path)));
                    throw const SyncUploadHttpException(503, 'later');
                  }));
          await stored({_key: true, OnDeviceSettingsStore.enabledKey: true});
          await controller.ensureLoaded();
          await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: false));
          expect(KeepOnPhone.on, isFalse);
        });

        test('no sound from before the update goes up by itself, and a person can still send it', () async {
          await sync.syncAll();
          expect(await sync.releaseLinkedAudioForUpgrade(includeUnlinked: true), 0, reason: 'nor with a new plan');
          expect(uploaded, isEmpty);
          expect([phone, drained, live, linked, allowance].every((w) => w.onDeviceOnly), isTrue);

          expect(await sync.releaseDrainedDeviceAudioForUpload(), 3);
          await sync.syncAll();
          expect(uploaded.toSet(), {'drained.bin', 'live.bin', 'linked.bin'});
          await sync.stop();
        });

        test('no text of it goes up either', () async {
          await runner.run(transcribeNow: true);
          expect(requests, isEmpty);
          expect(published.map((row) => row.id), everyElement(startsWith('ondevice-')));
          expect([phone, drained, allowance].map((w) => w.onDeviceConversation), everyElement(isNotNull));
          expect(linked.onDeviceConversation, isNull, reason: 'its conversation is in the cloud');
        });

        test('what is recorded after the switch went off is sent as before', () async {
          sync.testWals = [
            recording('after.bin', now.add(const Duration(hours: 1)))
              ..onDeviceOnly = false
              ..capturedOnDeviceOnly = false
          ];
          await sync.syncAll();
          expect(uploaded, ['after.bin']);
          await sync.stop();
        });
      });

      test('an edit of its text is saved here and survives a restart', () async {
        final kept = recording('kept.bin', on.add(const Duration(hours: 1)));
        await wait([kept]);
        await runner.start();
        await runner.run(transcribeNow: true);
        final row = published.single..transcriptSegments.single.text = 'Corrected.';
        expect(await controller.saveLocalConversation!(row), isTrue);
        final loaded = ServerConversation.fromJson(Wal.fromJson(kept.toJson()).onDeviceConversation!);
        expect(loaded.transcriptSegments.single.text, 'Corrected.');
        expect(OnDeviceProvenance.fromConversation(loaded), isNotNull);
        final unknown = ServerConversation.fromJson(row.toJson()..['id'] = 'ondevice-other');
        expect(await controller.saveLocalConversation!(unknown), isFalse);
        expect(requests, isEmpty);
      });

      test('turned on during a pass, the pass stops before its text is sent', () async {
        await wait([recording('after.bin', off.add(const Duration(hours: 1)))]);
        await runner.start();
        requests.clear();
        var stopped = 0;
        final cancel = controller.cancelRun!;
        controller.cancelRun = () async {
          stopped++;
          await cancel();
        };
        await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: true));
        expect(stopped, 1);
        await controller.updateSettings(controller.settings.copyWith(wifiOnlyDownload: false));
        await controller.updateSettings(controller.settings.copyWith(keepEverythingOnDevice: false));
        expect(stopped, 1, reason: 'only turning it on needs that');
      });
    });
  });
}
