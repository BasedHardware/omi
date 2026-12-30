import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/experiments/phone_first_gate.dart';
import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/on_device_fakes.dart';

/// SCA-6157 C: audio the server kept on this phone is transcribed on the phone with no opt-in, and
/// the phone advertises phone-first only when it can do that.
class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('omi-phone-first-runner-');
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    OnDeviceRunnerGate.debugForce = true;
    PhoneFirstGate.debugForce = true;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => directory.path);
  });

  tearDown(() async {
    OnDeviceRunnerGate.debugReset();
    PhoneFirstGate.debugReset();
    PhoneFirst.debugReset();
    AnalyticsManager.resetForTesting();
    await directory.delete(recursive: true);
  });

  void recording(String name, {int frames = 1000}) {
    final builder = BytesBuilder();
    for (var i = 0; i < frames; i++) {
      builder.add((ByteData(4)..setUint32(0, 320, Endian.little)).buffer.asUint8List());
      builder.add(Uint8List(320));
    }
    File('${directory.path}/$name').writeAsBytesSync(builder.takeBytes());
  }

  Wal phoneWal(String name, {required int start, bool kept = false}) => Wal(
        timerStart: start,
        codec: BleAudioCodec.pcm16,
        seconds: 10,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone',
        filePath: name,
        onDeviceOnly: true,
        keptForAllowance: kept,
      );

  OnDeviceRunner runnerFor(LocalWalSyncImpl sync, OnDeviceTranscriptionController controller, List<String> heard) =>
      OnDeviceRunner(
          sync: sync,
          controller: controller,
          publish: (_) {},
          transcribeChunk: (bytes, language) async {
            heard.add(language);
            return const OnDeviceBatchResult(
                engine: 'synthetic', text: 'Kept on the phone.', words: [OnDeviceWord('Kept on the phone.', 0, 1)]);
          });

  test('kept audio transcribes without the overflow opt-in; other phone-only audio still needs it', () async {
    recording('kept.bin');
    recording('overflow.bin');
    final kept = phoneWal('kept.bin', start: 1700000100, kept: true);
    final overflow = phoneWal('overflow.bin', start: 1700000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [kept, overflow];
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
    // Phone-first, overflow opt-in off; "keep everything" keeps this test off the network.
    controller.debugActivate(
        settings: const OnDeviceSettings(enabled: false, keepEverythingOnDevice: true),
        storefront: false,
        phoneFirst: true);
    final heard = <String>[];
    final runner = runnerFor(sync, controller, heard);

    await runner.run(transcribeNow: true);

    expect(heard, isNotEmpty);
    expect(kept.onDeviceConversation, isNotNull);
    expect(overflow.onDeviceConversation, isNull);
    runner.dispose();
    controller.dispose();
  });

  test('kept audio with no speech model starts the Wi-Fi-only setup', () async {
    recording('kept.bin');
    final kept = phoneWal('kept.bin', start: 1700000100, kept: true);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [kept];
    final model = FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded));
    final controller = OnDeviceTranscriptionController(model: model, power: FakePhonePowerSource());
    controller.debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true);
    final runner = runnerFor(sync, controller, []);

    await runner.run();

    expect(model.downloads, 1);
    expect(model.lastWifiOnly, isTrue);
    expect(kept.onDeviceConversation, isNull);
    runner.dispose();
    controller.dispose();
  });

  test('no kept audio, no model download', () async {
    recording('overflow.bin');
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})
      ..testWals = [phoneWal('overflow.bin', start: 1700000000)];
    final model = FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded));
    final controller = OnDeviceTranscriptionController(model: model, power: FakePhonePowerSource());
    controller.debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true);
    final runner = runnerFor(sync, controller, []);
    await runner.run();
    expect(model.downloads, 0);
    runner.dispose();
    controller.dispose();
  });

  test('a recording the engine fails on goes back to the cloud once, and does not stop the others', () async {
    recording('fails.bin', frames: 1000);
    recording('works.bin', frames: 900);
    final fails = phoneWal('fails.bin', start: 1700100000);
    final works = phoneWal('works.bin', start: 1700000000);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [fails, works];
    await sync.keepOnPhoneForAllowance([fails, works], sync.sessionGeneration);
    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
      ..debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true);
    final tried = <String>[];
    final runner = OnDeviceRunner(
      sync: sync,
      controller: controller,
      publish: (_) {},
      transcribeChunk: (bytes, _) async {
        tried.add(bytes.length > 300000 ? 'fails' : 'works');
        throw PlatformException(code: tried.last == 'fails' ? 'ON_DEVICE_FAILED' : 'CANCELLED');
      },
    );

    await runner.run(transcribeNow: true);
    expect(tried, ['fails', 'works']);
    expect(fails.onDeviceOnly, isFalse);
    expect(works.keptForAllowance, isTrue);

    // The server keeps it again: it stays on the phone, and later runs reach the other recording.
    await sync.keepOnPhoneForAllowance([fails], sync.sessionGeneration);
    await runner.run(transcribeNow: true);
    await runner.run(transcribeNow: true);
    expect(tried, ['fails', 'works', 'fails', 'works']);
    expect(fails.keptForAllowance, isTrue);
    runner.dispose();
    controller.dispose();
  });

  test('denied speech recognition: no header, and kept audio goes back to the cloud', () async {
    recording('kept.bin');
    final kept = phoneWal('kept.bin', start: 1700000100);
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [kept];
    await sync.keepOnPhoneForAllowance([kept], sync.sessionGeneration);
    var permission = LivePreviewPermission.authorized;
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(null, 'sfspeech'),
      power: FakePhonePowerSource(),
      store: OnDeviceSettingsStore(),
      readGate: () async => true,
      readStorefrontGate: () async => false,
      readPhoneFirstGate: () async => true,
      speechPermission: () async => permission,
    );
    await controller.ensureLoaded();
    expect(PhoneFirst.headers(), isNotEmpty);
    final heard = <String>[];
    final runner = runnerFor(sync, controller, heard);
    await runner.run();
    expect(kept.keptForAllowance, isTrue);

    permission = LivePreviewPermission.blocked;
    await runner.run(transcribeNow: true);
    expect(PhoneFirst.headers(), isEmpty);
    expect(kept.keptForAllowance, isFalse);
    expect(kept.onDeviceOnly, isFalse);
    expect(heard, isEmpty);

    permission = LivePreviewPermission.authorized;
    await runner.run();
    expect(PhoneFirst.headers(), isNotEmpty);
    runner.dispose();
    controller.dispose();
  });

  group('capability', () {
    Future<OnDeviceTranscriptionController> loaded(
        {required bool phoneFirst, bool runner = true, OnDeviceModelPhase phase = OnDeviceModelPhase.installed}) async {
      final controller = OnDeviceTranscriptionController(
        model: FakeOnDeviceModel(OnDeviceModelStatus(phase: phase)),
        power: FakePhonePowerSource(),
        store: OnDeviceSettingsStore(),
        readGate: () async => runner,
        readStorefrontGate: () async => false,
        readPhoneFirstGate: () async => phoneFirst,
      );
      await controller.ensureLoaded();
      return controller;
    }

    test('phone-first on and an engine this phone can run: the header is sent', () async {
      final controller = await loaded(phoneFirst: true, phase: OnDeviceModelPhase.notDownloaded);
      expect(controller.phoneFirstActive, isTrue);
      expect(controller.phoneFirstCapable, isTrue);
      expect(PhoneFirst.headers(), {'X-Omi-Phone-First': '1'});
      // The Android charging worker runs for kept audio too.
      expect(SharedPreferencesUtil().getBool('onDeviceOverflowConfigured'), isTrue);
      controller.dispose();
    });

    test('a phone that cannot transcribe never asks the server to keep audio on it', () async {
      final controller = await loaded(phoneFirst: true, phase: OnDeviceModelPhase.unsupported);
      expect(controller.phoneFirstActive, isTrue);
      expect(controller.phoneFirstCapable, isFalse);
      expect(PhoneFirst.headers(), isEmpty);
      // It still reads its held cloud audio.
      expect(PhoneFirst.subscriptionHeaders(), {'X-Omi-Phone-First': '1'});
      controller.dispose();
    });

    test('a kill set while the app was closed holds before the gates are read in this process', () async {
      // The last process left phone-first on and a fresh out-of-minutes read behind.
      SharedPreferencesUtil().uid = 'owner-a';
      final now = DateTime.now().toUtc();
      await SharedPreferencesUtil().saveBool('phoneFirstCapable', true);
      await PhoneFirst.recordAllowance(owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: now);
      PhoneFirst.debugReset();
      // Before the controller has read the gates: no header anywhere, and uploads are not skipped.
      expect(PhoneFirst.headers(), isEmpty);
      expect(PhoneFirst.subscriptionHeaders(), isEmpty);
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);

      final killed = await loaded(phoneFirst: false);
      expect(PhoneFirst.headers(), isEmpty);
      expect(PhoneFirst.subscriptionHeaders(), isEmpty);
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
      killed.dispose();

      PhoneFirst.debugReset();
      final on = await loaded(phoneFirst: true);
      expect(PhoneFirst.headers(), {'X-Omi-Phone-First': '1'});
      expect(PhoneFirst.knownOutOfMinutes(now), isTrue);
      on.dispose();
    });

    test('the kill switch stops the header; a runner kill stops it too', () async {
      final killed = await loaded(phoneFirst: false);
      expect(killed.phoneFirstActive, isFalse);
      expect(PhoneFirst.headers(), isEmpty);
      expect(PhoneFirst.subscriptionHeaders(), isEmpty);
      expect(SharedPreferencesUtil().getBool('onDeviceOverflowConfigured'), isFalse);
      killed.dispose();

      final on = await loaded(phoneFirst: true);
      expect(PhoneFirst.headers(), isNotEmpty);
      await on.deactivateForKill();
      expect(PhoneFirst.headers(), isEmpty);
      on.dispose();
    });

    test('a phone-first kill that arrives while running reaches the header', () async {
      var phoneFirst = true;
      final controller = OnDeviceTranscriptionController(
        model: FakeOnDeviceModel(),
        power: FakePhonePowerSource(),
        store: OnDeviceSettingsStore(),
        readGate: () async => true,
        readStorefrontGate: () async => false,
        readPhoneFirstGate: () async => phoneFirst,
      );
      await controller.ensureLoaded();
      expect(PhoneFirst.headers(), isNotEmpty);
      phoneFirst = false;
      await controller.refreshPhoneFirst();
      expect(controller.phoneFirstActive, isFalse);
      expect(PhoneFirst.headers(), isEmpty);
      controller.dispose();
    });
  });
}
