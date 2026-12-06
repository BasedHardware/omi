/// When the update prompt shows. Not Now snoozes it for upgrader's durationUntilAlertAgain instead
/// of bringing it back on every launch, and a TestFlight install gets no App Store prompt unless
/// the update is required.
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:upgrader/upgrader.dart';
import 'package:version/version.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/widgets/upgrade_alert.dart';

const _installed = '1.0.604';

PackageInfo _packageInfo() =>
    PackageInfo(appName: 'Omi', packageName: 'com.example.omi', version: _installed, buildNumber: '1688');

class _FakeStore extends UpgraderStore {
  _FakeStore(this.storeVersion);

  final String storeVersion;

  @override
  Future<UpgraderVersionInfo> getVersionInfo({
    required UpgraderState state,
    required Version installedVersion,
    required String? country,
    required String? language,
  }) async =>
      UpgraderVersionInfo(appStoreVersion: Version.parse(storeVersion), installedVersion: installedVersion);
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
  setUp(() => SharedPreferences.setMockInitialValues({}));

  group('MyUpgrader', () {
    test('a newer store version prompts an App Store install; the same version does not', () async {
      expect((await _upgrader()).shouldDisplayUpgrade(), isTrue);
      expect((await _upgrader(storeVersion: _installed)).shouldDisplayUpgrade(), isFalse);
    });

    test('once shown, it stays quiet across launches until the snooze runs out', () async {
      final first = await _upgrader();
      await first.saveLastAlerted();

      final nextLaunch = await _upgrader();
      expect(nextLaunch.isTooSoon(), isTrue);
      expect(nextLaunch.shouldDisplayUpgrade(), isFalse);

      final fourDaysAgo = DateTime.now().subtract(const Duration(days: 4));
      SharedPreferences.setMockInitialValues({'lastTimeAlerted': fourDaysAgo.toString()});
      expect((await _upgrader()).shouldDisplayUpgrade(), isTrue);
    });

    test('TestFlight gets no App Store prompt, even with a newer store version', () async {
      expect((await _upgrader(testFlight: true)).shouldDisplayUpgrade(), isFalse);
    });

    test('a required update still shows on TestFlight, snoozed or not', () async {
      final required = await _upgrader(testFlight: true, minVersion: '1.0.605');
      expect(required.blocked(), isTrue);
      expect(required.shouldDisplayUpgrade(), isTrue);

      await required.saveLastAlerted();
      expect((await _upgrader(testFlight: true, minVersion: '1.0.605')).shouldDisplayUpgrade(), isTrue);
    });
  });

  testWidgets('showing the queued sheet stamps the alert time, so the next launch stays quiet', (tester) async {
    final upgrader = MyUpgrader(
      isTestFlight: () => false,
      upgraderOS: MockUpgraderOS(ios: true),
      storeController: UpgraderStoreController(oniOS: () => _FakeStore('1.0.605')),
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
    // The alert's initState starts initialize(): prefs, then the (fake) store lookup. Let that IO
    // run in real time, then let the queue present the sheet.
    for (var i = 0; i < 10; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
      await tester.pump();
    }
    // upgrader defers the dialog with a zero timer that is registered outside the fake clock, so
    // give it real time too; then let the sheet animate in.
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));

    expect(find.byKey(const ValueKey('update_now')), findsOneWidget);
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('lastTimeAlerted'), isNotNull);

    await tester.tap(find.byKey(const ValueKey('update_not_now')));
    await tester.pump(const Duration(seconds: 1));
    expect((await _upgrader()).shouldDisplayUpgrade(), isFalse, reason: 'Not Now holds on the next launch');
  });
}
