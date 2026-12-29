import 'dart:async';
import 'dart:math' as math;

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/gestures.dart' show kDoubleTapTimeout;
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/pages/settings/widgets/cancel_flow_offer.dart';
import 'package:omi/pages/settings/widgets/leave_flow_widgets.dart';
import 'package:omi/pages/settings/widgets/paid_cancel_offer.dart';
import 'package:omi/pages/settings/widgets/superwall_cancel_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/other/temp.dart';

const _stepCount = 3;

/// Subscription cancellation: reason → feedback → consequences. A pushed page, not a sheet; each
/// step is its own route, so the iOS edge swipe and system back step back one step. This widget
/// is step 1 and owns the flow; [show] resolves `true` when the subscription was cancelled.
class CancelSubscriptionFlow extends StatefulWidget {
  const CancelSubscriptionFlow({
    super.key,
    this.loadOffer,
    this.loadTestOffer,
    this.acceptTestOffer,
    this.devicePage,
    this.loadPaidOffer,
    this.acceptPaidOffer,
  });

  /// Hermetic preview/test seam; production reads the retention endpoint.
  final Future<wire.GeneratedRetentionOfferResponse?> Function()? loadOffer;

  /// Hermetic seams for the cancel-flow test; production calls `/v1/payments/cancel-flow-offer`.
  final Future<wire.GeneratedCancelFlowOfferResponse?> Function(String? reason)? loadTestOffer;
  final Future<bool> Function(String? reason)? acceptTestOffer;

  /// The page Check My Omi opens; tests swap in a plain page. Defaults to [DeviceSettings].
  final Widget Function()? devicePage;
  final LoadPaidOffer? loadPaidOffer;
  final AcceptPaidOffer? acceptPaidOffer;

  /// The Superwall-drawn flow for the readers it has a screen for ([SuperwallCancelPage]); this flow for
  /// everyone else, and whenever Superwall shows nothing.
  static Future<bool?> show(BuildContext context) async {
    final served = await SuperwallCancelPage.showInstead(context);
    if (served != null || !context.mounted) return served;
    return Navigator.of(context).push<bool>(omiPageRoute(builder: (_) => const CancelSubscriptionFlow()));
  }

  @override
  State<CancelSubscriptionFlow> createState() => _CancelSubscriptionFlowState();
}

/// What the reader has entered so far, shared by the three steps.
class _CancelFlow {
  _CancelFlow(
      {this.loadOffer,
      this.loadTestOffer,
      this.acceptTestOffer,
      this.devicePage,
      required this.paidLookup,
      this.acceptPaidOffer});
  final Future<wire.GeneratedRetentionOfferResponse?> Function()? loadOffer;
  final Future<wire.GeneratedCancelFlowOfferResponse?> Function(String? reason)? loadTestOffer;
  final Future<bool> Function(String? reason)? acceptTestOffer;
  final Widget Function()? devicePage;
  final PaidOfferLookup paidLookup;
  final AcceptPaidOffer? acceptPaidOffer;
  final exit = LeaveFlowExit();
  final details = TextEditingController();
  String? reason;

  /// The last step showed the free-trial notice; the step-1 abandon carries it.
  bool trialNotice = false;

  void dispose() => details.dispose();
}

class _CancelSubscriptionFlowState extends State<CancelSubscriptionFlow> {
  late final _flow = _CancelFlow(
    loadOffer: widget.loadOffer,
    loadTestOffer: widget.loadTestOffer,
    acceptTestOffer: widget.acceptTestOffer,
    devicePage: widget.devicePage,
    paidLookup: PaidOfferLookup(context.read<UsageProvider?>()?.subscription?.subscription, widget.loadPaidOffer),
    acceptPaidOffer: widget.acceptPaidOffer,
  );

  static const _reasons = [
    _Reason('too_expensive', FontAwesomeIcons.wallet),
    _Reason('not_using_enough', FontAwesomeIcons.clock),
    _Reason('missing_features', FontAwesomeIcons.puzzlePiece),
    _Reason('audio_quality', FontAwesomeIcons.microphone),
    _Reason('battery_drain', FontAwesomeIcons.batteryQuarter),
    _Reason('found_alternative', FontAwesomeIcons.arrowRightArrowLeft),
    _Reason('other', FontAwesomeIcons.ellipsis),
  ];

  @override
  void initState() {
    super.initState();
    PlatformManager.instance.analytics.subscriptionCancelFlowStarted();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _flow.exit.attach(context);
  }

  @override
  void dispose() {
    _flow.dispose();
    super.dispose();
  }

  String _label(String key) => switch (key) {
        'too_expensive' => context.l10n.cancelReasonTooExpensive,
        'not_using_enough' => context.l10n.cancelReasonNotUsing,
        'missing_features' => context.l10n.cancelReasonMissingFeatures,
        'audio_quality' => context.l10n.cancelReasonAudioQuality,
        'battery_drain' => context.l10n.cancelReasonBatteryDrain,
        'found_alternative' => context.l10n.cancelReasonFoundAlternative,
        'other' => context.l10n.cancelReasonOther,
        _ => key,
      };

  @override
  Widget build(BuildContext context) {
    final reason = _flow.reason;
    return LeaveFlowStepScaffold(
      step: 0,
      stepCount: _stepCount,
      title: context.l10n.whyAreYouCanceling,
      subtitle: context.l10n.cancelReasonSubtitle,
      onPopInvoked: (didPop) {
        if (didPop && !_flow.exit.finished) {
          PlatformManager.instance.analytics
              .subscriptionCancelAbandoned(step: 1, reason: _flow.reason, trialNotice: _flow.trialNotice);
        }
      },
      body: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final (i, r) in _reasons.indexed) ...[
              if (i > 0) const SizedBox(height: OmiSpacing.xs),
              LeaveFlowReasonTile(
                icon: r.icon,
                label: _label(r.key),
                selected: reason == r.key,
                onTap: () => setState(() => _flow.reason = r.key),
              ),
            ],
          ],
        ),
      ),
      actions: OmiButton(
        label: context.l10n.continueButton,
        expand: true,
        onPressed: reason == null
            ? null
            : () {
                PlatformManager.instance.analytics.subscriptionCancelReasonSelected(reason: reason);
                routeToPage(context, _CancelFeedbackStep(flow: _flow));
              },
      ),
    );
  }
}

/// Reasons a device check might fix; only these offer Check My Omi on the feedback step.
const _deviceCheckReasons = {'not_using_enough', 'audio_quality'};

/// A connected Omi, or one this account saved. A connected one uses the provider's capability-normalized
/// identity (an OmiGlass that advertises as Omi resolves as OpenGlass). Without an Omi, Device Settings
/// has nothing to check.
bool cancelFlowHasOmi(DeviceProvider? device) {
  final connected = device?.connectedDevice == null ? null : device?.capabilityNormalizedDevice;
  final identity =
      connected != null && connected.id.isNotEmpty ? connected : SharedPreferencesUtil().accountSavedDevice;
  return identity.id.isNotEmpty && DeviceConnectionFactory.resolveDeviceType(identity) == DeviceType.omi;
}

class _CancelFeedbackStep extends StatelessWidget {
  const _CancelFeedbackStep({required this.flow});

  final _CancelFlow flow;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final title = switch (flow.reason) {
      'too_expensive' => l10n.feedbackTitleTooExpensive,
      'missing_features' => l10n.feedbackTitleMissingFeatures,
      'audio_quality' => l10n.feedbackTitleAudioQuality,
      'battery_drain' => l10n.feedbackTitleBatteryDrain,
      'found_alternative' => l10n.feedbackTitleFoundAlternative,
      'not_using_enough' => l10n.feedbackTitleNotUsing,
      _ => l10n.tellUsMore,
    };
    final subtitle = switch (flow.reason) {
      'too_expensive' => l10n.feedbackSubtitleTooExpensive,
      'missing_features' => l10n.feedbackSubtitleMissingFeatures,
      'audio_quality' => l10n.feedbackSubtitleAudioQuality,
      'battery_drain' => l10n.feedbackSubtitleBatteryDrain,
      'found_alternative' => l10n.feedbackSubtitleFoundAlternative,
      'not_using_enough' => l10n.feedbackSubtitleNotUsing,
      _ => l10n.cancelReasonDetailHint,
    };
    void next() => routeToPage(context, _CancelConfirmStep(flow: flow));
    final reason = flow.reason;
    final field = LeaveFlowTextField(controller: flow.details, maxLength: 300);
    final offerCheck = reason != null &&
        _deviceCheckReasons.contains(reason) &&
        context.select<DeviceProvider?, bool>(cancelFlowHasOmi);

    return LeaveFlowStepScaffold(
      step: 1,
      stepCount: _stepCount,
      title: title,
      subtitle: subtitle,
      scrollActionsWhenCramped: true,
      // The field stays first in one Column, so a change in eligibility never rebuilds it (focus stays).
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          field,
          // Compact buttons pad their label by md; xs more lines it up with the field's xl gutter.
          if (offerCheck)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xs),
              child: OmiButton.tertiary(
                key: const ValueKey('cancel_check_my_omi'),
                label: l10n.cancelCheckMyOmi,
                size: OmiButtonSize.compact,
                maxLines: null,
                onPressed: () {
                  const TypedEvents().emit(SubscriptionCancelHelpTapped(
                      reason: SubscriptionCancelHelpTappedReason.values.firstWhere((r) => r.wireName == reason,
                          orElse: () => SubscriptionCancelHelpTappedReason.unknown)));
                  routeToPage(context, flow.devicePage?.call() ?? const DeviceSettings());
                },
              ),
            ),
        ],
      ),
      // One action: Skip for Now while the field is empty, Continue once there is feedback. Both go on.
      actions: ValueListenableBuilder<TextEditingValue>(
        valueListenable: flow.details,
        builder: (context, value, _) => value.text.trim().isEmpty
            // Wraps instead of cutting to "Skip for N…" at the largest text size.
            ? OmiButton.tertiary(label: l10n.skipForNow, expand: true, maxLines: null, onPressed: next)
            : OmiButton(label: l10n.continueButton, expand: true, maxLines: null, onPressed: next),
      ),
    );
  }
}

/// When the free trial of [sub] ends, while it is still running; null for a paid subscription (the usual flow).
DateTime? cancelFlowTrialEnd(Subscription? sub, DateTime now) {
  final end = sub?.trialEnd;
  if (sub == null || end == null || sub.status != SubscriptionStatus.active || !sub.plan.isPaid) return null;
  final at = DateTime.fromMillisecondsSinceEpoch(end * 1000);
  return at.isAfter(now) ? at : null;
}

class _CancelConfirmStep extends StatefulWidget {
  const _CancelConfirmStep({required this.flow});

  final _CancelFlow flow;

  @override
  State<_CancelConfirmStep> createState() => _CancelConfirmStepState();
}

class _CancelConfirmStepState extends State<_CancelConfirmStep> {
  bool _isCancelling = false;
  bool _isAcceptingOffer = false;

  /// The last failure, drawn above the buttons. A toast would cover Cancel Subscription while it is up.
  String? _error;
  wire.GeneratedRetentionOfferResponse? _offer;

  /// The cancel-flow test's offer arm (`CancelFlowOfferExperiment`); the live stay offer wins if both load.
  CancelFlowTestOffer? _testOffer;
  late final Future<PaidCancelOffer?> _paidDecision;
  PaidCancelOffer? _paidOffer;

  bool _left = false;

  Subscription? _current() => mounted && !_left && !_busy && !_flow.exit.finished
      ? context.read<UsageProvider>().subscription?.subscription
      : null;

  /// Set while the subscription being cancelled is still in its free trial: the trial notice and Keep My Trial.
  late final DateTime? _trialEnd;

  _CancelFlow get _flow => widget.flow;

  bool get _busy => _isCancelling || _isAcceptingOffer;

  void _started({bool cancelling = false}) => setState(() {
        _isCancelling = cancelling;
        _isAcceptingOffer = !cancelling;
        _error = null;
      });

  void _failed(String message) => setState(() {
        _isCancelling = _isAcceptingOffer = false;
        _error = message;
      });

  @override
  void initState() {
    super.initState();
    final sub = context.read<UsageProvider>().subscription?.subscription;
    _trialEnd = cancelFlowTrialEnd(sub, DateTime.now());
    if (_trialEnd != null) _flow.trialNotice = true;
    _paidDecision = _flow.paidLookup.resolve(_current);
    _paidDecision.then((offer) {
      if (mounted && offer != null) setState(() => _paidOffer = offer);
    });
    _loadOffer();
    _loadTestOffer();
  }

  /// Asks the server for this reader's arm. Control keeps today's screen; both arms record the exposure.
  Future<void> _loadTestOffer() async {
    final reason = _flow.reason;
    final response = await (_flow.loadTestOffer ?? payment_api.getCancelFlowOffer)(reason);
    if (response == null || await _paidDecision != null || !mounted || _left || _busy || _flow.exit.finished) return;
    final assignment = CancelFlowOfferExperiment.assignment(response);
    if (assignment == null) return;
    final (key, arm) = assignment;
    final offer = CancelFlowTestOffer.fromWire(response);
    // An offer answer missing its terms shows nothing and records nothing, so control stays clean.
    if (arm != 'control' && offer == null) return;
    CancelFlowOfferExperiment.recordExposure(arm, key: key);
    const TypedEvents().emit(SubscriptionCancelOfferShown(
      arm: arm == 'offer' ? SubscriptionCancelOfferShownArm.offer : SubscriptionCancelOfferShownArm.control,
      offer: SubscriptionCancelOfferShownOffer.values
          .firstWhere((o) => o.wireName == offer?.kind, orElse: () => SubscriptionCancelOfferShownOffer.none),
      reason: SubscriptionCancelOfferShownReason.values.firstWhere((r) => r.wireName == (reason ?? 'none'),
          orElse: () => SubscriptionCancelOfferShownReason.unknown),
    ));
    if (offer != null) setState(() => _testOffer = offer);
  }

  Future<void> _acceptTestOffer() async {
    final offer = _testOffer;
    if (offer == null || _busy) return;
    if (!await offer.confirm(context) || !mounted) return;
    _started();
    final ok = await (_flow.acceptTestOffer ?? payment_api.acceptCancelFlowOffer)(_flow.reason);
    const TypedEvents().emit(SubscriptionCancelOfferAccepted(
      offer: SubscriptionCancelOfferAcceptedOffer.values.firstWhere((o) => o.wireName == offer.kind),
      outcome: ok ? SubscriptionCancelOfferAcceptedOutcome.applied : SubscriptionCancelOfferAcceptedOutcome.failed,
    ));
    if (!mounted) return;
    if (ok) {
      await context
          .read<UsageProvider>()
          .refreshAfterCancelOffer(priceChanged: offer.kind == CancelFlowTestOffer.switchToYearly);
      if (!mounted) return;
      OmiFeedback.confirm(context, offer.appliedMessage(context));
      _flow.exit.close(context, false);
    } else {
      _failed(context.l10n.anErrorOccurredTryAgain);
    }
  }

  Future<void> _loadOffer() async {
    final offer = await (_flow.loadOffer ?? payment_api.getRetentionOffer)();
    if (offer == null ||
        !offer.eligible ||
        offer.discountedAmount == null ||
        await _paidDecision != null ||
        !mounted ||
        _left ||
        _busy ||
        _flow.exit.finished) {
      return;
    }
    setState(() => _offer = offer);
    PlatformManager.instance.analytics
        .track('Retention Offer Shown', properties: {'reason': _flow.reason, 'percent_off': offer.percentOff});
  }

  String _monthlyPrice(wire.GeneratedRetentionOfferResponse offer) =>
      formatBillingPrice(offer.discountedAmount!, offer.currency ?? 'usd');

  Future<void> _acceptOffer() async {
    final offer = _offer;
    if (offer == null || _busy) return;
    _started();
    PlatformManager.instance.analytics
        .track('Retention Offer Accepted', properties: {'reason': _flow.reason, 'percent_off': offer.percentOff});
    final ok = await payment_api.acceptRetentionOffer();
    if (!mounted) return;
    if (ok) {
      await context.read<UsageProvider>().fetchSubscription(fresh: true);
      if (!mounted) return;
      OmiFeedback.confirm(context, context.l10n.retentionOfferApplied(offer.percentOff, offer.durationMonths));
      _flow.exit.close(context, false);
    } else {
      _failed(context.l10n.anErrorOccurredTryAgain);
    }
  }

  bool _presenting = false;

  Future<void> _onCancelTapped() async {
    if (_busy || _presenting) return;
    _presenting = true;
    try {
      final paid = _paidOffer;
      final trial = _testOffer;
      if (paid != null && paid.matches(_current())) {
        await routeToPage(
            context,
            CancelOfferStep.paid(
              offer: paid,
              reason: _flow.reason,
              accept: _flow.acceptPaidOffer,
              onAccepted: () => _flow.exit.close(context, false),
              onCancel: _cancelFromOffer,
            ));
      } else if (trial != null && trial.isLongerTrial) {
        setState(() => _error = null);
        await routeToPage(
          context,
          CancelTrialOfferStep(
            offer: trial,
            onAccept: () async {
              await _acceptTestOffer();
              return _error;
            },
            onCancel: _cancelFromOffer,
          ),
        );
      } else {
        await _confirmCancel();
      }
    } finally {
      _presenting = false;
    }
  }

  Future<String?> _cancelFromOffer() async {
    await _confirmCancel();
    return _error;
  }

  Future<void> _confirmCancel() async {
    _started(cancelling: true);
    final provider = context.read<UsageProvider>();
    final details = _flow.details.text.trim().isNotEmpty ? _flow.details.text.trim() : null;
    final attempt =
        ProductTelemetry.instance.start(ProductJourney.subscriptionCancel, surface: ProductSurface.settings);
    final trialNotice = _trialEnd != null;
    if (!trialNotice) {
      PlatformManager.instance.analytics.subscriptionCancelConfirmed(reason: _flow.reason!, details: details);
    }

    try {
      final success = await provider.cancelUserSubscription(reason: _flow.reason, reasonDetails: details);
      if (!mounted) return;
      if (success) {
        if (trialNotice) {
          PlatformManager.instance.analytics
              .subscriptionCancelConfirmed(reason: _flow.reason!, details: details, trialNotice: true);
        }
        attempt.complete(ProductOutcome.success);
        OmiFeedback.confirm(context, context.l10n.subscriptionSetToCancel);
        _flow.exit.close(context, true);
      } else {
        attempt.complete(ProductOutcome.failure, failure: ProductFailure.server);
        _failed(context.l10n.failedToCancelSubscription);
      }
    } catch (e) {
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.network);
      if (mounted) _failed(context.l10n.anErrorOccurredTryAgain);
    }
  }

  @override
  Widget build(BuildContext context) {
    final sub = context.read<UsageProvider>().subscription?.subscription;
    final periodEnd = sub?.currentPeriodEnd;
    final renewalDate =
        periodEnd == null ? '' : OmiDateFormat.of(context).date(DateTime.fromMillisecondsSinceEpoch(periodEnd * 1000));
    final offer = _offer;
    final longerTrial = _testOffer?.isLongerTrial ?? false;
    final testOffer = offer == null && !longerTrial ? _testOffer : null;
    final trialEnd = _trialEnd;
    final trialEndDate = trialEnd == null ? '' : OmiDateFormat.of(context).date(trialEnd);

    return LeaveFlowStepScaffold(
      step: 2,
      stepCount: longerTrial || _paidOffer != null ? _stepCount + 1 : _stepCount,
      title: context.l10n.justAMoment,
      subtitle: context.l10n.cancelConsequencesSubtitle,
      onPopInvoked: (didPop) {
        if (didPop) _left = true;
      },
      canPop: !_busy,
      body: Column(
        children: [
          LeaveFlowNotice(
            key: trialEnd == null ? null : const ValueKey('cancel_trial_notice'),
            icon: FontAwesomeIcons.circleInfo,
            text: trialEnd == null
                ? context.l10n.cancelBillingPeriodInfo(renewalDate)
                : context.l10n.cancelTrialNotice(trialEndDate),
            color: OmiColors.textPrimary,
          ),
          const SizedBox(height: OmiSpacing.md),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                LeaveFlowConsequenceRow(icon: FontAwesomeIcons.cloud, text: context.l10n.cancelConsequenceNoAccess),
                LeaveFlowConsequenceRow(
                    icon: FontAwesomeIcons.mobileScreen, text: context.l10n.cancelConsequenceBattery),
                LeaveFlowConsequenceRow(icon: FontAwesomeIcons.userGroup, text: context.l10n.cancelConsequenceSpeakers),
                LeaveFlowConsequenceRow(
                  icon: FontAwesomeIcons.phone,
                  text: context.l10n.cancelConsequencePhoneCalls,
                ),
              ],
            ),
          ),
        ],
      ),
      actions: _BoundedActions(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            // The offer's price sits right above the button that takes it, pinned at every text size.
            if (offer != null) ...[
              LeaveFlowOfferLine(
                key: const ValueKey('cancel_retention_offer_terms'),
                icon: FontAwesomeIcons.tag,
                text: context.l10n.retentionOfferBody(_monthlyPrice(offer), offer.durationMonths),
              ),
              const SizedBox(height: OmiSpacing.sm),
            ],
            if (testOffer != null) ...[
              CancelFlowOfferTerms(key: const ValueKey('cancel_flow_offer_terms'), offer: testOffer),
              const SizedBox(height: OmiSpacing.sm),
            ],
            if (_error != null) ...[
              Semantics(
                liveRegion: true,
                child: Text(
                  _error!,
                  key: const ValueKey('cancel_step_error'),
                  textAlign: TextAlign.center,
                  style: OmiType.subhead.copyWith(color: OmiColors.danger),
                ),
              ),
              const SizedBox(height: OmiSpacing.sm),
            ],
            if (testOffer != null)
              OmiButton(
                key: const ValueKey('cancel_flow_offer_accept'),
                label: testOffer.acceptLabel(context),
                expand: true,
                maxLines: null,
                isLoading: _isAcceptingOffer,
                // Not awaited: the confirm question must not spin this button; it spins once the offer is being applied.
                onPressed: _busy ? null : () => unawaited(_acceptTestOffer()),
              )
            else if (offer != null)
              OmiButton(
                key: const ValueKey('cancel_stay_offer'),
                label: context.l10n.retentionOfferAccept(offer.percentOff),
                expand: true,
                maxLines: null,
                isLoading: _isAcceptingOffer,
                onPressed: _busy ? null : _acceptOffer,
              )
            else
              OmiButton(
                key: trialEnd == null ? null : const ValueKey('cancel_keep_trial'),
                label: trialEnd == null ? context.l10n.keepSubscription : context.l10n.keepMyTrial,
                expand: true,
                maxLines: null,
                onPressed: _isCancelling
                    ? null
                    : () {
                        PlatformManager.instance.analytics
                            .subscriptionCancelKeptPlan(step: 3, reason: _flow.reason, trialNotice: trialEnd != null);
                        _flow.exit.close(context, false);
                      },
              ),
            const SizedBox(height: OmiSpacing.xs),
            OmiButton.destructive(
              label: context.l10n.cancelSubscription,
              expand: true,
              maxLines: null,
              isLoading: _isCancelling,
              onPressed: _isAcceptingOffer ? null : _onCancelTapped,
            ),
          ],
        ),
      ),
    );
  }
}

/// The longer trial, after Cancel Subscription. The step below it owns both writes; each callback returns the
/// failure to show here, and on success the whole flow closes.
class CancelTrialOfferStep extends StatelessWidget {
  const CancelTrialOfferStep({super.key, required this.offer, required this.onAccept, required this.onCancel});

  final CancelFlowTestOffer offer;
  final Future<String?> Function() onAccept;
  final Future<String?> Function() onCancel;

  @override
  Widget build(BuildContext context) => CancelOfferStep._(
        prefix: 'cancel_trial_offer',
        title: CancelTrialOfferBody.title(context, offer),
        subtitle: CancelTrialOfferBody.subtitle(context, offer),
        body: CancelTrialOfferBody(offer: offer),
        terms: CancelTrialOfferPrice(key: const ValueKey('cancel_trial_offer_price'), offer: offer),
        acceptLabel: CancelTrialOfferBody.acceptLabel(context, offer),
        onAccept: onAccept,
        onCancel: onCancel,
      );
}

class CancelOfferStep extends StatefulWidget {
  const CancelOfferStep._(
      {this.onShown,
      this.guardDoubleTap = false,
      required this.prefix,
      required this.title,
      required this.subtitle,
      required this.body,
      required this.terms,
      required this.acceptLabel,
      required this.onAccept,
      required this.onCancel});

  static Widget paid(
          {required PaidCancelOffer offer,
          required String? reason,
          required AcceptPaidOffer? accept,
          required VoidCallback onAccepted,
          required Future<String?> Function() onCancel}) =>
      Builder(
          builder: (context) => CancelOfferStep._(
                guardDoubleTap: true,
                prefix: 'cancel_paid_offer',
                onShown: () => offer.shown(reason),
                title: offer.title(context),
                subtitle: context.l10n.cancelPaidSubtitle,
                body: offer.card(context),
                terms: Text(offer.terms(context),
                    key: const ValueKey('cancel_paid_offer_price'),
                    textAlign: TextAlign.center,
                    style: OmiType.subhead.copyWith(color: OmiColors.textPrimary)),
                acceptLabel: offer.label(context),
                onAccept: () async {
                  final failure = context.l10n.anErrorOccurredTryAgain;
                  final provider = context.read<UsageProvider>();
                  if (!await offer.claim(provider.subscription?.subscription, accept)) return failure;
                  if (!context.mounted) return null;
                  await provider.refreshAfterCancelOffer(priceChanged: false);
                  if (context.mounted) {
                    OmiFeedback.confirm(context,
                        context.l10n.cancelOfferBilledApplied(offer.price, OmiDateFormat.of(context).date(offer.due)));
                    onAccepted();
                  }
                  return null;
                },
                onCancel: onCancel,
              ));

  final VoidCallback? onShown;
  final bool guardDoubleTap;
  final String prefix, title, subtitle, acceptLabel;
  final Widget body, terms;
  final Future<String?> Function() onAccept, onCancel;

  @override
  State<CancelOfferStep> createState() => _CancelOfferStepState();
}

class _CancelOfferStepState extends State<CancelOfferStep> {
  bool _accepting = false;
  bool _cancelling = false;
  String? _error;

  bool get _busy => _accepting || _cancelling;

  // A fast rejection can arrive between the two taps. Keep the other action available immediately.
  bool? _lastTapWasCancel;
  Timer? _doubleTapWindow;

  @override
  void initState() {
    super.initState();
    if (widget.onShown != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) widget.onShown!();
      });
    }
  }

  @override
  void dispose() {
    _doubleTapWindow?.cancel();
    super.dispose();
  }

  Future<void> _run(Future<String?> Function() action, {required bool cancelling}) async {
    if (_busy || _lastTapWasCancel == cancelling) return;
    if (widget.guardDoubleTap) {
      _doubleTapWindow?.cancel();
      _lastTapWasCancel = cancelling;
      _doubleTapWindow = Timer(kDoubleTapTimeout, () => _lastTapWasCancel = null);
    }
    setState(() {
      _accepting = !cancelling;
      _cancelling = cancelling;
      _error = null;
    });
    String? error;
    try {
      error = await action();
    } catch (_) {
      if (!mounted) return;
      error = context.l10n.anErrorOccurredTryAgain;
    }
    if (!mounted || error == null) return;
    setState(() {
      _accepting = _cancelling = false;
      _error = error;
    });
  }

  @override
  Widget build(BuildContext context) {
    return LeaveFlowStepScaffold(
      step: _stepCount,
      stepCount: _stepCount + 1,
      title: widget.title,
      subtitle: widget.subtitle,
      canPop: !_busy,
      body: widget.body,
      actions: _BoundedActions(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            widget.terms,
            const SizedBox(height: OmiSpacing.sm),
            if (_error != null) ...[
              Semantics(
                liveRegion: true,
                child: Text(
                  _error!,
                  key: ValueKey('${widget.prefix}_error'),
                  textAlign: TextAlign.center,
                  style: OmiType.subhead.copyWith(color: OmiColors.danger),
                ),
              ),
              const SizedBox(height: OmiSpacing.sm),
            ],
            OmiButton(
              key: ValueKey('${widget.prefix}_accept'),
              label: widget.acceptLabel,
              expand: true,
              maxLines: null,
              isLoading: _accepting,
              onPressed: _busy ? null : () => _run(widget.onAccept, cancelling: false),
            ),
            const SizedBox(height: OmiSpacing.xs),
            OmiButton.destructive(
              key: ValueKey('${widget.prefix}_cancel'),
              label: context.l10n.cancelSubscription,
              expand: true,
              maxLines: null,
              isLoading: _cancelling,
              onPressed: _busy ? null : () => _run(widget.onCancel, cancelling: true),
            ),
          ],
        ),
      ),
    );
  }
}

/// The last step's pinned actions, like the trial paywall's footer: at accessibility sizes their text stops
/// growing at [_actionsMaxScale], and they take at most [_actionsMaxShare] of the height under the app bar.
/// If a long translation still does not fit, the offer terms, Stay and Cancel Subscription shrink together as
/// one block, so Cancel is never pushed off screen or cut. The title and consequences above keep full size.
class _BoundedActions extends StatelessWidget {
  const _BoundedActions({required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final toolbar = Theme.of(context).appBarTheme.toolbarHeight ?? kToolbarHeight;
    // LeaveFlowStepScaffold pads its actions by sm above, md below and xl at the sides, inside the safe area.
    final room =
        media.size.height - media.padding.vertical - media.viewInsets.bottom - toolbar - OmiSpacing.sm - OmiSpacing.md;
    final width = media.size.width - media.padding.horizontal - 2 * OmiSpacing.xl;
    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: math.max(0, room * _actionsMaxShare)),
      child: MediaQuery.withClampedTextScaling(
        maxScaleFactor: _actionsMaxScale,
        child: FittedBox(
          fit: BoxFit.scaleDown,
          child: SizedBox(width: math.max(0, width), child: child),
        ),
      ),
    );
  }
}

/// The last step's pinned text stops growing here (AX5 body text draws at 29pt instead of 53pt): the same cap
/// as the trial paywall's pinned footer.
const _actionsMaxScale = 1.7;

/// The pinned actions' share of the height under the app bar. English at the cap fits unscaled on a 320x568
/// phone (about 385 of 398 pt); the title keeps the rest.
const _actionsMaxShare = 0.85;

class _Reason {
  final String key;
  final FaIconData icon;
  const _Reason(this.key, this.icon);
}
