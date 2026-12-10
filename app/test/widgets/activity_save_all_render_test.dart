import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart' show ShareResultStatus;

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/activity/on_this_phone_section.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/render_shells.dart';

class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  _Recordings(this.recordings);

  @override
  final List<LocalRecording> recordings;

  @override
  bool isPlaying(LocalRecording recording) => false;

  @override
  bool canPlay(LocalRecording r) => true;

  @override
  Future<({ShareResultStatus status, int saved, int skipped})> saveAllAudio(List<LocalRecording> recordings,
          {void Function(int skipped)? onPartial}) async =>
      (status: ShareResultStatus.success, saved: recordings.length, skipped: 0);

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
  setUpAll(loadFonts);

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
}
