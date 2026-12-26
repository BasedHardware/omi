import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/widgets/feedback_prompt_policy.dart';
import 'package:omi/pages/conversation_detail/widgets/summary_tab.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';

// A separate isolate from feedback_prompt_sheet_test.dart on purpose:
// Env.init writes a late final, so this file initializes Env with an Intercom
// app id while that file initializes it without one. A configured messenger
// also needs its platform SDK key and successful initialization.
String? _platformKey = 'test-intercom-key';

class _EnvWithIntercom implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => null;
  @override
  String? get intercomAppId => 'test-intercom-app';
  @override
  String? get intercomIOSApiKey => _platformKey;
  @override
  String? get intercomAndroidApiKey => _platformKey;
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

void main() {
  setUpAll(() => Env.init(_EnvWithIntercom()));

  setUp(() async {
    // Create and drain the identity queue outside the widget test's fake-async zone.
    await IntercomManager.instance.disposeForTesting();
    VisibilityDetectorController.instance.updateInterval = Duration.zero;
    SharedPreferences.setMockInitialValues({});
    AnalyticsManager().bindIdentity('feedback-test-owner');
    ProductTelemetry.instance = ProductTelemetry(emit: (_) {});
  });

  for (final scenario in [
    (name: 'chat row stays hidden before Intercom initializes', initialize: false, configured: true),
    (name: 'chat row appears in the sheet when Intercom is available', initialize: true, configured: true),
    (name: 'chat row stays hidden without the platform SDK key', initialize: true, configured: false),
  ]) {
    testWidgets(scenario.name, (tester) async {
      _platformKey = scenario.configured ? 'test-intercom-key' : null;
      final manager = IntercomManager.instance;
      const channel = MethodChannel('maido.io/intercom');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final nativeCalls = <String>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        nativeCalls.add(call.method);
        expect(call.method, 'initialize');
        return null;
      });
      addTearDown(() async {
        await manager.disposeForTesting();
        messenger.setMockMethodCallHandler(channel, null);
        _platformKey = 'test-intercom-key';
      });
      manager.allowStart();
      if (scenario.initialize) await tester.runAsync(manager.initIntercom);
      final available = scenario.initialize && scenario.configured;
      expect(manager.isIntercomEnabled, available);
      expect(nativeCalls, [if (available) 'initialize']);

      // Constructed inside the body's zone; see feedback_prompt_sheet_test.dart.
      FeedbackPromptPolicy.instance = FeedbackPromptPolicy(sampleFraction: 1, ownerKey: () => 'feedback-test-owner');
      final calls = <_Captured>[];
      await tester.pumpWidget(
        MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: CustomScrollView(
              slivers: [
                RecordingQualityFeedbackPrompt(recordingId: 'conversation-0', submitFeedback: _submitter(calls)),
              ],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('recording_feedback_give_feedback')));
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('feedback_chat_with_us')), available ? findsOneWidget : findsNothing);
      expect(calls, isEmpty);
    });
  }
}

class _Captured {
  _Captured(this.kind, this.targetId, this.value, this.reason, this.feedbackId);
  final MobileFeedbackKind kind;
  final String targetId;
  final int value;
  final MobileFeedbackReason? reason;
  final String? feedbackId;
}

MobileFeedbackSubmit _submitter(List<_Captured> calls) {
  return ({
    required kind,
    required targetId,
    required value,
    reason,
    correlationId,
    feedbackId,
    required targetKind,
  }) async {
    calls.add(_Captured(kind, targetId, value, reason, feedbackId));
    return MobileFeedbackReceipt(feedbackId: feedbackId ?? 'feedback-1', eventId: 'event-1', created: true);
  };
}
