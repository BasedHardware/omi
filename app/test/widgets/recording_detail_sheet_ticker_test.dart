import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/conversations/recording_detail/recording_detail_sheet.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/waveform_painter.dart';

// SCA-9445: the playback sheet's 5 Hz position tick ran for as long as the sheet stayed mounted, playing
// or not, including behind a locked screen. It now runs only while that recording plays in front.

const _recording = LocalRecording(
  fileName: 'audio_phone_opus_1790730000.bin',
  filePath: '/tmp/audio_phone_opus_1790730000.bin',
  timerStart: 1790730000,
  codec: BleAudioCodec.opus,
  frameSize: 160,
  sizeBytes: 4096,
  seconds: 60,
  state: LocalRecordingState.pending,
);

class _Recordings extends LocalRecordingsProvider {
  _Recordings() : super(initialize: false);
  bool playing = false;
  int builds = 0;

  @override
  LocalRecording? getById(String id) {
    builds++;
    return null;
  }

  @override
  bool isPlaying(LocalRecording r) => playing;
  @override
  bool canPlay(LocalRecording r) => true;
  Duration position = Duration.zero;
  final seeks = <Duration>[];
  Completer<void>? seeking;
  void tick(Duration value) {
    position = value;
    notifyListeners();
  }

  @override
  Duration get currentPosition => position;
  @override
  Duration get totalDuration => Duration.zero;
  @override
  double get playbackProgress => position.inMilliseconds / 60000;
  @override
  Future<void> seekTo(Duration position) async {
    seeks.add(position);
    await seeking?.future;
    tick(position);
  }

  @override
  Future<List<double>?> getWaveform(LocalRecording r) async => null;
  @override
  Future<void> togglePlayback(LocalRecording r) async {
    playing = !playing;
    notifyListeners();
  }
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('the 5 Hz tick runs only while this recording plays with the app in front', (tester) async {
    final recordings = _Recordings();
    addTearDown(recordings.dispose);
    await tester.pumpWidget(ChangeNotifierProvider<LocalRecordingsProvider>.value(
      value: recordings,
      child: MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () => showRecordingDetailSheet(context, _recording),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    final sheet = find.byWidgetPredicate((w) => w.runtimeType.toString() == '_RecordingDetailSheet');
    expect(sheet, findsOneWidget);
    bool ticking() => (tester.state(sheet) as dynamic).tickerActive as bool;

    var builds = recordings.builds;
    await tester.pump(const Duration(seconds: 10));
    expect(ticking(), isFalse, reason: 'idle: no timer at all');
    expect(recordings.builds, builds);

    await recordings.togglePlayback(_recording);
    await tester.pump();
    expect(ticking(), isTrue);
    builds = recordings.builds;
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 200));
    }
    expect(recordings.builds, greaterThanOrEqualTo(builds + 5), reason: 'the position follows playback');

    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    expect(ticking(), isFalse, reason: 'hidden: no callbacks even while audio plays');
    builds = recordings.builds;
    for (var i = 0; i < 50; i++) {
      await tester.pump(const Duration(milliseconds: 200));
    }
    await tester.pump(const Duration(minutes: 10));
    expect(recordings.builds, builds);

    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    expect(ticking(), isTrue);

    await recordings.togglePlayback(_recording);
    await tester.pump();
    expect(ticking(), isFalse, reason: 'stopped: the tick stops with it');

    Navigator.of(tester.element(sheet)).pop();
    await tester.pumpAndSettle();
  });

  testWidgets('dragging the waveform follows the finger and seeks once, on release', (tester) async {
    final recordings = _Recordings()
      ..playing = true
      ..seeking = Completer<void>();
    addTearDown(recordings.dispose);
    await tester.pumpWidget(ChangeNotifierProvider<LocalRecordingsProvider>.value(
      value: recordings,
      child: MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(onPressed: () => showRecordingDetailSheet(context, _recording), child: const Text('open')),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    final wave = find.byWidgetPredicate((w) => w is CustomPaint && w.painter is WaveformPainter);
    double playhead() => (tester.widget<CustomPaint>(wave).painter! as WaveformPainter).playbackProgress;
    final box = tester.getRect(wave);

    final finger = await tester.startGesture(box.centerLeft + const Offset(10, 0));
    await finger.moveBy(const Offset(40, 0));
    await finger.moveTo(box.center);
    recordings.tick(const Duration(seconds: 3)); // the player reports its own position meanwhile
    await tester.pump();
    expect(playhead(), closeTo(0.5, 0.01));
    expect(find.text('0:30'), findsOneWidget);
    expect(recordings.seeks, isEmpty, reason: 'nothing seeks while the finger moves');

    await finger.up();
    recordings.tick(const Duration(seconds: 4)); // the seek has not landed yet
    await tester.pump();
    expect(playhead(), closeTo(0.5, 0.01));
    expect(recordings.seeks, hasLength(1));
    recordings.seeking!.complete();
    await tester.pump();
    recordings.tick(const Duration(seconds: 31));
    await tester.pump();
    expect(find.text('0:31'), findsOneWidget, reason: 'the player leads again');

    await tester.tapAt(box.centerLeft + Offset(box.width / 4, 0));
    await tester.pump();
    expect(recordings.seeks.last.inSeconds, 15);
    recordings.playing = false;
    recordings.tick(Duration.zero);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
