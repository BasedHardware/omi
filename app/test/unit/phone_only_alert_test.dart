import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/home/widgets/phone_only_alert.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart' show CaptureStorageAtRisk;

// After the October backlog cutoff (phoneOnlyAgingBacklogCutoff), so 45-60 day old fixtures age normally.
final _now = DateTime(2027, 1, 20, 12);

final _full = CaptureStorageAtRisk(
  engagedAt: DateTime(2027, 1, 20, 9),
  blockedCount: 2,
  retainedCount: 4,
  reason: 'disk_reserve',
);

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
  CaptureStorageAtRisk? storage,
  PhoneOnlySnooze? snooze,
  DateTime? now,
}) =>
    phoneOnlyAlert(
      recordings: recordings,
      onDeviceActive: onDevice,
      now: now ?? _now,
      storage: storage,
      snooze: snooze,
    );

void main() {
  test('low storage while recording stays active never produces a paused Home alert', () {
    final low = CaptureStorageAtRisk(engagedAt: DateTime.now(), blockedCount: 0, retainedCount: 0, reason: 'disk_low');
    expect(_alert([], storage: low), isNull);
  });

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

  test('old audio alerts from 45 days and stops at the 60-day limit', () {
    expect(_alert([_rec('r', daysOld: 44)]), isNull);
    expect(_alert([_rec('r', daysOld: 45)])!.trigger, PhoneOnlyTrigger.aging);
    expect(_alert([_rec('r', daysOld: 59)])!.trigger, PhoneOnlyTrigger.aging);
    expect(_alert([_rec('r', daysOld: 60)]), isNull, reason: 'the server no longer takes it: no Home row');
    expect(_alert([_rec('r', daysOld: 200)]), isNull);
  });

  test('a recording 60 days or older never triggers, counts or dates the card', () {
    final tooOld = _rec('ancient', daysOld: 61);
    final failedTooOld = _rec('ancient-failed', daysOld: 70, state: LocalRecordingState.failed);
    expect(_alert([tooOld, failedTooOld]), isNull, reason: 'a failed send past the limit cannot be retried either');
    final alert = _alert([tooOld, _rec('old', daysOld: 50), _rec('new', daysOld: 3)])!;
    expect(alert.recordings.map((r) => r.id), ['old', 'new']);
    expect(alert.keys, {'aging:old'});
    expect(alert.sendBefore, alert.recordings.first.startedAt.add(const Duration(days: 60)));
  });

  test('the October backlog never brings the old-audio row back, and is not counted', () {
    LocalRecording at(String id, DateTime when, {LocalRecordingState state = LocalRecordingState.pending}) =>
        LocalRecording(
          fileName: id,
          filePath: '/tmp/$id',
          timerStart: when.millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          frameSize: 160,
          sizeBytes: 1000,
          seconds: 600,
          state: state,
        );
    final oct20 = at('oct20', DateTime.utc(2026, 10, 20, 12));
    final oct23 = at('oct23', DateTime.utc(2026, 10, 23, 12));
    expect(_alert([oct20], now: DateTime.utc(2026, 12, 9, 12)), isNull, reason: '50 days old, before the migration');
    final shown = _alert([oct23], now: DateTime.utc(2026, 12, 7, 12))!;
    expect(shown.trigger, PhoneOnlyTrigger.aging, reason: '45 days old, after the migration');

    final both = _alert([oct20, oct23], now: DateTime.utc(2026, 12, 7, 12))!;
    expect(both.keys, {'aging:oct23'});
    expect(both.counted.map((r) => r.id), ['oct23']);
    expect(both.recordings.map((r) => r.id), ['oct20', 'oct23'], reason: 'the sheet still lists it');
    expect(both.sendBefore, oct23.startedAt.add(const Duration(days: 60)));

    final failed = at('oct20-failed', DateTime.utc(2026, 10, 20, 12), state: LocalRecordingState.failed);
    expect(_alert([failed], now: DateTime.utc(2026, 12, 9, 12))!.trigger, PhoneOnlyTrigger.failed,
        reason: 'a failed send is unchanged');
    expect(_alert([oct20], storage: _full, now: DateTime.utc(2026, 12, 9, 12))!.trigger, PhoneOnlyTrigger.storage);
  });

  test('only old audio that can still be sent ages into an alert', () {
    expect(_alert([_rec('t', daysOld: 50, state: LocalRecordingState.failed, retryCanHelp: false)]), isNull);
  });

  test('old audio swipes away; a failed send or a full phone does not', () {
    expect(_alert([_rec('old', daysOld: 50)])!.dismissible, isTrue);
    expect(_alert([_rec('f', state: LocalRecordingState.failed)])!.dismissible, isFalse);
    expect(_alert([_rec('old', daysOld: 50), _rec('f', state: LocalRecordingState.failed)])!.dismissible, isFalse);
    expect(_alert([_rec('old', daysOld: 50)], storage: _full)!.dismissible, isFalse);
  });

  test('a recording kept for on-device transcription only never ages into an alert', () {
    expect(_alert([_rec('local', daysOld: 50, onDeviceOnly: true)]), isNull);
  });

  test('a full phone that paused recording is an alert even with nothing kept, and its copy wins', () {
    expect(_alert([], storage: _full)!.trigger, PhoneOnlyTrigger.storage);
    final both = _alert([_rec('old', daysOld: 50), _rec('f', state: LocalRecordingState.failed)], storage: _full)!;
    expect(both.trigger, PhoneOnlyTrigger.storage);
    expect(both.keys, {'storage:${_full.engagedAt.millisecondsSinceEpoch}', 'aging:old', 'failed:f'});
    expect(both.storageUnknown, isFalse);
  });

  test('storage failure outranks uploading, processing and on-device transcription', () {
    final failed = _rec('f', state: LocalRecordingState.failed);
    expect(_alert([failed, _rec('u', state: LocalRecordingState.uploading)]), isNull);
    for (final state in [LocalRecordingState.processing, LocalRecordingState.uploading, LocalRecordingState.pending]) {
      final rows = [failed, _rec('p', state: state)];
      expect(_alert(rows, onDevice: true), isNull);
      expect(_alert(rows, onDevice: true, storage: _full)?.trigger, PhoneOnlyTrigger.storage);
    }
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
    expect(_alert([old], storage: _full, snooze: snooze), isNotNull, reason: 'a full phone is a new trigger');
  });

  test('the snooze round-trips through its stored form and ignores junk', () {
    final snooze = PhoneOnlySnooze(until: DateTime.fromMillisecondsSinceEpoch(1764950400000), keys: const {'a', 'b'});
    final back = PhoneOnlySnooze.fromJson('{"until":1764950400000,"keys":["a","b"]}')!;
    expect(back.until, snooze.until);
    expect(back.keys, snooze.keys);
    expect(PhoneOnlySnooze.fromJson('not json'), isNull);
    expect(PhoneOnlySnooze.fromJson('{"until":"x","keys":[]}'), isNull);
  });

  test('a phone that frees space and fills again is a new trigger; an unreadable disk says so', () {
    final first = _alert([], storage: _full)!;
    final snooze = PhoneOnlySnooze(until: _now.add(phoneOnlySnoozeLength), keys: first.keys);
    expect(_alert([], storage: _full, snooze: snooze), isNull, reason: 'the same episode stays snoozed');
    final again = CaptureStorageAtRisk(
        engagedAt: _now.add(const Duration(hours: 5)), blockedCount: 1, retainedCount: 4, reason: 'disk_reserve');
    expect(_alert([], storage: again, snooze: snooze, now: _now.add(const Duration(hours: 6))), isNotNull);
    final unknown = CaptureStorageAtRisk(
        engagedAt: _full.engagedAt, blockedCount: 1, retainedCount: 4, reason: 'disk_space_unknown');
    expect(_alert([], storage: unknown)!.storageUnknown, isTrue);
  });

  test('a snooze never runs past the day before the oldest recording\'s 60-day limit', () {
    expect(phoneOnlySnoozeUntil(now: _now), _now.add(phoneOnlySnoozeLength));
    final far = _now.add(const Duration(days: 20));
    expect(phoneOnlySnoozeUntil(now: _now, sendBefore: far), _now.add(phoneOnlySnoozeLength));
    final soon = _now.add(const Duration(days: 2));
    expect(phoneOnlySnoozeUntil(now: _now, sendBefore: soon), _now.add(const Duration(days: 1)));
    expect(phoneOnlySnoozeUntil(now: _now, sendBefore: _now.add(const Duration(hours: 20))), isNull,
        reason: 'on the last day there is no room to hide the card');
  });
}
