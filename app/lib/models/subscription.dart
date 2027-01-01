import 'package:clock/clock.dart';

import 'package:omi/backend/schema/gen/subscription_usage_wire.g.dart' as wire;
import 'package:omi/models/transcription_allowance.dart';

enum SubscriptionStatus { active, inactive }

/// A subscription plan identity received from the backend.
///
/// This is intentionally a class rather than an enum. The backend can deploy
/// a new plan before this app is updated, and decoding that value must not
/// silently turn a paying subscriber into [PlanType.basic]. Known plan values
/// retain the enum-shaped API used by the app (`PlanType.values`, `.name`, and
/// the static plan constants), while unknown values retain their raw wire ID.
class PlanType {
  static const PlanType basic = PlanType._('basic', 'basic', 'basic');
  static const PlanType unlimited = PlanType._('unlimited', 'unlimited', 'unlimited');
  static const PlanType architect = PlanType._('architect', 'architect', 'architect');
  static const PlanType operator = PlanType._('operator', 'operator', 'operator');
  static const PlanType plus = PlanType._('plus', 'plus', 'plus');
  static const PlanType unlimitedV2 = PlanType._('unlimitedV2', 'unlimited_v2', 'unlimited_v2');

  /// The canonical catalog identities known by this client.
  ///
  /// Legacy aliases and future identities are deliberately not included.
  static const List<PlanType> values = <PlanType>[basic, unlimited, architect, operator, plus, unlimitedV2];

  /// Dart-style identifier used by existing analytics and UI call sites.
  final String name;

  /// The exact plan ID to use at the backend wire boundary.
  ///
  /// For an unknown plan this is the raw value received from the backend.
  final String wireName;

  /// Canonical catalog identity, or null for an unrecognized future value.
  final String? _canonicalWireName;

  const PlanType._(this.name, this.wireName, this._canonicalWireName);

  /// Creates a lossless representation for a plan ID unknown to this client.
  factory PlanType.unknown(String rawWireName) {
    return PlanType._(rawWireName, rawWireName, null);
  }

  /// Decodes a backend plan ID without collapsing unknown values to Basic.
  ///
  /// `pro` is the catalog's legacy alias for Architect and is canonicalized to
  /// Architect's identity at the domain boundary.
  factory PlanType.fromWire(String? value) {
    switch (value) {
      case 'basic':
        return PlanType.basic;
      case 'unlimited':
        return PlanType.unlimited;
      case 'architect':
        return PlanType.architect;
      case 'operator':
        return PlanType.operator;
      case 'plus':
        return PlanType.plus;
      case 'unlimited_v2':
        return PlanType.unlimitedV2;
      case 'pro':
        return PlanType.architect;
      case null:
        // GeneratedSubscription supplies the legacy default for an omitted
        // plan field. Keep this defensive path aligned with that contract.
        return PlanType.basic;
      default:
        return PlanType.unknown(value);
    }
  }

  bool get isUnknown => _canonicalWireName == null;

  /// Unknown plans never infer paid access from an unfamiliar ID.
  bool get isPaid => !isUnknown && _canonicalWireName != PlanType.basic.wireName;

  /// Plans with no monthly transcription cap. Plus is paid but metered
  /// (1500 min/month), so it is deliberately excluded. Unknown plans are
  /// conservative and do not infer unlimited access.
  bool get hasUnlimitedTranscription =>
      _canonicalWireName == PlanType.unlimited.wireName ||
      _canonicalWireName == PlanType.operator.wireName ||
      _canonicalWireName == PlanType.architect.wireName ||
      _canonicalWireName == PlanType.unlimitedV2.wireName;

  /// Mirrors backend DESKTOP_ENTITLED_PLAN_TYPES.
  bool get grantsDesktop =>
      _canonicalWireName == PlanType.operator.wireName ||
      _canonicalWireName == PlanType.architect.wireName ||
      _canonicalWireName == PlanType.unlimitedV2.wireName;

  @override
  bool operator ==(Object other) {
    if (other is! PlanType) return false;
    if (isUnknown || other.isUnknown) {
      return isUnknown && other.isUnknown && wireName == other.wireName;
    }
    return _canonicalWireName == other._canonicalWireName;
  }

  @override
  int get hashCode => isUnknown ? wireName.hashCode : _canonicalWireName.hashCode;

  @override
  String toString() => isUnknown ? 'PlanType.unknown($wireName)' : 'PlanType.$name';
}

PlanType _planTypeFromWire(String? value) => PlanType.fromWire(value);

SubscriptionStatus _subscriptionStatusFromWire(String? value) {
  return SubscriptionStatus.values.asNameMap()[value] ?? SubscriptionStatus.inactive;
}

class PlanLimits {
  final int? transcriptionSeconds;
  final int? chatQuestionsPerMonth;
  final double? chatCostUsdPerMonth;

  PlanLimits({
    this.transcriptionSeconds,
    this.chatQuestionsPerMonth,
    this.chatCostUsdPerMonth,
  });

  factory PlanLimits.fromJson(Map<String, dynamic> json) {
    return PlanLimits.fromGenerated(wire.GeneratedPlanLimits.fromJson(json));
  }

  factory PlanLimits.fromGenerated(wire.GeneratedPlanLimits generated) {
    return PlanLimits(
      transcriptionSeconds: generated.transcriptionSeconds,
      chatQuestionsPerMonth: generated.chatQuestionsPerMonth,
      chatCostUsdPerMonth: generated.chatCostUsdPerMonth,
    );
  }

  wire.GeneratedPlanLimits toGenerated() {
    return wire.GeneratedPlanLimits(
      transcriptionSeconds: transcriptionSeconds,
      chatQuestionsPerMonth: chatQuestionsPerMonth,
      chatCostUsdPerMonth: chatCostUsdPerMonth,
    );
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

class Subscription {
  final PlanType plan;
  final SubscriptionStatus status;
  final int? currentPeriodEnd;
  final int? trialStart;
  final int? trialEnd;
  final String? stripeSubscriptionId;
  final String? currentPriceId;
  final List<String> features;
  final bool cancelAtPeriodEnd;
  final bool deprecated;
  final String? deprecationMessage;
  final PlanLimits limits;

  /// 'play' for a Google Play Billing subscription; null for Stripe and legacy rows.
  final String? provider;

  /// A prepaid no-card plan: it ends at [currentPeriodEnd] and has nothing to renew or resubscribe.
  final bool prepaid;

  Subscription({
    required this.plan,
    required this.status,
    this.currentPeriodEnd,
    this.trialStart,
    this.trialEnd,
    this.stripeSubscriptionId,
    this.currentPriceId,
    this.features = const [],
    this.cancelAtPeriodEnd = false,
    this.deprecated = false,
    this.deprecationMessage,
    PlanLimits? limits,
    this.provider,
    this.prepaid = false,
  }) : limits = limits ?? PlanLimits();

  /// Stable key for this trial while the Home guide can be shown.
  DateTime? get homeGuideTrialStartedAt => homeGuideTrialStartedAtOn(DateTime.now());

  DateTime? homeGuideTrialStartedAtOn(DateTime now) {
    final start = trialStart;
    final end = trialEnd;
    final seconds = now.millisecondsSinceEpoch ~/ 1000;
    if (status != SubscriptionStatus.active ||
        !plan.isPaid ||
        prepaid ||
        start == null ||
        end == null ||
        start <= 0 ||
        seconds < start ||
        seconds >= end ||
        seconds - start >= const Duration(hours: 72).inSeconds) {
      return null;
    }
    return DateTime.fromMillisecondsSinceEpoch(start * 1000, isUtc: true);
  }

  bool get billedByPlay => provider == 'play';

  /// Whether the server will remind this reader before the first charge: a Stripe trial that goes on
  /// to a charge. Stripe asks for it three days before the end, so a shorter rest gets none.
  bool trialReminderComes([DateTime? now]) =>
      status == SubscriptionStatus.active &&
      hasRecurringStripeSubscription &&
      !cancelAtPeriodEnd &&
      (trialEnd ?? 0) > (now ?? DateTime.now()).add(const Duration(days: 3)).millisecondsSinceEpoch ~/ 1000;

  /// True when this entitlement is backed by a recurring Stripe subscription
  /// (`sub_...`). Granted plans (missing id or one-time `pi_...` org grants) and
  /// Google Play plans have no recurring Stripe subscription to modify or cancel.
  bool get hasRecurringStripeSubscription =>
      !billedByPlay &&
      stripeSubscriptionId != null &&
      stripeSubscriptionId!.isNotEmpty &&
      !stripeSubscriptionId!.startsWith('pi_');

  factory Subscription.fromJson(Map<String, dynamic> json) {
    return Subscription.fromGenerated(wire.GeneratedSubscription.fromJson(json));
  }

  factory Subscription.fromGenerated(wire.GeneratedSubscription generated) {
    return Subscription(
      plan: _planTypeFromWire(generated.plan),
      status: _subscriptionStatusFromWire(generated.status),
      currentPeriodEnd: generated.currentPeriodEnd,
      trialStart: generated.trialStart,
      trialEnd: generated.trialEnd,
      stripeSubscriptionId: generated.stripeSubscriptionId,
      currentPriceId: generated.currentPriceId,
      features: generated.features,
      cancelAtPeriodEnd: generated.cancelAtPeriodEnd,
      deprecated: generated.deprecated,
      deprecationMessage: generated.deprecationMessage,
      limits: PlanLimits.fromGenerated(generated.limits),
      provider: generated.provider,
      prepaid: generated.prepaid == true,
    );
  }

  wire.GeneratedSubscription toGenerated() {
    return wire.GeneratedSubscription(
      plan: plan.wireName,
      status: status.name,
      currentPeriodEnd: currentPeriodEnd,
      trialStart: trialStart,
      trialEnd: trialEnd,
      stripeSubscriptionId: stripeSubscriptionId,
      currentPriceId: currentPriceId,
      features: features,
      cancelAtPeriodEnd: cancelAtPeriodEnd,
      deprecated: deprecated,
      deprecationMessage: deprecationMessage,
      limits: limits.toGenerated(),
      provider: provider,
      prepaid: prepaid ? true : null,
    );
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

class PricingOption {
  final String id;
  final String title;
  final String? description;
  final String priceString;

  PricingOption({required this.id, required this.title, this.description, required this.priceString});

  factory PricingOption.fromJson(Map<String, dynamic> json) {
    return PricingOption.fromGenerated(wire.GeneratedPricingOption.fromJson(json));
  }

  factory PricingOption.fromGenerated(wire.GeneratedPricingOption generated) {
    return PricingOption(
      id: generated.id,
      title: generated.title,
      description: generated.description,
      priceString: generated.priceString,
    );
  }

  wire.GeneratedPricingOption toGenerated() {
    return wire.GeneratedPricingOption(id: id, title: title, description: description, priceString: priceString);
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

class SubscriptionPlan {
  final String id;
  final String title;
  final List<String> features;
  final List<PricingOption> prices;

  SubscriptionPlan({required this.id, required this.title, this.features = const [], this.prices = const []});

  factory SubscriptionPlan.fromJson(Map<String, dynamic> json) {
    return SubscriptionPlan.fromGenerated(wire.GeneratedSubscriptionPlan.fromJson(json));
  }

  factory SubscriptionPlan.fromGenerated(wire.GeneratedSubscriptionPlan generated) {
    return SubscriptionPlan(
      id: generated.id,
      title: generated.title,
      features: generated.features,
      prices: generated.prices.map(PricingOption.fromGenerated).toList(),
    );
  }

  wire.GeneratedSubscriptionPlan toGenerated() {
    return wire.GeneratedSubscriptionPlan(
      id: id,
      title: title,
      features: features,
      prices: prices.map((price) => price.toGenerated()).toList(),
    );
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

class PhoneCallQuota {
  final bool hasAccess;
  final bool isPaid;
  final int? monthlyLimit;
  final int monthlyUsed;
  final int? remaining;
  final int? maxDurationSeconds;
  final List<String> allowedCountries;
  final int? resetAt;

  PhoneCallQuota({
    required this.hasAccess,
    required this.isPaid,
    this.monthlyLimit,
    this.monthlyUsed = 0,
    this.remaining,
    this.maxDurationSeconds,
    this.allowedCountries = const [],
    this.resetAt,
  });

  factory PhoneCallQuota.fromJson(Map<String, dynamic> json) {
    return PhoneCallQuota.fromGenerated(wire.GeneratedPhoneCallQuota.fromJson(json));
  }

  factory PhoneCallQuota.fromGenerated(wire.GeneratedPhoneCallQuota generated) {
    return PhoneCallQuota(
      hasAccess: generated.hasAccess,
      isPaid: generated.isPaid,
      monthlyLimit: generated.monthlyLimit,
      monthlyUsed: generated.monthlyUsed,
      remaining: generated.remaining,
      maxDurationSeconds: generated.maxDurationSeconds,
      allowedCountries: generated.allowedCountries,
      resetAt: generated.resetAt,
    );
  }

  wire.GeneratedPhoneCallQuota toGenerated() {
    return wire.GeneratedPhoneCallQuota(
      hasAccess: hasAccess,
      isPaid: isPaid,
      monthlyLimit: monthlyLimit,
      monthlyUsed: monthlyUsed,
      remaining: remaining,
      maxDurationSeconds: maxDurationSeconds,
      allowedCountries: allowedCountries,
      resetAt: resetAt,
    );
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

class HeldAudioRecording {
  final String id;
  final int startedAt;
  final int seconds;

  const HeldAudioRecording({required this.id, required this.startedAt, required this.seconds});

  factory HeldAudioRecording.fromGenerated(wire.GeneratedHeldAudioRecording generated) {
    return HeldAudioRecording(id: generated.id, startedAt: generated.startedAt, seconds: generated.seconds);
  }
}

class HeldAudioSummary {
  final String state;
  bool get isRecovering => state == 'recovering';
  final int seconds;
  final int resetAt;
  final bool retainLive;
  final int count;
  final List<HeldAudioRecording> recordings;

  const HeldAudioSummary({
    this.state = 'paused',
    required this.seconds,
    required this.resetAt,
    required this.retainLive,
    this.count = 0,
    this.recordings = const [],
  });

  factory HeldAudioSummary.fromGenerated(wire.GeneratedHeldAudioSummary generated) {
    return HeldAudioSummary(
      state: generated.state,
      seconds: generated.seconds,
      resetAt: generated.resetAt,
      retainLive: generated.retainLive,
      count: generated.count,
      recordings: generated.recordings.map(HeldAudioRecording.fromGenerated).toList(),
    );
  }
}

/// Allowance-held audio already in the cloud (SCA-6157 C, contract §3). It waits until "Process
/// now" (§4) uses this month's minutes or a plan upgrade processes it; a new month does not process
/// it on its own. Omitted by the server when nothing is held.
///
/// Parsed from the raw subscription JSON (not the generated wire) so the app reads the field the
/// moment the server sends it.
class CloudHeldAudio {
  final int count;
  final int seconds;

  /// A manual process run is in flight.
  final bool processing;

  const CloudHeldAudio({required this.count, required this.seconds, this.processing = false});

  bool get isEmpty => count <= 0 && seconds <= 0;

  static CloudHeldAudio? tryParse(Object? json) {
    if (json is! Map) return null;
    int readInt(Object? value) => value is num ? value.toInt() : 0;
    final held = CloudHeldAudio(
      count: readInt(json['count']),
      seconds: readInt(json['seconds']),
      processing: json['processing'] == true,
    );
    return held.isEmpty ? null : held;
  }

  CloudHeldAudio copyWith({bool? processing}) =>
      CloudHeldAudio(count: count, seconds: seconds, processing: processing ?? this.processing);

  Map<String, dynamic> toJson() => {'count': count, 'seconds': seconds, 'processing': processing};
}

/// Server-owned processing estimate and choice. Never infer a reset/upgrade
/// decision from the legacy held_audio recovery state or a client clock.
class ProcessingBacklog {
  final String state;
  final bool budgetExhausted;
  final int heldAudioCount;
  final int heldAudioSeconds;
  final int deferredConversations;
  final int deferredSeconds;
  final double estimatedUnits;
  final double estimatedHours;
  final double estimatedPercent;
  final double? remainingUnits;
  final bool exceedsRemaining;

  const ProcessingBacklog({
    required this.state,
    this.budgetExhausted = true,
    this.heldAudioCount = 0,
    this.heldAudioSeconds = 0,
    this.deferredConversations = 0,
    this.deferredSeconds = 0,
    this.estimatedUnits = 0,
    this.estimatedHours = 0,
    this.estimatedPercent = 0,
    this.remainingUnits,
    this.exceedsRemaining = false,
  });

  int get waitingCount => heldAudioCount + deferredConversations;
  int get waitingSeconds => heldAudioSeconds + deferredSeconds;

  bool get isCapped => state == 'capped';
  bool get isWaitingChoice => state == 'waiting_choice';
  bool get isProcessing => state == 'processing';
  bool get isVisible => isCapped || isWaitingChoice || isProcessing;

  /// Nothing more fits this month, so starting would process nothing.
  bool get isLimitUsed =>
      isCapped && budgetExhausted || isWaitingChoice && remainingUnits != null && remainingUnits! <= 0;

  factory ProcessingBacklog.fromJson(Map<String, dynamic> json) =>
      ProcessingBacklog.fromGenerated(wire.GeneratedProcessingBacklog.fromJson(json));

  factory ProcessingBacklog.fromGenerated(wire.GeneratedProcessingBacklog generated) => ProcessingBacklog(
        state: generated.state,
        budgetExhausted: generated.budgetExhausted,
        heldAudioCount: generated.heldAudioCount,
        heldAudioSeconds: generated.heldAudioSeconds,
        deferredConversations: generated.deferredConversations,
        deferredSeconds: generated.deferredSeconds,
        estimatedUnits: generated.estimatedUnits,
        estimatedHours: generated.estimatedHours,
        estimatedPercent: generated.estimatedPercent,
        remainingUnits: generated.remainingUnits,
        exceedsRemaining: generated.exceedsRemaining,
      );

  wire.GeneratedProcessingBacklog toGenerated() => wire.GeneratedProcessingBacklog(
        state: state,
        budgetExhausted: budgetExhausted,
        heldAudioCount: heldAudioCount,
        heldAudioSeconds: heldAudioSeconds,
        deferredConversations: deferredConversations,
        deferredSeconds: deferredSeconds,
        estimatedUnits: estimatedUnits,
        estimatedHours: estimatedHours,
        estimatedPercent: estimatedPercent,
        remainingUnits: remainingUnits,
        exceedsRemaining: exceedsRemaining,
      );

  Map<String, dynamic> toJson() => {
        'state': state,
        'budget_exhausted': budgetExhausted,
        'held_audio_count': heldAudioCount,
        'held_audio_seconds': heldAudioSeconds,
        'deferred_conversations': deferredConversations,
        'deferred_seconds': deferredSeconds,
        'estimated_units': estimatedUnits,
        'estimated_hours': estimatedHours,
        'estimated_percent': estimatedPercent,
        'remaining_units': remainingUnits,
        'exceeds_remaining': exceedsRemaining,
      };
}

/// A declined charge the user can still pay (backend `payment_issue`). Present only while the
/// plan's Stripe subscription is past_due or unpaid with an open invoice; the entitlement itself
/// already reads as Free.
class PaymentIssue {
  static const renewalDeclined = 'renewal_declined';
  static const trialChargeDeclined = 'trial_charge_declined';

  final String status;
  final PlanType plan;

  /// [renewalDeclined], or [trialChargeDeclined] when the first charge after a free trial failed and the plan never
  /// started. Servers that predate it omit it, which reads as a renewal; an unknown value also reads as a renewal.
  final String kind;

  /// A declined yearly renewal can move to the same plan's monthly price instead. Null when not offered
  /// (and always from servers that predate it).
  final MonthlySwitchOffer? monthlySwitch;

  /// The account's place in the `yearly-decline-step-down` test; null outside it (and from servers
  /// that predate it).
  final PaymentIssueAutoMonthly? autoMonthly;

  const PaymentIssue({
    required this.status,
    required this.plan,
    this.kind = renewalDeclined,
    this.monthlySwitch,
    this.autoMonthly,
  });

  bool get isTrialChargeDeclined => kind == trialChargeDeclined;

  /// A declined first charge after a trial offers the monthly switch only in the test's `auto_monthly` arm.
  bool get offersMonthlySwitch =>
      monthlySwitch != null && (!isTrialChargeDeclined || autoMonthly?.isAutoMonthly == true);

  factory PaymentIssue.fromGenerated(wire.GeneratedPaymentIssue generated) => PaymentIssue(
        status: generated.status,
        plan: PlanType.fromWire(generated.plan),
        kind: generated.kind,
        monthlySwitch:
            generated.monthlySwitch == null ? null : MonthlySwitchOffer.fromGenerated(generated.monthlySwitch!),
        autoMonthly:
            generated.autoMonthly == null ? null : PaymentIssueAutoMonthly.fromGenerated(generated.autoMonthly!),
      );

  wire.GeneratedPaymentIssue toGenerated() => wire.GeneratedPaymentIssue(
        status: status,
        plan: plan.wireName,
        kind: kind,
        monthlySwitch: monthlySwitch?.toGenerated(),
        autoMonthly: autoMonthly?.toGenerated(),
      );

  @override
  bool operator ==(Object other) =>
      other is PaymentIssue &&
      other.status == status &&
      other.plan == plan &&
      other.kind == kind &&
      other.monthlySwitch == monthlySwitch &&
      other.autoMonthly == autoMonthly;

  @override
  int get hashCode => Object.hash(status, plan, kind, monthlySwitch, autoMonthly);
}

/// The account's arm in the `yearly-decline-step-down` test (backend `payment_issue.auto_monthly`).
///
/// [arm] is reported as the exposure when the payment row shows. In `auto_monthly`, once the advance
/// notice went out, [moveNotBefore] (Unix seconds) is the first moment the server may move the plan
/// to [monthlyAmount] a month because the yearly charge of [yearlyAmount] keeps failing; amounts are
/// minor units of [currency]. The three are set together or not at all.
class PaymentIssueAutoMonthly {
  static const experimentKey = 'yearly-decline-step-down';
  static const autoMonthlyArm = 'auto_monthly';

  final String arm;
  final int? moveNotBefore;
  final int? monthlyAmount;
  final int? yearlyAmount;
  final String? currency;

  const PaymentIssueAutoMonthly({
    required this.arm,
    this.moveNotBefore,
    this.monthlyAmount,
    this.yearlyAmount,
    this.currency,
  });

  bool get isAutoMonthly => arm == autoMonthlyArm;

  /// The move was announced: every figure the notice names is present.
  bool get announcesMove =>
      isAutoMonthly && moveNotBefore != null && monthlyAmount != null && yearlyAmount != null && currency != null;

  factory PaymentIssueAutoMonthly.fromGenerated(wire.GeneratedPaymentIssueAutoMonthly generated) =>
      PaymentIssueAutoMonthly(
        arm: generated.arm,
        moveNotBefore: generated.moveNotBefore,
        monthlyAmount: generated.monthlyAmount,
        yearlyAmount: generated.yearlyAmount,
        currency: generated.currency,
      );

  wire.GeneratedPaymentIssueAutoMonthly toGenerated() => wire.GeneratedPaymentIssueAutoMonthly(
        arm: arm,
        moveNotBefore: moveNotBefore,
        monthlyAmount: monthlyAmount,
        yearlyAmount: yearlyAmount,
        currency: currency,
      );

  @override
  bool operator ==(Object other) =>
      other is PaymentIssueAutoMonthly &&
      other.arm == arm &&
      other.moveNotBefore == moveNotBefore &&
      other.monthlyAmount == monthlyAmount &&
      other.yearlyAmount == yearlyAmount &&
      other.currency == currency;

  @override
  int get hashCode => Object.hash(arm, moveNotBefore, monthlyAmount, yearlyAmount, currency);
}

/// The server moved a declined yearly plan to monthly (backend `monthly_move`), sent for 30 days so
/// Home can confirm it once: [amount] (minor units of [currency]) was charged at [movedAt] (Unix seconds).
class MonthlyMove {
  final int amount;
  final String currency;
  final int movedAt;

  const MonthlyMove({required this.amount, required this.currency, required this.movedAt});

  factory MonthlyMove.fromGenerated(wire.GeneratedMonthlyMove generated) =>
      MonthlyMove(amount: generated.amount, currency: generated.currency, movedAt: generated.movedAt);

  wire.GeneratedMonthlyMove toGenerated() =>
      wire.GeneratedMonthlyMove(amount: amount, currency: currency, movedAt: movedAt);

  @override
  bool operator ==(Object other) =>
      other is MonthlyMove && other.amount == amount && other.currency == currency && other.movedAt == movedAt;

  @override
  int get hashCode => Object.hash(amount, currency, movedAt);
}

/// The plan's catalog monthly price, charged today if the reader switches (backend
/// `payment_issue.monthly_switch`). Amounts are minor units of [currency]; [yearlyAmount] is the
/// unpaid yearly charge the switch cancels.
class MonthlySwitchOffer {
  final String priceId;
  final int amount;
  final String currency;
  final int yearlyAmount;

  const MonthlySwitchOffer({
    required this.priceId,
    required this.amount,
    required this.currency,
    required this.yearlyAmount,
  });

  factory MonthlySwitchOffer.fromGenerated(wire.GeneratedPaymentIssueMonthlySwitch generated) => MonthlySwitchOffer(
        priceId: generated.priceId,
        amount: generated.amount,
        currency: generated.currency,
        yearlyAmount: generated.yearlyAmount,
      );

  wire.GeneratedPaymentIssueMonthlySwitch toGenerated() => wire.GeneratedPaymentIssueMonthlySwitch(
        priceId: priceId,
        amount: amount,
        currency: currency,
        yearlyAmount: yearlyAmount,
      );

  @override
  bool operator ==(Object other) =>
      other is MonthlySwitchOffer &&
      other.priceId == priceId &&
      other.amount == amount &&
      other.currency == currency &&
      other.yearlyAmount == yearlyAmount;

  @override
  int get hashCode => Object.hash(priceId, amount, currency, yearlyAmount);
}

/// Server-sent Google Play Billing setup for an Android build that must buy through Play.
class PlayBillingConfig {
  final String productId;

  /// Base plan id -> 'month' | 'year'.
  final Map<String, String> basePlans;
  final String trialOfferId;
  final String obfuscatedAccountId;

  const PlayBillingConfig({
    required this.productId,
    required this.basePlans,
    required this.trialOfferId,
    required this.obfuscatedAccountId,
  });

  factory PlayBillingConfig.fromGenerated(wire.GeneratedPlayBillingConfig generated) => PlayBillingConfig(
        productId: generated.productId,
        basePlans: {for (final plan in generated.basePlans) plan.id: plan.interval},
        trialOfferId: generated.trialOfferId,
        obfuscatedAccountId: generated.obfuscatedAccountId,
      );

  wire.GeneratedPlayBillingConfig toGenerated() => wire.GeneratedPlayBillingConfig(
        productId: productId,
        basePlans: [
          for (final entry in basePlans.entries) wire.GeneratedPlayBasePlan(id: entry.key, interval: entry.value),
        ],
        trialOfferId: trialOfferId,
        obfuscatedAccountId: obfuscatedAccountId,
      );
}

/// The server's word that Home may warn this free owner about used minutes, with the seconds
/// transcription admission counts and the month they belong to. Absent means no warning.
class FreeMinutesWarningSnapshot {
  const FreeMinutesWarningSnapshot({
    required this.usedSeconds,
    required this.limitSeconds,
    required this.periodEnd,
    required this.asOf,
  });

  final int usedSeconds;
  final int limitSeconds;

  /// End of the usage month (Unix seconds, start of the next UTC month), from the same read as the usage.
  final int periodEnd;

  /// The server's clock at that read (Unix seconds).
  final int asOf;

  factory FreeMinutesWarningSnapshot.fromGenerated(wire.GeneratedFreeMinutesWarning generated) =>
      FreeMinutesWarningSnapshot(
        usedSeconds: generated.usedSeconds,
        limitSeconds: generated.limitSeconds,
        periodEnd: generated.periodEnd,
        asOf: generated.asOf,
      );

  wire.GeneratedFreeMinutesWarning toGenerated() => wire.GeneratedFreeMinutesWarning(
        usedSeconds: usedSeconds,
        limitSeconds: limitSeconds,
        periodEnd: periodEnd,
        asOf: asOf,
      );
}

class UserSubscriptionResponse {
  final Subscription subscription;
  final int transcriptionSecondsUsed;
  final int transcriptionSecondsLimit;
  final int wordsTranscribedUsed;
  final int insightsGainedUsed;
  final List<SubscriptionPlan> availablePlans;
  final bool showSubscriptionUi;

  /// Backend-confirmed: this reader can still get an introductory free trial on checkout.
  final bool trialEligible;
  // Chat quota fields — populated from subscription endpoint
  final double chatQuotaUsed;
  final String? chatQuotaUnit;
  final double chatQuotaPercent;
  final bool chatQuotaAllowed;
  final int? chatQuotaResetAt;
  final PhoneCallQuota? phoneCallQuota;
  final TranscriptionAllowanceSnapshot? transcriptionAllowance;
  final HeldAudioSummary? heldAudio;
  final ProcessingBacklog? processingBacklog;
  final PaymentIssue? paymentIssue;

  /// Set for 30 days after the server moved a declined yearly plan to monthly; null otherwise.
  final MonthlyMove? monthlyMove;

  /// Allowance-held cloud audio (contract §3); null when the server sent none.
  final CloudHeldAudio? cloudHeldAudio;

  /// Present only when this Android build must start new purchases through Google Play.
  final PlayBillingConfig? playBilling;

  /// Server switch: this user may redeem a prepaid code with no card. False when omitted.
  final bool prepaidCodeRedeem;

  /// Present only while the server lets Home warn this free owner about used minutes.
  final FreeMinutesWarningSnapshot? freeMinutesWarning;

  /// When the cloud transcription that comes with a first Omi ends (7 days, no card). Null when the
  /// server sent none: an older server, or an account without that window.
  final DateTime? pairingCloudWindowEndsAt;

  /// [pairingCloudWindowEndsAt] while it lies ahead and is what this account transcribes with: null on
  /// a paid plan or trial.
  DateTime? get openPairingCloudWindowEndsAt {
    final plan = subscription.plan;
    final endsAt = pairingCloudWindowEndsAt;
    if (plan.isPaid || plan.isUnknown || endsAt == null) return null;
    return endsAt.isAfter(clock.now()) ? endsAt : null;
  }

  UserSubscriptionResponse({
    required this.subscription,
    required this.transcriptionSecondsUsed,
    required this.transcriptionSecondsLimit,
    required this.wordsTranscribedUsed,
    required this.insightsGainedUsed,
    this.availablePlans = const [],
    this.showSubscriptionUi = true,
    this.trialEligible = false,
    this.chatQuotaUsed = 0.0,
    this.chatQuotaUnit,
    this.chatQuotaPercent = 0.0,
    this.chatQuotaAllowed = true,
    this.chatQuotaResetAt,
    this.phoneCallQuota,
    this.transcriptionAllowance,
    this.heldAudio,
    this.processingBacklog,
    this.paymentIssue,
    this.monthlyMove,
    this.playBilling,
    this.prepaidCodeRedeem = false,
    this.cloudHeldAudio,
    this.freeMinutesWarning,
    this.pairingCloudWindowEndsAt,
  });

  /// False when the server says this free plan has no monthly cloud minutes.
  bool get hasMonthlyCloudMinutes => transcriptionAllowance?.monthlyCloudMinutes ?? true;

  /// False when the server refuses uploads from this phone, so kept audio cannot spend minutes.
  bool get uploadsUseCloudMinutes => transcriptionAllowance?.uploadsUseCloudMinutes ?? true;

  /// Monthly free cloud minutes to name on a paywall; 0 when there are none to name.
  int get freeCloudMinutes => hasMonthlyCloudMinutes ? transcriptionSecondsLimit ~/ 60 : 0;

  /// The same response with [trialEligible] replaced (Play decides trial eligibility per Google account).
  UserSubscriptionResponse withTrialEligible(bool value) => _copy(subscription, cloudHeldAudio, trial: value);

  /// The same response with [cloudHeldAudio] replaced (null clears it).
  UserSubscriptionResponse withCloudHeldAudio(CloudHeldAudio? value) => _copy(subscription, value);

  UserSubscriptionResponse withCancellationConfirmed() => _copy(
        Subscription.fromJson({...subscription.toJson(), 'cancel_at_period_end': true}),
        cloudHeldAudio,
      );

  UserSubscriptionResponse _copy(Subscription currentSubscription, CloudHeldAudio? value, {bool? trial}) =>
      UserSubscriptionResponse(
        subscription: currentSubscription,
        transcriptionSecondsUsed: transcriptionSecondsUsed,
        transcriptionSecondsLimit: transcriptionSecondsLimit,
        wordsTranscribedUsed: wordsTranscribedUsed,
        insightsGainedUsed: insightsGainedUsed,
        availablePlans: availablePlans,
        showSubscriptionUi: showSubscriptionUi,
        trialEligible: trial ?? trialEligible,
        chatQuotaUsed: chatQuotaUsed,
        chatQuotaUnit: chatQuotaUnit,
        chatQuotaPercent: chatQuotaPercent,
        chatQuotaAllowed: chatQuotaAllowed,
        chatQuotaResetAt: chatQuotaResetAt,
        phoneCallQuota: phoneCallQuota,
        transcriptionAllowance: transcriptionAllowance,
        heldAudio: heldAudio,
        processingBacklog: processingBacklog,
        paymentIssue: paymentIssue,
        monthlyMove: monthlyMove,
        playBilling: playBilling,
        prepaidCodeRedeem: prepaidCodeRedeem,
        cloudHeldAudio: value,
        freeMinutesWarning: freeMinutesWarning,
        pairingCloudWindowEndsAt: pairingCloudWindowEndsAt,
      );

  factory UserSubscriptionResponse.fromJson(Map<String, dynamic> json) {
    final response = UserSubscriptionResponse.fromGenerated(wire.GeneratedUserSubscriptionResponse.fromJson(json));
    return response._copy(response.subscription, CloudHeldAudio.tryParse(json['cloud_held_audio']));
  }

  factory UserSubscriptionResponse.fromGenerated(wire.GeneratedUserSubscriptionResponse generated) {
    final windowEnd = generated.transcriptionAllowance?.pairingCloudWindowEndsAt;
    return UserSubscriptionResponse(
      pairingCloudWindowEndsAt:
          windowEnd == null ? null : DateTime.fromMillisecondsSinceEpoch(windowEnd * 1000, isUtc: true),
      subscription: Subscription.fromGenerated(generated.subscription),
      processingBacklog:
          generated.processingBacklog == null ? null : ProcessingBacklog.fromGenerated(generated.processingBacklog!),
      transcriptionSecondsUsed: generated.transcriptionSecondsUsed,
      transcriptionSecondsLimit: generated.transcriptionSecondsLimit,
      wordsTranscribedUsed: generated.wordsTranscribedUsed,
      insightsGainedUsed: generated.insightsGainedUsed,
      availablePlans: generated.availablePlans.map(SubscriptionPlan.fromGenerated).toList(),
      showSubscriptionUi: generated.showSubscriptionUi,
      trialEligible: generated.trialEligible,
      chatQuotaUsed: generated.chatQuotaUsed,
      chatQuotaUnit: generated.chatQuotaUnit,
      chatQuotaPercent: generated.chatQuotaPercent,
      chatQuotaAllowed: generated.chatQuotaAllowed,
      chatQuotaResetAt: generated.chatQuotaResetAt,
      phoneCallQuota: generated.phoneCallQuota == null ? null : PhoneCallQuota.fromGenerated(generated.phoneCallQuota!),
      transcriptionAllowance: generated.transcriptionAllowance == null
          ? null
          : TranscriptionAllowanceSnapshot.fromGenerated(generated.transcriptionAllowance!),
      heldAudio: generated.heldAudio == null ? null : HeldAudioSummary.fromGenerated(generated.heldAudio!),
      paymentIssue: generated.paymentIssue == null ? null : PaymentIssue.fromGenerated(generated.paymentIssue!),
      monthlyMove: generated.monthlyMove == null ? null : MonthlyMove.fromGenerated(generated.monthlyMove!),
      playBilling: generated.playBilling == null ? null : PlayBillingConfig.fromGenerated(generated.playBilling!),
      prepaidCodeRedeem: generated.prepaidCodeRedeem == true,
      freeMinutesWarning: generated.freeMinutesWarning == null
          ? null
          : FreeMinutesWarningSnapshot.fromGenerated(generated.freeMinutesWarning!),
    );
  }

  wire.GeneratedUserSubscriptionResponse toGenerated() {
    return wire.GeneratedUserSubscriptionResponse(
      subscription: subscription.toGenerated(),
      processingBacklog: processingBacklog?.toGenerated(),
      transcriptionSecondsUsed: transcriptionSecondsUsed,
      transcriptionSecondsLimit: transcriptionSecondsLimit,
      wordsTranscribedUsed: wordsTranscribedUsed,
      // Released readers require zero for unlimited legacy quotas.
      wordsTranscribedLimit: 0,
      insightsGainedUsed: insightsGainedUsed,
      insightsGainedLimit: 0,
      availablePlans: availablePlans.map((plan) => plan.toGenerated()).toList(),
      showSubscriptionUi: showSubscriptionUi,
      trialEligible: trialEligible,
      chatQuotaUsed: chatQuotaUsed,
      chatQuotaUnit: chatQuotaUnit,
      chatQuotaPercent: chatQuotaPercent,
      chatQuotaAllowed: chatQuotaAllowed,
      chatQuotaResetAt: chatQuotaResetAt,
      phoneCallQuota: phoneCallQuota?.toGenerated(),
      transcriptionAllowance: transcriptionAllowance?.toGenerated(),
      paymentIssue: paymentIssue?.toGenerated(),
      monthlyMove: monthlyMove?.toGenerated(),
      playBilling: playBilling?.toGenerated(),
      prepaidCodeRedeem: prepaidCodeRedeem ? true : null,
      freeMinutesWarning: freeMinutesWarning?.toGenerated(),
      heldAudio: heldAudio == null
          ? null
          : wire.GeneratedHeldAudioSummary(
              state: heldAudio!.state,
              recordings: heldAudio!.recordings
                  .map(
                    (row) =>
                        wire.GeneratedHeldAudioRecording(id: row.id, seconds: row.seconds, startedAt: row.startedAt),
                  )
                  .toList(),
              resetAt: heldAudio!.resetAt,
              retainLive: heldAudio!.retainLive,
              seconds: heldAudio!.seconds,
              count: heldAudio!.count,
            ),
    );
  }

  Map<String, dynamic> toJson() => {
        ...toGenerated().toJson(),
        if (processingBacklog != null) 'processing_backlog': processingBacklog!.toJson(),
        if (cloudHeldAudio != null) 'cloud_held_audio': cloudHeldAudio!.toJson(),
      };
}
