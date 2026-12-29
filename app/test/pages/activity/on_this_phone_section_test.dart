// The Activity log's On this phone section (SCA-5226): recordings kept only on this phone are
// listed here, not on Home; Transcribe all sends what can be sent.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart' show ShareResultStatus;

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/activity/on_this_phone_section.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/ui/ui.dart';

class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  _Recordings(this._recordings);

  List<LocalRecording> _recordings;
  final sent = <String>[];
  LocalUploadOutcome answer = LocalUploadOutcome.started;

  @override
  List<LocalRecording> get recordings => _recordings;

  @override
  bool get hasOwnerUnknownAudio => false;

  set recordings(List<LocalRecording> value) {
    _recordings = value;
    notifyListeners();
  }

  @override
  bool isPlaying(LocalRecording recording) => false;

  @override
  Future<LocalUploadOutcome> upload(LocalRecording rec) async {
    sent.add(rec.id);
    return answer;
  }

  final saved = <List<String>>[];
  final deleted = <String>[];

  @override
  bool canPlay(LocalRecording r) => true;

  @override
  Future<ShareResultStatus> saveAudio(List<LocalRecording> recordings) async {
    saved.add([for (final r in recordings) r.id]);
    return ShareResultStatus.success;
  }

  final savedAll = <List<String>>[];

  /// While set, Save All reports progress through [progress] and waits for this to complete.
  Completer<void>? saveAllGate;
  void Function(int done, int total)? progress;

  @override
  Future<({ShareResultStatus status, int saved, int skipped})> saveAllAudio(List<LocalRecording> recordings,
      {required Future<bool> Function(int count) confirmUnmatched,
      void Function(int done, int total)? onProgress}) async {
    savedAll.add([for (final r in recordings) r.id]);
    progress = onProgress;
    await saveAllGate?.future;
    return (status: ShareResultStatus.success, saved: recordings.length, skipped: 0);
  }

  @override
  Future<void> delete(LocalRecording rec) async {
    deleted.add(rec.id);
    recordings = [
      for (final r in _recordings)
        if (r.id != rec.id) r,
    ];
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

LocalRecording _rec(String id, LocalRecordingState state,
        {int minutesAgo = 10, bool retryCanHelp = true, bool onDeviceOnly = false}) =>
    LocalRecording(
      fileName: id,
      filePath: '/tmp/$id.bin',
      timerStart: DateTime.now().subtract(Duration(minutes: minutesAgo)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      frameSize: 160,
      sizeBytes: 4096,
      seconds: 60,
      state: state,
      retryCanHelp: retryCanHelp,
      onDeviceOnly: onDeviceOnly,
    );

Widget _app(_Recordings recordings, Widget child) => ChangeNotifierProvider<LocalRecordingsProvider>.value(
      value: recordings,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Scaffold(body: ListView(children: [child])),
      ),
    );

Future<void> _frames(WidgetTester tester) async {
  for (var i = 0; i < 4; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  testWidgets('an unlinked first recording has only a count and no actions', (tester) async {
    final provider = _Recordings([]);
    await tester.pumpWidget(_app(provider, const OnThisPhoneSection(unlinked: 1)));
    await _frames(tester);
    expect(find.textContaining('1 recording on this phone'), findsOneWidget);
    expect(find.byKey(const Key('activity_save_all')), findsNothing);
    expect(find.byKey(const Key('activity_transcribe_all')), findsNothing);
    expect(find.byType(OmiButton), findsNothing);
    expect(provider.sent, isEmpty);
    expect(provider.savedAll, isEmpty);
    await tester.pumpWidget(_app(provider, const OnThisPhoneSection()));
    await _frames(tester);
    expect(find.byKey(const Key('activity_on_this_phone')), findsNothing);
  });

  test('lists every recording not being sent or processed, in the provider\'s newest-first order', () {
    final listed = onThisPhoneRecordings([
      _rec('new', LocalRecordingState.failed, minutesAgo: 5),
      _rec('sending', LocalRecordingState.uploading),
      _rec('old', LocalRecordingState.pending, minutesAgo: 60),
      _rec('processing', LocalRecordingState.processing),
    ]);
    expect([for (final r in listed) r.id], ['new', 'old']);
  });

  test('Transcribe all sends a waiting recording, and a failed one only when sending again can help', () {
    final now = DateTime.now();
    bool sendable(LocalRecording r, {bool onDevice = false}) =>
        sendableFromPhone(r, onDeviceActive: onDevice, now: now);
    expect(sendable(_rec('w', LocalRecordingState.pending)), isTrue);
    expect(sendable(_rec('private', LocalRecordingState.pending, onDeviceOnly: true)), isFalse,
        reason: 'a switch to cloud cannot turn Transcribe all into consent for private audio');
    expect(sendable(_rec('w', LocalRecordingState.pending), onDevice: true), isFalse,
        reason: 'on-device transcription owns the waiting ones');
    expect(sendable(_rec('f', LocalRecordingState.failed)), isTrue);
    expect(sendable(_rec('t', LocalRecordingState.failed, retryCanHelp: false)), isFalse);
    expect(sendable(_rec('old', LocalRecordingState.pending, minutesAgo: 59 * 24 * 60)), isTrue);
    expect(sendable(_rec('too-old', LocalRecordingState.pending, minutesAgo: 60 * 24 * 60 + 5)), isFalse,
        reason: 'the server no longer takes audio 60 days old');
    expect(sendable(_rec('too-old', LocalRecordingState.failed, minutesAgo: 61 * 24 * 60)), isFalse);
  });

  testWidgets('a recording too old to transcribe says so, is not sent, and offers Save and Delete', (tester) async {
    final recordings = _Recordings([
      _rec('waiting', LocalRecordingState.pending),
      _rec('ancient', LocalRecordingState.failed, minutesAgo: 70 * 24 * 60),
    ]);
    await tester.pumpWidget(_app(recordings, const OnThisPhoneSection()));
    await _frames(tester);
    expect(find.text('Too old to transcribe'), findsOneWidget);
    expect(find.byKey(const ValueKey('rec_retry_ancient')), findsNothing, reason: 'no Try Again past the limit');

    await tester.tap(find.byKey(const Key('activity_transcribe_all')));
    await _frames(tester);
    expect(recordings.sent, ['waiting'], reason: 'Transcribe all skips it');

    await tester.tap(find.byKey(const ValueKey('rec_save_ancient')));
    await _frames(tester);
    expect(recordings.saved, [
      ['ancient']
    ]);
    expect(recordings.recordings.map((r) => r.id), contains('ancient'), reason: 'saving keeps the recording');

    await tester.tap(find.byKey(const ValueKey('rec_delete_ancient')));
    await _frames(tester);
    expect(recordings.deleted, isEmpty, reason: 'deleting asks first');
    await tester.tap(find.text('Delete').last);
    await _frames(tester);
    expect(recordings.deleted, ['ancient']);
  });

  testWidgets('the section counts them, Transcribe all sends the sendable ones, and nothing shows when empty',
      (tester) async {
    final recordings = _Recordings([
      _rec('waiting', LocalRecordingState.pending),
      _rec('refused', LocalRecordingState.failed, retryCanHelp: false),
      _rec('processing', LocalRecordingState.processing),
    ]);
    await tester.pumpWidget(_app(recordings, const OnThisPhoneSection()));
    await _frames(tester);
    expect(find.text('ON THIS PHONE'), findsOneWidget);
    expect(find.text('2 recordings, kept only on this phone'), findsOneWidget);
    expect(find.byKey(const ValueKey('activity_rec_processing')), findsNothing);

    await tester.tap(find.byKey(const Key('activity_transcribe_all')));
    await _frames(tester);
    expect(recordings.sent, ['waiting'], reason: 'a terminal refusal is not sent again');

    recordings.recordings = [_rec('refused', LocalRecordingState.failed, retryCanHelp: false)];
    await _frames(tester);
    expect(find.byKey(const Key('activity_transcribe_all')), findsNothing, reason: 'nothing left that can be sent');

    recordings.recordings = [_rec('processing', LocalRecordingState.processing)];
    await _frames(tester);
    expect(find.byKey(const Key('activity_on_this_phone')), findsNothing);
  });

  testWidgets('with nothing left to send, the header offers Save All for every recording on the phone', (tester) async {
    final recordings = _Recordings([
      _rec('ancient', LocalRecordingState.failed, minutesAgo: 70 * 24 * 60),
      _rec('older', LocalRecordingState.pending, minutesAgo: 80 * 24 * 60),
    ]);
    await tester.pumpWidget(_app(recordings, const OnThisPhoneSection()));
    await _frames(tester);
    expect(find.byKey(const Key('activity_transcribe_all')), findsNothing);
    await tester.tap(find.byKey(const Key('activity_save_all')));
    await _frames(tester);
    expect(
        recordings.savedAll,
        [
          ['ancient', 'older']
        ],
        reason: 'one export, which also takes the owner_unknown files');
    expect(recordings.saved, isEmpty);

    recordings.recordings = [_rec('waiting', LocalRecordingState.pending), ...recordings.recordings];
    await _frames(tester);
    expect(find.byKey(const Key('activity_save_all')), findsNothing, reason: 'Transcribe all comes first');
  });

  testWidgets('Download all counts the files it prepares in the button, then reads Download all again', (tester) async {
    final recordings = _Recordings([_rec('ancient', LocalRecordingState.failed, minutesAgo: 70 * 24 * 60)])
      ..saveAllGate = Completer<void>();
    await tester.pumpWidget(_app(recordings, const OnThisPhoneSection()));
    await _frames(tester);
    await tester.tap(find.byKey(const Key('activity_save_all')));
    await tester.pump();
    expect(find.byType(OmiSpinner), findsOneWidget, reason: 'a spinner while the files are found');

    recordings.progress!(0, 8716);
    await tester.pump();
    expect(find.text('Preparing 0 of 8,716'), findsOneWidget);
    expect(find.byType(OmiSpinner), findsNothing, reason: 'the count shows, not a spinner over it');
    recordings.progress!(1234, 8716);
    await tester.pump();
    expect(find.text('Preparing 1,234 of 8,716'), findsOneWidget);
    expect(find.byType(OmiSpinner), findsNothing);
    await tester.tap(find.byKey(const Key('activity_save_all')));
    await tester.pump();
    expect(recordings.savedAll, hasLength(1), reason: 'one export at a time');

    recordings.saveAllGate!.complete();
    await _frames(tester);
    expect(find.text('Download all'), findsOneWidget);
    expect(find.textContaining('Preparing'), findsNothing);
    expect(find.byType(OmiSpinner), findsNothing);
  });

  testWidgets('Transcribe all stops at the allowance and says so', (tester) async {
    final recordings = _Recordings([
      _rec('a', LocalRecordingState.pending, minutesAgo: 1),
      _rec('b', LocalRecordingState.pending, minutesAgo: 2),
    ])
      ..answer = LocalUploadOutcome.fairUseLimited;
    await tester.pumpWidget(_app(recordings, const OnThisPhoneSection()));
    await _frames(tester);
    await tester.tap(find.byKey(const Key('activity_transcribe_all')));
    await _frames(tester);
    expect(recordings.sent, ['a']);
  });
}
