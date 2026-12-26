import 'dart:async';
import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/notifications/full_phone_notice.dart';

const _almostFull = 'Phone storage low|Free up space to keep recording.';
const _paused = 'Omi can’t save audio|Free up space on your phone.';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late DateTime now;
  late AppLifecycleState? lifecycle;
  late List<String> shown;
  late int cleared;
  late bool allowed;
  late FullPhoneNotice notice;

  FullPhoneNotice make() => FullPhoneNotice(
        now: () => now,
        lifecycle: () => lifecycle,
        show: (title, body, valid) async {
          if (!await valid()) return false;
          if (allowed) shown.add('$title|$body');
          return allowed;
        },
        clear: (id) async {
          expect(id, 15502);
          cleared++;
        },
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    now = DateTime(2026, 12, 26, 12);
    lifecycle = AppLifecycleState.paused;
    shown = [];
    cleared = 0;
    allowed = true;
    notice = make();
  });

  void run(void Function() body) => fakeAsync((async) {
        body();
        async.flushMicrotasks();
      });
  void accepted({required bool low}) => run(() => notice.onRecordingSaved(low: low, stillLow: () async => low));
  void refused({bool reachesServer = false, bool microphone = false, String capture = 'session'}) => run(() {
        if (reachesServer) {
          notice.onLiveRecovery();
        } else {
          notice.onSoundRefused(capture: capture, microphone: microphone, stillBlocked: () async => true);
        }
      });
  void continuous(int seconds, {String capture = 'session'}) {
    for (var i = 0; i < seconds; i++) {
      now = now.add(const Duration(seconds: 1));
      refused(capture: capture);
    }
  }

  test('one notice of each kind a day, also after a restart of the app', () {
    accepted(low: true);
    accepted(low: true);
    expect(shown, [_almostFull]);
    refused(microphone: true);
    refused(microphone: true);
    expect(shown, [_almostFull, _paused]);

    notice = make();
    now = now.add(const Duration(hours: 23, minutes: 59));
    accepted(low: true);
    refused(microphone: true);
    expect(shown, hasLength(2));

    now = now.add(const Duration(minutes: 1));
    accepted(low: true);
    refused(microphone: true);
    expect(shown, [_almostFull, _paused, _almostFull, _paused]);
  });

  test('nothing while the app is open, then at the next recording after it closes', () {
    for (final open in [AppLifecycleState.resumed, AppLifecycleState.inactive, null]) {
      lifecycle = open;
      accepted(low: true);
      refused(microphone: true);
    }
    expect(shown, isEmpty);
    lifecycle = AppLifecycleState.hidden;
    accepted(low: true);
    expect(shown, [_almostFull]);
  });

  test('a gap, accepted frame, live recovery or different capture restarts the minute', () {
    refused();
    now = now.add(const Duration(hours: 1));
    refused();
    continuous(59);
    refused(reachesServer: true);
    refused();
    continuous(59);
    notice.onFrameAccepted();
    refused();
    continuous(59);
    refused(capture: 'new');
    continuous(59, capture: 'new');
    expect(shown, isEmpty);
    continuous(1, capture: 'new');
    expect(shown, [_paused]);
    refused(reachesServer: true);
    expect(cleared, 1);
  });

  test('stays silent when recording alerts are off', () {
    SharedPreferencesUtil().syncAlertsEnabled = false;
    accepted(low: true);
    refused(microphone: true);
    expect(shown, isEmpty);
  });

  test('a notice the phone blocked does not use up the day and is not retried for every frame', () {
    allowed = false;
    refused(microphone: true);
    allowed = true;
    refused(microphone: true);
    expect(shown, isEmpty);
    now = now.add(const Duration(minutes: 9, seconds: 59));
    refused(microphone: true);
    expect(shown, isEmpty);
    now = now.add(const Duration(seconds: 1));
    refused(microphone: true);
    expect(shown, [_paused]);
  });

  test('recovery clears a pause even when a low warning is rate limited', () {
    accepted(low: true);
    refused(microphone: true);
    accepted(low: true);
    expect(shown, [_almostFull, _paused]);
    expect(cleared, 1);
    notice = make();
    notice.reset(restarting: true);
    expect(cleared, 2);
  });

  test('sign-out preserves the opt-out and both daily limits, including clock rollback', () async {
    accepted(low: true);
    refused(microphone: true);
    SharedPreferencesUtil().syncAlertsEnabled = false;
    await clearPreferencesForSignOut();
    final prefs = SharedPreferencesUtil();
    expect(prefs.syncAlertsEnabled, isFalse);
    prefs.uid = 'new';
    prefs.syncAlertsEnabled = true;
    now = now.subtract(const Duration(seconds: 1));
    notice = make();
    accepted(low: true);
    refused(microphone: true);
    now = now.add(const Duration(minutes: 11));
    accepted(low: true);
    refused(microphone: true);
    expect(shown, [_almostFull, _paused]);
  });

  test('permission delay rechecks foreground and an in-flight late post is cancelled', () async {
    final permission = Completer<void>();
    final posted = Completer<bool>();
    final posting = Completer<void>();
    notice = FullPhoneNotice(
        now: () => now,
        lifecycle: () => lifecycle,
        show: (title, body, valid) async {
          await permission.future;
          if (!await valid()) return false;
          posting.complete();
          return posted.future;
        },
        clear: (id) async {
          expect(id, 15502);
          cleared++;
        });
    notice.onRecordingSaved(low: true, stillLow: () async => true);
    lifecycle = AppLifecycleState.resumed;
    permission.complete();
    await Future<void>.delayed(Duration.zero);
    expect(posting.isCompleted, isFalse);
    lifecycle = AppLifecycleState.paused;
    notice.onSoundRefused(capture: 'mic', microphone: true, stillBlocked: () async => true);
    await posting.future;
    notice.onFrameAccepted();
    posted.complete(true);
    await Future<void>.delayed(Duration.zero);
    expect(cleared, 1);
  });

  test('every language has its own text', () {
    final english = lookupAppLocalizations(const Locale('en'));
    for (final locale in AppLocalizations.supportedLocales.where((l) => l.languageCode != 'en')) {
      final l10n = lookupAppLocalizations(locale);
      for (final kind in FullPhoneNoticeKind.values) {
        final (title, body) = FullPhoneNotice.textFor(kind, l10n);
        final (englishTitle, englishBody) = FullPhoneNotice.textFor(kind, english);
        expect(title, isNot(englishTitle), reason: '$locale');
        expect(body, isNot(englishBody), reason: '$locale');
      }
    }
  });
}
