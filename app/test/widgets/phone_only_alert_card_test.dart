// Home's alert card for recordings kept only on this phone, and the sheet behind it.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/home/widgets/phone_only_alert.dart';
import 'package:omi/providers/local_recordings_provider.dart';

final _now = DateTime(2026, 12, 5, 12);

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
      expect(find.text('Send before Dec 18'), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('phone_only_alert_open')));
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

  testWidgets('× hides the card for 3 days for the triggers it showed', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('old', 50)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_dismiss')));
      await tester.pump();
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

  testWidgets('Remind Me in 3 Days snoozes from the sheet', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('a', 46), _rec('b', 2), _rec('c', 1)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_open')));
      await tester.pumpAndSettle();
      expect(find.text('Transcribe All'), findsOneWidget);
      await tester.tap(find.text('Remind Me in 3 Days'));
      await tester.pumpAndSettle();
      expect(PhoneOnlySnoozeStore.instance.read()!.keys, {'aging:a'});
      expect(recordings.sent, isEmpty);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('two days before the limit, Remind is gone and × hides the card only until the last day', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('old', 58)]);
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_open')));
      await tester.pumpAndSettle();
      expect(find.text('2 days left'), findsOneWidget);
      expect(find.byKey(const ValueKey('phone_only_remind')), findsNothing,
          reason: 'a 3-day reminder would come after the audio can no longer be sent');
      Navigator.of(tester.element(find.text('Only on this phone'))).pop();
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('phone_only_alert_dismiss')));
      await tester.pump();
      expect(PhoneOnlySnoozeStore.instance.read()!.until, alert.sendBefore!.subtract(const Duration(days: 1)));
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a send the edge throttles keeps the sheet open and says so', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final recordings = _Recordings([_rec('a', 50), _rec('b', 3)])..outcome = LocalUploadOutcome.busy;
      final alert = phoneOnlyAlert(recordings: recordings.recordings, onDeviceActive: false, now: _now)!;
      await tester.pumpWidget(_app(recordings, alert));
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_open')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Transcribe Both'));
      await tester.pumpAndSettle();
      expect(recordings.sent, ['a'], reason: 'the rest would be throttled the same way');
      expect(find.text('Only on this phone'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });
}
