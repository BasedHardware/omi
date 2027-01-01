import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/episodes/live_transcript_view.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/wals/wal.dart';

import '../helpers/render_shells.dart';

/// The live screen's upload pill promises a retry only when one starts by itself.
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the PNGs.
class _Capture extends CaptureProvider {
  _Capture(this.unsyncedSessionWals)
      : super(
          externalActions: const NoopCaptureExternalActions(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );
  @override
  final List<Wal> unsyncedSessionWals;
  @override
  int get inFlightAudioSeconds => 0;
  @override
  ({int pending, int total}) get sessionTranscriptionBacklogCounts => (pending: 0, total: 0);
}

class _Online extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _NoDevice extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Sync extends ChangeNotifier implements SyncProvider {
  _Sync({required bool syncing}) : syncState = SyncState(status: syncing ? SyncStatus.syncing : SyncStatus.idle);
  @override
  final SyncState syncState;
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  final l = AppLocalizationsEn();
  final off = '${l.syncStatusAutoUploadOff} · ${l.audioSavedLocally('1m 20s')}';
  setUpAll(loadFonts);

  for (final (name, autoSync, syncing, retries, expected) in [
    ('auto-sync-off', false, false, 1, off),
    ('auto-sync-on', true, false, 1, l.audioUploadRetrying('1m 20s')),
    ('auto-sync-off-while-syncing', false, true, 1, l.audioUploadRetrying('1m 20s')),
    ('never-tried', false, false, 0, l.audioSavedLocally('1m 20s')),
  ]) {
    testWidgets('live pill, $name', (tester) async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      SharedPreferencesUtil().autoSyncOfflineRecordings = autoSync;
      final capture = _Capture([
        Wal(
          timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - 80,
          codec: BleAudioCodec.opus,
          seconds: 80,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'omi',
          filePath: 'audio.bin',
          retryCount: retries,
        ),
      ]);
      await pumpRenderApp(
        tester,
        const Scaffold(body: SafeArea(child: LiveTranscriptView())),
        includeDefaultProviders: false,
        providers: [
          ChangeNotifierProvider<ConnectivityProvider>(create: (_) => _Online()),
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<DeviceProvider>(create: (_) => _NoDevice()),
          ChangeNotifierProvider<UsageProvider>(create: (_) => UsageProvider()),
          ChangeNotifierProvider<SyncProvider>(create: (_) => _Sync(syncing: syncing)),
        ],
      );
      expect(find.text(expected), findsOneWidget);
      await captureRenderFrame(tester, 'live-pill-$name');
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 5));
      capture.dispose();
    });
  }
}
