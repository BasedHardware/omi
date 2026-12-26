import 'dart:async';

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
import 'package:omi/utils/audio_player_utils.dart' show AudioExportNoSpace;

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
  bool get unavailable => false;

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

  /// What the next Save All reports: files built of the total before [gate] completes, a partial
  /// export's counts once its share sheet closes, or an error such as no space. [unmatched] files
  /// no record matches to the account are confirmed first; [confirmed] keeps each answer.
  ({int done, int total})? progress;
  int unmatched = 0;
  final confirmed = <bool>[];
  ({int saved, int skipped})? partial;
  Object? error;
  Completer<void>? gate;

  @override
  Future<({ShareResultStatus status, int saved, int skipped})> saveAllAudio(List<LocalRecording> recordings,
      {required Future<bool> Function(int count) confirmUnmatched,
      void Function(int done, int total)? onProgress}) async {
    exports.add(recordings);
    if (error case final error?) throw error;
    if (unmatched > 0) {
      confirmed.add(await confirmUnmatched(unmatched));
      if (!confirmed.last) return (status: ShareResultStatus.dismissed, saved: 0, skipped: 0);
    }
    if (progress case (:final done, :final total)) onProgress?.call(done, total);
    await gate?.future;
    if (partial case (:final saved, :final skipped)) {
      return (status: ShareResultStatus.success, saved: saved, skipped: skipped);
    }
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

  // The three states the 2026-12-13 device check asked for, on the light Activity log it used.
  Future<_Recordings> pumpDownloadAll(WidgetTester tester, void Function(_Recordings) arrange) async {
    final recordings = _Recordings([], ownerUnknownOnDisk: true)..gate = Completer<void>();
    arrange(recordings);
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
      brightness: Brightness.light,
      providers: [ChangeNotifierProvider<LocalRecordingsProvider>.value(value: recordings)],
      includeDefaultProviders: false,
    );
    await tester.tap(find.byKey(const Key('activity_save_all')));
    await settleRenderFrames(tester);
    return recordings;
  }

  Future<void> finish(WidgetTester tester, _Recordings recordings) async {
    if (!recordings.gate!.isCompleted) recordings.gate!.complete();
    await tester.pump(const Duration(seconds: 10));
    await settleRenderFrames(tester);
  }

  testWidgets('Download all counts the files it prepares in its button', (tester) async {
    final recordings = await pumpDownloadAll(tester, (r) => r.progress = (done: 1234, total: 8716));
    expect(find.text('Preparing 1,234 of 8,716'), findsOneWidget);
    expect(find.byType(OmiSpinner), findsNothing, reason: 'the count shows, not a spinner over it');
    await captureRenderFrame(tester, '002-mobile-ios-activity-download-all-preparing');
    await finish(tester, recordings);
    expect(find.text('Download all'), findsOneWidget);
  });

  testWidgets('a partial Download all says how many files were saved once the share sheet closes', (tester) async {
    const partial = "Saved 774 of 775 files. 1 couldn't be read.";
    final recordings = await pumpDownloadAll(
        tester,
        (r) => r
          ..progress = (done: 775, total: 775)
          ..partial = (saved: 774, skipped: 1));
    expect(find.text(partial), findsNothing, reason: 'the share sheet would cover it');
    recordings.gate!.complete();
    await tester.pump(const Duration(seconds: 1));
    await settleRenderFrames(tester);
    expect(find.text(partial), findsOneWidget);
    expect(find.text("Couldn't save the audio."), findsNothing);
    expect(find.text('Download all'), findsOneWidget);
    await captureRenderFrame(tester, '003-mobile-ios-activity-download-all-partial');
    await finish(tester, recordings);
  });

  testWidgets('Download all stops before copying when the phone lacks space, and says how much it needs',
      (tester) async {
    final recordings =
        await pumpDownloadAll(tester, (r) => r.error = const AudioExportNoSpace(14 * 1024 * 1024 * 1024 + 1));
    expect(find.text('Not enough free space. Saving this audio needs about 15 GB free.'), findsOneWidget);
    await captureRenderFrame(tester, '004-mobile-ios-activity-download-all-no-space');
    await finish(tester, recordings);
  });

  for (final answer in ['Cancel', 'Continue']) {
    testWidgets('Download all asks once before saving recordings not matched to the account: $answer', (tester) async {
      final recordings = await pumpDownloadAll(tester, (r) => r.unmatched = 775);
      expect(find.text("775 recordings can't be matched to your account"), findsOneWidget);
      expect(find.text('They may come from another account used on this phone.'), findsOneWidget);
      if (answer == 'Cancel') await captureRenderFrame(tester, '005-mobile-ios-activity-download-all-unmatched');
      await tester.tap(find.text(answer));
      await settleRenderFrames(tester);
      expect(recordings.confirmed, [answer == 'Continue']);
      expect(find.text("775 recordings can't be matched to your account"), findsNothing);
      await finish(tester, recordings);
      expect(find.text('Download all'), findsOneWidget);
      expect(find.text("Couldn't save the audio."), findsNothing, reason: 'neither answer is a failure');
    });
  }
}
