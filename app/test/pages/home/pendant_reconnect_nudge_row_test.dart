// EXP-005 row gestures, visibility receipts and eligibility on Home.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/home/widgets/pendant_reconnect_nudge_row.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

class _Device extends ChangeNotifier implements DeviceProvider {
  final attempts = <String>[];

  @override
  Future<void> reconnectSavedDeviceFromUser(String trigger) async => attempts.add(trigger);

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  late _Device device;
  const treatment = 'fixture-1';
  const otherTreatment = 'fixture-2';
  const holdout = 'fixture-0';
  const rowKey = ValueKey('pendant_reconnect_nudge');
  const eligibleName = 'Pendant Reconnect Nudge Eligible';
  const shownName = 'Pendant Reconnect Nudge Shown';
  final preferences = SharedPreferencesUtil();
  final emitted = <RegisteredEvent>[];
  var flagReads = 0;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    device = _Device();
    addTearDown(device.dispose);
    emitted.clear();
    flagReads = 0;
    OmiColors.active = OmiPalette.dark;
    addTearDown(() => OmiColors.active = OmiPalette.light);
  });

  void seed({
    String uid = treatment,
    Duration gap = const Duration(days: 4),
    DeviceType type = DeviceType.omi,
  }) {
    preferences.uid = uid;
    preferences.btDevice = BtDevice(id: 'paired', name: 'Omi', type: type, rssi: 0);
    preferences.saveStringList('pairedDeviceIds:$uid', ['paired']);
    preferences.recordPendantLink(preferences.btDevice);
    preferences.recordPendantLink(preferences.btDevice, disconnectedAt: DateTime.now().subtract(gap));
  }

  Future<void> pumpHome(
    WidgetTester tester, {
    String? uid = treatment,
    bool homeSelected = true,
    bool? enabled = true,
    bool unreadable = false,
    bool offstage = false,
  }) async {
    if (tester.binding.lifecycleState != AppLifecycleState.resumed) {
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    }
    await tester.pumpWidget(MaterialApp(
      theme: buildOmiTheme(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(
          backgroundColor: OmiColors.surface0,
          body: ChangeNotifierProvider<DeviceProvider>.value(
              value: device,
              child: Offstage(
                  offstage: offstage,
                  child: Column(children: [
                    if (homeSelected) const SizedBox.shrink(),
                    PendantReconnectNudgeRow(
                      key: const ValueKey('nudge_fixture'),
                      uid: uid,
                      createdAt: DateTime.now().subtract(const Duration(days: 60)),
                      paying: false,
                      homeSelected: homeSelected,
                      pendantConnected: false,
                      readFlag: (_) async {
                        flagReads++;
                        if (unreadable) throw StateError('flag read failed');
                        return enabled;
                      },
                      emit: emitted.add,
                      devicePage: const Scaffold(body: Text('Device settings fixture')),
                    ),
                    if (!homeSelected) const SizedBox.shrink(),
                  ])))),
    ));
    await tester.pumpAndSettle();
  }

  List<String> eventNames() => emitted.map((event) => event.wireName).toList();

  testWidgets('eligible treatment renders once, logs the same context, and dismisses on Home', (tester) async {
    seed(type: DeviceType.friendPendant);
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsOneWidget);
    expect(find.text('Connect your Omi'), findsOneWidget);
    expect(find.byType(HomeRowShell), findsOneWidget);
    expect(find.textContaining('Not connected since '), findsOneWidget);
    expect(eventNames(), [eligibleName, shownName]);
    expect(emitted[1].properties, emitted[0].properties);
    expect(preferences.pendantReconnectNudgeLastShownAt, greaterThan(0));
    expect(preferences.pendantDropoffSurfaceLastDay, isNotEmpty);

    await pumpHome(tester);
    expect(eventNames(), [eligibleName, shownName]);
    expect(flagReads, 1);

    await tester.tap(find.byKey(const ValueKey('pendant_reconnect_nudge_dismiss')));
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsNothing);
    expect(find.text('Device settings fixture'), findsNothing);
    expect(device.attempts, isEmpty);
    expect(eventNames(), [eligibleName, shownName, 'Pendant Reconnect Nudge Dismissed']);
    expect(emitted.last.properties, emitted.first.properties);
  });

  testWidgets('swiping the row dismisses once without starting a reconnect', (tester) async {
    seed();
    await pumpHome(tester);
    await tester.drag(find.byKey(rowKey), const Offset(-650, 0));
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsNothing);
    expect(device.attempts, isEmpty);
    expect(eventNames(), [eligibleName, shownName, 'Pendant Reconnect Nudge Dismissed']);
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsNothing);
  });

  testWidgets('an offstage row spends neither the daily claim nor the 30-day cap', (tester) async {
    seed();
    await pumpHome(tester, offstage: true);
    expect(flagReads, 1);
    expect(emitted, isEmpty);
    expect(preferences.pendantReconnectNudgeLastEnrolledAt, 0);
    expect(preferences.pendantReconnectNudgeLastShownAt, 0);
    expect(preferences.pendantDropoffSurfaceLastDay, isEmpty);
    await pumpHome(tester);
    expect(eventNames(), [eligibleName, shownName]);
  });

  testWidgets('tapping the row starts reconnect, opens device settings and consumes the row', (tester) async {
    seed();
    await pumpHome(tester);
    await tester.tap(find.byKey(rowKey));
    expect(device.attempts, ['pendant_reconnect_nudge']);
    await tester.pumpAndSettle();
    expect(find.text('Device settings fixture'), findsOneWidget);
    expect(eventNames(), [eligibleName, shownName, 'Pendant Reconnect Nudge Tapped']);
    expect(emitted.last.properties, emitted.first.properties);
    Navigator.of(tester.element(find.text('Device settings fixture'))).pop();
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsNothing);
  });

  testWidgets('holdout enrolls once per cooldown and sees no row on a later resume', (tester) async {
    seed(uid: holdout);
    await pumpHome(tester, uid: holdout, homeSelected: false);
    expect(flagReads, 0);
    await pumpHome(tester, uid: holdout);
    expect(find.byKey(rowKey), findsNothing);
    expect(eventNames(), [eligibleName]);
    expect(emitted.single.properties['arm'], 'holdout');
    await pumpHome(tester, uid: holdout);
    expect(eventNames(), [eligibleName]);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpAndSettle();
    expect(eventNames(), [eligibleName]);
    expect(flagReads, 1);
    expect(preferences.pendantReconnectNudgeLastEnrolledAt, greaterThan(0));
    expect(preferences.pendantReconnectNudgeLastShownAt, 0);
    expect(preferences.pendantDropoffSurfaceLastDay, isEmpty);
  });

  testWidgets('a gap under 72 hours is silent', (tester) async {
    seed(gap: const Duration(hours: 71));
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsNothing);
    expect(emitted, isEmpty);
    expect(flagReads, 0);
  });

  testWidgets('a pending row survives switching away from and back to Home', (tester) async {
    seed();
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsOneWidget);
    final shownAt = preferences.pendantReconnectNudgeLastShownAt;

    await pumpHome(tester, homeSelected: false);
    expect(find.byKey(rowKey), findsNothing);
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsOneWidget);
    expect(eventNames(), [eligibleName, shownName]);
    expect(preferences.pendantReconnectNudgeLastShownAt, shownAt);
    expect(flagReads, 1);
  });

  testWidgets('a pending row survives app resume and can still be dismissed', (tester) async {
    seed();
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsOneWidget);
    final shownAt = preferences.pendantReconnectNudgeLastShownAt;

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsOneWidget);
    expect(eventNames(), [eligibleName, shownName]);
    expect(preferences.pendantReconnectNudgeLastShownAt, shownAt);
    expect(flagReads, 2);

    await tester.tap(find.byKey(const ValueKey('pendant_reconnect_nudge_dismiss')));
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsNothing);
    expect(eventNames(), [eligibleName, shownName, 'Pendant Reconnect Nudge Dismissed']);
    expect(flagReads, 2);
  });

  testWidgets('reselecting Home evaluates a gap that crossed 72 hours on another tab', (tester) async {
    seed(gap: const Duration(hours: 71));
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsNothing);
    expect(flagReads, 0);

    await pumpHome(tester, homeSelected: false);
    seed(gap: const Duration(hours: 73));
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsOneWidget);
    expect(eventNames(), [eligibleName, shownName]);
    expect(flagReads, 1);
  });

  testWidgets('returning to the Home route reevaluates eligibility', (tester) async {
    seed(gap: const Duration(hours: 71));
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsNothing);
    expect(flagReads, 0);

    final navigator = Navigator.of(tester.element(find.byType(PendantReconnectNudgeRow)));
    final routeClosed =
        navigator.push<void>(MaterialPageRoute(builder: (_) => const Scaffold(body: Text('Other route'))));
    await tester.pumpAndSettle();
    seed(gap: const Duration(hours: 73));
    navigator.pop();
    await tester.pumpAndSettle();
    await routeClosed;
    expect(find.byKey(rowKey), findsOneWidget);
    expect(eventNames(), [eligibleName, shownName]);
    expect(flagReads, 1);
  });

  testWidgets('the persisted cap suppresses treatment on Home', (tester) async {
    seed();
    preferences.pendantReconnectNudgeLastShownAt =
        DateTime.now().subtract(const Duration(days: 29)).millisecondsSinceEpoch;
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsNothing);
    expect(emitted, isEmpty);
    expect(flagReads, 0);
  });

  testWidgets('a second account on the installation shares the shown cooldown', (tester) async {
    seed();
    await pumpHome(tester);
    final shownAt = preferences.pendantReconnectNudgeLastShownAt;
    expect(shownAt, greaterThan(0));

    seed(uid: otherTreatment);
    preferences.pendantDropoffSurfaceLastDay = '';
    expect(preferences.pendantReconnectNudgeLastEnrolledAt, 0);
    await pumpHome(tester, uid: otherTreatment);
    expect(find.byKey(rowKey), findsNothing);
    expect(preferences.pendantReconnectNudgeLastShownAt, shownAt);
    expect(eventNames(), [eligibleName, shownName]);
    expect(flagReads, 1);
  });

  testWidgets('a missing pendant skips the flag and a saved pairing reevaluates Home', (tester) async {
    preferences.uid = treatment;

    await pumpHome(tester);
    expect(flagReads, 0);

    seed();
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsOneWidget);
    expect(flagReads, 1);
  });

  testWidgets('stale true cannot restore a row after a switch-off', (tester) async {
    seed();
    await pumpHome(tester);
    await pumpHome(tester, enabled: false);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsNothing);
    expect(eventNames(), [eligibleName, shownName]);
  });

  testWidgets('another pendant or account cannot inherit an old offline interval', (tester) async {
    seed();
    preferences.uid = otherTreatment;
    await pumpHome(tester, uid: otherTreatment);
    expect(flagReads, 0);
    preferences.uid = treatment;
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsOneWidget);
    preferences.btDevice = BtDevice(id: 'replacement', name: 'Omi', type: DeviceType.omi, rssi: 0);
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsNothing);
    expect(preferences.pendantOfflineSince, 0);
  });

  testWidgets('a reconnect while reading the flag invalidates the gap', (tester) async {
    seed();
    await tester.pumpWidget(MaterialApp(
        home: PendantReconnectNudgeRow(
      uid: treatment,
      createdAt: null,
      paying: null,
      homeSelected: true,
      pendantConnected: false,
      readFlag: (_) async {
        preferences.recordPendantLink(preferences.btDevice);
        return true;
      },
      emit: emitted.add,
    )));
    await tester.pumpAndSettle();
    expect(emitted, isEmpty);
    expect(find.byKey(rowKey), findsNothing);
  });

  testWidgets('a new sync alert on resume invalidates a pending row', (tester) async {
    seed();
    await pumpHome(tester);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    preferences.lastSyncAlertTimestamp = preferences.pendantReconnectNudgeLastShownAt + 1;
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpAndSettle();
    expect(find.byKey(rowKey), findsNothing);
    expect(flagReads, 1);
  });

  testWidgets('Omi variants do not start a pendant gap or inherit one from an old classification', (tester) async {
    seed();
    final original = preferences.btDevice;
    for (final model in ['Omi DevKit 2', 'Omi Neo', 'Omi Glass', 'Friend DevKit']) {
      preferences.btDevice = original.copyWith(modelNumber: model);
      await pumpHome(tester);
      expect(flagReads, 0);
      expect(find.byKey(rowKey), findsNothing);
      preferences.recordPendantLink(original);
      preferences.recordPendantLink(preferences.btDevice,
          disconnectedAt: DateTime.now().subtract(const Duration(days: 4)));
      expect(preferences.pendantOfflineSince, 0);
    }
  });

  testWidgets('same-day suppression skips the flag', (tester) async {
    seed();
    preferences.pendantDropoffSurfaceLastDay = DateTime.now().toIso8601String().split('T').first;
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsNothing);
    expect(emitted, isEmpty);
    expect(flagReads, 0);
  });

  testWidgets('a definitive off answer is silent and throttles immediate resumes', (tester) async {
    seed();
    await pumpHome(tester, enabled: false);
    expect(find.byKey(rowKey), findsNothing);
    expect(emitted, isEmpty);
    expect(flagReads, 1);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpHome(tester, enabled: false);
    expect(find.byKey(rowKey), findsNothing);
    expect(emitted, isEmpty);
    expect(preferences.pendantReconnectNudgeLastShownAt, 0);
    expect(flagReads, 1);
  });

  testWidgets('an unavailable flag retries once after identity can settle', (tester) async {
    seed();
    await pumpHome(tester, enabled: null);
    expect(emitted, isEmpty);
    expect(flagReads, 1);
    await pumpHome(tester);
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();
    expect(eventNames(), [eligibleName, shownName]);
    expect(flagReads, 2);
  });

  testWidgets('an unreadable flag fails closed after the bounded retry', (tester) async {
    seed();
    await pumpHome(tester, unreadable: true);
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();
    await pumpHome(tester);
    expect(find.byKey(rowKey), findsNothing);
    expect(emitted, isEmpty);
    expect(flagReads, 2);
  });

  testWidgets('signed-out Home never reads the flag or emits', (tester) async {
    seed();
    await pumpHome(tester, uid: null);
    expect(flagReads, 0);
    expect(find.byKey(rowKey), findsNothing);
    expect(emitted, isEmpty);
  });
}
