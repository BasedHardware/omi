import 'dart:io';

import 'package:flutter/material.dart';
import 'package:omi/pages/episodes/live_preview_transcript.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/live_preview/live_preview_engine.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/live_preview/live_words_route.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_telemetry.dart';
import 'package:omi/services/live_preview/live_words_coordinator.dart';
import 'package:omi/services/live_preview/vendor_live_words.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/live_preview_fakes.dart';
import 'vendor_live_words_test.dart' show FakeSocket, pendantPacket;

// Reliability experiment vendor_recognizer_on_opened_app: when the live-words layer runs. Capture
// active and the app exactly in front: the phone's recogniser runs without the grant and the vendor
// stream is open. Background, pause or stop: the stream closes.

class FakeCapture extends ChangeNotifier implements LiveWordsCapture {
  @override
  RecordingState recordingState = RecordingState.stop;
  @override
  bool isPaused = false;
  @override
  bool liveWordsUseCustomStt = false;
  @override
  final liveWordsRoute = LiveWordsRoute();

  void resolve(SttResolvedPath path) => liveWordsRoute.resolved(liveWordsRoute.begin(), path);
  @override
  bool liveWordsLeftOutByTour = false;
  int seals = 0;
  final List<bool> shown = [];

  @override
  void sealOpenPhoneFile() => seals++;
  @override
  void showLiveWordsInFront(bool value) {
    if (shown.isEmpty || shown.last != value) shown.add(value);
  }

  void set({RecordingState? state, bool? paused}) {
    recordingState = state ?? recordingState;
    isPaused = paused ?? isPaused;
    notifyListeners();
  }
}

void main() {
  // Exercise the earlier layout selected by the remote off switch.
  setUp(() => ExperimentalDesign.debugOverride = false);
  tearDown(() => ExperimentalDesign.debugOverride = null);

  TestWidgetsFlutterBinding.ensureInitialized();

  late FakeCapture capture;
  late FakeLivePreviewEngine engine;
  late LivePreviewController preview;
  late VendorLiveWords vendor;
  late List<FakeSocket> sockets;
  late List<(String, Map<String, Object?>)> logged;
  late LiveWordsCoordinator coordinator;
  var enabled = true;
  AppLifecycleState? lifecycle = AppLifecycleState.resumed;
  var clock = DateTime.utc(2026, 11, 25, 12);

  void speak(int frames) {
    for (var i = 0; i < frames; i++) {
      clock = clock.add(const Duration(milliseconds: 20));
      vendor.onPendantPacket(pendantPacket(i % 256), BleAudioCodec.opusFS320);
    }
  }

  void build({LiveWordsCapture? source, ValueNotifier<ListenClientStateSnapshot>? visibility}) {
    coordinator = LiveWordsCoordinator(
      capture: source ?? capture,
      visibility: visibility,
      fallbackActive: () => preview.vendorFallbackActive,
      preview: preview,
      vendor: vendor,
      enabled: () => enabled,
      language: () => 'en',
      lifecycleState: () => lifecycle,
      log: (event, fields) => logged.add((event, fields)),
    )..start();
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    enabled = true;
    lifecycle = AppLifecycleState.resumed;
    clock = DateTime.utc(2026, 11, 25, 12);
    capture = FakeCapture()..resolve(SttResolvedPath.managed);
    final previous = OnDeviceTranscriptionController.instance;
    final controller = OnDeviceTranscriptionController(manageNativeCustody: false);
    OnDeviceTranscriptionController.instance = controller;
    addTearDown(() {
      OnDeviceTranscriptionController.instance = previous;
      controller.dispose();
    });
    engine = FakeLivePreviewEngine();
    sockets = [];
    logged = [];
    preview = LivePreviewController(
      engine: engine,
      telemetry: LivePreviewTelemetry(emit: (_) {}),
      platform: LivePreviewPlatform.ios,
      osMajor: 26,
      now: () => clock,
      ownResultsMuted: () => false,
    );
    vendor = VendorLiveWords(
      onLines: preview.onVendorLines,
      connect: (url) {
        final socket = FakeSocket(url);
        sockets.add(socket);
        return socket;
      },
      now: () => clock,
      baseUrl: () => 'ws://server/',
      uid: () => 'owner',
    );
  });
  tearDown(() {
    coordinator.dispose();
    preview.dispose();
  });

  testWidgets('fallback renders vendor words and dwells only when hidden in front', (tester) async {
    enabled = false;
    const hidden = ListenClientStateSnapshot(foreground: true, transcriptVisible: false);
    const shown = ListenClientStateSnapshot(foreground: true, transcriptVisible: true);
    final visibility = ValueNotifier(hidden);
    engine.nextStart = const LivePreviewStart.none(LivePreviewReason.localeAssetMissing);
    build(visibility: visibility);
    capture.set(state: RecordingState.deviceRecord);
    await tester.runAsync(() async {
      preview.admit(language: 'en');
      await pumpEventQueue();
    });
    expect(preview.phase, LivePreviewPhase.unavailable);
    preview.enableVendorFallback();
    preview.setVisible(false);
    preview.setVisible(true);
    expect(preview.phase, LivePreviewPhase.streaming);
    coordinator.sync();
    speak(2);
    expect(sockets, isEmpty);
    visibility.value = shown;
    speak(2);
    await tester.pump();
    expect(sockets.single.sent, hasLength(2));
    expect(preview.frontAdmitted, false);
    expect(preview.engineUnavailable, true);
    preview.onVendorLines([
      LivePreviewLine(
          id: 'vendor',
          text: 'Hello here',
          isFinal: true,
          startedAt: clock,
          endedAt: clock.add(const Duration(seconds: 1)))
    ]);
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: LivePreviewTranscript(preview: preview))));
    expect(find.text('Hello here'), findsOneWidget);
    visibility.value = hidden;
    await tester.pump(const Duration(seconds: 14));
    visibility.value = shown;
    await tester.pump(const Duration(seconds: 2));
    expect(sockets.single.stops, 0);
    visibility.value = hidden;
    await tester.pump(const Duration(seconds: 15));
    expect(sockets.single.stops, 1);
    visibility.value = shown;
    speak(1);
    await tester.pump();
    visibility.value = const ListenClientStateSnapshot(foreground: false, transcriptVisible: false);
    expect(sockets.last.stops, 1);
    expect(sockets, hasLength(2));
    visibility.value = shown;
    speak(1);
    await tester.pump();
    visibility.value = hidden;
    capture.liveWordsUseCustomStt = true;
    coordinator.sync();
    expect(sockets.last.stops, 1);
    visibility.value = shown;
    speak(1);
    await tester.pump();
    expect(sockets, hasLength(3));
    expect(vendor.ringFramesForTesting, 0);
    coordinator.dispose();
    preview.endCapture();
    visibility.dispose();
  });

  for (final deleting in [false, true]) {
    test('clearUserData closes pendant preview before preferences change (deleting: $deleting)', () async {
      final directory = await Directory.systemTemp.createTemp('words-identity-');
      final world = await CaptureReplayWorld.boot(
        tempDir: directory,
        initialPrefs: {'uid': 'owner'},
        pendantCodec: BleAudioCodec.opus,
      );
      final controller = world.controller;
      final link = ScriptedDeviceConnection();
      world.deviceConnection = link;
      SttModeResolver.instance = SttModeResolver(flagReader: () => false);
      void forward(List<int> frame) => vendor.onCaptureFrame(frame, controller.pendantTapCodec);
      controller.addCaptureFrameListener(forward);
      build(source: controller);
      addTearDown(() async {
        coordinator.dispose();
        controller.removeCaptureFrameListener(forward);
        SttModeResolver.debugResetInstance();
        await world.dispose();
        await directory.delete(recursive: true);
      });
      await controller.streamDeviceRecording(
        device: BtDevice(id: 'pendant', type: DeviceType.omi, name: 'Omi', rssi: -40),
      );
      link.emitAudio(value: 1);
      await pumpEventQueue();
      expect(sockets.single.sent, isNotEmpty);
      expect(vendor.ringFramesForTesting, greaterThan(0));
      final sent = sockets.single.sent.length;
      final generation = LocalSttCustody.generation;

      final clearing = controller.clearUserData(accountDeleted: deleting);
      expect(sockets.single.stops, 1);
      expect(vendor.ringFramesForTesting, 0);
      expect(LocalSttCustody.generation, greaterThan(generation));
      expect(SharedPreferencesUtil().uid, 'owner');
      link.emitAudio(value: 2);
      await clearing;
      coordinator.sync();
      link.emitAudio(value: 3);
      await pumpEventQueue();
      expect(SharedPreferencesUtil().uid, 'owner');
      expect(sockets.single.sent, hasLength(sent));
      expect(vendor.ringFramesForTesting, 0);
    });
  }

  void expectNoPreview() {
    speak(180);
    expect(vendor.ringFramesForTesting, 0);
    expect(sockets, isEmpty);
  }

  for (final key in [
    OnDeviceSettingsStore.keepOnDeviceKey,
    OnDeviceSettingsStore.saveLiveHoursKey,
    'onDeviceOverflowActive',
    'batchModeEnabled',
    'autoSyncOfflineRecordings',
  ]) {
    test('$key closes immediately and cannot buffer while the controller is cold', () async {
      build();
      capture.set(state: RecordingState.deviceRecord);
      speak(5);
      await pumpEventQueue();
      final saving = SharedPreferencesUtil().saveBool(key, key != 'autoSyncOfflineRecordings');
      expect(sockets.single.stops, 1);
      speak(180);
      expect(vendor.ringFramesForTesting, 0);
      await saving;
      expect(sockets.single.sent, hasLength(5));
    });

    test('$key wrong type refuses without repair', () async {
      final raw = SharedPreferencesUtil.rawPreferences!;
      await raw.setString(key, 'bad');
      build();
      capture.set(state: RecordingState.deviceRecord);
      expectNoPreview();
      expect(raw.get(key), 'bad');
    });
  }

  for (final key in [
    OnDeviceSettingsStore.keepOnDeviceKey,
    OnDeviceSettingsStore.saveLiveHoursKey,
    'onDeviceOverflowActive',
    'batchModeEnabled',
    'autoSyncOfflineRecordings',
    'customSttConfig',
    'uid',
  ]) {
    test('quarantined $key is not consent', () async {
      await SharedPreferencesUtil.rawPreferences!.setString('$key.corrupt-123', 'backup');
      build();
      capture.set(state: RecordingState.record);
      expectNoPreview();
    });
  }

  for (final value in <Object>[
    true,
    '',
    'broken',
    '[]',
    '{}',
    '{"provider":"future"}',
    '{"provider":"omi","api_key":1}',
    '{"provider":"omi","send_raw_audio_to_omi":0}',
    '{"provider":"omi","send_raw_audio_to_omi":"true"}',
  ]) {
    test('unreadable or unknown STT choice refuses without repair ($value)', () async {
      final raw = SharedPreferencesUtil.rawPreferences!;
      if (value is bool) {
        await raw.setBool('customSttConfig', value);
      } else {
        await raw.setString('customSttConfig', value as String);
      }
      build();
      capture.set(state: RecordingState.record);
      expectNoPreview();
      expect(raw.get('customSttConfig'), value);
    });
  }

  for (final mode in ['keep', 'always', 'overflow']) {
    test('controller $mode closes before its preference write', () async {
      build();
      capture.set(state: RecordingState.deviceRecord);
      speak(5);
      await pumpEventQueue();
      final phone = OnDeviceTranscriptionController.instance;
      phone.debugActivate(
          settings:
              OnDeviceSettings(enabled: true, keepEverythingOnDevice: mode == 'keep', saveLiveHours: mode == 'always'));
      if (mode == 'overflow') phone.updateEntitlement(atCap: true, paid: false);
      expect(sockets.single.stops, 1);
      speak(180);
      expect(vendor.ringFramesForTesting, 0);
    });
  }

  test('start and reconnect require a current managed decision, including when blocked', () async {
    final route = capture.liveWordsRoute;
    final stale = route.begin();
    build();
    capture.set(state: RecordingState.deviceRecord);
    expectNoPreview();
    for (final path in [SttResolvedPath.blocked, SttResolvedPath.onDevice, SttResolvedPath.honorCustom]) {
      capture.resolve(path);
      route.resolved(stale, SttResolvedPath.managed);
      expectNoPreview();
    }
    capture.resolve(SttResolvedPath.managed);
    speak(2);
    await pumpEventQueue();
    expect(sockets.single.sent, hasLength(2));
    final pending = route.begin();
    expect(sockets.single.stops, 1);
    speak(180);
    expect(vendor.ringFramesForTesting, 0);
    route.resolved(pending, SttResolvedPath.blocked);
    speak(180);
    expect(vendor.ringFramesForTesting, 0);
    expect(sockets, hasLength(1));
  });

  test('an empty account cannot start a preview', () async {
    await SharedPreferencesUtil().saveString('uid', '');
    capture.resolve(SttResolvedPath.managed);
    build();
    capture.set(state: RecordingState.record);
    expectNoPreview();
  });

  test('clear retires the old capture before sign-out yields and leaves its audio route', () async {
    build();
    capture.set(state: RecordingState.deviceRecord);
    speak(2);
    await pumpEventQueue();
    final clearing = SharedPreferencesUtil().clear();
    expect(sockets.single.stops, 1);
    speak(100);
    expect(vendor.ringFramesForTesting, 0);
    await clearing;
    await SharedPreferencesUtil().saveString('uid', 'owner');
    speak(180);
    expect(vendor.ringFramesForTesting, 0);
    expect(sockets, hasLength(1));
    LocalSttCustody.selectedLocalRoute = true;
    addTearDown(() => LocalSttCustody.selectedLocalRoute = false);
    await SharedPreferencesUtil().clear();
    expect(LocalSttCustody.selectedLocalRoute, true);
  });

  for (final config in [
    const CustomSttConfig(provider: SttProvider.onDeviceWhisper),
    const CustomSttConfig(provider: SttProvider.localWhisper),
    const CustomSttConfig(provider: SttProvider.deepgram, sendRawAudioToOmi: false),
    const CustomSttConfig(provider: SttProvider.omi, sendRawAudioToOmi: false),
  ]) {
    test('switching to ${config.provider.name} closes immediately and drops the entire buffer', () async {
      build();
      capture.set(state: RecordingState.deviceRecord);
      speak(50);
      await pumpEventQueue();
      expect(sockets.single.sent, isNotEmpty);
      final sent = sockets.single.sent.length;
      final saving = SharedPreferencesUtil().saveCustomSttConfig(config);
      expect(sockets.single.stops, 1);
      expect(vendor.ringFramesForTesting, 0);
      speak(5);
      await saving;
      coordinator.onLifecycle(AppLifecycleState.paused);
      speak(180);
      coordinator.onLifecycle(AppLifecycleState.resumed);
      speak(50);
      await pumpEventQueue();
      expect(vendor.ringFramesForTesting, 0);
      expect(sockets.single.sent, hasLength(sent));
      expect(capture.seals, 0);
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      speak(2);
      expect(vendor.ringFramesForTesting, 0);
      capture.resolve(SttResolvedPath.managed);
      speak(2);
      await pumpEventQueue();
      expect(sockets, hasLength(2));
      expect(sockets.last.sent, hasLength(2));
    });
  }

  test('an automatic on-device choice stops the stream without waiting for a capture event', () async {
    addTearDown(() => LocalSttCustody.selectedLocalRoute = false);
    build();
    capture.set(state: RecordingState.deviceRecord);
    speak(50);
    await pumpEventQueue();
    LocalSttCustody.selectedLocalRoute = true;
    expect(sockets.single.stops, 1);
    speak(50);
    expect(vendor.ringFramesForTesting, 0);
  });

  test('a resolved custom route alone prevents opening and buffering', () async {
    capture.liveWordsUseCustomStt = true;
    build();
    capture.set(state: RecordingState.record);
    speak(180);
    await pumpEventQueue();
    expect(vendor.ringFramesForTesting, 0);
    expect(sockets, isEmpty);
  });

  test('off: capture in front starts nothing, connects nothing, seals nothing', () async {
    enabled = false;
    build();
    capture.set(state: RecordingState.deviceRecord);
    speak(50);
    coordinator.onLifecycle(AppLifecycleState.paused);
    coordinator.onLifecycle(AppLifecycleState.resumed);
    speak(50);
    await pumpEventQueue();
    expect(preview.phase, LivePreviewPhase.inactive);
    expect(preview.frontAdmitted, isFalse);
    expect(engine.startedLanguages, isEmpty);
    expect(sockets, isEmpty);
    expect(vendor.ringFramesForTesting, 0);
    expect(capture.seals, 0);
    expect(capture.shown, [false]);
    expect(logged, isEmpty);
  });

  test('off, on the connection the device tour left: only the recogniser runs, and only in front', () async {
    enabled = false;
    capture.liveWordsLeftOutByTour = true;
    build();
    expect(preview.phase, LivePreviewPhase.inactive); // Nothing is capturing yet.
    capture.set(state: RecordingState.deviceRecord);
    speak(50);
    await pumpEventQueue();
    expect(engine.startedLanguages, ['en']);
    expect(preview.phase, LivePreviewPhase.streaming);
    expect(capture.shown, [false, true]);
    coordinator.onLifecycle(AppLifecycleState.paused);
    expect(preview.frontAdmitted, isFalse);
    coordinator.onLifecycle(AppLifecycleState.resumed);
    expect(preview.frontAdmitted, isTrue);
    capture.set(paused: true);
    expect(preview.frontAdmitted, isFalse);
    capture.set(paused: false);
    expect(preview.frontAdmitted, isTrue);
    // The next connection has its answer.
    capture.liveWordsLeftOutByTour = false;
    capture.set();
    expect(preview.phase, LivePreviewPhase.inactive);
    expect(capture.shown.last, isFalse);
    expect(sockets, isEmpty);
    expect(vendor.ringFramesForTesting, 0);
    expect(capture.seals, 0);
    expect(logged, isEmpty);
  });

  test('capture active in front: the phone\'s recogniser starts without a grant and the stream opens', () async {
    build();
    expect(preview.phase, LivePreviewPhase.inactive); // Nothing is capturing yet.
    capture.set(state: RecordingState.deviceRecord);
    await pumpEventQueue();
    expect(engine.startedLanguages, ['en']);
    expect(preview.phase, LivePreviewPhase.streaming);
    expect(capture.shown, [false, true]); // The screens were told live words can show.
    speak(5);
    await pumpEventQueue();
    expect(sockets.single.sent, hasLength(5));
    expect(logged.first.$1, 'active');
    expect(logged.first.$2['active'], true);
  });

  test('the app leaving the front closes the stream and stops an ungranted recogniser', () async {
    build();
    capture.set(state: RecordingState.deviceRecord);
    speak(5);
    await pumpEventQueue();
    coordinator.onLifecycle(AppLifecycleState.inactive); // The notification shade is not "in front".
    await pumpEventQueue();
    expect(sockets.single.stops, 1);
    expect(preview.phase, LivePreviewPhase.inactive);
    expect(engine.stops, 1);
    expect(capture.shown, [false, true, false]);
    speak(50); // Audio keeps coming in the background: lead-in only.
    expect(sockets, hasLength(1));
    expect(logged.map((entry) => entry.$1), containsAllInOrder(['active', 'active', 'counters']));
  });

  test('coming back to the front seals the open phone file, restarts the recogniser and redials', () async {
    build();
    capture.set(state: RecordingState.deviceRecord);
    speak(5);
    await pumpEventQueue();
    coordinator.onLifecycle(AppLifecycleState.paused);
    speak(200);
    coordinator.onLifecycle(AppLifecycleState.resumed);
    expect(capture.seals, 1);
    await pumpEventQueue();
    expect(preview.phase, LivePreviewPhase.streaming);
    speak(1);
    await pumpEventQueue();
    expect(sockets, hasLength(2));
    // The last 3 s captured in the background go first.
    expect(sockets[1].sent, hasLength(150));
  });

  test('a granted session keeps its recogniser in the background; only the stream closes', () async {
    build();
    preview.admit(language: 'en');
    capture.set(state: RecordingState.deviceRecord);
    speak(5);
    await pumpEventQueue();
    coordinator.onLifecycle(AppLifecycleState.paused);
    await pumpEventQueue();
    expect(sockets.single.stops, 1);
    expect(preview.phase, LivePreviewPhase.streaming);
    expect(engine.stops, 0);
  });

  test('pause and stop close the stream each time; resume opens it again', () async {
    build();
    capture.set(state: RecordingState.deviceRecord);
    speak(5);
    await pumpEventQueue();
    capture.set(state: RecordingState.pause, paused: true);
    expect(sockets[0].stops, 1);
    expect(vendor.ringFramesForTesting, 0);
    speak(50); // A paused pendant sends nothing, and anything that did arrive is not kept.
    expect(sockets, hasLength(1));
    capture.set(state: RecordingState.deviceRecord, paused: false);
    speak(5);
    await pumpEventQueue();
    expect(sockets, hasLength(2));
    capture.set(state: RecordingState.stop);
    expect(sockets[1].stops, 1);
    await pumpEventQueue();
    expect(preview.phase, LivePreviewPhase.inactive);
    expect(capture.seals, 0); // Only coming to the front seals.
  });

  test('a start in the background is not "in front" until the app is resumed', () async {
    lifecycle = null; // What iOS reports for a launch in the background.
    build();
    capture.set(state: RecordingState.deviceRecord);
    speak(50);
    await pumpEventQueue();
    expect(coordinator.inFront, isFalse);
    expect(sockets, isEmpty);
    expect(preview.phase, LivePreviewPhase.inactive);
    coordinator.onLifecycle(AppLifecycleState.resumed);
    speak(1);
    await pumpEventQueue();
    expect(sockets, hasLength(1));
    expect(preview.phase, LivePreviewPhase.streaming);
  });

  test('phone-microphone capture counts as active too', () async {
    build();
    capture.set(state: RecordingState.record);
    await pumpEventQueue();
    expect(preview.phase, LivePreviewPhase.streaming);
    clock = clock.add(const Duration(milliseconds: 20));
    vendor.onPhonePcm(List.filled(640, 1));
    await pumpEventQueue();
    expect(sockets.single.url, contains('codec=pcm16'));
  });

  test('vendor lines reach every screen through the one merged list', () async {
    build();
    capture.set(state: RecordingState.deviceRecord);
    final start = clock;
    speak(250);
    await pumpEventQueue();
    sockets.single.serverSays({
      'type': 'lines',
      'lines': [
        {
          'id': 'a',
          'start': 1.0,
          'end': 2.0,
          'text': 'only the vendor heard this',
          'words': [
            ['only', 1.0, 1.2],
            ['the', 1.2, 1.3],
            ['vendor', 1.3, 1.6],
            ['heard', 1.6, 1.8],
            ['this', 1.8, 2.0],
          ],
        }
      ],
    });
    expect(preview.lines.single.text, 'only the vendor heard this');
    expect(preview.lines.single.startedAt, start.add(const Duration(seconds: 1)));
    expect(preview.latestLine, 'only the vendor heard this');
  });
}
