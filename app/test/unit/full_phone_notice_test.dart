import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/notifications/full_phone_notice.dart';

const _almostFull = 'Phone storage almost full|About 1 GB or less is free.';
const _paused = 'Phone storage full|Recording paused';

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
        show: (title, body) async {
          if (allowed) shown.add('$title|$body');
          return allowed;
        },
        clear: () => cleared++,
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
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
  void accepted({required bool low}) => run(() => notice.onRecordingAccepted(low: low));
  void refused({bool reachesServer = false, bool microphone = false}) =>
      run(() => notice.onSoundRefused(reachesServer: reachesServer, microphone: microphone));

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

  test('a pendant counts as paused only after a minute without the phone or the server taking its sound', () {
    refused();
    now = now.add(const Duration(seconds: 59));
    refused();
    refused(reachesServer: true);
    now = now.add(const Duration(minutes: 5));
    refused(reachesServer: true);
    refused();
    now = now.add(const Duration(seconds: 59));
    refused();
    expect(shown, isEmpty);
    now = now.add(const Duration(seconds: 1));
    refused();
    expect(shown, [_paused]);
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
    now = now.add(FullPhoneNotice.retryAfter);
    refused(microphone: true);
    expect(shown, [_paused]);
  });

  test('goes away once there is space again, not while the phone is still nearly full', () {
    accepted(low: false);
    expect(cleared, 0);
    refused(microphone: true);
    accepted(low: true);
    expect(cleared, 0);
    accepted(low: false);
    accepted(low: false);
    expect(cleared, 1);
  });

  test('a clock set back does not silence the notice', () {
    accepted(low: true);
    now = now.subtract(const Duration(days: 40));
    accepted(low: true);
    expect(shown, [_almostFull, _almostFull]);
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
