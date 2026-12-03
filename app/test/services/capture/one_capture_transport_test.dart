// Reliability experiment one_capture_transport_v2: pendant audio is not sent on a listening connection
// the server only keeps for batch. Each case runs the production CaptureController, phone-file
// journal and safety copy over a scripted pendant and socket.
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_telemetry.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/reliability_experiments.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/live_preview_fakes.dart';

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

const _experiment = 'one_capture_transport_v2';
// The experiment acts only together with this one (End must be able to close a conversation fed by files).
const _endExperiment = 'end_open_conversation';

String _status(String status, {bool grant = false, bool preview = false, bool? batchOnly}) =>
    '{"type":"service_status",'
    '"status":"$status","mobile_standard_batch":$grant'
    '${preview ? ',"local_preview":true' : ''}${batchOnly == null ? '' : ',"server_batch_only":$batchOnly'}}';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final state = ListenClientState.instance;
  late Directory directory;
  late MobileBatchBuffer buffer;
  late MobileStandardBatch lane;
  late List<Wal> published;
  late FakeLivePreviewEngine engine;
  late CaptureReplayWorld world;

  LivePreviewController preview() => LivePreviewController(
        engine: engine,
        telemetry: LivePreviewTelemetry(emit: (_) {}),
        platform: LivePreviewPlatform.ios,
        osMajor: 26,
        decodeOpus: (opus) => Int16List(opus.length * 4),
        requestAllowed: () async => true,
        feedChunkBytes: 640,
      );

  /// [withPreview] false is a phone that never asks for the on-phone preview (Android today).
  /// [autoSync] false is a phone whose owner turned Auto-Sync off: it uploads nothing by itself.
  Future<void> boot({bool withPreview = true, bool autoSync = true}) async {
    world = await CaptureReplayWorld.boot(
        tempDir: directory,
        pendantCodec: BleAudioCodec.opus,
        initialPrefs: {'uid': 'owner', if (!autoSync) 'autoSyncOfflineRecordings': false});
    world.deviceConnection = ScriptedDeviceConnection();
    world.controller.installMobileStandardBatch(lane);
    if (withPreview) world.controller.installLivePreview(preview());
    await world.controller
        .streamDeviceRecording(device: BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40));
    await world.settle();
  }

  Future<void> server(String message) async {
    world.socket!.emitServerMessage(message);
    await lane.pendingInitialization;
    await world.settle();
  }

  Future<void> packet(int value) async {
    world.deviceConnection!.emitAudio(value: value);
    await world.settle();
    await lane.pendingInference;
  }

  List<int> onSocket() => [for (final frame in world.socket!.sentBinary) frame.first];
  List<int> inSafetyCopy() => [for (final frame in world.wal.syncs.phone.testFrames) frame.payload.first];

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('one_capture_transport_');
    published = [];
    state.resetForTest();
    buffer = MobileBatchBuffer(directory: directory, publish: (wal) async => published.add(wal));
    lane = MobileStandardBatch(
        buffer: buffer,
        loadVad: () async => _Vad(),
        freeDiskBytes: () async => 1 << 40,
        visibility: state,
        ownerUid: () => 'owner',
        now: DateTime.now);
    engine = FakeLivePreviewEngine();
    _Vad.fail = false;
    ReliabilityExperiments.overrideForTesting({_experiment, _endExperiment});
  });

  tearDown(() async {
    ReliabilityExperiments.overrideForTesting(null);
    await world.dispose();
    await lane.close();
    state.resetForTest();
    await directory.delete(recursive: true);
  });

  test('Standard grant: keep batch frames in the journal across open and close, then stream on live renewal', () async {
    await boot(withPreview: false);
    await server(_status('ready', grant: true, batchOnly: true));
    buffer.maxFileSeconds = 15;
    await packet(1);
    state.capturePageOpened();
    await packet(2);
    state.capturePageClosed();
    await packet(3);
    // An older server can keep granting Standard on a connection which now transcribes live.
    await server(_status('mobile_batch_admission', grant: true, batchOnly: false));
    await packet(4);
    state.capturePageOpened();
    await packet(5);
    await server(_status('mobile_batch_admission', grant: true));
    await packet(6);
    await server(_status('mobile_batch_admission', grant: true, batchOnly: true));
    await packet(7);
    buffer.seal();
    await buffer.pending;
    expect(onSocket(), [4, 5, 6]);
    expect(inSafetyCopy(), [4, 5, 6]);
    expect(published.fold<int>(0, (count, wal) => count + wal.totalFrames), 4);
  });

  test('Standard grant without both rollout flags keeps legacy visibility routing', () async {
    ReliabilityExperiments.overrideForTesting({_experiment});
    await boot(withPreview: false);
    await server(_status('ready', grant: true, batchOnly: true));
    await packet(1);
    state.capturePageOpened();
    await packet(2);
    buffer.seal();
    await buffer.pending;
    expect(onSocket(), [2]);
    expect(inSafetyCopy(), [2]);
    expect(published.single.totalFrames, 1);
  });

  test('live ready overrides a stale preview grant and releases held audio', () async {
    await boot();
    await packet(1);
    await server(_status('ready', grant: true, preview: true));
    expect(world.controller.allowsLiveWordsOverlay, isFalse);
    expect(world.controller.localPreviewAdmitted, isFalse);
    await packet(2);
    expect(onSocket(), [1, 2]);
    expect(inSafetyCopy(), [1, 2]);
    expect(published, isEmpty);
  });

  test('batch-only connection: a packet the journal takes is a phone file and nothing is sent', () async {
    await boot();
    await server(_status('ready', grant: true, preview: true, batchOnly: true));
    expect(world.controller.withholdsSocketAudioForTesting, isTrue);
    await packet(7);
    await packet(8);
    expect(onSocket(), isEmpty);
    expect(inSafetyCopy(), isEmpty, reason: 'one copy per packet: the phone file');
    buffer.seal();
    await buffer.pending;
    expect(published, hasLength(1));
  });

  test('batch-only connection: a packet the journal declines stays in the safety copy and is not sent', () async {
    await boot();
    await server(_status('ready', grant: true, preview: true, batchOnly: true));
    _Vad.fail = true;
    await packet(10); // The journal took this one; its model then failed and switched the route off.
    await packet(9);
    await packet(11);
    expect(onSocket(), isEmpty);
    expect(inSafetyCopy(), [9, 11]);
  });

  test('off: the same declined packets are also sent on the connection', () async {
    ReliabilityExperiments.overrideForTesting(const {});
    await boot();
    await server(_status('ready', grant: true, preview: true, batchOnly: true));
    expect(world.controller.withholdsSocketAudioForTesting, isFalse);
    _Vad.fail = true;
    await packet(10);
    await packet(9);
    await packet(11);
    expect(onSocket(), [9, 11]);
    expect(inSafetyCopy(), [9, 11]);
  });

  test('without end_open_conversation for the account the experiment does nothing', () async {
    ReliabilityExperiments.overrideForTesting({_experiment});
    await boot(withPreview: false);
    await packet(1);
    expect(onSocket(), [1], reason: 'not held: sent from the first packet, as today');
    await server(_status('ready', batchOnly: true));
    expect(world.controller.withholdsSocketAudioForTesting, isFalse);
    await packet(2);
    expect(onSocket(), [1, 2]);
    expect(inSafetyCopy(), [1, 2]);
  });

  // A phone with Auto-Sync off uploads nothing by itself, so the upload cannot be its one transport:
  // the connection is, exactly as with the experiment off.
  group('Auto-Sync off', () {
    test('every packet is sent on a batch-only connection, from the first one', () async {
      await boot(withPreview: false, autoSync: false);
      await packet(1);
      expect(onSocket(), [1], reason: 'not held: sent from the first packet, as today');
      await server(_status('ready', batchOnly: true));
      expect(world.controller.withholdsSocketAudioForTesting, isFalse);
      await packet(2);
      expect(onSocket(), [1, 2]);
      expect(inSafetyCopy(), [1, 2]);
    });

    test('a granted preview changes nothing: no phone file, every packet sent', () async {
      await boot(autoSync: false);
      expect(world.localPreviewRequests.last, false, reason: 'the phone does not ask with Auto-Sync off');
      await server(_status('ready', grant: true, preview: true, batchOnly: true));
      expect(world.controller.allowsLiveWordsOverlay, isTrue);
      await packet(1);
      await packet(2);
      expect(onSocket(), [1, 2]);
      expect(inSafetyCopy(), [1, 2]);
      buffer.seal();
      await buffer.pending;
      expect(published, isEmpty);
    });

    test('turned off and on during a connection: sending follows the setting from the next packet', () async {
      await boot(withPreview: false);
      await server(_status('ready', batchOnly: true));
      await packet(1);
      expect(onSocket(), isEmpty);
      SharedPreferencesUtil().autoSyncOfflineRecordings = false;
      expect(world.controller.withholdsSocketAudioForTesting, isFalse);
      await packet(2);
      await packet(3);
      expect(onSocket(), [2, 3]);
      SharedPreferencesUtil().autoSyncOfflineRecordings = true;
      await packet(4);
      expect(onSocket(), [2, 3]);
      expect(inSafetyCopy(), [1, 2, 3, 4]);
    });

    // The other half of the same switch: with a transcription service of the owner's choice the upload
    // queue does not run either, whatever Auto-Sync says.
    test('a custom transcription service chosen during a connection: every later packet is sent', () async {
      await boot(withPreview: false);
      await server(_status('ready', batchOnly: true));
      await packet(1);
      expect(onSocket(), isEmpty);
      await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.deepgram));
      expect(SharedPreferencesUtil().autoSyncOfflineRecordings, isTrue);
      expect(SharedPreferencesUtil().uploadsHeldAudioUnasked, isFalse);
      expect(world.controller.withholdsSocketAudioForTesting, isFalse);
      await packet(2);
      expect(onSocket(), [2]);
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      await packet(3);
      expect(onSocket(), [2]);
      expect(inSafetyCopy(), [1, 2, 3]);
    });
  });

  test('a phone that never asks for the preview is held until the first answer, then sends nothing', () async {
    await boot(withPreview: false);
    expect(world.localPreviewRequests.last, false);
    await packet(1);
    await packet(2);
    expect(onSocket(), isEmpty, reason: 'held: the mode of this connection is not known yet');
    expect(inSafetyCopy(), [1, 2]);
    // No grant at all: every packet falls to the safety copy.
    await server(_status('ready', batchOnly: true));
    await packet(3);
    expect(onSocket(), isEmpty);
    expect(inSafetyCopy(), [1, 2, 3]);
  });

  test('off: a phone that never asks for the preview streams from the first packet', () async {
    ReliabilityExperiments.overrideForTesting(const {});
    await boot(withPreview: false);
    await packet(1);
    expect(onSocket(), [1]);
  });

  test('live connection: held packets go out in order at the first answer, then every packet as today', () async {
    await boot(withPreview: false);
    await packet(1);
    await packet(2);
    expect(onSocket(), isEmpty);
    await server(_status('ready'));
    expect(world.controller.withholdsSocketAudioForTesting, isFalse);
    expect(onSocket(), [1, 2]);
    await packet(3);
    expect(onSocket(), [1, 2, 3]);
    expect(inSafetyCopy(), [1, 2, 3], reason: 'a live connection keeps its safety copy');
  });

  test('live connection that asked for the preview and was refused streams as today', () async {
    await boot();
    await packet(1);
    expect(onSocket(), isEmpty);
    await server(_status('ready'));
    expect(onSocket(), [1]);
    await packet(2);
    expect(onSocket(), [1, 2]);
  });

  test('no first answer within the hold: the held packets are sent, as for an unanswered preview request', () async {
    await boot(withPreview: false);
    await packet(1);
    await world.elapse(const Duration(seconds: 11));
    await packet(2);
    expect(onSocket(), [1, 2]);
  });

  test('a renewal can turn sending back on and off', () async {
    await boot(withPreview: false);
    await server(_status('ready', batchOnly: true));
    await packet(1);
    expect(onSocket(), isEmpty);
    await server(_status('mobile_batch_admission', batchOnly: false));
    await packet(2);
    expect(onSocket(), [2]);
    // A renewal from a server without the experiment says nothing about the mode and changes nothing.
    await server(_status('mobile_batch_admission'));
    await packet(3);
    expect(onSocket(), [2, 3]);
    await server(_status('mobile_batch_admission', batchOnly: true));
    await packet(4);
    expect(onSocket(), [2, 3]);
    expect(inSafetyCopy(), [1, 2, 3, 4]);
  });

  test('a new connection starts unknown: nothing carries over from the batch-only one before it', () async {
    await boot(withPreview: false);
    await server(_status('ready', batchOnly: true));
    final first = world.socket!;
    first.emitClose(1006);
    await world.settle();
    expect(world.controller.withholdsSocketAudioForTesting, isFalse);
    await world.elapse(const Duration(seconds: 16));
    expect(world.socket, isNot(same(first)));
    await packet(5);
    expect(onSocket(), isEmpty, reason: 'held until this connection answers');
    await server(_status('ready'));
    expect(onSocket(), [5]);
  });

  test('capture end hands copies the safety copy may hold only in memory to the open connection', () async {
    // Custody before the rule: these two packets were kept off the batch-only connection, and the safety
    // copy has not written them yet. An account change would discard that unwritten tail.
    await boot();
    await packet(1);
    await packet(2);
    await server(_status('ready', grant: true, preview: true, batchOnly: true));
    expect(onSocket(), isEmpty);
    world.controller.updateRecordingState(RecordingState.stop);
    expect(onSocket(), [1, 2]);
  });

  group('safety copies of a batch-only stretch', () {
    ServerConversation saved(String id, DateTime origin) => ServerConversation(
          id: id,
          createdAt: origin,
          startedAt: origin,
          structured: Structured('fixture', 'fixture'),
          transcriptSegments: [
            TranscriptSegment(
                id: '$id-words',
                text: 'synthetic words',
                speaker: 'SPEAKER_00',
                isUser: false,
                personId: null,
                start: 0,
                end: 140,
                translations: [])
          ],
        );

    Future<void> pendantSeconds(int seconds) async {
      for (var s = 0; s < seconds; s++) {
        for (var i = 0; i < 100; i++) {
          world.deviceConnection!.emitAudio();
        }
        await world.elapse(const Duration(seconds: 1));
      }
    }

    /// The server closes the conversation that started at [origin]; returns the safety copies after.
    Future<List<Wal>> close(String row, DateTime origin) async {
      world.controller.onMessageEventReceived(ConversationProcessingStartedEvent(memory: saved(row, origin)));
      for (var i = 0; i < 60; i++) {
        await world.settle();
        await Future<void>.delayed(const Duration(milliseconds: 15));
      }
      final copies = await world.wal.syncs.phone.getAllWals();
      expect(copies, isNotEmpty);
      return copies;
    }

    /// 140 s of pendant audio on one connection, [midWindow] after the first 70 s, then the close.
    Future<List<Wal>> copiesAfterClose(
        {required bool batchOnly, bool autoSync = true, Future<void> Function()? midWindow}) async {
      await boot(withPreview: false, autoSync: autoSync);
      await server(_status('ready', batchOnly: batchOnly));
      final origin = world.clock.now();
      await pendantSeconds(70);
      await midWindow?.call();
      await pendantSeconds(70);
      return close('row-1', origin);
    }

    test('are not tagged with the server recording row, so they upload as ordinary files', () async {
      final copies = await copiesAfterClose(batchOnly: true);
      expect(world.socket!.sentBinary, isEmpty);
      expect(copies.where((wal) => wal.conversationId != null), isEmpty);
    });

    test('Auto-Sync off on a batch-only connection: sent and tagged as today', () async {
      final copies = await copiesAfterClose(batchOnly: true, autoSync: false);
      expect(world.socket!.sentBinary, isNotEmpty);
      expect(copies.where((wal) => wal.conversationId == 'row-1'), isNotEmpty);
    });

    test('Auto-Sync turned off mid-window: the window had audio the row never got, so no copy is tagged', () async {
      final copies = await copiesAfterClose(
          batchOnly: true, midWindow: () async => SharedPreferencesUtil().autoSyncOfflineRecordings = false);
      expect(world.socket!.sentBinary, isNotEmpty, reason: 'the second half was sent');
      expect(copies.where((wal) => wal.conversationId != null), isEmpty);
    });

    test('live connection: tagged as today', () async {
      final copies = await copiesAfterClose(batchOnly: false);
      expect(world.socket!.sentBinary, isNotEmpty);
      expect(copies.where((wal) => wal.conversationId == 'row-1'), isNotEmpty);
    });

    // The mode can change on a renewal inside one conversation window. Whichever way it turns, the
    // window had audio the recording row never got, so none of its copies is tagged; and none is a
    // "sent" copy (pendant audio is never marked so), so every one stays an ordinary pending upload.
    for (final (name, first, second) in [
      ('live, then batch-only', false, true),
      ('batch-only, then live', true, false),
    ]) {
      test('a renewal changes the mode mid-window ($name): no copy is tagged and every copy still uploads', () async {
        final copies = await copiesAfterClose(
            batchOnly: first, midWindow: () => server(_status('mobile_batch_admission', batchOnly: second)));
        expect(world.socket!.sentBinary, isNotEmpty, reason: 'the live half was sent');
        expect(copies.where((wal) => wal.conversationId != null), isEmpty);
        expect(copies.where((wal) => wal.status != WalStatus.miss), isEmpty);
      });
    }

    test('the next window on a connection that turned live is tagged again', () async {
      await copiesAfterClose(batchOnly: true, midWindow: () => server(_status('mobile_batch_admission')));
      await server(_status('mobile_batch_admission', batchOnly: false));
      final origin = world.clock.now();
      await pendantSeconds(140);
      final copies = await close('row-2', origin);
      expect(copies.where((wal) => wal.conversationId == 'row-1'), isEmpty);
      expect(copies.where((wal) => wal.conversationId == 'row-2'), isNotEmpty);
    });

    test('packets held for the first answer and then kept as copies by a grant are not tagged either', () async {
      await boot();
      final origin = world.clock.now();
      await packet(1);
      await packet(2);
      await server(_status('ready', grant: true, preview: true, batchOnly: true));
      expect(onSocket(), isEmpty);
      expect(inSafetyCopy(), [1, 2]);
      // Later packets go to the journal as phone files: the two held ones are the only safety copy.
      await packet(3);
      expect(inSafetyCopy(), [1, 2]);
      await world.elapse(const Duration(seconds: 140));
      final copies = await close('row-1', origin);
      expect(world.socket!.sentBinary, isEmpty);
      expect(copies.where((wal) => wal.conversationId != null), isEmpty);
    });
  });
}
