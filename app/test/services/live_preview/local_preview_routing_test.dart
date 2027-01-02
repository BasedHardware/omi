import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_engine.dart';
import 'package:omi/services/live_preview/live_preview_telemetry.dart';
import 'package:omi/services/live_preview/live_words_coordinator.dart';
import 'package:omi/services/live_preview/vendor_live_words.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/faulting_wal_writer.dart';
import '../../support/live_preview_fakes.dart';
import 'vendor_live_words_test.dart' show FakeSocket;

class _Vad implements MobileBatchVad {
  static bool fail = false;
  @override
  Future<double> probability(List<int> opus) async {
    if (fail) throw StateError('model failure');
    return 0;
  }

  @override
  Future<void> close() async {}
}

List<List<int>> _frames(File file) {
  final bytes = file.readAsBytesSync();
  final frames = <List<int>>[];
  var offset = 0;
  while (offset < bytes.length) {
    final length = ByteData.sublistView(bytes).getUint32(offset, Endian.little);
    frames.add(bytes.sublist(offset + 4, offset + 4 + length));
    offset += 4 + length;
  }
  return frames;
}

const _fallback =
    '{"type":"service_status","status":"ready","mobile_standard_batch":true,"local_preview":true,"live_words_fallback":true}';
const _admitted = '{"type":"service_status","status":"ready","mobile_standard_batch":true,"local_preview":true}';
const _batchOnly = '{"type":"service_status","status":"ready","mobile_standard_batch":true}';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final state = ListenClientState.instance;
  late Directory directory;
  late MobileBatchBuffer buffer;
  late MobileStandardBatch lane;
  late List<Wal> published;
  late FakeLivePreviewEngine engine;
  late CaptureReplayWorld world;
  Completer<void>? vadGate;
  var loads = 0;
  var failWrite = false;

  late List<RegisteredEvent> telemetry;
  LivePreviewController preview({bool allowed = true}) => LivePreviewController(
        engine: engine,
        telemetry: LivePreviewTelemetry(emit: telemetry.add),
        platform: LivePreviewPlatform.ios,
        osMajor: 26,
        decodeOpus: (opus) => Int16List(opus.length * 4),
        requestAllowed: () async => allowed,
        feedChunkBytes: 640,
      );

  Future<void> boot({
    LivePreviewController? livePreview,
    BleAudioCodec codec = BleAudioCodec.opus,
    DeviceType type = DeviceType.omi,
    Map<String, Object> prefs = const {},
    Future<void> Function(List<Wal>)? persist,
    bool connect = true,
    bool journal = true,
  }) async {
    world = await CaptureReplayWorld.boot(
        tempDir: directory, pendantCodec: codec, initialPrefs: {'uid': 'owner', ...prefs}, phonePersistWals: persist);
    world.deviceConnection = ScriptedDeviceConnection();
    if (journal) world.controller.installMobileStandardBatch(lane);
    if (livePreview != null) world.controller.installLivePreview(livePreview);
    if (!connect) return;
    await world.controller.streamDeviceRecording(device: BtDevice(id: 'omi', name: 'Omi', type: type, rssi: -40));
    await world.settle();
  }

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('local_preview_routing_');
    published = [];
    state.resetForTest();
    loads = 0;
    failWrite = false;
    buffer = MobileBatchBuffer(
        directory: directory,
        openWriter: (file) => FaultingWalWriter(file)..failWrite = failWrite,
        publish: (wal) async {
          if (wal.ownerUid != SharedPreferencesUtil().uid) throw StateError('Batch owner retired');
          published.add(wal);
        });
    lane = MobileStandardBatch(
        buffer: buffer,
        loadVad: () async {
          loads++;
          await vadGate?.future;
          return _Vad();
        },
        freeDiskBytes: () async => 1 << 40,
        visibility: state,
        ownerUid: () => SharedPreferencesUtil().uid,
        now: DateTime.now);
    engine = FakeLivePreviewEngine();
    vadGate = null;
    telemetry = [];
    _Vad.fail = false;
  });

  tearDown(() async {
    await world.dispose();
    await lane.close();
    state.resetForTest();
    await directory.delete(recursive: true);
  });

  List<Map<String, dynamic>> unavailableEvents() => world.socket!.sentText
      .map((text) => jsonDecode(text) as Map<String, dynamic>)
      .where((event) => event['type'] == 'local_preview_engine_unavailable')
      .toList();

  test('unavailable engine keeps one journal owner on renewal, display shutdown and reconnect', () async {
    engine.nextStart = const LivePreviewStart.none(LivePreviewReason.localeAssetMissing);
    final live = preview();
    await boot(livePreview: live);
    final display = FakeSocket('ws://display');
    final vendor = VendorLiveWords(
      onLines: live.onVendorLines,
      connect: (_) => display,
      baseUrl: () => 'ws://display/',
      uid: () => 'owner',
    );
    final capture = world.controller;
    void tap(List<int> payload) => vendor.onCaptureFrame(payload, capture.pendantTapCodec);
    capture.addCaptureFrameListener(tap);
    final coordinator = LiveWordsCoordinator(
      capture: capture,
      preview: live,
      vendor: vendor,
      visibility: state,
      enabled: () => false,
      fallbackActive: () => capture.liveWordsFallbackActive,
      language: () => 'en',
      log: (_, fields) {},
    )..start();
    addTearDown(() {
      capture.removeCaptureFrameListener(tap);
      coordinator.dispose();
    });
    state.capturePageOpened();
    final first = world.socket!;
    first.emitServerMessage(_fallback);
    await lane.pendingInitialization;
    await world.settle();
    expect(unavailableEvents().single['fallback'], 'live_words');
    expect(live.engineUnavailable, true);
    expect(live.phase, LivePreviewPhase.streaming);
    expect(world.controller.liveWordsFallbackActive, true);
    world.deviceConnection!.emitAudio(value: 1);
    await world.settle();
    expect(display.sent, hasLength(1));
    display.serverCloses(1008);
    expect(vendor.connected, false);
    first.emitServerMessage(_admitted.replaceFirst('"ready"', '"mobile_batch_admission"'));
    await world.settle();
    expect(lane.eligible, true);
    world.deviceConnection!.emitAudio(value: 2);
    await world.settle();
    expect(first.sentBinary, isEmpty);
    first.emitClose(1006);
    await world.settle();
    expect(world.controller.liveWordsFallbackActive, false);
    await world.elapse(const Duration(seconds: 16));
    expect(world.socket, isNot(same(first)));
    world.socket!.emitServerMessage(_fallback);
    await world.settle();
    expect(unavailableEvents(), isEmpty);
    world.deviceConnection!.emitAudio(value: 3);
    await world.settle();
    await lane.finishRecording();
    expect(world.socket!.sentBinary, isEmpty);
    expect(world.wal.syncs.phone.testFrames, isEmpty);
    expect([for (final wal in published) ..._frames(File('${directory.path}/${wal.filePath}')).map((f) => f.first)],
        [1, 2, 3]);
  });

  test('no engine rescinds once, drops journal preview, and reconnect never declares again', () async {
    engine.nextStart = const LivePreviewStart.none(LivePreviewReason.localeAssetMissing);
    final live = preview();
    await boot(livePreview: live);
    world.socket!.emitServerMessage(_admitted);
    await world.settle();
    expect(unavailableEvents(), [
      {'type': 'local_preview_engine_unavailable', 'reason': 'locale_asset_missing'}
    ]);
    expect(world.controller.localPreviewAdmitted, false);
    expect(lane.eligible, false);
    expect(live.phase, LivePreviewPhase.inactive);
    world.socket!.emitServerMessage(_admitted);
    await world.settle();
    expect(unavailableEvents(), hasLength(1));
    expect(engine.startedLanguages, hasLength(1));
    final first = world.socket!;
    first.emitClose(1006);
    await world.settle();
    await world.elapse(const Duration(seconds: 16));
    expect(world.socket, isNot(same(first)));
    expect(world.localPreviewRequests.last, false);
    world.socket!.emitServerMessage(_batchOnly);
    await world.settle();
    expect(unavailableEvents(), isEmpty);
    expect(engine.startedLanguages, hasLength(1));
  });

  test('running engine sends no unavailable event; terminal retry failure sends engine_error once', () async {
    engine.laterStarts.add(const LivePreviewStart(LivePreviewEngineKind.whisper, LivePreviewReason.ok));
    await boot(livePreview: preview());
    world.socket!.emitServerMessage(_admitted);
    await world.settle();
    expect(unavailableEvents(), isEmpty);
    engine.fail(LivePreviewEngineKind.speechTranscriber);
    await world.settle();
    expect(unavailableEvents(), isEmpty, reason: 'one engine retry remains local');
    engine.fail(LivePreviewEngineKind.whisper);
    await world.settle();
    expect(unavailableEvents(), [
      {'type': 'local_preview_engine_unavailable', 'reason': 'engine_error'}
    ]);
    expect(world.controller.localPreviewAdmitted, false);
    world.socket!.emitServerMessage(_admitted);
    await world.settle();
    expect(unavailableEvents(), hasLength(1));
  });

  test('admitted: visible and voice-command frames keep journal custody after VAD failure', () async {
    final live = preview();
    await boot(livePreview: live);
    expect(world.localPreviewRequests.last, true, reason: 'iOS client declares local_preview=enabled');

    // Before the verdict a local-preview socket gets no audio (that would open
    // the deferred cloud stream); the ordinary safety WAL still keeps it.
    world.deviceConnection!.emitAudio(value: 6);
    await world.settle();
    expect(world.socket!.sentBinary, isEmpty);
    expect(world.wal.syncs.phone.testFrames.map((frame) => frame.payload.first), [6]);

    world.socket!.emitServerMessage(_admitted);
    await lane.pendingInitialization;
    await world.settle();
    expect(world.controller.localPreviewAdmitted, true);
    expect(live.phase, LivePreviewPhase.streaming);
    expect(lane.eligible, true);

    // Visible preview and voice commands keep the same journal owner.
    state.capturePageOpened();
    world.deviceConnection!.emitAudio(value: 7);
    // Voice command audio is copied for the command and still journaled.
    world.controller.debugArmVoiceCommandTimeout('omi');
    world.deviceConnection!.emitAudio(value: 8);
    await world.settle();
    await lane.pendingInference;
    expect(world.socket!.sentBinary, isEmpty);
    expect(world.wal.syncs.phone.testFrames.length, 1, reason: 'journaled frames never enter the safety WAL');

    // A model failure closes the current chunk without revoking custody.
    _Vad.fail = true;
    world.deviceConnection!.emitAudio(value: 10);
    await world.settle();
    await lane.pendingInference;
    world.deviceConnection!.emitAudio(value: 9);
    await world.settle();
    await buffer.pending;
    expect(world.controller.localPreviewAdmitted, true);
    expect(world.socket!.sentBinary, isEmpty);
    expect(world.wal.syncs.phone.testFrames.single.payload, List.filled(80, 6));
    expect(_frames(File('${directory.path}/${published.single.filePath}')),
        [List.filled(80, 7), List.filled(80, 8), List.filled(80, 10)]);

    // The preview received a decoded copy of every pendant packet it saw.
    expect(engine.fed, isNotEmpty);
    expect(world.controller.segments, isEmpty, reason: 'preview text never enters capture segments');
  });

  test('a per-session gate flipping mid-session drops the grant for the rest of the socket', () async {
    final live = preview();
    await boot(livePreview: live);
    world.socket!.emitServerMessage(_admitted);
    await lane.pendingInitialization;
    await world.settle();
    expect(world.controller.localPreviewAdmitted, true);
    expect(state.value.transcriptVisible, false);
    SharedPreferencesUtil().autoSyncOfflineRecordings = false;
    world.deviceConnection!.emitAudio(value: 5);
    await world.settle();
    expect(world.controller.localPreviewAdmitted, false, reason: 'the preview hides; today\'s cloud view returns');
    expect(live.phase, LivePreviewPhase.inactive);
    expect(lane.eligible, false);
    expect(world.socket!.sentBinary.single, List.filled(80, 5));
    final refused = telemetry.whereType<LivePreviewNotRequested>().single.properties;
    expect(refused, {'reason': 'auto_sync_off', 'mid_session': true});
    // A renewed grant on the same socket never re-admits it.
    SharedPreferencesUtil().autoSyncOfflineRecordings = true;
    world.socket!.emitServerMessage(_admitted.replaceFirst('"ready"', '"mobile_batch_admission"'));
    await world.settle();
    expect(world.controller.localPreviewAdmitted, false);
  });

  for (final (name, codec, type, prefs, reason) in [
    ('not an Omi pendant', BleAudioCodec.opus, DeviceType.friendPendant, <String, Object>{}, 'device_unsupported'),
    ('not an Opus codec', BleAudioCodec.pcm16, DeviceType.omi, <String, Object>{}, 'codec_unsupported'),
    (
      'auto-sync off',
      BleAudioCodec.opus,
      DeviceType.omi,
      <String, Object>{'autoSyncOfflineRecordings': false},
      'auto_sync_off'
    ),
  ]) {
    test('$name: local_preview is not requested and the reason is reported', () async {
      await boot(livePreview: preview(), codec: codec, type: type, prefs: prefs);
      expect(world.localPreviewRequests.last, false);
      expect(
          telemetry.whereType<LivePreviewNotRequested>().single.properties, {'reason': reason, 'mid_session': false});
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      expect(world.socket!.sentBinary, isNotEmpty, reason: 'today\'s streaming, no hold');
    });
  }

  group("the first recording page and a connect, which ends with reading the Omi's details", () {
    final omi = BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40);
    late LivePreviewController live;
    late PipelineActivationCapture page;

    // The order of DeviceProvider: recording starts, then the details are read and update the Omi again.
    Future<void> start() async {
      world.controller.updateRecordingDevice(omi);
      await world.controller.streamDeviceRecording(device: omi);
      await world.settle();
    }

    Future<void> details() async {
      world.controller.updateRecordingDevice(omi);
      await world.settle();
    }

    Future<void> open() async {
      expect(await page.start(), ActivationStart.listening);
      await world.settle();
    }

    Future<void> expectWords(String text) async {
      expect(world.controller.recordingState, RecordingState.deviceRecord);
      expect(live.phase, LivePreviewPhase.streaming);
      expect(engine.running, 1);
      final now = DateTime.now();
      engine.emit(text, text, false,
          startedAt: now.add(const Duration(seconds: 1)), endedAt: now.add(const Duration(seconds: 2)));
      await world.settle();
      expect(page.liveText.value, contains(text));
    }

    Future<void> bootPage() async {
      live = preview();
      await boot(livePreview: live, connect: false);
      page = PipelineActivationCapture.withProviders(
          world.controller, ConversationProvider(isSignedIn: () => false), HomeProvider(),
          expectDevice: true);
    }

    test('opened before the Omi connects: words', () async {
      await bootPage();
      final opening = open();
      await start();
      await opening;
      await details();
      await expectWords('hello from my week');
      expect(engine.mostRunning, 1);
    });

    test('opened while the Omi connects: words', () async {
      await bootPage();
      await start();
      await open();
      await expectWords('said before the details');
      await details();
      expect(page.liveText.value, contains('said before the details'), reason: 'the same recording goes on');
      await expectWords('hello from my week');
      expect(engine.startedLanguages, hasLength(1));
    });

    test('opened after the Omi connected: words', () async {
      await bootPage();
      await start();
      await details();
      await open();
      await expectWords('hello from my week');
      expect(engine.mostRunning, 1);
    });

    test('left open while the link drops and comes back: words again', () async {
      await bootPage();
      await start();
      await open();
      await details();
      world.controller.updateRecordingDevice(null, reconnectDeviceId: 'omi');
      await world.settle();
      await start();
      await details();
      await expectWords('hello again');
      expect(engine.mostRunning, 1);
    });

    for (final (name, leave) in [
      ('Skip or back', () => page.cancel()),
      ('Continue', () => page.finish(timeout: const Duration(milliseconds: 100))),
    ]) {
      test('left with $name before the details arrive: off, and it stays off', () async {
        await bootPage();
        await start();
        await open();
        await leave();
        await world.settle();
        expect(live.phase, LivePreviewPhase.inactive);
        await details();
        expect(live.phase, LivePreviewPhase.inactive);
        expect(engine.running, 0);
        expect(engine.startedLanguages, hasLength(1));
      });
    }

    test('another Omi is another recording: the old words go', () async {
      await bootPage();
      await start();
      await open();
      await expectWords('hello from my week');
      world.controller.updateRecordingDevice(BtDevice(id: 'other', name: 'Omi', type: DeviceType.omi, rssi: -40));
      await world.settle();
      expect(live.phase, LivePreviewPhase.inactive);
      expect(live.lines, isEmpty);
    });

    test("words only the server's grant kept running still end with the details", () async {
      live = preview();
      await boot(livePreview: live);
      world.socket!.emitServerMessage(_admitted);
      await world.settle();
      expect(live.phase, LivePreviewPhase.streaming);
      await details();
      expect(live.phase, LivePreviewPhase.inactive);
    });
  });

  group('after the device tour, on the connection the tour used', () {
    final omi = BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40);
    late LivePreviewController live;
    late DeviceOnboardingProvider tour;
    late LiveWordsCoordinator coordinator;

    Future<void> bootHome({LivePreviewController? livePreview}) async {
      live = livePreview ?? preview();
      await boot(livePreview: live, connect: false);
      coordinator = LiveWordsCoordinator(
        capture: world.controller,
        preview: live,
        vendor: VendorLiveWords(
            onLines: live.onVendorLines, connect: (_) => throw StateError('opened a display connection')),
        enabled: () => false,
        language: () => 'en',
        lifecycleState: () => AppLifecycleState.resumed,
      )..start();
      addTearDown(coordinator.dispose);
      tour = DeviceOnboardingProvider();
      addTearDown(tour.dispose);
    }

    void startTour() {
      world.controller.deviceOnboardingProvider = tour;
      tour.startOnboarding();
    }

    // As the tour's screen does it; the metrics timer then tells the screens within 5 s.
    Future<void> endTour() async {
      tour.completeOnboarding();
      world.controller.deviceOnboardingProvider = null;
      world.controller.notifyListeners();
      await world.settle();
    }

    Future<void> connect() async {
      await world.controller.streamDeviceRecording(device: omi);
      await world.settle();
    }

    Future<void> connectInTour() async {
      startTour();
      await connect();
      expect(world.localPreviewRequests.last, false);
      world.socket!.emitServerMessage(_batchOnly);
      await world.settle();
    }

    void expectWords(bool shown) {
      expect(world.controller.liveWordsShown, shown);
      expect(live.phase, shown ? LivePreviewPhase.streaming : LivePreviewPhase.inactive);
      expect(engine.running, shown ? 1 : 0);
    }

    test('opened during the tour: words on Home, and the audio goes where it went before', () async {
      await bootHome();
      await connectInTour();
      expectWords(false);
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      final socket = world.socket!;
      final before = socket.sentBinary.length;
      expect(before, greaterThan(0));

      await endTour();
      expectWords(true);
      expect(world.socket, same(socket));
      expect(world.controller.localPreviewAdmitted, false, reason: 'display only');
      expect(lane.eligible, false);
      world.deviceConnection!.emitAudio(value: 3);
      await world.settle();
      expect(socket.sentBinary.length, greaterThan(before), reason: 'the audio still goes to the connection');
      expect(published, isEmpty);
    });

    test('connected before the tour, which ended the grant: words again after it', () async {
      await bootHome();
      await connect();
      world.socket!.emitServerMessage(_admitted);
      await world.settle();
      expectWords(true);
      startTour();
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      expectWords(false);
      await endTour();
      expectWords(true);
      expect(world.controller.localPreviewAdmitted, false);
    });

    test('connected before the tour: the renewal answered on that connection leaves the words on', () async {
      await bootHome();
      await connect();
      world.socket!.emitServerMessage(_admitted);
      await world.settle();
      startTour();
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      await endTour();
      expectWords(true);
      // The app renews its lease once a minute, and the server answers on the same connection.
      world.socket!.emitServerMessage(_admitted.replaceFirst('ready', 'mobile_batch_admission'));
      await world.settle();
      expectWords(true);
      expect(world.controller.localPreviewAdmitted, false, reason: 'the tour ended the grant for this connection');
      expect(engine.startedLanguages, hasLength(2));
    });

    // DeviceProvider updates the Omi once more when its details are read, on the same connection.
    Future<void> details() async {
      world.controller.updateRecordingDevice(omi);
      await world.settle();
    }

    // The first recording page after the tour, left with Continue.
    Future<void> firstRecording() async {
      final page = PipelineActivationCapture.withProviders(
          world.controller, ConversationProvider(isSignedIn: () => false), HomeProvider(),
          expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      await world.settle();
      await page.finish(timeout: const Duration(milliseconds: 100));
      await world.settle();
    }

    test('connected before the tour, details read: words after it, and Continue keeps them', () async {
      await bootHome();
      world.controller.updateRecordingDevice(omi);
      await connect();
      await details();
      world.socket!.emitServerMessage(_admitted);
      await world.settle();
      startTour();
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      expectWords(false);
      final socket = world.socket!;
      await endTour();
      await firstRecording();
      expect(world.socket, same(socket));
      expectWords(true);
    });

    test('connected during the tour, details read: words after it, and Continue keeps them', () async {
      await bootHome();
      world.controller.updateRecordingDevice(omi);
      await connectInTour();
      await details();
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      expectWords(false);
      final socket = world.socket!;
      await endTour();
      await firstRecording();
      expect(world.socket, same(socket));
      expectWords(true);
    });

    test('switched off and on in the tour: words after it, and Continue keeps them', () async {
      await bootHome();
      world.controller.updateRecordingDevice(omi);
      await connect();
      await details();
      world.socket!.emitServerMessage(_admitted);
      await world.settle();
      startTour();
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      world.controller.updateRecordingDevice(null, reconnectDeviceId: 'omi');
      await world.settle();
      await world.elapse(const Duration(seconds: 15));
      world.controller.updateRecordingDevice(omi);
      await connect();
      await details();
      world.deviceConnection!.emitAudio(value: 3);
      await world.settle();
      expectWords(false);
      await endTour();
      await firstRecording();
      expectWords(true);
    });

    test('details read after the route changed: the words stay off', () async {
      await bootHome();
      world.controller.updateRecordingDevice(omi);
      await connectInTour();
      await SharedPreferencesUtil().saveBool('batchModeEnabled', true);
      await details();
      await endTour();
      expectWords(false);
    });

    test('after a drop the recogniser restarts once and the next grant keeps it running', () async {
      await bootHome();
      await connectInTour();
      await endTour();
      expect(engine.startedLanguages, hasLength(1));
      final first = world.socket!;
      first.emitClose(1006);
      await world.settle();
      await world.elapse(const Duration(seconds: 16));
      expect(world.socket, isNot(same(first)));
      expect(world.localPreviewRequests.last, true);
      expectWords(true);
      // Losing the socket invalidates the old route until the new one resolves.
      expect(engine.stops, 1);
      expect(engine.startedLanguages, hasLength(2));
      expect(engine.mostRunning, 1);
      world.socket!.emitServerMessage(_admitted);
      await world.settle();
      expect(world.controller.localPreviewAdmitted, true);
      expect(live.frontAdmitted, false);
      expectWords(true);
      expect(engine.startedLanguages, hasLength(2));
    });

    test('the next connection is refused: the words end', () async {
      await bootHome();
      await connectInTour();
      await endTour();
      world.socket!.emitClose(1006);
      await world.settle();
      await world.elapse(const Duration(seconds: 16));
      world.socket!.emitServerMessage(_batchOnly);
      await world.settle();
      expectWords(false);
    });

    test('no recogniser on the phone: the next granted connection is told, and the audio stays on it', () async {
      engine.nextStart = const LivePreviewStart.none(LivePreviewReason.speechPermissionDenied);
      await bootHome();
      await connectInTour();
      await endTour();
      expect(engine.startedLanguages, hasLength(1), reason: 'the tour is over: the recogniser was tried');
      expectWords(false);
      expect(unavailableEvents(), isEmpty, reason: 'the tour connection asked for nothing');
      world.socket!.emitClose(1006);
      await world.settle();
      await world.elapse(const Duration(seconds: 16));
      expect(world.localPreviewRequests.last, true);
      world.socket!.emitServerMessage(_admitted);
      await lane.pendingInitialization;
      await world.settle();
      expect(unavailableEvents(), [
        {'type': 'local_preview_engine_unavailable', 'reason': 'speech_permission_denied'}
      ]);
      expect(world.controller.localPreviewAdmitted, false);
      expect(world.controller.liveWordsShown, false);
      expect(lane.eligible, false);
      final socket = world.socket!;
      final before = socket.sentBinary.length;
      for (var value = 1; value <= 5; value++) {
        world.deviceConnection!.emitAudio(value: value);
      }
      await world.settle();
      expect(socket.sentBinary.length, before + 5, reason: 'the audio goes to the connection');
      expect(published, isEmpty);
    });

    test('another reason still stands after the tour: no words', () async {
      await bootHome();
      await connectInTour();
      SharedPreferencesUtil().autoSyncOfflineRecordings = false;
      await endTour();
      expectWords(false);
    });

    test('kill switch: no words after the tour either', () async {
      await bootHome(livePreview: preview(allowed: false));
      await connectInTour();
      await endTour();
      expectWords(false);
    });

    test('without a tour a refused connection shows none', () async {
      await bootHome();
      await connect();
      world.socket!.emitServerMessage(_batchOnly);
      world.controller.notifyListeners();
      await world.settle();
      expectWords(false);
    });
  });

  test('socket close revokes admission until the server grants it again', () async {
    final live = preview();
    await boot(livePreview: live);
    world.socket!.emitServerMessage(_admitted);
    await lane.pendingInitialization;
    await world.settle();
    expect(world.controller.localPreviewAdmitted, true);
    world.controller.onClosed(1006);
    expect(world.controller.localPreviewAdmitted, false);
    expect(live.phase, LivePreviewPhase.inactive);
    expect(lane.eligible, false);
  });

  test('a refusal streams the frames held before it, in order, then live frames', () async {
    final live = preview();
    await boot(livePreview: live);
    world.deviceConnection!.emitAudio(value: 1);
    world.deviceConnection!.emitAudio(value: 2);
    await world.settle();
    expect(world.socket!.sentBinary, isEmpty);
    world.socket!.emitServerMessage(_batchOnly);
    await world.settle();
    expect(world.socket!.sentBinary, [List.filled(80, 1), List.filled(80, 2)]);
    state.capturePageOpened();
    world.deviceConnection!.emitAudio(value: 3);
    await world.settle();
    expect(world.socket!.sentBinary, [List.filled(80, 1), List.filled(80, 2), List.filled(80, 3)]);
    expect(world.wal.syncs.phone.testFrames.map((frame) => frame.payload.first), [1, 2, 3]);
    expect(live.phase, LivePreviewPhase.inactive);
    final verdict = telemetry.whereType<LivePreviewVerdict>().single.properties;
    expect([verdict['verdict'], verdict['platform'], verdict['held_frames'], verdict['hold_timeout_replayed']],
        ['refused', 'ios', 2, false]);
  });

  test('socket close before the verdict: held frames are replayed to the replacement socket on refusal', () async {
    await boot(livePreview: preview());
    final first = world.socket!;
    world.deviceConnection!.emitAudio(value: 1);
    world.deviceConnection!.emitAudio(value: 2);
    await world.settle();
    first.emitClose(1006);
    await world.settle();
    await world.elapse(const Duration(seconds: 16));
    final second = world.socket!;
    expect(second, isNot(same(first)));
    expect(world.localPreviewRequests.last, true);
    world.deviceConnection!.emitAudio(value: 3);
    await world.settle();
    expect(first.sentBinary, isEmpty);
    expect(second.sentBinary, isEmpty);
    second.emitServerMessage(_batchOnly);
    await world.settle();
    expect(second.sentBinary, [List.filled(80, 1), List.filled(80, 2), List.filled(80, 3)],
        reason: 'live-transcript continuity across the reconnect, oldest first');
  });

  for (final crash in [false, true]) {
    test('held WAL and fallback journal upload once under one recording, crash=$crash', () async {
      vadGate = Completer<void>();
      engine.nextStart = const LivePreviewStart.none(LivePreviewReason.localeAssetMissing);
      await boot(livePreview: preview());
      final phone = world.wal.syncs.phone;
      final uploaded = <int>[];
      final ids = <String?>[];
      world.uploads.delegate = (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        ids.add(recordingSessionId);
        for (final file in files) {
          uploaded.addAll(_frames(file).map((frame) => frame.first));
        }
        return ScriptedUploads.success();
      };
      world.deviceConnection!.emitAudio(value: 1);
      await world.settle();
      await world.elapse(const Duration(milliseconds: 500));
      world.socket!.emitServerMessage(_fallback);
      await lane.pendingInitialization;
      await world.settle();
      expect(lane.eligible, true);
      for (final value in [2, 3]) {
        world.deviceConnection!.emitAudio(value: value);
        await world.settle();
      }
      expect(world.socket!.sentBinary, isEmpty);
      expect(phone.testFrames.map((frame) => frame.payload.first), [1]);
      await phone.finalizeCurrentSession();
      await world.settle();
      if (!crash) await lane.finishRecording();
      final files = crash ? await MobileBatchBuffer.recover(directory, []) : published;
      final journal = files.single;
      expect(journal.totalFrames, 2);
      expect(journal.recordingSessionId, isNotEmpty);
      expect(await MobileBatchBuffer.recover(directory, files), hasLength(1));
      await phone.addExternalWal(journal, admittedGeneration: phone.sessionGeneration);
      await world.coordinator.wake(WakeTrigger.userRetry);
      await world.settle();
      await world.coordinator.wake(WakeTrigger.userRetry);
      await world.settle();
      expect(ids.toSet(), {journal.recordingSessionId});
      expect(uploaded, unorderedEquals([1, 2, 3]));
      vadGate!.complete();
    });
  }

  test('WAL refused (storage blocked) during the pre-verdict hold: frames reach the socket, in order', () async {
    await boot(livePreview: preview());
    world.deviceConnection!.emitAudio(value: 1); // WAL-accepted: held
    await world.settle();
    expect(world.socket!.sentBinary, isEmpty);
    world.wal.syncs.phone.debugRefusePendantFrames = true;
    world.deviceConnection!.emitAudio(value: 2); // WAL refused: no custody, so never held
    await world.settle();
    expect(world.socket!.sentBinary, [List.filled(80, 1), List.filled(80, 2)]);
    expect(world.wal.syncs.phone.testFrames.map((frame) => frame.payload.first), [1]);
  });

  test('account change during admitted warm-up, socket open: every suppressed frame reaches the socket', () async {
    vadGate = Completer<void>();
    await boot(livePreview: preview());
    world.deviceConnection!.emitAudio(value: 1); // held pre-verdict
    await world.settle();
    world.socket!.emitServerMessage(_admitted); // granted: kept as a copy until durable
    await world.settle();
    await lane.pendingInitialization;
    expect(lane.eligible, true);
    world.deviceConnection!.emitAudio(value: 2); // Model still loading, journal already owns it.
    await world.settle();
    expect(world.socket!.sentBinary, isEmpty);
    final socket = world.socket!;
    world.controller.clearUserData();
    expect(socket.sentBinary, [List.filled(80, 1)],
        reason: 'the not-yet-durable copy goes out before the WAL cleanup drops its memory');
    vadGate!.complete();
    await lane.pendingInitialization;
  });

  for (final failure in ['none', 'writer', 'disk full', 'index', 'deleted']) {
    test('cold locked iOS disconnect preserves preview across sign-out (write failure=$failure)', () async {
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      var failIndex = false;
      await boot(
          livePreview: preview(),
          persist: (rows) async {
            if (failIndex) throw const FileSystemException('injected index failure');
            await WalFileManager.saveWals(rows);
          });
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      state.resetForTest(foreground: false);
      final scans = MobileBatchBuffer.usageScansForTesting;
      final recording = world.controller.activeRecordingId;
      final socket = world.socket!;
      world.deviceConnection!.emitAudio(value: 1);
      world.deviceConnection!.emitAudio(value: 2);
      await world.settle();
      socket.emitServerMessage(_admitted);
      await world.settle();
      expect(world.controller.localPreviewAdmitted, isTrue);
      expect(lane.eligible, isFalse);
      socket.emitClose(1006);
      await world.settle();
      failWrite = failure != 'none';
      final noSpace = failure == 'disk full' || failure == 'deleted';
      if (noSpace) world.freeDiskBytes = 0;
      failIndex = failure == 'index';
      final needsRetry = noSpace || failIndex;
      final sync = world.wal.syncs.phone;
      // Credentials may have switched before the outgoing tree is retired.
      SharedPreferencesUtil().uid = 'successor';
      final indexed = await world.controller.clearUserData(ownerUid: 'owner');
      debugDefaultTargetPlatformOverride = null;
      sync.clearUserData(ownerUid: 'owner');
      await buffer.pending;
      expect(socket.sentBinary, isEmpty);
      expect(loads, 0);
      expect(MobileBatchBuffer.usageScansForTesting, scans);
      expect(indexed, !needsRetry);
      final expected = [List.filled(80, 1), List.filled(80, 2)];
      expect(published, isEmpty, reason: 'the successor must never publish retiring audio');
      if (needsRetry) {
        await sync.rehydrateForCurrentUser();
        expect(sync.testWals, isEmpty);
        final pending = sync.testRetiredWals.single;
        expect(pending.ownerUid, 'owner');
        expect(pending.data, expected);
        if (failure == 'deleted') await sync.purgeAccountWals('owner');
        failIndex = false;
        world.freeDiskBytes = 1 << 40;
        await world.elapse(const Duration(minutes: 2));
        if (failure == 'deleted') {
          expect(sync.testRetiredWals, isEmpty);
          expect(await WalFileManager.loadIndexedWals(), isEmpty);
          return;
        }
        expect(pending.data, isEmpty);
        expect(sync.testWals, isEmpty);
      }
      final wal = failWrite
          ? (await WalFileManager.loadIndexedWals()).single
          : (await MobileBatchBuffer.recover(directory, [])).single;
      expect(wal.ownerUid, 'owner');
      expect(wal.recordingSessionId, recording);
      expect(_frames(File((await Wal.getFilePath(wal.filePath!))!)), expected);
      expect(loads, 0);
    });
  }

  test('account change during admitted warm-up, socket closed: suppressed frames are journaled for the old owner',
      () async {
    vadGate = Completer<void>();
    await boot(livePreview: preview());
    world.deviceConnection!.emitAudio(value: 1); // held pre-verdict
    await world.settle();
    world.socket!.emitServerMessage(_admitted); // granted: copy kept until the WAL is durable
    await world.settle();
    await pumpEventQueue(); // the journal's files are ready; its model is still loading
    await lane.pendingInitialization;
    expect(lane.eligible, true);
    world.socket!.emitClose(1006);
    await world.settle();
    world.controller.clearUserData();
    await buffer.pending;
    final journaled = [for (final wal in published) ..._frames(File('${directory.path}/${wal.filePath}'))];
    expect(journaled, [List.filled(80, 1)], reason: 'durable for the old owner although the WAL tail is cleared');
    expect(published.single.ownerUid, 'owner');
    vadGate!.complete();
    await lane.pendingInitialization;
  });

  test('account change mid-hold sends the held frames to the still-open socket before teardown', () async {
    await boot(livePreview: preview());
    world.deviceConnection!.emitAudio(value: 1);
    world.deviceConnection!.emitAudio(value: 2);
    await world.settle();
    final socket = world.socket!;
    expect(socket.sentBinary, isEmpty);
    world.controller.clearUserData();
    expect(socket.sentBinary, [List.filled(80, 1), List.filled(80, 2)],
        reason: 'the WAL in-memory tail does not survive an account change on main');
  });

  test('FriendPendant (no BleDeviceSource, no batch, no safety WAL) routes exactly as main', () async {
    // Pin: main 86fcbcce500 capture_controller.dart:2341-2344 creates a
    // BleDeviceSource only for Omi/OpenGlass, :2089 batch needs that source,
    // :2132-2134 the safety WAL needs Omi/OpenGlass + Opus, :2148-2165 sends
    // the raw packet when a socket is connected. #23617 never declares
    // local_preview here and its router sends such a frame unchanged.
    await boot(livePreview: preview(), type: DeviceType.friendPendant);
    expect(world.localPreviewRequests, everyElement(false));
    final packet = [0, 0, 0, ...List.filled(80, 6)];
    world.deviceConnection!.emitRawAudio(packet);
    await world.settle();
    final sent = world.socket!.sentBinary;
    expect(sent, hasLength(1));
    expect(world.wal.syncs.phone.testFrames, isEmpty, reason: 'no safety WAL for this device on main either');
    expect(published, isEmpty, reason: 'no batch journal');
    // No socket: as on main, nothing holds the frame (no journal, no WAL).
    world.socket!.emitClose(1006);
    await world.settle();
    world.deviceConnection!.emitRawAudio(packet);
    await world.settle();
    expect(world.wal.syncs.phone.testFrames, isEmpty);
    expect(sent, hasLength(1));
    // No source: the whole packet, header included, exactly as main sends it.
    expect(sent.single, packet);
  });

  test('a server without local_preview keeps today: visible frames stream, no preview', () async {
    final live = preview();
    await boot(livePreview: live);
    world.socket!.emitServerMessage(_batchOnly);
    await lane.pendingInitialization;
    await world.settle();
    expect(world.controller.localPreviewAdmitted, false);
    expect(live.phase, LivePreviewPhase.inactive);
    state.capturePageOpened();
    world.deviceConnection!.emitAudio(value: 4);
    await world.settle();
    expect(world.socket!.sentBinary.single, List.filled(80, 4));
    expect(engine.startedLanguages, isEmpty);
  });

  test('kill switch or no preview engine on this platform: local_preview is never declared', () async {
    await boot(livePreview: preview(allowed: false));
    expect(world.localPreviewRequests.last, false);
    await world.dispose();
    await boot();
    expect(world.localPreviewRequests.last, false);
    world.socket!.emitServerMessage(_admitted);
    await world.settle();
    expect(world.controller.localPreviewAdmitted, false, reason: 'a grant to a socket that did not ask is ignored');
  });

  group('the Omi connects before the recording index has loaded', () {
    final omi = BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40);

    Future<void> connect() async {
      await boot(livePreview: preview(), connect: false, journal: false);
      await world.controller.streamDeviceRecording(device: omi);
      await world.settle();
    }

    test('sound is kept from the start, and the first socket asks for local preview', () async {
      await connect();
      expect(world.localPreviewRequests, isEmpty);
      world.deviceConnection!.emitAudio(value: 1);
      await world.settle();
      expect(world.wal.syncs.phone.testFrames, isNotEmpty);
      world.controller.installMobileStandardBatch(lane);
      await world.elapse(const Duration(seconds: 21));
      expect(world.localPreviewRequests, [true]);
      expect(telemetry.whereType<LivePreviewNotRequested>(), isEmpty);
    });

    test('a journal that never comes delays the socket, not for good', () async {
      await connect();
      await world.elapse(const Duration(seconds: 30));
      expect(world.localPreviewRequests, [false]);
      expect(telemetry.whereType<LivePreviewNotRequested>().single.properties['reason'], 'no_journal');
    });
  });

  test('audio taps are multicast: onboarding keeps its slot and listeners get the same packet', () async {
    await boot();
    final onboarding = <List<int>>[];
    final extra = <List<int>>[];
    void listener(List<int> packet) => extra.add(packet);
    world.controller.deviceAudioTap = onboarding.add;
    world.controller.addDeviceAudioListener(listener);
    world.deviceConnection!.emitAudio(value: 3, payloadLength: 4);
    await world.settle();
    expect(onboarding.single, [0, 0, 0, 3, 3, 3, 3]);
    expect(extra.single, [0, 0, 0, 3, 3, 3, 3]);
    world.controller.removeDeviceAudioListener(listener);
    world.controller.deviceAudioTap = null;
    world.deviceConnection!.emitAudio(value: 2, payloadLength: 4);
    await world.settle();
    expect(onboarding.length, 1);
    expect(extra.length, 1);
  });
}
