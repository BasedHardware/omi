// Exercises both stages of the Home setup row against the real prompt slot.
// Provider fixtures represent a connected pendant and a confirmed trial.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';

class _Pendant extends ChangeNotifier implements DeviceProvider {
  @override
  final pairedDevice = BtDevice(id: 'test', name: 'Omi', type: DeviceType.omi, rssi: -50);
  @override
  BtDevice? get connectedDevice => pairedDevice;
  @override
  bool get isConnected => true;
  @override
  bool get hasRememberedDevice => true;
  @override
  bool get havingNewFirmware => false;
  @override
  bool get supportsInteractiveTutorial => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<void> _mount(WidgetTester tester, {required bool hasVoice, bool trial = true}) async {
  SharedPreferences.setMockInitialValues({'uid': 'owner'});
  await SharedPreferencesUtil.init();
  final start = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 1200;
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<HomeProvider>(
          create: (_) => HomeProvider()
            ..hasSpeakerProfile = hasVoice
            ..speakerProfileKnown = true),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => _Pendant()),
      ChangeNotifierProvider<UsageProvider>(
          create: (_) => UsageProvider()
            ..debugSetSubscription(UserSubscriptionResponse(
              subscription: Subscription(
                  plan: PlanType.unlimitedV2,
                  status: SubscriptionStatus.active,
                  trialStart: trial ? start : null,
                  trialEnd: trial ? start + 86400 : null),
              transcriptionSecondsUsed: 0,
              transcriptionSecondsLimit: 0,
              wordsTranscribedUsed: 0,
              wordsTranscribedLimit: 0,
              insightsGainedUsed: 0,
              insightsGainedLimit: 0,
            ))),
    ],
    child: MaterialApp(
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const Scaffold(body: HomePromptHeading(heading: Text('Today'), child: HomePromptSlot()))),
  ));
  await tester.pump();
}

void main() {
  final voice = find.text('Teach Omi your voice');
  final guide = find.text('How to Use Your Omi');
  final close = find.byKey(const ValueKey('home-setup-dismiss'));

  testWidgets('close voice, show guide in its place, close guide', (tester) async {
    await _mount(tester, hasVoice: false);
    expect(find.text('Today'), findsOneWidget);
    expect(voice, findsOneWidget);
    expect(guide, findsNothing);
    await tester.tap(close);
    await tester.pump();
    expect(voice, findsNothing);
    expect(guide, findsOneWidget);
    await tester.tap(close);
    await tester.pump();
    expect(guide, findsNothing);
    expect(voice, findsNothing);
    expect(find.text('Today'), findsNothing);
  });

  testWidgets('known voice goes directly to the guide', (tester) async {
    await _mount(tester, hasVoice: true);
    expect(voice, findsNothing);
    expect(guide, findsOneWidget);
  });

  testWidgets('paid owner outside a trial has no guide on an ordinary visit', (tester) async {
    await _mount(tester, hasVoice: true, trial: false);
    expect(guide, findsNothing);
  });
}
