import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/pages/onboarding/without_pendant/ai_proof_step.dart';
import 'package:omi/pages/onboarding/without_pendant/setup_choice_step.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../helpers/render_shells.dart';

const _uid = 'without-pendant';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil()
      ..uid = _uid
      ..givenName = 'Nora';
    addTearDown(AnalyticsManager.resetForTesting);
    await AnalyticsManager().optOutTracking();
  });

  Future<List<String>> pump(WidgetTester tester) async {
    final finished = <String>[];
    await pumpRenderApp(
      tester,
      PocketOnboardingFlow(
        key: UniqueKey(),
        onComplete: ({required paywallShown}) async {
          finished.add('done');
          return true;
        },
      ),
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider(create: (_) => DeviceProvider()),
        ChangeNotifierProvider(create: (_) => UsageProvider()),
      ],
    );
    return finished;
  }

  Future<void> tap(WidgetTester tester, String key) async {
    await tester.ensureVisible(find.byKey(Key(key)));
    await tester.tap(find.byKey(Key(key)));
    await settleRenderFrames(tester);
  }

  testWidgets('without a pendant: choose, pick the AI, see it work, done', (tester) async {
    final finished = await pump(tester);
    expect(find.byType(SetupChoiceStep), findsOneWidget);
    await tap(tester, 'setup_choice_ai');
    expect(find.byType(AiToolsStep), findsOneWidget);
    expect(find.byType(PermissionPrimingStep), findsNothing);
    await tap(tester, 'ai_tools_skip');
    expect(find.byType(AiProofStep), findsOneWidget);

    // A relaunch in the AI app's sign-in comes back to the same step, not to the pendant's.
    await tester.pumpWidget(const SizedBox());
    expect(PocketOnboardingFlow.resumesPastPairing(_uid), isFalse);
    await pump(tester);
    expect(find.byType(AiProofStep), findsOneWidget);
    await tester.binding.handlePopRoute();
    await settleRenderFrames(tester);
    expect(find.byType(AiToolsStep), findsOneWidget);
    await tester.binding.handlePopRoute();
    await settleRenderFrames(tester);
    expect(find.byType(SetupChoiceStep), findsOneWidget);
    expect(finished, isEmpty);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('with a pendant the steps are the ones from before', (tester) async {
    await pump(tester);
    await tap(tester, 'setup_choice_pendant');
    expect(find.byType(PermissionPrimingStep), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('leaving the proof step finishes the setup', (tester) async {
    await pump(tester);
    await tap(tester, 'setup_choice_ai');
    await tap(tester, 'ai_tools_none');
    final finished = await pump(tester);
    await tap(tester, 'ai_proof_skip');
    expect(finished, ['done']);
    await tester.pumpWidget(const SizedBox());
  });
}
