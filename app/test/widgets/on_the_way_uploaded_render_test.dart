import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';

import '../helpers/render_shells.dart';

/// On the Way while uploaded recordings wait for an answer: the phone knows they were uploaded, not
/// that anything is transcribing them. `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the PNGs.
final _now = DateTime(2026, 11, 28, 9);

class _FakeSync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _FakeSync(this.wals);

  final List<Wal> wals;

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  bool get isRateLimited => false;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => [...wals]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Connectivity extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Wal _wal(DateTime start, int seconds, WalStatus status) => Wal(
      timerStart: start.millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: status,
      uploadedAt: status == WalStatus.uploaded ? _now.millisecondsSinceEpoch ~/ 1000 : 0,
      storage: WalStorage.disk,
      device: 'omi',
    );

void main() {
  setUpAll(loadFonts);

  for (final brightness in Brightness.values) {
    testWidgets('an uploaded day reads Uploaded, not Transcribing (${brightness.name})', (tester) async {
      final sync = _FakeSync([
        _wal(DateTime(2026, 11, 28, 8), 12 * 60, WalStatus.miss)..isSyncing = true,
        _wal(DateTime(2026, 11, 27, 15, 10), 3 * 3600, WalStatus.uploaded),
        _wal(DateTime(2026, 11, 26, 9, 30), 5 * 3600, WalStatus.uploaded),
        _wal(DateTime(2026, 11, 25, 9), 40 * 60, WalStatus.miss),
        _wal(DateTime(2026, 11, 24, 9), 2 * 3600, WalStatus.miss),
      ]);
      await pumpRenderApp(
        tester,
        OnTheWayPage(multiFileSync: true, clock: () => _now),
        brightness: brightness,
        includeDefaultProviders: false,
        providers: [
          ChangeNotifierProvider<SyncProvider>.value(value: sync),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
        ],
      );
      await captureRenderFrame(tester, 'on-the-way-uploaded-${brightness.name}');

      expect(find.text('Uploaded'), findsNWidgets(2));
      expect(find.text('Transcribing'), findsNothing);
      for (final status in ['Uploading', 'Queued', 'Next']) {
        expect(find.text(status), findsOneWidget);
      }
    });
  }
}
