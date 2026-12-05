import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/home/widgets/phone_only_alert.dart';

final _now = DateTime(2026, 12, 5, 12);

LocalRecording _rec(
  String id, {
  int daysOld = 1,
  LocalRecordingState state = LocalRecordingState.pending,
  bool retryCanHelp = true,
  bool onDeviceOnly = false,
}) =>
    LocalRecording(
      fileName: id,
      filePath: '/tmp/$id',
      timerStart: _now.subtract(Duration(days: daysOld)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      frameSize: 160,
      sizeBytes: 1000,
      seconds: 600,
      state: state,
      retryCanHelp: retryCanHelp,
      onDeviceOnly: onDeviceOnly,
    );

PhoneOnlyAlertState? _alert(
  List<LocalRecording> recordings, {
  bool onDevice = false,
  bool storage = false,
  PhoneOnlySnooze? snooze,
  DateTime? now,
}) =>
    phoneOnlyAlert(
      recordings: recordings,
      onDeviceActive: onDevice,
      storagePaused: storage,
      now: now ?? _now,
      snooze: snooze,
    );

void main() {
  test('waiting alone is normal, not an alert', () {
    expect(_alert([_rec('a'), _rec('b', daysOld: 44)]), isNull);
    expect(_alert([]), isNull);
  });

  test('a failed send that trying again can help is an alert; a terminal refusal is not', () {
    final alert = _alert([_rec('a', state: LocalRecordingState.failed)])!;
    expect(alert.trigger, PhoneOnlyTrigger.failed);
    expect(alert.keys, {'failed:a'});
    expect(_alert([_rec('a', state: LocalRecordingState.failed, retryCanHelp: false)]), isNull);
  });

  test('the oldest recording at 45 days or more is an alert, dated by the 60-day limit', () {
    final alert = _alert([_rec('new', daysOld: 2), _rec('old', daysOld: 45)])!;
    expect(alert.trigger, PhoneOnlyTrigger.aging);
    expect(alert.recordings.map((r) => r.id), ['old', 'new'], reason: 'oldest first');
    expect(alert.sendBefore, alert.recordings.first.startedAt.add(const Duration(days: 60)));
    expect(phoneOnlyDaysLeft(alert.recordings.first, _now), 15);
    expect(phoneOnlyDaysLeft(_rec('x', daysOld: 70), _now), 0);
  });

  test('a recording kept for on-device transcription only never ages into an alert', () {
    expect(_alert([_rec('local', daysOld: 50, onDeviceOnly: true)]), isNull);
  });

  test('a full phone that paused recording is an alert even with nothing kept, and its copy wins', () {
    expect(_alert([], storage: true)!.trigger, PhoneOnlyTrigger.storage);
    final both = _alert([_rec('old', daysOld: 50), _rec('f', state: LocalRecordingState.failed)], storage: true)!;
    expect(both.trigger, PhoneOnlyTrigger.storage);
    expect(both.keys, {'storage', 'aging:old', 'failed:f'});
  });

  test('never while a recording is sending or processing, or on-device transcription works through them', () {
    final failed = _rec('f', state: LocalRecordingState.failed);
    expect(_alert([failed, _rec('u', state: LocalRecordingState.uploading)]), isNull);
    expect(_alert([failed, _rec('p', state: LocalRecordingState.processing)], storage: true), isNull);
    expect(_alert([failed, _rec('w', daysOld: 50)], onDevice: true), isNull);
    expect(_alert([failed], onDevice: true), isNotNull, reason: 'nothing waiting for on-device transcription');
  });

  test('a snooze hides the card for 3 days unless a new trigger appears', () {
    final snooze = PhoneOnlySnooze(until: _now.add(phoneOnlySnoozeLength), keys: const {'aging:old'});
    final old = _rec('old', daysOld: 50);
    expect(_alert([old], snooze: snooze), isNull);
    expect(_alert([old], snooze: snooze, now: _now.add(const Duration(days: 3, minutes: 1))), isNotNull,
        reason: 'the snooze ran out');
    expect(_alert([old, _rec('f', state: LocalRecordingState.failed)], snooze: snooze), isNotNull,
        reason: 'a new failure is a new trigger');
    expect(_alert([old], storage: true, snooze: snooze), isNotNull, reason: 'a full phone is a new trigger');
  });

  test('the snooze round-trips through its stored form and ignores junk', () {
    final snooze = PhoneOnlySnooze(until: DateTime.fromMillisecondsSinceEpoch(1764950400000), keys: const {'a', 'b'});
    final back = PhoneOnlySnooze.fromJson('{"until":1764950400000,"keys":["a","b"]}')!;
    expect(back.until, snooze.until);
    expect(back.keys, snooze.keys);
    expect(PhoneOnlySnooze.fromJson('not json'), isNull);
    expect(PhoneOnlySnooze.fromJson('{"until":"x","keys":[]}'), isNull);
  });
}
