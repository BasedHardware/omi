import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../support/on_device_fakes.dart';

class _Capture extends Fake implements CaptureProvider {
  @override
  bool freemiumThresholdReached = false;
  @override
  bool get freemiumRequiresUserAction => freemiumThresholdReached;
}

// Use the real queue and its display predicate. Replace the presenter so dismissal
// can be driven without loading storefront copy or making a billing request.
class _PromptQueue extends PromptQueue {
  _PromptQueue(BuildContext Function() readContext) : super(contextProvider: readContext);

  int offers = 0;
  int displays = 0;
  Completer<void>? _dismissal;

  @override
  bool enqueue(
    String id,
    int priority, {
    required PromptPresenter show,
    bool Function()? canShowNow,
    bool phoneWide = false,
  }) {
    final queued = super.enqueue(id, priority, canShowNow: canShowNow, phoneWide: phoneWide, show: (_) {
      expect(id, kFreemiumPlansPromptId);
      displays++;
      _dismissal = Completer<void>();
      return _dismissal!.future;
    });
    if (queued) offers++;
    return queued;
  }

  void dismiss() {
    _dismissal?.complete();
    _dismissal = null;
  }
}

class _Scenario {
  final usage = UsageProvider(subscriptionRequest: () async => null);
  final capture = _Capture();
  late BuildContext context;
  late final queue = _PromptQueue(() => context)..blocked = () => recording;
  late FreemiumSwitchHandler handler = FreemiumSwitchHandler(queue: queue);
  bool recording = false;

  Future<void> mount(WidgetTester tester) async {
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: Builder(builder: (context) {
        this.context = context;
        return const SizedBox();
      }),
    ));
    addTearDown(() {
      queue.dismiss();
      handler.dispose();
      usage.dispose();
    });
  }

  void setPlan(PlanType plan, String mode, String reason, {int? currentPeriodEnd}) {
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active, currentPeriodEnd: currentPeriodEnd),
      transcriptionSecondsUsed: 3600,
      transcriptionSecondsLimit: 3600,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(mode: mode, reason: reason),
    ));
  }

  void captureChanged({required bool recording}) {
    this.recording = recording;
    handler.checkAndShowPaywall(context, capture);
    queue.pump();
  }

  void recreateHandler() {
    handler.dispose();
    handler = FreemiumSwitchHandler(queue: queue);
  }
}

void main() {
  final originalController = OnDeviceTranscriptionController.instance;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().saveString('uid', 'synthetic-user');
    FreemiumTranscriptionService().resetDialogShownFlag();
    OnDeviceTranscriptionController.instance = OnDeviceTranscriptionController(model: FakeOnDeviceModel())
      ..debugActivate(storefront: false);
  });

  tearDown(() {
    OnDeviceTranscriptionController.instance.dispose();
    OnDeviceTranscriptionController.instance = originalController;
  });

  testWidgets('a sent code with no answer holds the limit offer back, and it comes once the code is refused',
      (tester) async {
    final scenario = _Scenario();
    await scenario.mount(tester);
    scenario.setPlan(PlanType.basic, TranscriptionAllowanceSnapshot.modeOnDevice, planAllowanceExhaustedReason);
    scenario.capture.freemiumThresholdReached = true;
    scenario.usage.addPendingCode('OMI-TEST-CODE');
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 0);
    scenario.usage.removePendingCode('OMI-TEST-CODE');
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 1);
  });

  testWidgets('P-Plus meter warning appears at most once per subscription period', (tester) async {
    final scenario = _Scenario();
    await scenario.mount(tester);
    scenario.setPlan(
      PlanType.plus,
      TranscriptionAllowanceSnapshot.modeOnDevice,
      planAllowanceExhaustedReason,
      currentPeriodEnd: 1800000000,
    );
    scenario.capture.freemiumThresholdReached = true;
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 1);
    expect(scenario.queue.displays, 1);
    scenario.queue.dismiss();
    await tester.pump();

    // A capture-session reset and a rebuilt handler must not repeat the same paid-period warning.
    scenario.handler.resetDialogFlag();
    scenario.recreateHandler();
    scenario.captureChanged(recording: true);
    scenario.setPlan(
      PlanType.plus,
      TranscriptionAllowanceSnapshot.modeOnDevice,
      planAllowanceExhaustedReason,
      currentPeriodEnd: 1800000000,
    );
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 1);
    expect(scenario.queue.displays, 1);

    // A period refresh makes the warning eligible even if the threshold stays active.
    scenario.setPlan(
      PlanType.plus,
      TranscriptionAllowanceSnapshot.modeOnDevice,
      planAllowanceExhaustedReason,
      currentPeriodEnd: 1802592000,
    );
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 2);
    expect(scenario.queue.displays, 2);
    scenario.queue.dismiss();
    await tester.pump();
  });

  for (final plan in [PlanType.architect, PlanType.unlimited]) {
    testWidgets('P-Unlimited (${plan.wireName}) never prompts during transient or managed allowance', (tester) async {
      final scenario = _Scenario();
      await scenario.mount(tester);
      scenario.setPlan(plan, TranscriptionAllowanceSnapshot.modeOnDevice, 'allowance_unavailable');
      scenario.captureChanged(recording: true);
      scenario.captureChanged(recording: false);
      final transientCount = scenario.queue.offers;
      scenario.queue.dismiss();
      await tester.pump();

      scenario.setPlan(plan, TranscriptionAllowanceSnapshot.modeManaged, 'within_allowance');
      scenario.captureChanged(recording: false);
      expect(scenario.queue.offers - transientCount, 0, reason: 'managed allowance');
      expect(transientCount, 0, reason: 'transient unavailable allowance');
    });
  }

  testWidgets('F-control displays exactly one free-cap prompt after capture and dismissal', (tester) async {
    final scenario = _Scenario();
    await scenario.mount(tester);
    scenario.setPlan(PlanType.basic, TranscriptionAllowanceSnapshot.modeOnDevice, planAllowanceExhaustedReason);
    scenario.captureChanged(recording: true);
    expect(scenario.queue.pendingIds, [kFreemiumPlansPromptId]);
    expect(scenario.queue.displays, 0);
    scenario.captureChanged(recording: false);
    expect(scenario.queue.displays, 1);
    scenario.queue.dismiss();
    await tester.pump();

    scenario.captureChanged(recording: true);
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 1);
    expect(scenario.queue.displays, 1);
  });

  testWidgets('Plus can still receive its explicit capture-meter warning', (tester) async {
    final scenario = _Scenario();
    await scenario.mount(tester);
    scenario.setPlan(PlanType.plus, TranscriptionAllowanceSnapshot.modeManaged, 'within_allowance',
        currentPeriodEnd: 1800000000);
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 0);

    scenario.capture.freemiumThresholdReached = true;
    scenario.captureChanged(recording: false);
    expect(scenario.queue.offers, 1);
    expect(scenario.queue.displays, 1);
    scenario.queue.dismiss();
    await tester.pump();
  });

  testWidgets('display rechecks a queued free-cap prompt when a paid entitlement arrives', (tester) async {
    final scenario = _Scenario();
    await scenario.mount(tester);
    scenario.setPlan(PlanType.basic, TranscriptionAllowanceSnapshot.modeOnDevice, planAllowanceExhaustedReason);
    scenario.captureChanged(recording: true);
    expect(scenario.queue.pendingIds, [kFreemiumPlansPromptId]);

    scenario.setPlan(PlanType.architect, TranscriptionAllowanceSnapshot.modeOnDevice, 'allowance_unavailable');
    scenario.captureChanged(recording: false);
    final displays = scenario.queue.displays;
    scenario.queue.dismiss();
    await tester.pump();
    expect(displays, 0);
  });
}
