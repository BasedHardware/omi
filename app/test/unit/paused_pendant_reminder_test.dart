// The paused-pendant experiment's rules (product/experiments/paused-pendant-reminder.md): who is
// enrolled, when the one notification goes out, and that a pause never earns a second one.
import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/experiments/server_experiments.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final noon = DateTime(2026, 12, 28, 12);
  late String arm;
  late bool allowed;
  late int posts;
  late int withdrawn;
  late List<String> events;
  int? session;
  Completer<void>? holdPermission;
  Completer<void>? holdPost;

  PausedPendantReminder boot() => PausedPendantReminder(
        arm: () => arm,
        notificationsAllowed: () async {
          await holdPermission?.future;
          return allowed;
        },
        post: (current) async {
          if (!allowed || !current()) return false;
          posts++;
          await holdPost?.future;
          return true;
        },
        session: () {
          final started = session;
          return started == null ? null : () => session == started;
        },
        withdraw: () => withdrawn++,
        emit: (event) => events.add('${event.wireName.replaceFirst('Paused Omi Reminder ', '')} ${event.properties}'),
      );

  late PausedPendantReminder reminder;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    arm = 'test';
    allowed = true;
    session = 1;
    holdPermission = holdPost = null;
    posts = withdrawn = 0;
    events = [];
    reminder = boot();
  });

  Future<bool> check({Duration paused = const Duration(hours: 13), DateTime? now}) async {
    final at = now ?? noon;
    final enrolled = reminder.check(pausedSince: at.subtract(paused), now: at);
    await pumpEventQueue();
    return enrolled;
  }

  test('this build asks the server for the arm', () {
    expect(ServerExperiments.shown, contains(PausedPendantReminder.enabledFlag));
  });

  test('a pause that Sign Out leaves in force counts anew for the next account', () async {
    var now = noon;
    LegacyPauseWindowStore.clock = () => now;
    addTearDown(() => LegacyPauseWindowStore.clock = DateTime.now);
    final prefs = SharedPreferencesUtil();
    await prefs.setCaptureMuted(true);
    expect(prefs.pausedSince, noon);

    now = noon.add(const Duration(hours: 20));
    await clearPreferencesForSignOut();
    prefs.uid = 'next';
    expect(prefs.capturePolicy.muted, isTrue);
    expect(prefs.pausedSince, now);
    expect(reminder.check(pausedSince: prefs.pausedSince, now: now.add(const Duration(hours: 11))), isFalse);
    expect(reminder.check(pausedSince: prefs.pausedSince, now: now.add(const Duration(hours: 12))), isTrue);
    await pumpEventQueue();
  });

  test('a pause is enrolled and notified at 12 hours, not a minute before', () async {
    expect(await check(paused: const Duration(hours: 11, minutes: 59)), isFalse);
    expect(reminder.offersResume, isFalse);
    expect(events, isEmpty);
    expect(await check(paused: const Duration(hours: 12)), isTrue);
    expect(posts, 1);
    expect(reminder.offersResume, isTrue);
    expect(events, ['Enrolled {arm: test, hours_paused: 12, notifications_allowed: true}', 'Notified {}']);
  });

  test('a pause with no known start is left alone', () async {
    expect(reminder.check(pausedSince: null, now: noon), isFalse);
    expect(events, isEmpty);
  });

  test('one reminder per pause: later checks, an app restart and a borrowed pause send no second one', () async {
    await check();
    await check(now: noon.add(const Duration(hours: 2)));
    reminder = boot();
    await check(now: noon.add(const Duration(days: 1)));
    // A phone recording borrowed the pause and handed it back: its stored start is new, the pause is not.
    await check(now: noon.add(const Duration(days: 2)), paused: const Duration(hours: 12));
    expect(posts, 1);
    expect(events.where((e) => e.startsWith('Enrolled')), hasLength(1));
  });

  test('two checks in the same moment send one reminder', () async {
    reminder.check(pausedSince: noon.subtract(const Duration(hours: 13)), now: noon);
    reminder.check(pausedSince: noon.subtract(const Duration(hours: 13)), now: noon);
    await pumpEventQueue();
    expect(posts, 1);
  });

  test('after a resume, a new long pause is a new one', () async {
    await check();
    reminder.pauseEnded(onHome: true);
    expect(withdrawn, 1);
    expect(reminder.offersResume, isFalse);
    expect(events.last, 'Resumed {arm: test, notified: true, on_home: true}');
    reminder.audioArrived(noon.add(const Duration(hours: 5)));
    reminder.audioArrived(noon.add(const Duration(hours: 6)));
    expect(events.where((e) => e.startsWith('Recorded')), ['Recorded {arm: test, hours_since_enrolled: 5}']);
    await check(now: noon.add(const Duration(days: 3)));
    expect(posts, 2);
  });

  test('audio of a pause that has not ended is not a recording', () async {
    await check();
    reminder.audioArrived(noon);
    expect(events.where((e) => e.startsWith('Recorded')), isEmpty);
    expect(reminder.offersResume, isTrue);
  });

  test('control is counted and sees nothing', () async {
    arm = 'control';
    expect(await check(), isTrue);
    expect(posts, 0);
    expect(reminder.offersResume, isFalse);
    reminder.pauseEnded();
    reminder.audioArrived(noon);
    expect(withdrawn, 0);
    expect(events, [
      'Enrolled {arm: control, hours_paused: 13, notifications_allowed: true}',
      'Resumed {arm: control, notified: false, on_home: false}',
      'Recorded {arm: control, hours_since_enrolled: 0}',
    ]);
  });

  test('an account without an arm keeps today\'s app and is not counted', () async {
    for (final none in ['', 'someday']) {
      arm = none;
      expect(await check(), isFalse);
    }
    expect(posts, 0);
    expect(events, isEmpty);
    expect(reminder.offersResume, isFalse);
  });

  test('someone who pauses with a double tap is left out', () async {
    SharedPreferencesUtil().doubleTapAction = 1;
    expect(await check(), isFalse);
    expect(posts, 0);
    expect(events, isEmpty);
    // Chosen after the enrolment: the button goes too.
    SharedPreferencesUtil().doubleTapAction = 0;
    await check();
    SharedPreferencesUtil().doubleTapAction = 1;
    expect(reminder.offersResume, isFalse);
  });

  test('quiet hours hold the reminder until a check in the morning', () async {
    await check(now: DateTime(2026, 12, 28, 22));
    expect(await check(now: DateTime(2026, 12, 29, 7, 59)), isFalse);
    expect(posts, 0);
    expect(reminder.offersResume, isTrue);
    await check(now: DateTime(2026, 12, 29, 8));
    expect(posts, 1);
  });

  test('notifications off: nothing is sent or counted as sent, and allowing them later still brings the one', () async {
    allowed = false;
    await check();
    expect(posts, 0);
    expect(events, ['Enrolled {arm: test, hours_paused: 13, notifications_allowed: false}']);
    allowed = true;
    await check(now: noon.add(const Duration(hours: 1)));
    await check(now: noon.add(const Duration(hours: 2)));
    expect(posts, 1);
  });

  test('switching the experiment off stops a reminder that is still waiting', () async {
    await check(now: DateTime(2026, 12, 28, 23));
    arm = '';
    await check(now: DateTime(2026, 12, 29, 9));
    expect(posts, 0);
  });

  test('nothing is enrolled from the end date on', () async {
    expect(await check(now: PausedPendantReminder.endsAt), isFalse);
    expect(await check(now: PausedPendantReminder.endsAt.subtract(const Duration(minutes: 1))), isTrue);
  });

  test('a resume while the notification is being posted takes it down again', () async {
    reminder.check(pausedSince: noon.subtract(const Duration(hours: 13)), now: noon);
    reminder.pauseEnded();
    await pumpEventQueue();
    expect(withdrawn, greaterThan(0));
    expect(reminder.offersResume, isFalse);
  });

  group('a reminder ends with its session', () {
    test('one that is showing is taken down at sign-out and at an account change', () async {
      await check();
      reminder.sessionChanged();
      expect(withdrawn, 0, reason: 'the same account, for example after a restart');
      session = null;
      reminder.sessionChanged();
      expect(withdrawn, 1);
      session = 2;
      SharedPreferencesUtil().uid = 'other';
      reminder.sessionChanged();
      expect(withdrawn, 2);
    });

    test('one that waits for the permission check is not posted', () async {
      holdPermission = Completer();
      await check();
      session = 2;
      holdPermission!.complete();
      await pumpEventQueue();
      expect(posts, 0);
      expect(events, isEmpty);
    });

    test('one the phone takes only afterwards is taken down, and not counted', () async {
      holdPost = Completer();
      await check();
      expect(posts, 1);
      session = 2;
      reminder.sessionChanged();
      withdrawn = 0;
      holdPost!.complete();
      await pumpEventQueue();
      expect(withdrawn, 1);
      expect(events.where((e) => e.startsWith('Notified')), isEmpty);
    });

    test('without a session no pause is enrolled', () async {
      session = null;
      expect(await check(), isFalse);
      expect(events, isEmpty);
    });
  });

  test('another account on this phone starts clean', () async {
    await check();
    SharedPreferencesUtil().uid = 'other';
    expect(reminder.offersResume, isFalse);
    reminder.pauseEnded();
    expect(events.where((e) => e.startsWith('Resumed')), isEmpty);
  });

  group('when the pause began', () {
    tearDown(() => LegacyPauseWindowStore.clock = DateTime.now);

    test('it is kept across an app restart, and a second pause request does not move it', () async {
      final start = DateTime(2026, 12, 27, 20);
      LegacyPauseWindowStore.clock = () => start;
      await SharedPreferencesUtil().setCaptureMuted(true);
      LegacyPauseWindowStore.clock = () => noon;
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().setCaptureMuted(true);
      expect(SharedPreferencesUtil().pausedSince, start);
      await SharedPreferencesUtil().setCaptureMuted(false);
      expect(SharedPreferencesUtil().pausedSince, isNull);
    });
  });
}
