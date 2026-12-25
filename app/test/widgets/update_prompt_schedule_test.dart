/// How a newer store version is surfaced. Quiet first: a dot on the Settings gear and an Update
/// Omi row ([AppUpdateNotice]). After two days behind, or two versions, one toast with Update, at
/// most every three days. Only a required update gets the modal sheet. A TestFlight install gets
/// none of it except a required update.
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:upgrader/upgrader.dart';
import 'package:version/version.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/widgets/upgrade_alert.dart';

const _installed = '1.0.604';

PackageInfo _packageInfo() =>
    PackageInfo(appName: 'Omi', packageName: 'com.example.omi', version: _installed, buildNumber: '1688');

class _FakeStore extends UpgraderStore {
  _FakeStore(this.storeVersion, {this.minVersion});

  final String storeVersion;
  final String? minVersion;

  @override
  Future<UpgraderVersionInfo> getVersionInfo({
    required UpgraderState state,
    required Version installedVersion,
    required String? country,
    required String? language,
  }) async =>
      UpgraderVersionInfo(
        appStoreVersion: Version.parse(storeVersion),
        installedVersion: installedVersion,
        minAppVersion: minVersion == null ? null : Version.parse(minVersion!),
      );
}

/// Records store opens instead of launching the store.
class _RecordingUpgrader extends MyUpgrader {
  _RecordingUpgrader({required super.upgraderOS, required super.storeController}) : super(isTestFlight: () => false);

  int storeOpens = 0;

  @override
  Future<void> sendUserToAppStore() async => storeOpens++;
}

/// An upgrader that has loaded its saved prefs and sees [storeVersion] in the store.
Future<MyUpgrader> _upgrader({String storeVersion = '1.0.605', bool testFlight = false, String? minVersion}) async {
  final upgrader = MyUpgrader(isTestFlight: () => testFlight);
  await upgrader.getSavedPrefs();
  upgrader.updateState(upgrader.state.copyWith(
    packageInfo: _packageInfo(),
    versionInfo: UpgraderVersionInfo(
      appStoreVersion: Version.parse(storeVersion),
      minAppVersion: minVersion == null ? null : Version.parse(minVersion),
    ),
  ));
  return upgrader;
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
    AppUpdateNotice.instance.clear();
    PromptQueue.instance.reset();
  });

  group('MyUpgrader', () {
    test('the modal sheet is only for a required update, TestFlight included', () async {
      expect((await _upgrader()).shouldDisplayUpgrade(), isFalse);
      expect((await _upgrader(minVersion: '1.0.605')).shouldDisplayUpgrade(), isTrue);
      expect((await _upgrader(testFlight: true, minVersion: '1.0.605')).shouldDisplayUpgrade(), isTrue);
    });

    test('a required update is never snoozed: the sheet returns on the next launch', () async {
      final first = await _upgrader(minVersion: '1.0.605');
      await first.saveLastAlerted();
      final nextLaunch = await _upgrader(minVersion: '1.0.605');
      expect(nextLaunch.isTooSoon(), isTrue);
      expect(nextLaunch.shouldDisplayUpgrade(), isTrue);
    });

    test('a fresh update is quiet; two days behind it earns the toast', () async {
      final now = DateTime(2026, 12, 5, 12);
      expect(await (await _upgrader()).nudge(now: now), UpdateNudge.quiet);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString(MyUpgrader.behindSinceKey), isNotNull);

      final dayLater = now.add(const Duration(days: 1));
      expect(await (await _upgrader()).nudge(now: dayLater), UpdateNudge.quiet);
      final twoDaysLater = now.add(MyUpgrader.staleAfter);
      expect(await (await _upgrader()).nudge(now: twoDaysLater), UpdateNudge.toast);
    });

    test('two versions behind earns the toast at once', () async {
      expect(await (await _upgrader(storeVersion: '1.0.606')).nudge(), UpdateNudge.toast);
      expect(await (await _upgrader(storeVersion: '1.1.0')).nudge(), UpdateNudge.toast);
    });

    test('after a toast, the next launches stay quiet until the snooze runs out', () async {
      final first = await _upgrader(storeVersion: '1.0.606');
      await first.saveLastAlerted();
      expect(await (await _upgrader(storeVersion: '1.0.606')).nudge(), UpdateNudge.quiet);

      final fourDaysAgo = DateTime.now().subtract(const Duration(days: 4));
      SharedPreferences.setMockInitialValues({'lastTimeAlerted': fourDaysAgo.toString()});
      expect(await (await _upgrader(storeVersion: '1.0.606')).nudge(), UpdateNudge.toast);
    });

    test('TestFlight gets nothing; up to date gets nothing and forgets when it fell behind', () async {
      expect(await (await _upgrader(testFlight: true, storeVersion: '1.0.606')).nudge(), UpdateNudge.none);

      await (await _upgrader()).nudge();
      expect(await (await _upgrader(storeVersion: _installed)).nudge(), UpdateNudge.none);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString(MyUpgrader.behindSinceKey), isNull);
    });

    test('a required update is quiet too, never a toast on top of its sheet', () async {
      expect(await (await _upgrader(storeVersion: '1.0.606', minVersion: '1.0.606')).nudge(), UpdateNudge.quiet);
    });
  });

  group('on Home', () {
    Future<MyUpgrader> pumpHome(WidgetTester tester, _FakeStore store) async {
      final upgrader = MyUpgrader(
        isTestFlight: () => false,
        upgraderOS: MockUpgraderOS(ios: true),
        storeController: UpgraderStoreController(oniOS: () => store),
      );
      addTearDown(upgrader.dispose);
      upgrader.updateState(upgrader.state.copyWith(packageInfo: _packageInfo()));
      // The alert wraps the page below the root navigator, as Home has it.
      await tester.pumpWidget(MaterialApp(
        navigatorKey: globalNavigatorKey,
        theme: ThemeData(useMaterial3: false, brightness: Brightness.dark, platform: TargetPlatform.iOS),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(body: MyUpgradeAlert(upgrader: upgrader, child: const SizedBox.expand())),
      ));
      // initialize() (prefs, then the fake store lookup) and upgrader's deferred dialog timer run
      // off the fake clock: give them real time, then let the queue present.
      for (var i = 0; i < 10; i++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
        await tester.pump();
      }
      for (var i = 0; i < 3; i++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
      }
      return upgrader;
    }

    testWidgets('a fresh update: no sheet, no toast, just the quiet notice', (tester) async {
      await pumpHome(tester, _FakeStore('1.0.605'));
      expect(find.byType(BottomSheet), findsNothing);
      expect(find.byType(SnackBar), findsNothing);
      expect(AppUpdateNotice.instance.version, '1.0.605');
    });

    testWidgets('two versions behind: one toast with Update, and the snooze is stamped', (tester) async {
      await pumpHome(tester, _FakeStore('1.0.606'));
      expect(find.byType(BottomSheet), findsNothing);
      expect(find.text('Omi 1.0.606 is ready'), findsOneWidget);
      expect(find.widgetWithText(SnackBarAction, 'Update'), findsOneWidget);
      expect(AppUpdateNotice.instance.version, '1.0.606');
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('lastTimeAlerted'), isNotNull);

      await tester.pump(const Duration(seconds: 7));
      await tester.pump(const Duration(seconds: 1));
      expect(find.byType(SnackBar), findsNothing, reason: 'the offer times out on its own');
    });

    testWidgets('Home going away (sign-out) drops its queued toast and its offer', (tester) async {
      // Hold the queue, as during a recording, so the toast is still waiting when Home goes.
      PromptQueue.instance.blocked = () => true;
      await pumpHome(tester, _FakeStore('1.0.606'));
      expect(PromptQueue.instance.pendingIds, contains('update-toast'));
      expect(AppUpdateNotice.instance.available, isTrue);

      await tester.pumpWidget(const SizedBox());
      expect(PromptQueue.instance.pendingIds, isNot(contains('update-toast')));
      expect(AppUpdateNotice.instance.available, isFalse);
    });

    testWidgets('a toast still up after Home goes away still opens the store', (tester) async {
      final upgrader = _RecordingUpgrader(
        upgraderOS: MockUpgraderOS(ios: true),
        storeController: UpgraderStoreController(oniOS: () => _FakeStore('1.0.606')),
      );
      addTearDown(upgrader.dispose);
      upgrader.updateState(upgrader.state.copyWith(packageInfo: _packageInfo()));
      Widget app(Widget home) => MaterialApp(
            navigatorKey: globalNavigatorKey,
            theme: ThemeData(useMaterial3: false, brightness: Brightness.dark, platform: TargetPlatform.iOS),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: home,
          );
      await tester.pumpWidget(app(Scaffold(body: MyUpgradeAlert(upgrader: upgrader, child: const SizedBox.expand()))));
      for (var i = 0; i < 10; i++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
        await tester.pump();
      }
      for (var i = 0; i < 3; i++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
      }
      expect(find.text('Omi 1.0.606 is ready'), findsOneWidget);

      // Sign-out replaces Home; the app's ScaffoldMessenger carries the toast to the next screen.
      await tester.pumpWidget(app(const Scaffold(body: SizedBox.expand(key: ValueKey('signed-out')))));
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byKey(const ValueKey('signed-out')), findsOneWidget);
      expect(find.text('Omi 1.0.606 is ready'), findsOneWidget);

      await tester.tap(find.widgetWithText(SnackBarAction, 'Update'));
      await tester.pump(const Duration(seconds: 1));
      expect(tester.takeException(), isNull);
      expect(upgrader.storeOpens, 1);
    });

    test('an old alert going away keeps the offer a newer alert made', () {
      void oldOpen() {}
      void newOpen() {}
      AppUpdateNotice.instance.offer('1.0.605', openStore: oldOpen);
      AppUpdateNotice.instance.offer('1.0.605', openStore: newOpen);
      AppUpdateNotice.instance.withdraw(oldOpen);
      expect(AppUpdateNotice.instance.available, isTrue);
      AppUpdateNotice.instance.withdraw(newOpen);
      expect(AppUpdateNotice.instance.available, isFalse);
    });

    testWidgets('a required update still gets the sheet, with no Not Now', (tester) async {
      await pumpHome(tester, _FakeStore('1.0.606', minVersion: '1.0.606'));
      expect(find.text('Update required'), findsOneWidget);
      expect(find.byKey(const ValueKey('update_not_now')), findsNothing);
      expect(find.byType(SnackBar), findsNothing);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('lastTimeAlerted'), isNotNull, reason: 'the shown sheet stamps upgrader\'s alert time');
      expect((await _upgrader(minVersion: '1.0.606')).shouldDisplayUpgrade(), isTrue,
          reason: 'and the stamp never hides a required update');
    });
  });
}
