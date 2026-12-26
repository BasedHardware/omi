// Home's alert card for recordings kept only on this phone, and the sheet behind it.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart' show ShareResultStatus;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/home/widgets/phone_only_alert.dart';
import 'package:omi/providers/local_recordings_provider.dart';

// After the October backlog cutoff (phoneOnlyAgingBacklogCutoff), so 45-60 day old fixtures age normally.
final _now = DateTime(2027, 1, 20, 12);

class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  _Recordings(this._recordings);

  final List<LocalRecording> _recordings;
  final sent = <String>[];
  final played = <String>[];
  LocalUploadOutcome outcome = LocalUploadOutcome.started;

  @override
  List<LocalRecording> get recordings => _recordings;

  @override
  bool isPlaying(LocalRecording recording) => false;

  @override
  Future<void> togglePlayback(LocalRecording r) async => played.add(r.id);

  @override
  Future<LocalUploadOutcome> upload(LocalRecording rec) async {
    sent.add(rec.id);
    return outcome;
  }

  final saved = <List<String>>[];
  final deleted = <String>[];
  Completer<ShareResultStatus>? saveGate;
  Object? saveError;

  @override
  bool canPlay(LocalRecording r) => true;

  @override
  Future<ShareResultStatus> saveAudio(List<LocalRecording> recordings) async {
    saved.add([for (final r in recordings) r.id]);
    if (saveError != null) throw saveError!;
    final gate = saveGate;
    return gate == null ? ShareResultStatus.success : await gate.future;
  }

  /// Save All goes through the unified export (also owner_unknown files); same record, same gate.
  @override
  Future<({ShareResultStatus status, int saved, int skipped})> saveAllAudio(List<LocalRecording> recordings,
          {required Future<bool> Function(int count) confirmUnmatched,
          void Function(int done, int total)? onProgress}) async =>
      (status: await saveAudio(recordings), saved: recordings.length, skipped: 0);

  @override
  Future<void> delete(LocalRecording rec) async {
    deleted.add(rec.id);
    _recordings.removeWhere((r) => r.id == rec.id);
    notifyListeners();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

LocalRecording _rec(String id, int daysOld, {int seconds = 600}) => LocalRecording(
      fileName: id,
      filePath: '/tmp/$id.bin',
      timerStart: _now.subtract(Duration(days: daysOld)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      frameSize: 160,
      sizeBytes: 4096,
      seconds: seconds,
      state: LocalRecordingState.pending,
    );

Widget _app(_Recordings recordings, PhoneOnlyAlertState alert) => ChangeNotifierProvider<LocalRecordingsProvider>.value(
      value: recordings,
      child: MaterialApp(
        locale: const Locale('en', 'US'),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(body: ListView(children: [PhoneOnlyAlertCard(alert: alert)])),
      ),
    );

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
    await SharedPreferencesUtil.init();
  });

  testWidgets('the card names the risk; its sheet lists each recording and transcribes both', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('old', 47, seconds: 2280), _rec('new', 5, seconds: 720)]);
      final alert = phoneOnlyAlert(
        recordings: recordings.recordings,
        onDeviceActive: false,
        now: _now,
      )!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.pump();
      expect(find.text('2 recordings only on this phone'), findsOneWidget);
      expect(find.text('Send before Feb 2'), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      expect(find.text('Only on this phone'), findsOneWidget);
      expect(find.text('Omi can transcribe audio up to 60 days old.'), findsOneWidget);
      expect(find.text('13 days left'), findsOneWidget);
      expect(find.text('55 days left'), findsOneWidget);
      expect(find.text('38m'), findsOneWidget);
      final rows = [
        tester.getTopLeft(find.byKey(const ValueKey('phone_only_row_old'))).dy,
        tester.getTopLeft(find.byKey(const ValueKey('phone_only_row_new'))).dy,
      ];
      expect(rows[0], lessThan(rows[1]), reason: 'oldest first');

      await tester.tap(find.byTooltip('Play').first);
      expect(recordings.played, ['old']);

      await tester.tap(find.text('Transcribe Both'));
      await tester.pumpAndSettle();
      expect(recordings.sent, ['old', 'new']);
      expect(find.text('Only on this phone'), findsNothing, reason: 'the sheet closes once both are sent');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('old audio swipes away for 3 days for the triggers it showed; the row has no ×', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('old', 50)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      expect(find.byIcon(Icons.close_rounded), findsNothing);
      expect(find.byIcon(Icons.chevron_right_rounded), findsOneWidget);
      await tester.drag(find.byKey(const ValueKey('phone_only_alert_card')), const Offset(-500, 0));
      await tester.pumpAndSettle();
      final snooze = PhoneOnlySnoozeStore.instance.read()!;
      expect(snooze.keys, {'aging:old'});
      expect(snooze.until, _now.add(const Duration(days: 3)));
      expect(
        phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now, snooze: snooze),
        isNull,
      );
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a failed send and a paused recording are problems: they do not swipe away', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final failed = LocalRecording(
        fileName: 'f',
        filePath: '/tmp/f.bin',
        timerStart: _now.subtract(const Duration(days: 2)).millisecondsSinceEpoch ~/ 1000,
        codec: BleAudioCodec.opus,
        frameSize: 160,
        sizeBytes: 4096,
        seconds: 60,
        state: LocalRecordingState.failed,
      );
      final recordings = _Recordings([failed, _rec('old', 50)]);
      final alerts = [
        phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!,
        const PhoneOnlyAlertState(trigger: PhoneOnlyTrigger.storage, keys: {'storage:1'}, recordings: []),
      ];
      for (final alert in alerts) {
        await tester.pumpWidget(_app(recordings, alert));
        expect(find.byType(Dismissible), findsNothing, reason: '${alert.trigger}');
        expect(find.byIcon(Icons.close_rounded), findsNothing);
        await tester.drag(find.byKey(const ValueKey('phone_only_alert_card')), const Offset(-500, 0));
        await tester.pumpAndSettle();
        expect(PhoneOnlySnoozeStore.instance.read(), isNull);
      }
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Remind Me in 3 Days snoozes from the sheet', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('a', 46), _rec('b', 2), _rec('c', 1)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      expect(find.text('Transcribe All'), findsOneWidget);
      await tester.tap(find.text('Remind Me in 3 Days'));
      await tester.pumpAndSettle();
      expect(PhoneOnlySnoozeStore.instance.read()!.keys, {'aging:a'});
      expect(recordings.sent, isEmpty);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('two days before the limit, Remind is gone and a swipe hides the card only until the last day',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('old', 58)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      expect(find.text('2 days left'), findsOneWidget);
      expect(find.byKey(const ValueKey('phone_only_remind')), findsNothing,
          reason: 'a 3-day reminder would come after the audio can no longer be sent');
      Navigator.of(tester.element(find.text('Only on this phone'))).pop();
      await tester.pumpAndSettle();

      await tester.drag(find.byKey(const ValueKey('phone_only_alert_card')), const Offset(-500, 0));
      await tester.pumpAndSettle();
      expect(PhoneOnlySnoozeStore.instance.read()!.until, alert.sendBefore!.subtract(const Duration(days: 1)));
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a send the edge throttles keeps the sheet open and says so', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('a', 50), _rec('b', 3)])..outcome = LocalUploadOutcome.busy;
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Transcribe Both'));
      await tester.pumpAndSettle();
      expect(recordings.sent, ['a'], reason: 'the rest would be throttled the same way');
      expect(find.text('Only on this phone'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('each row saves its audio and Save All saves every one; nothing is sent or removed', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('old', 47), _rec('new', 5)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      expect(find.bySemanticsLabel('Save audio'), findsNWidgets(2));

      recordings.saveGate = Completer();
      await tester.tap(find.byKey(const ValueKey('phone_only_save_old')));
      await tester.pump();
      expect(find.byKey(const ValueKey('phone_only_saving')), findsOneWidget,
          reason: 'progress while the WAV is built');
      recordings.saveGate!.complete(ShareResultStatus.success);
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('phone_only_saving')), findsNothing);
      recordings.saveGate = null;

      await tester.tap(find.text('Save All'));
      await tester.pumpAndSettle();
      expect(recordings.saved, [
        ['old'],
        ['old', 'new'],
      ]);
      expect(recordings.sent, isEmpty);
      expect(recordings.deleted, isEmpty);
      expect(find.text('Only on this phone'), findsOneWidget, reason: 'saving keeps the sheet open');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a save that fails says so', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('old', 47)])..saveError = Exception('no audio');
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      expect(find.text('Save All'), findsNothing, reason: 'Save All needs two recordings');
      await tester.tap(find.byKey(const ValueKey('phone_only_save_old')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text("Couldn't save the audio."), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a recording past 60 days is listed as too old: Save and Delete, never sent', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('ancient', 64), _rec('old', 47), _rec('new', 5)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      expect(alert.recordings.map((r) => r.id), ['old', 'new'], reason: 'it does not count in the card');
      await tester.pumpWidget(_app(recordings, alert));
      expect(find.text('2 recordings only on this phone'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      expect(find.text('Too old to transcribe'), findsOneWidget);
      expect(find.byKey(const ValueKey('phone_only_delete_old')), findsNothing, reason: 'Delete only past the limit');

      await tester.tap(find.byKey(const ValueKey('phone_only_save_ancient')));
      await tester.pumpAndSettle();
      expect(recordings.saved, [
        ['ancient']
      ]);

      await tester.tap(find.byKey(const ValueKey('phone_only_delete_ancient')));
      await tester.pumpAndSettle();
      expect(recordings.deleted, isEmpty, reason: 'deleting asks first');
      await tester.tap(find.text('Delete').last);
      await tester.pumpAndSettle();
      expect(recordings.deleted, ['ancient']);

      await tester.tap(find.text('Transcribe Both'));
      await tester.pumpAndSettle();
      expect(recordings.sent, ['old', 'new']);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Transcribe All skips a recording past 60 days', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('ancient', 61), _rec('a', 50), _rec('b', 3), _rec('c', 1)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Transcribe All'));
      await tester.pumpAndSettle();
      expect(recordings.sent, ['a', 'b', 'c']);
      await tester.pumpWidget(const SizedBox());
    });
  });
}
