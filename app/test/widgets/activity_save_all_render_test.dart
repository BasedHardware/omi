import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart' show ShareResultStatus;

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/activity/on_this_phone_section.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/render_shells.dart';

class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  _Recordings(this.recordings, {this.ownerUnknownOnDisk = false});

  @override
  final List<LocalRecording> recordings;

  final bool ownerUnknownOnDisk;
  final exports = <List<LocalRecording>>[];

  @override
  bool hasOwnerUnknownAudio = false;

  @override
  Future<void> refresh() async {}

  @override
  Future<void> refreshExportAvailability() async {
    hasOwnerUnknownAudio = ownerUnknownOnDisk;
    notifyListeners();
  }

  @override
  bool isPlaying(LocalRecording recording) => false;

  @override
  bool canPlay(LocalRecording r) => true;

  @override
  Future<({ShareResultStatus status, int saved, int skipped})> saveAllAudio(List<LocalRecording> recordings,
      {void Function(int skipped)? onPartial}) async {
    exports.add(recordings);
    return (status: ShareResultStatus.dismissed, saved: recordings.length + (ownerUnknownOnDisk ? 1 : 0), skipped: 0);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

LocalRecording _rec(String id, int daysAgo) => LocalRecording(
      fileName: id,
      filePath: '/tmp/$id.bin',
      timerStart: DateTime(2026, 12, 10, 9).subtract(Duration(days: daysAgo)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      frameSize: 160,
      sizeBytes: 4096,
      seconds: 1800,
      state: LocalRecordingState.failed,
      retryCanHelp: true,
    );

/// Activity's On this phone with only recordings too old to transcribe: the header offers Save All,
/// the phone's one audio export (SCA-8066). With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes
/// the PR evidence PNG.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    Env.init(HomeFixtureEnv());
    await loadFonts();
  });

  testWidgets('On this phone with only too-old recordings offers Save All', (tester) async {
    await pumpRenderApp(
      tester,
      ChangeNotifierProvider<LocalRecordingsProvider>.value(
        value: _Recordings([_rec('a', 62), _rec('b', 75), _rec('c', 90)]),
        child: Builder(
          builder: (context) => Scaffold(
            backgroundColor: OmiColors.surface0,
            body: SafeArea(child: ListView(children: const [OnThisPhoneSection()])),
          ),
        ),
      ),
      includeDefaultProviders: false,
    );
    expect(find.byKey(const Key('activity_save_all')), findsOneWidget);
    await captureRenderFrame(tester, '001-mobile-ios-activity-save-all');
  });

  testWidgets('Activity offers Download all with owner_unknown audio and no held rows', (tester) async {
    final recordings = _Recordings([], ownerUnknownOnDisk: true);
    final store = PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
    );
    addTearDown(recordings.dispose);
    addTearDown(store.dispose);
    await pumpRenderApp(
      tester,
      ActivityLogPage(
        pendingWork: store,
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
        probeDreamReport: () async => false,
      ),
      providers: [ChangeNotifierProvider<LocalRecordingsProvider>.value(value: recordings)],
      includeDefaultProviders: false,
    );

    expect(find.byKey(const Key('activity_log_history_empty')), findsNothing);
    expect(find.text('ON THIS PHONE'), findsOneWidget);
    expect(find.textContaining('recordings, kept only on this phone'), findsNothing);
    expect(find.byKey(const Key('activity_transcribe_all')), findsNothing);
    expect(find.text('Download all'), findsOneWidget);
    await captureRenderFrame(tester, '001-mobile-ios-activity-owner-unknown');
    await tester.tap(find.byKey(const Key('activity_save_all')));
    await settleRenderFrames(tester);
    expect(recordings.exports.single, isEmpty);
  });
}
