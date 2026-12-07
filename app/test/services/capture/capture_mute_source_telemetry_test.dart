// `Recording Mute Toggled`: one event per mute or unmute that took effect, with the closed
// `source` that asked for it. A muted pendant stays muted until someone unmutes it and muted audio
// is stored nowhere, so every path has to be counted, not only the live bar and the double tap.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/recording_analytics.dart';

void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  late RecordingAnalytics analytics;
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('capture_mute_source_');
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      deviceMuteReader: (_) async => null,
      deviceMuteWriter: (_, __) async {},
    );
    world.deviceConnection = ScriptedDeviceConnection();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });
  tearDown(() async {
    await world.dispose();
    AnalyticsManager.resetForTesting();
    directory.deleteSync(recursive: true);
  });

  Future<List<Map<String, Object>>> toggles() async {
    await world.settle();
    await AnalyticsManager.flushPending(force: true);
    return [
      for (final event in analytics.propertiesOf('Recording Mute Toggled'))
        {'is_muted': event['is_muted']!, 'recording_type': event['recording_type']!, 'source': event['source']!},
    ];
  }

  Map<String, Object> toggled(bool muted, String source) =>
      {'is_muted': muted, 'recording_type': 'device', 'source': source};

  test('the closed source set is the wire contract', () {
    expect(CaptureMuteSource.values.map((source) => source.wireName), [
      'live_bar',
      'live_page',
      'device_settings',
      'quick_action',
      'siri',
      'system_surface',
      'delete_account',
      'pendant_double_tap',
      'pendant_state',
      'other',
    ]);
  });

  for (final source in [
    CaptureMuteSource.liveBar,
    CaptureMuteSource.livePage,
    CaptureMuteSource.deviceSettings,
    CaptureMuteSource.quickAction,
    CaptureMuteSource.siri,
    CaptureMuteSource.deleteAccount,
  ]) {
    test('${source.wireName}: pause and resume each report once with that source', () async {
      await world.controller.pauseCapture(source: source);
      expect(await toggles(), [toggled(true, source.wireName)]);
      await world.controller.resumeCapture(source: source);
      expect(await toggles(), [toggled(true, source.wireName), toggled(false, source.wireName)]);
    });
  }

  test('the device toggle reports too, and a caller that names no source is counted as other', () async {
    await world.controller.pauseDeviceRecording(source: CaptureMuteSource.siri);
    await world.controller.resumeDeviceRecording();
    expect(await toggles(), [toggled(true, 'siri'), toggled(false, 'other')]);
  });

  test('a request that changes nothing reports nothing', () async {
    await world.controller.resumeCapture(source: CaptureMuteSource.livePage);
    await world.controller.pauseCapture(source: CaptureMuteSource.deleteAccount);
    await world.controller.pauseDeviceRecording(source: CaptureMuteSource.deleteAccount);
    expect(await toggles(), [toggled(true, 'delete_account')]);
  });

  test('the pendant double tap reports mute and unmute', () async {
    SharedPreferencesUtil().doubleTapAction = 1;
    world.controller.handleButtonEventForTesting(pendant.id, 2);
    expect(await toggles(), [toggled(true, 'pendant_double_tap')]);
    world.controller.handleButtonEventForTesting(pendant.id, 2);
    expect(await toggles(), [toggled(true, 'pendant_double_tap'), toggled(false, 'pendant_double_tap')]);
  });

  test('the Live Activity and notification controls report as the system surface', () async {
    Future<void> act(String action) => world.controller.performSystemSurfaceAction(
          action,
          recordingId: world.controller.activeRecordingId!,
          conversationRevision: world.controller.systemSurfaceConversationRevision,
        );
    await act('pause');
    expect(await toggles(), [toggled(true, 'system_surface')]);
    await act('resume');
    expect(await toggles(), [toggled(true, 'system_surface'), toggled(false, 'system_surface')]);
  });

  test('a mute read back from the pendant reports only when it changes the phone', () async {
    expect(await world.controller.applyReconnectMute(deviceMuted: false), isFalse);
    expect(await toggles(), isEmpty);
    expect(await world.controller.applyReconnectMute(deviceMuted: true), isTrue);
    expect(await world.controller.applyReconnectMute(deviceMuted: true), isTrue);
    expect(await world.controller.applyReconnectMute(deviceMuted: null), isTrue);
    expect(await toggles(), [toggled(true, 'pendant_state')]);
    expect(await world.controller.applyReconnectMute(deviceMuted: false), isFalse);
    expect(await toggles(), [toggled(true, 'pendant_state'), toggled(false, 'pendant_state')]);
  });

  test('every app caller of the mute API names its source', () {
    final call = RegExp(r'\.(pauseCapture|resumeCapture|pauseDeviceRecording|resumeDeviceRecording)\(([^)]*)\)');
    final unnamed = <String>[];
    for (final file in Directory('lib').listSync(recursive: true).whereType<File>()) {
      if (!file.path.endsWith('.dart')) continue;
      final lines = file.readAsLinesSync();
      for (var i = 0; i < lines.length; i++) {
        for (final match in call.allMatches(lines[i])) {
          if (!match.group(2)!.contains('source:')) unnamed.add('${file.path}:${i + 1}');
        }
      }
    }
    expect(unnamed, isEmpty, reason: 'pass a CaptureMuteSource so the mute is attributed');
  });
}
