import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/on_device/free_cap_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';

/// The plan-choice row in the real Home shell (header, device pill, prompt slot, Ask Omi bar).
/// With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'render-uid'});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  final row = find.byKey(const ValueKey('plan_choice_row'));

  UsageProvider usage({required TranscriptionAllowanceSnapshot allowance, PaymentIssue? paymentIssue}) {
    final provider = UsageProvider()
      ..debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 18000,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        transcriptionAllowance: allowance,
        paymentIssue: paymentIssue,
      ));
    addTearDown(provider.dispose);
    return provider;
  }

  const credit = TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'support_credit', remainingSeconds: 250000);
  const spent =
      TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);

  for (final brightness in Brightness.values) {
    final theme = brightness.name;
    final offset = brightness == Brightness.light ? 0 : 3;
    String name(int index, String slug) => '${(index + offset).toString().padLeft(3, '0')}-mobile-ios-$slug-$theme';

    testWidgets('Home asks how to continue while the cloud still transcribes ($theme)', (tester) async {
      await pumpHomeShell(
        tester,
        brightness: brightness,
        providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage(allowance: credit))],
      );
      expect(row, findsOneWidget);
      expect(find.text('Omi is still recording'), findsNothing);
      expect(find.text('Omi Pro or on this phone'), findsOneWidget);
      await captureRenderFrame(tester, name(1, 'home-plan-choice'));
    });

    testWidgets('the row asks first when a trial could not be charged ($theme)', (tester) async {
      await pumpHomeShell(
        tester,
        brightness: brightness,
        providers: [
          ChangeNotifierProvider<UsageProvider>.value(
            value: usage(
              allowance: credit,
              paymentIssue: const PaymentIssue(
                status: 'past_due',
                plan: PlanType.unlimited,
                kind: PaymentIssue.trialChargeDeclined,
              ),
            ),
          ),
        ],
      );
      expect(row, findsOneWidget);
    });

    testWidgets('Home says the phone took over ($theme)', (tester) async {
      await PhoneTranscriptionChoice.adopt(
        const CustomSttConfig(provider: SttProvider.onDeviceWhisper, language: 'en'),
        SharedPreferencesUtil(),
      );
      await pumpHomeShell(
        tester,
        brightness: brightness,
        providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage(allowance: spent))],
      );
      expect(row, findsOneWidget);
      expect(find.text('Transcribing on this phone'), findsOneWidget);
      await captureRenderFrame(tester, name(2, 'home-phone-took-over'));
    });

    testWidgets('the sheet the row opens ($theme)', (tester) async {
      await pumpSheetOnShell(
        tester,
        (context) => showFreeCapSheet(context),
        brightness: brightness,
        providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage(allowance: credit))],
      );
      expect(find.byKey(const Key('free_cap_upgrade')), findsOneWidget);
      await captureRenderFrame(tester, name(3, 'plan-choice-sheet'));
    });
  }
}
