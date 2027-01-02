import 'dart:async';

import 'package:connectivity_plus/connectivity_plus.dart';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart';

import 'package:clock/clock.dart';
import 'package:uuid/uuid.dart';

import 'package:omi/services/billing/play_restore_flow.dart';
import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api/payment.dart' as payment_api show getNewOwnerOffer, startNewOwnerOffer;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/capture/free_tier_on_device_stt_flag.dart';
import 'package:omi/services/capture/on_device_stt_preparer.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/services/billing/checkout_failure.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/utils/logger.dart';

typedef SubscriptionCodeRequest = Future<ApiResult<bool>> Function(String code, {bool Function()? canSend});

typedef UsageRequest = Future<UserUsageResponse?> Function({required String period, required String? timeZone});

typedef ProcessingBacklogRequest = Future<ProcessingBacklog?> Function({required String idempotencyKey});

typedef CloudHeldProcessRequest = Future<CloudHeldProcessOutcome> Function(
    {required String idempotencyKey, String? conversationId});

/// The allowance reason for a plan that used this month's cloud seconds (backend `subscription.py`).
const planAllowanceExhaustedReason = 'plan_allowance_exhausted';

/// Phone-first (SCA-6157 C): a free plan whose allowance snapshot says exactly 0 cloud seconds
/// remain because the month's minutes are used up. Unknown (an unknown plan, no snapshot, null
/// remaining) is not "out", and neither is 0 for another reason (`allowance_unavailable` or
/// `usage_invalid` when a dependency failed): the upload goes and the server decides (it keeps on
/// device only for its `free` entitlement class).
bool freeOutOfCloudMinutes(UserSubscriptionResponse subscription) {
  final plan = subscription.subscription.plan;
  if (plan.isUnknown || plan.isPaid) return false;
  final allowance = subscription.transcriptionAllowance;
  return allowance != null && allowance.remainingSeconds == 0 && allowance.reason == planAllowanceExhaustedReason;
}

/// What Restore Purchases found: a paid plan, the free plan, or no answer.
enum RestoreOutcome { paid, free, failed }

/// [UsageProvider.codeAccount]: the account session and the uid that signs the requests.
typedef CodeAccount = (int, String?);

class UsageProvider with ChangeNotifier {
  UsageProvider({
    Future<String?> Function()? deviceTimeZone,
    UsageRequest? usageRequest,
    Future<UserSubscriptionResponse?> Function()? subscriptionRequest,
    Future<Map<String, String>?> Function()? portalRequest,
    Future<Map<String, dynamic>?> Function()? availablePlansRequest,
    ProcessingBacklogRequest? processBacklogRequest,
    CloudHeldProcessRequest? cloudHeldProcessRequest,
    SubscriptionCodeRequest? redeemCodeRequest,
    DateTime Function()? now,
    PlayBilling? playBilling,
    Stopwatch Function()? stopwatch,
  })  : _playBilling = playBilling,
        _newStopwatch = stopwatch ?? Stopwatch.new,
        _deviceTimeZone = deviceTimeZone ?? getUsageDeviceTimeZone,
        _usageRequest = usageRequest ?? getUserUsage,
        _subscriptionRequest = subscriptionRequest ?? getUserSubscription,
        _portalRequest = portalRequest ?? createCustomerPortalSession,
        _availablePlansRequest = availablePlansRequest ?? getAvailablePlans,
        _processBacklogRequest = processBacklogRequest ?? processProcessingBacklog,
        _cloudHeldProcessRequest = cloudHeldProcessRequest ?? postCloudHeldAudioProcess,
        _redeemCodeRequest = redeemCodeRequest ?? redeemSubscriptionCode,
        _now = now ?? DateTime.now;

  final Future<String?> Function() _deviceTimeZone;
  final UsageRequest _usageRequest;
  final Future<UserSubscriptionResponse?> Function() _subscriptionRequest;
  final Future<Map<String, String>?> Function() _portalRequest;
  final Future<Map<String, dynamic>?> Function() _availablePlansRequest;
  final SubscriptionCodeRequest _redeemCodeRequest;
  final DateTime Function() _now;
  final ProcessingBacklogRequest _processBacklogRequest;
  final CloudHeldProcessRequest _cloudHeldProcessRequest;
  final PlayBilling? _playBilling;
  PlayOffers? _playOffers;
  bool _playOffersLoading = false;
  bool _playPendingSent = false;
  String? _backlogIdempotencyKey;
  bool _isProcessingBacklog = false;
  int _subscriptionMutationGeneration = 0;
  Timer? _backlogRefreshTimer;

  void _scheduleBacklogRefresh() {
    _backlogRefreshTimer?.cancel();
    _backlogRefreshTimer = null;
    if (_subscription?.processingBacklog?.isProcessing != true) return;
    _backlogRefreshTimer = Timer(const Duration(seconds: 15), () => unawaited(fetchSubscription()));
  }

  @override
  void dispose() {
    _backlogRefreshTimer?.cancel();
    _playManageFollowUp?.cancel();
    unawaited(_wifiWait?.cancel());
    _wifiWait = null;
    _sessionGeneration++;
    super.dispose();
  }

  bool get isProcessingBacklog => _isProcessingBacklog;

  // Held cloud audio (SCA-6157 C). One idempotency key per target ('' = all, else a conversation
  // id), kept through transport failures and cleared by any definitive answer.
  final Map<String, String> _cloudHeldKeys = {};
  final Set<String> _cloudHeldInFlight = {};
  static const _maxProcessContinuations = 10;

  /// A Process request for [conversationId] (null: all held audio) is in flight.
  bool isProcessingCloudHeld([String? conversationId]) => _cloudHeldInFlight.contains(conversationId ?? '');

  /// Allowance-held cloud audio from the last subscription read.
  CloudHeldAudio? get cloudHeldAudio => _subscription?.cloudHeldAudio;

  /// Seconds of cloud minutes left this month, null when unlimited or unknown.
  int? get remainingAllowanceSeconds => _subscription?.transcriptionAllowance?.remainingSeconds;

  /// This month's minutes can pay for something now: unlimited, or some remain.
  bool get hasAllowanceLeft {
    final allowance = _subscription?.transcriptionAllowance;
    if (allowance == null) return !isOutOfCredits && _subscription != null;
    if (allowance.isBlocked) return false;
    final remaining = allowance.remainingSeconds;
    return remaining == null ? allowance.isManaged : remaining > 0;
  }

  /// Sends recordings the free allowance kept on the phone once a paid plan can take them. The
  /// argument is what the plan has left in seconds, null when it has no monthly limit. A read that
  /// came before the callback is delivered when it is set.
  Future<void> Function(int? maxSeconds)? _onUpgradeMinutes;
  ({int? maxSeconds})? _upgradeMinutes;
  set onUpgradeMinutes(Future<void> Function(int? maxSeconds)? callback) {
    _onUpgradeMinutes = callback;
    _deliverUpgradeMinutes();
  }

  /// An unlimited plan always can. A limited paid plan (Plus) only on the first read after the
  /// account was free and out: a new month never spends its minutes on old audio by itself.
  void _noteUpgradeMinutes(UserSubscriptionResponse subscription) {
    final plan = subscription.subscription.plan;
    final allowance = subscription.transcriptionAllowance;
    if (allowance == null || !allowance.isManaged) return;
    final remaining = allowance.remainingSeconds;
    final unlimited = plan.hasUnlimitedTranscription && remaining == null;
    final upgraded = plan.isPaid && remaining != null && remaining > 0 && PhoneFirst.lastReadWasOut;
    if (!unlimited && !upgraded) return;
    _upgradeMinutes = (maxSeconds: remaining);
  }

  /// An upload refused for the plan paused every upload for a day. A read that says the plan can take
  /// uploads (an upgrade, support credit) ends the pause now, without a restart.
  void _releasePlanRefusal() {
    if (_subscriptionStale) return;
    final allowance = _subscription?.transcriptionAllowance;
    final admitted = allowance == null ? _isPaidPlan : allowance.isManaged && allowance.uploadsUseCloudMinutes;
    if (admitted) SyncRateLimiter.instance.clearPlanRefusal();
  }

  /// Only after the read released the free plan's phone choice, which would hold these uploads back.
  void _deliverUpgradeMinutes() {
    final callback = _onUpgradeMinutes, minutes = _upgradeMinutes;
    if (callback == null || minutes == null) return;
    _upgradeMinutes = null;
    unawaited(callback(minutes.maxSeconds));
  }

  /// Process held cloud audio with this month's minutes, newest first (contract §4). Only after
  /// an explicit tap. Refreshes the subscription on every definitive answer.
  Future<CloudHeldProcessOutcome> processCloudHeldAudio({String? conversationId}) async {
    final target = conversationId ?? '';
    if (_cloudHeldInFlight.contains(target)) return const CloudHeldProcessFailed();
    final generation = _sessionGeneration;
    final key = _cloudHeldKeys[target] ??= const Uuid().v4();
    _cloudHeldInFlight.add(target);
    notifyListeners();
    try {
      var outcome = await _cloudHeldProcessRequest(idempotencyKey: key, conversationId: conversationId);
      // One tap releases everything that fits: the server bounds each request (`truncated`), and
      // each continuation is a new request with a new key (contract §4).
      for (var more = 0;
          more < _maxProcessContinuations &&
              generation == _sessionGeneration &&
              outcome is CloudHeldProcessReleased &&
              outcome.truncated &&
              outcome.releasedCount > 0 &&
              (outcome.leftCount > 0 || outcome.leftSeconds > 0);
          more++) {
        final previous = outcome;
        final next = await _cloudHeldProcessRequest(idempotencyKey: const Uuid().v4(), conversationId: conversationId);
        if (next is! CloudHeldProcessReleased) break;
        outcome = CloudHeldProcessReleased(
          releasedCount: previous.releasedCount + next.releasedCount,
          releasedSeconds: previous.releasedSeconds + next.releasedSeconds,
          leftCount: next.leftCount,
          leftSeconds: next.leftSeconds,
          remainingSeconds: next.remainingSeconds,
          truncated: next.truncated,
        );
      }
      if (generation != _sessionGeneration) return const CloudHeldProcessFailed();
      if (outcome is! CloudHeldProcessFailed) {
        _cloudHeldKeys.remove(target);
        final held = _subscription?.cloudHeldAudio;
        if (outcome is CloudHeldProcessReleased && held != null && _subscription != null && conversationId == null) {
          _subscription = _subscription!.withCloudHeldAudio(outcome.leftCount > 0 || outcome.leftSeconds > 0
              ? CloudHeldAudio(
                  count: outcome.leftCount, seconds: outcome.leftSeconds, processing: outcome.releasedCount > 0)
              : null);
        }
        unawaited(fetchSubscription(fresh: true));
      }
      return outcome;
    } catch (e) {
      Logger.debug('Failed to process held cloud audio: $e');
      return const CloudHeldProcessFailed();
    } finally {
      if (generation == _sessionGeneration) {
        _cloudHeldInFlight.remove(target);
        notifyListeners();
      }
    }
  }

  /// Changes when the account is cleared, independently of ordinary plan refreshes.
  int get accountSession => _sessionGeneration;

  int get accountSessionGeneration => _sessionGeneration;

  /// Whom a code belongs to. On an account switch the signing account changes first and the session, with
  /// [clearUserData], a moment later or not at all.
  CodeAccount get codeAccount => (_sessionGeneration, AuthService.instance.signingUid);

  /// Codes [_codesOwner] sent whose answer has not come. The server may still be applying one, so nothing is offered
  /// ([codePending]) until the plan is Pro, the server refuses the code or the app starts again: they are not stored.
  final _pendingCodes = <String>{};
  CodeAccount? _codesOwner;

  List<String> get pendingCodes => _codesOwner == codeAccount ? List.of(_pendingCodes) : const [];

  bool get codePending => _pendingCodes.isNotEmpty && _codesOwner == codeAccount && !hasActivePlan;

  bool get hasActivePlan {
    final plan = subscription?.subscription;
    return plan != null && plan.plan.isPaid && plan.status == SubscriptionStatus.active;
  }

  /// False when an earlier try of [code] is still without an answer.
  bool addPendingCode(String code) {
    if (_codesOwner != codeAccount) _forgetCodes();
    _codesOwner = codeAccount;
    final added = _pendingCodes.add(code);
    if (added) notifyListeners();
    return added;
  }

  void removePendingCode(String code) {
    if (_pendingCodes.remove(code)) notifyListeners();
  }

  /// The server said yes to one of them; the plan may show it a little later.
  bool get codeAccepted => _codeAccepted && _codesOwner == codeAccount;
  bool _codeAccepted = false;

  void markCodeAccepted() {
    _codeAccepted = true;
    notifyListeners();
  }

  void _forgetCodes() {
    _pendingCodes.clear();
    _codeAccepted = false;
  }

  /// A cancelled choice ends its retry identity. An in-flight request owns its
  /// identity until it answers, even if another surface is postponed.
  void cancelBacklogDecision() {
    if (!_isProcessingBacklog) _backlogIdempotencyKey = null;
  }

  /// Called only after confirmation. Keep one UUID through transport errors,
  /// lost replies and ordinary subscription refreshes, across A/B/C surfaces.
  Future<bool> processBacklog() async {
    if (_isProcessingBacklog || _subscription?.processingBacklog?.isWaitingChoice != true) return false;
    final generation = _sessionGeneration;
    final idempotencyKey = _backlogIdempotencyKey ??= const Uuid().v4();
    _isProcessingBacklog = true;
    _subscriptionMutationGeneration++;
    notifyListeners();
    try {
      final snapshot = await _processBacklogRequest(idempotencyKey: idempotencyKey);
      if (generation != _sessionGeneration || snapshot == null || _subscription == null) return false;
      _subscriptionMutationGeneration++;
      _subscription = UserSubscriptionResponse.fromJson({
        ..._subscription!.toJson(),
        'processing_backlog': snapshot.toJson(),
      });
      if (snapshot.isCapped) unawaited(fetchSubscription(fresh: true)); // A refusal carries no counts.
      _backlogIdempotencyKey = null; // A validated success definitively acknowledges this action.
      _scheduleBacklogRefresh();
      notifyListeners();
      return true;
    } catch (e) {
      Logger.debug('Failed to process backlog: $e');
      return false;
    } finally {
      if (generation == _sessionGeneration) {
        _isProcessingBacklog = false;
        notifyListeners();
      }
    }
  }

  String? _usageTimeZone;
  String? get usageTimeZone => _usageTimeZone;
  bool _usageTimeZoneResolved = false;
  int _timeZoneLookupGeneration = 0;
  int _usageTimeZoneGeneration = 0;
  Future<bool>? _timeZoneLookupInFlight;
  Future<void>? _usageFetchInFlight;

  UserSubscriptionResponse? _subscription;
  UserSubscriptionResponse? get subscription => _subscription;

  /// Defaults to true when the subscription response hasn't loaded yet, so a
  /// network blip doesn't silently hide paid surfaces from real users.
  bool get showSubscriptionUI => _subscription?.showSubscriptionUi ?? true;

  PlayBilling get playBillingService => _playBilling ?? PlayBilling.instance;

  /// Google Play Billing setup; only on Android, and only when the server sent it for this build.
  PlayBillingConfig? get playBilling =>
      !kIsWeb && defaultTargetPlatform == TargetPlatform.android ? _subscription?.playBilling : null;

  /// This client sells through Google Play (the server sent Play setup to this Android build), whatever
  /// the current plan. A reader who already pays on Stripe keeps their plan and can cancel it, but sees
  /// no action that starts a new Stripe charge.
  ///
  /// It follows the last successful subscription read: a failed refresh keeps the last known Play setup in
  /// force (so no Stripe action reopens), and a failed first read is false while [billingProviderFailed] holds.
  bool get buysThroughPlay => playBilling != null;

  /// Android before the first subscription read: the billing provider is not known yet, so no
  /// purchase surface may show a price (it could be the wrong provider's).
  bool get billingProviderUnknown =>
      !kIsWeb && defaultTargetPlatform == TargetPlatform.android && _subscription == null;

  /// The last subscription read failed, so the provider stays unknown until a retry. Only a subscription
  /// read sets or clears this (not the shared [error], which usage and plans reads also clear).
  bool get billingProviderFailed => billingProviderUnknown && _subscriptionReadFailed;
  bool _subscriptionReadFailed = false;

  /// The last subscription read failed: what [subscription] holds is from an earlier read.
  bool get subscriptionReadFailed => _subscriptionReadFailed;

  /// The last finished read of the plan failed, so [subscription] is an earlier answer. Unlike the
  /// failure flag above it holds while the next read is in flight, until one succeeds.
  bool get subscriptionStale => _subscriptionStale;
  bool _subscriptionStale = false;

  /// When the read that brought the plan on hand was sent, on this phone's clock, and how long ago
  /// on a clock nobody can set. Both null until a read succeeds. A server deadline is timed from
  /// here, not from the phone's date: counted from the send, a slow answer cannot outlive it.
  DateTime? get subscriptionReadAt => _subscriptionReadAt;
  Duration? get subscriptionAge => _subscriptionAge?.elapsed;
  DateTime? _subscriptionReadAt;
  Stopwatch? _subscriptionAge;
  final Stopwatch Function() _newStopwatch;

  void _markSubscriptionRead({DateTime? sentAt, Stopwatch? sinceSent}) {
    _subscriptionReadAt = sentAt ?? clock.now();
    _subscriptionAge = sinceSent ?? (_newStopwatch()..start());
  }

  /// The provider is not known yet and a read is (or will be) in flight: show loading, not an error.
  bool get billingProviderPending => billingProviderUnknown && !billingProviderFailed;

  /// New purchases go through Google Play. A live Stripe subscriber keeps today's Stripe management.
  bool get playBilledPurchaser {
    if (playBilling == null) return false;
    final sub = _subscription!.subscription;
    return !(sub.plan.isPaid && !sub.billedByPlay);
  }

  /// A paid plan not billed by Play on a build that sells through Google Play: an open native paywall has
  /// nothing to sell this reader and closes. Resubscribe at the same price while a Stripe cancel is pending
  /// stays (never for a prepaid plan, which ends on its own).
  bool get paywallClosedForPlay {
    if (!buysThroughPlay || playBilledPurchaser) return false;
    final sub = _subscription!.subscription;
    return sub.prepaid == true || !(sub.cancelAtPeriodEnd && sub.currentPriceId != null);
  }

  /// Play's prices for this Google account; null until loaded or when Play has no product.
  PlayOffers? get playOffers => _playOffers;
  bool get playOffersLoading => _playOffersLoading;

  void retryPlayOffers() {
    final config = playBilling;
    if (config == null || _playOffersLoading) return;
    _playOffersLoading = true;
    notifyListeners();
    unawaited(_loadPlayOffers(config, _sessionGeneration));
  }

  void _afterSubscriptionLoaded() {
    final android = !kIsWeb && defaultTargetPlatform == TargetPlatform.android;
    // A token paid for before the switch or build gate turned this reader off is still delivered.
    if (android && !_playPendingSent) {
      _playPendingSent = true;
      unawaited(_deliverPendingPlayTokens());
    }
    final config = playBilling;
    if (config == null) return;
    // Play decides trial eligibility per Google account: no trial offer listed, no trial promised.
    final offers = _playOffers;
    if (offers != null && !offers.hasTrial && _subscription!.trialEligible) {
      _subscription = _subscription!.withTrialEligible(false);
    }
    if (offers == null && !_playOffersLoading) {
      _playOffersLoading = true;
      unawaited(_loadPlayOffers(config, _sessionGeneration));
    }
    final session = _sessionGeneration;
    playBillingService.startListening(
      obfuscatedAccountId: config.obfuscatedAccountId,
      onSubscriptionGranted: () {
        if (session != _sessionGeneration) return;
        _lastResumeRefreshAt = null;
        unawaited(fetchSubscription(fresh: true));
      },
    );
  }

  Future<void> _loadPlayOffers(PlayBillingConfig config, int generation) async {
    try {
      final offers = await playBillingService.loadOffers(config);
      if (generation != _sessionGeneration) return;
      _playOffers = offers;
      if (offers != null && !offers.hasTrial && _subscription?.trialEligible == true) {
        _subscription = _subscription!.withTrialEligible(false);
      }
      notifyListeners();
    } catch (e) {
      // No offers: the plans sheet shows its retry state.
      _playOffers = null;
      Logger.debug('Failed to load Play offers: $e');
    } finally {
      _playOffersLoading = false;
      if (generation == _sessionGeneration) notifyListeners();
    }
  }

  /// A purchase paid for in an earlier session whose server confirmation never arrived.
  Future<void> _deliverPendingPlayTokens() async {
    try {
      if (await playBillingService.deliverPendingTokens()) await fetchSubscription(fresh: true);
    } catch (e) {
      // Try again on the next subscription read.
      _playPendingSent = false;
      Logger.debug('Failed to deliver pending Play purchases: $e');
    }
  }

  UsageStats? _todayUsage;
  int? _todayCacheKey;
  UsageStats? get todayUsage => _todayUsage;

  UsageStats? _monthlyUsage;
  int? _monthlyCacheKey;
  UsageStats? get monthlyUsage => _monthlyUsage;

  UsageStats? _yearlyUsage;
  int? _yearlyCacheKey;
  UsageStats? get yearlyUsage => _yearlyUsage;

  UsageStats? _allTimeUsage;
  UsageStats? get allTimeUsage => _allTimeUsage;

  List<UsageHistoryPoint>? _todayHistory;
  List<UsageHistoryPoint>? get todayHistory => _todayHistory;

  List<UsageHistoryPoint>? _monthlyHistory;
  List<UsageHistoryPoint>? get monthlyHistory => _monthlyHistory;

  List<UsageHistoryPoint>? _yearlyHistory;
  List<UsageHistoryPoint>? get yearlyHistory => _yearlyHistory;

  List<UsageHistoryPoint>? _allTimeHistory;
  List<UsageHistoryPoint>? get allTimeHistory => _allTimeHistory;

  bool _isUsageLoading = false;
  bool _isSubscriptionLoading = false;
  bool _isPaymentLoading = false;
  bool get isPaymentLoading => _isPaymentLoading;
  bool get isLoading => _isUsageLoading || _isSubscriptionLoading || _isPaymentLoading;

  String? _error;
  String? get error => _error;

  /// Bumped on [clearUserData] so responses from a previous session's
  /// in-flight fetches are discarded instead of repopulating cleared state.
  int _sessionGeneration = 0;

  // Chat quota derived from subscription response
  double get chatQuotaUsed => _subscription?.chatQuotaUsed ?? 0.0;
  String? get chatQuotaUnit => _subscription?.chatQuotaUnit;
  double get chatQuotaPercent => _subscription?.chatQuotaPercent ?? 0.0;
  bool get chatQuotaAllowed => _subscription?.chatQuotaAllowed ?? true;

  // Older servers omit the quota; preserve their paid-plan admission rule.
  PhoneCallQuota? get phoneCallQuota => _subscription?.phoneCallQuota;

  bool get _isPaidPlan => _subscription?.subscription.plan.isPaid ?? false;

  /// Called when the persisted phone choice changed outside Settings (a paid plan or sign-out
  /// released it, or "On Wi-Fi later" finished), so capture reconnects with the new source. Wired
  /// by the home page to the capture provider.
  VoidCallback? _onPhoneChoiceChanged;
  set onPhoneChoiceChanged(VoidCallback? callback) => _onPhoneChoiceChanged = callback;

  bool get canAccessPhoneCalls => phoneCallQuota?.hasAccess ?? _isPaidPlan;

  bool get shouldShowPhoneCallsEntry {
    if (_isPaidPlan) return true;
    final quota = phoneCallQuota;
    final freeTierEnabled = quota != null && (quota.monthlyLimit ?? 0) > 0;
    if (freeTierEnabled) return true;
    // Free tier disabled → only surface the entry for real users who can still
    // see the paywall. Hidden-paywall builds (App Review) keep it off-screen.
    return showSubscriptionUI;
  }

  // Payment-related state
  Map<String, dynamic>? _availablePlans;
  Map<String, dynamic>? get availablePlans => _availablePlans;
  Object? _plansRequest;
  bool get isLoadingPlans => _plansRequest != null;

  bool get isOutOfCredits {
    final allowance = _subscription?.transcriptionAllowance;
    if (allowance == null) {
      // Older servers only send plan limits and usage counters.
      final subscription = _subscription;
      if (subscription == null || subscription.subscription.plan.hasUnlimitedTranscription) return false;
      return subscription.transcriptionSecondsLimit > 0 &&
          subscription.transcriptionSecondsUsed >= subscription.transcriptionSecondsLimit;
    }
    if (allowance.isBlocked) return true;
    if (!allowance.isOnDevice) return false;
    // These reasons refuse a billed socket temporarily; they do not mean the
    // user spent their credits and must not present an upgrade as the remedy.
    if (allowance.reason == 'allowance_unavailable' || allowance.reason == 'usage_invalid') return false;
    return true;
  }

  /// Gets the on-device speech model ready before the cloud minutes run out (S17 flag on only),
  /// and finishes an Android "On Wi-Fi later" choice once its model lands.
  Future<void> _prepareOnDeviceNearCap(TranscriptionAllowanceSnapshot? allowance) async {
    final prefs = SharedPreferencesUtil();
    if (prefs.phoneModelOnWifiPending.isNotEmpty) return _finishPhoneOnWifi(prefs);
    if (!OnDeviceSttPreparer.shouldPrepareFor(allowance)) return;
    if (!FreeTierOnDeviceSttFlag.isEnabled() || await FreeTierOnDeviceSttFlag.killed()) return;
    if (prefs.customSttConfig.isEnabled) return;
    OnDeviceSttPreparer.prepare();
  }

  StreamSubscription<List<ConnectivityResult>>? _wifiWait;

  /// Android "On Wi-Fi later": downloads the model on Wi-Fi, then persists the phone choice. It
  /// never overrides a source chosen since, and decides pinning by the plan when it finishes.
  Future<void> _finishPhoneOnWifi(SharedPreferencesUtil prefs) async {
    final pending = prefs.phoneModelOnWifiPending;
    // The reader picked another Custom STT since: that choice stands.
    bool superseded() => prefs.customSttConfig.isEnabled && !PhoneTranscriptionChoice.isPinned(prefs);
    if (superseded()) {
      prefs.phoneModelOnWifiPending = '';
      return;
    }
    if (pending == 'pin' && await FreeTierOnDeviceSttFlag.killed()) return;
    await OnDeviceSttPreparer.prepareAndWait();
    if (prefs.phoneModelOnWifiPending != pending) return;
    final freemium = FreemiumTranscriptionService();
    final config = freemium.readiness == FreemiumReadiness.ready ? freemium.getFreemiumConfig() : null;
    if (config == null) return _retryOnWifi();
    if (superseded()) {
      prefs.phoneModelOnWifiPending = '';
      return;
    }
    prefs.phoneModelOnWifiPending = '';
    final onPhone = config.copyWith(sendRawAudioToOmi: false);
    // Upgraded while the model downloaded: a paid plan with cloud minutes keeps the choice unpinned.
    final allowance = _subscription?.transcriptionAllowance;
    final paidManaged = _isPaidPlan && (allowance == null || allowance.isManaged);
    if (pending == 'pin' && !paidManaged) {
      await PhoneTranscriptionChoice.adopt(onPhone, prefs);
    } else {
      await prefs.saveCustomSttConfig(onPhone);
    }
    _onPhoneChoiceChanged?.call();
  }

  /// The preparer only checks Wi-Fi once; a pending choice listens for the next Wi-Fi itself.
  void _retryOnWifi() {
    if (_wifiWait != null) return;
    _wifiWait = Connectivity().onConnectivityChanged.listen((networks) {
      if (!networks.contains(ConnectivityResult.wifi)) return;
      unawaited(_wifiWait?.cancel());
      _wifiWait = null;
      if (SharedPreferencesUtil().phoneModelOnWifiPending.isNotEmpty) {
        unawaited(_finishPhoneOnWifi(SharedPreferencesUtil()));
      }
    });
  }

  // The one-time new-owner price (backend/utils/new_owner_offer.py). Read for a free, never-billed
  // reader who buys through Stripe; never for a Google Play build, where the code cannot apply.
  NewOwnerOffer? _newOwnerOffer;
  NewOwnerOffer? get newOwnerOffer => _newOwnerOffer;
  Future<NewOwnerOffer?>? _newOwnerOfferRead;

  /// The reader may be offered the new-owner price on this build at all.
  bool get mayOfferNewOwnerPrice =>
      showSubscriptionUI &&
      !codePending &&
      !playBilledPurchaser &&
      !buysThroughPlay &&
      !billingProviderUnknown &&
      _subscription?.trialEligible == true &&
      _subscription?.subscription.plan.isPaid != true;

  /// Reads the offer once at a time; keeps the last answer when a read fails.
  Future<NewOwnerOffer?> loadNewOwnerOffer({Future<NewOwnerOffer?> Function()? read}) {
    if (!mayOfferNewOwnerPrice && _newOwnerOffer?.state != NewOwnerOfferState.open) {
      return Future.value(_newOwnerOffer);
    }
    return _newOwnerOfferRead ??= (read ?? payment_api.getNewOwnerOffer)().then((offer) {
      if (offer != null && offer != _newOwnerOffer) {
        _newOwnerOffer = offer;
        notifyListeners();
      }
      return _newOwnerOffer;
    }).whenComplete(() => _newOwnerOfferRead = null);
  }

  /// Opens the window as the offer is about to be shown. Null when it could not be opened: then it is not shown.
  Future<NewOwnerOffer?> startNewOwnerOffer({Future<NewOwnerOffer?> Function()? start}) async {
    final offer = await (start ?? payment_api.startNewOwnerOffer)();
    if (offer != null) {
      _newOwnerOffer = offer;
      notifyListeners();
    }
    return offer;
  }

  @visibleForTesting
  void debugSetNewOwnerOffer(NewOwnerOffer? value) {
    _newOwnerOffer = value;
    notifyListeners();
  }

  @visibleForTesting
  void debugSetSubscription(UserSubscriptionResponse? value) {
    _subscription = value;
    if (value != null) _markSubscriptionRead();
    TranscriptionAllowanceCache.replace(value?.transcriptionAllowance);
    notifyListeners();
  }

  @visibleForTesting
  void debugSetAvailablePlans(Map<String, dynamic>? value) {
    _availablePlans = value;
    notifyListeners();
  }

  @visibleForTesting
  void debugSetUsage(String period, UsageStats stats, List<UsageHistoryPoint> history) {
    switch (period) {
      case 'today':
        _todayUsage = stats;
        _todayCacheKey = _periodKey(period);
        _todayHistory = history;
      case 'monthly':
        _monthlyUsage = stats;
        _monthlyCacheKey = _periodKey(period);
        _monthlyHistory = history;
      case 'yearly':
        _yearlyUsage = stats;
        _yearlyCacheKey = _periodKey(period);
        _yearlyHistory = history;
      case 'all_time':
        _allTimeUsage = stats;
        _allTimeHistory = history;
    }
    notifyListeners();
  }

  /// Wipes user-scoped state on logout so the next account doesn't inherit
  /// the previous account's subscription/usage (e.g. a stale Pro badge).
  void clearUserData() {
    // The phone choice belongs to the account that made it; the next account starts on Omi.
    unawaited(PhoneTranscriptionChoice.release(SharedPreferencesUtil()));
    SharedPreferencesUtil().phoneModelOnWifiPending = '';
    unawaited(_wifiWait?.cancel());
    _wifiWait = null;
    _backlogIdempotencyKey = null;
    _backlogRefreshTimer?.cancel();
    _backlogRefreshTimer = null;
    _playManageFollowUp?.cancel();
    _playManageFollowUp = null;
    _openedPlayManage = false;
    _lastResumeRefreshAt = null;
    _subscriptionFetch = null; // The next account's read must not join this one's.
    _freshFetch = null;
    _isProcessingBacklog = false;
    TranscriptionAllowanceCache.clear();
    SyncRateLimiter.instance.clearPlanRefusal();
    _subscription = null;
    _upgradeMinutes = null;
    _restoreElsewhere = false;
    _lastPlayRestoreRefusal = null;
    _todayUsage = null;
    _todayCacheKey = null;
    _monthlyUsage = null;
    _monthlyCacheKey = null;
    _yearlyUsage = null;
    _yearlyCacheKey = null;
    _allTimeUsage = null;
    _todayHistory = null;
    _monthlyHistory = null;
    _yearlyHistory = null;
    _allTimeHistory = null;
    _usageTimeZone = null;
    _usageTimeZoneResolved = false;
    _timeZoneLookupGeneration++;
    _usageTimeZoneGeneration++;
    _timeZoneLookupInFlight = null;
    _usageFetchInFlight = null;
    _availablePlans = null;
    _playOffers = null;
    _newOwnerOffer = null;
    _playPendingSent = false;
    _error = null;
    _subscriptionReadFailed = false;
    _subscriptionStale = false;
    _subscriptionReadAt = null;
    _subscriptionAge = null;
    _sessionGeneration++;
    _forgetCodes();
    _cloudHeldKeys.clear();
    _cloudHeldInFlight.clear();
    _isSubscriptionLoading = false;
    _isUsageLoading = false;
    _isPaymentLoading = false;
    _plansRequest = null;
    notifyListeners();
  }

  Future<void> markAsOutOfCreditsAndRefresh() async {
    // The socket's existing invalidation signal requests a fresh server answer.
    // Keep the last answer while it loads, including when the request fails.
    await fetchSubscription();
  }

  Future<void>? _subscriptionFetch;

  static const resumeRefreshInterval = Duration(minutes: 2);
  static const playManageFollowUpDelay = Duration(seconds: 5);
  DateTime? _lastResumeRefreshAt;
  bool _openedPlayManage = false;
  Timer? _playManageFollowUp;
  Future<void>? _freshFetch;

  /// The reader is leaving for Google Play's subscription page; the next resume reads twice.
  void markOpenedPlayManage() => _openedPlayManage = true;

  /// Google Play's subscription page did not open, so the next resume is an ordinary one.
  void clearOpenedPlayManage() => _openedPlayManage = false;

  /// The app came back to the foreground: the plan may have changed in Google Play or the Stripe
  /// portal. At most one successful read per [resumeRefreshInterval]; none when signed out or while
  /// a Play purchase is being confirmed (its sheet closing is not a return, and the purchase reads
  /// on its own). After Play's subscription page, one more read [playManageFollowUpDelay] later,
  /// because the server learns of the change from Play's notification a few seconds after the
  /// reader returns.
  Future<void> refreshOnResume({required bool signedIn}) async {
    final fromPlay = _openedPlayManage;
    _openedPlayManage = false;
    if (!signedIn) return;
    if (playBilling != null && playBillingService.busy) return;
    final now = _now();
    final last = _lastResumeRefreshAt;
    if (!fromPlay && last != null && now.difference(last) < resumeRefreshInterval) return;
    final generation = _sessionGeneration;
    await fetchSubscription();
    if (generation != _sessionGeneration) return;
    if (!_subscriptionReadFailed) _lastResumeRefreshAt = now;
    if (!fromPlay) return;
    _playManageFollowUp?.cancel();
    _playManageFollowUp = Timer(playManageFollowUpDelay, () {
      _playManageFollowUp = null;
      unawaited(fetchSubscription(fresh: true));
    });
  }

  /// Fetches the subscription; concurrent callers share the request in flight instead of
  /// returning before it lands (the after-sign-up paywall gate awaits this right after sign-in,
  /// while AppShell's own fetch is usually still running).
  ///
  /// [fresh]: the server just changed (a purchase, cancel, code, plan switch). A read already in
  /// flight may have started before that change and carry the old plan, so wait for it and then
  /// read once more; fresh callers arriving meanwhile share that one later read.
  Future<void> fetchSubscription({bool fresh = false}) {
    final inflight = _subscriptionFetch;
    if (inflight != null) {
      if (!fresh) return inflight;
      final generation = _sessionGeneration;
      return _freshFetch ??= inflight.then((_) async {
        if (generation != _sessionGeneration) return;
        _freshFetch = null;
        await fetchSubscription();
      });
    }
    final completer = Completer<void>();
    final fetch = _subscriptionFetch = completer.future;
    _fetchSubscription().whenComplete(() {
      if (identical(_subscriptionFetch, fetch)) _subscriptionFetch = null;
      completer.complete();
    });
    return completer.future;
  }

  /// Restore Purchases: read the plan again. A read that failed is [RestoreOutcome.failed], never
  /// "Free plan" (ux-contract §17.2): a paying reader must not be told they are free.
  /// Why the last Google Play restore granted nothing (a server refusal code), or null.
  String? get lastPlayRestoreRefusal => _lastPlayRestoreRefusal;
  String? _lastPlayRestoreRefusal;
  bool _restoreElsewhere = false;
  bool get restoreElsewhere => _restoreElsewhere;

  Future<RestoreOutcome> restorePurchases() async {
    final config = playBilling;
    final session = _sessionGeneration;
    _lastPlayRestoreRefusal = null;
    _restoreElsewhere = false;
    bool failed = false;
    if (config != null) {
      final restored = await playBillingService.restore(obfuscatedAccountId: config.obfuscatedAccountId);
      if (session != _sessionGeneration) return RestoreOutcome.failed;
      _restoreElsewhere = restored.entitledElsewhere;
      failed = restored.outcome == PlayPurchaseOutcome.failed && restored.code == null;
      if (restored.outcome != PlayPurchaseOutcome.purchased) _lastPlayRestoreRefusal = restored.code;
    }
    await fetchSubscription(fresh: true);
    final plan = _subscription?.subscription.plan;
    if (session != _sessionGeneration ||
        _subscriptionReadFailed ||
        _error != null ||
        plan == null ||
        (failed && !plan.isPaid)) {
      return RestoreOutcome.failed;
    }
    return plan.isPaid ? RestoreOutcome.paid : RestoreOutcome.free;
  }

  Future<void> _fetchSubscription() async {
    if (_isSubscriptionLoading) return;

    final generation = _sessionGeneration;
    final mutationGeneration = _subscriptionMutationGeneration;
    final allowanceOwner = PhoneFirst.captureAllowanceOwner();
    final askedCloudHeld = PhoneFirst.active;
    _isSubscriptionLoading = true;
    _subscriptionReadFailed = false;
    _error = null;
    notifyListeners();

    try {
      final sentAt = clock.now();
      final sinceSent = _newStopwatch()..start();
      final subscription = await _subscriptionRequest();
      if (generation != _sessionGeneration || mutationGeneration != _subscriptionMutationGeneration) return;
      if (subscription == null) {
        _subscriptionReadFailed = true;
        _subscriptionStale = true;
        _error = 'Failed to load subscription data. Please try again later.';
        return;
      }
      _subscription = subscription;
      if (hasActivePlan) _forgetCodes();
      if (subscription.subscription.plan.isPaid && subscription.subscription.billedByPlay) {
        PlayRestoreFlow.instance.restored();
      }
      _subscriptionStale = false;
      _markSubscriptionRead(sentAt: sentAt, sinceSent: sinceSent);
      _lastReadAskedCloudHeld = askedCloudHeld;
      _afterSubscriptionLoaded();
      TranscriptionAllowanceCache.replace(subscription.transcriptionAllowance);
      _noteUpgradeMinutes(subscription);
      if (allowanceOwner != null) {
        unawaited(PhoneFirst.recordAllowance(
          owner: allowanceOwner,
          freeOutOfMinutes: freeOutOfCloudMinutes(subscription),
          at: _now(),
        ));
      }
      unawaited(_prepareOnDeviceNearCap(subscription.transcriptionAllowance));
      PlatformManager.instance.analytics.setSubscriptionTier(subscription.subscription.plan.name);
    } catch (e) {
      if (generation != _sessionGeneration) return;
      _subscriptionReadFailed = true;
      _subscriptionStale = true;
      _error = 'Failed to load subscription data. Please try again later.';
      Logger.debug('Failed to fetch subscription: $e');
    } finally {
      if (generation == _sessionGeneration) {
        try {
          await _releasePaywallOnDevicePin();
        } catch (e) {
          Logger.debug('Failed to release paywall STT pin: $e');
        }
        if (generation == _sessionGeneration) {
          _releasePlanRefusal();
          _deliverUpgradeMinutes();
          _isSubscriptionLoading = false;
          _scheduleBacklogRefresh();
          notifyListeners();
        }
      }
    }
  }

  /// The free plan's phone choice ([PhoneTranscriptionChoice]: the cap switch, the at-cap sheet,
  /// Settings, or the paywall's "switch to free") is permanent: the monthly reset keeps it, and the
  /// reader switches back in Settings. Only a paid plan releases it, so capture returns to Omi (and
  /// audio reaches Omi again, e.g. for audio-bytes webhooks) without the reader asking.
  Future<void> _releasePaywallOnDevicePin() async {
    final prefs = SharedPreferencesUtil();
    // A paid plan that is itself out of cloud minutes (a finite plan at its cap) stays on the phone.
    final allowance = _subscription?.transcriptionAllowance;
    final canUseManaged = _isPaidPlan && (allowance == null || allowance.isManaged);
    if (!canUseManaged || prefs.paywallOnDeviceSttConfigId.isEmpty) return;
    if (await PhoneTranscriptionChoice.release(prefs)) _onPhoneChoiceChanged?.call();
  }

  bool _lastReadAskedCloudHeld = false;

  /// Phone-first turned on in this process after the last subscription read went without
  /// [PhoneFirst.header] (the launch read usually starts before the on-device controller has
  /// evaluated its gates): read once more so `cloud_held_audio` shows.
  Future<void> refreshIfCloudHeldMissed() async {
    if (_subscription == null || _lastReadAskedCloudHeld || !PhoneFirst.active) return;
    await fetchSubscription(fresh: true);
  }

  /// Alias for fetchSubscription - refreshes subscription data from backend
  Future<void> refreshSubscription() => fetchSubscription();

  int _periodKey(String period) {
    final date = _now();
    return switch (period) {
      'today' => date.year * 10000 + date.month * 100 + date.day,
      'monthly' => date.year * 100 + date.month,
      'yearly' => date.year,
      _ => 0,
    };
  }

  bool _expireCalendarCaches() {
    var expired = false;
    if (_todayUsage != null && _todayCacheKey != _periodKey('today')) {
      _todayUsage = null;
      _todayHistory = null;
      _todayCacheKey = null;
      expired = true;
    }
    if (_monthlyUsage != null && _monthlyCacheKey != _periodKey('monthly')) {
      _monthlyUsage = null;
      _monthlyHistory = null;
      _monthlyCacheKey = null;
      expired = true;
    }
    if (_yearlyUsage != null && _yearlyCacheKey != _periodKey('yearly')) {
      _yearlyUsage = null;
      _yearlyHistory = null;
      _yearlyCacheKey = null;
      expired = true;
    }
    if (expired) notifyListeners();
    return expired;
  }

  /// Drop local-calendar periods when the device zone or calendar period changes.
  /// All-time usage has no local period boundary and remains reusable.
  Future<bool> refreshUsageTimeZone() {
    final pending = _timeZoneLookupInFlight;
    if (pending != null) return pending;
    late final Future<bool> lookup;
    lookup = _refreshUsageTimeZone().whenComplete(() {
      if (identical(_timeZoneLookupInFlight, lookup)) _timeZoneLookupInFlight = null;
    });
    return _timeZoneLookupInFlight = lookup;
  }

  Future<bool> _refreshUsageTimeZone() async {
    final session = _sessionGeneration;
    final lookup = ++_timeZoneLookupGeneration;
    String? zone;
    try {
      zone = await _deviceTimeZone();
    } catch (_) {
      // Match the API fallback when the platform timezone is unavailable.
    }
    if (session != _sessionGeneration || lookup != _timeZoneLookupGeneration) return false;
    if (!_usageTimeZoneResolved) {
      _usageTimeZone = zone;
      _usageTimeZoneResolved = true;
      return _expireCalendarCaches();
    }
    if (_usageTimeZone == zone) return _expireCalendarCaches();
    _usageTimeZone = zone;
    _usageTimeZoneGeneration++;
    _todayUsage = null;
    _todayCacheKey = null;
    _monthlyUsage = null;
    _monthlyCacheKey = null;
    _yearlyUsage = null;
    _yearlyCacheKey = null;
    _todayHistory = null;
    _monthlyHistory = null;
    _yearlyHistory = null;
    notifyListeners();
    return true;
  }

  Future<void> fetchUsageStats({required String period}) async {
    while (_usageFetchInFlight != null) {
      await _usageFetchInFlight;
    }
    final fetch = _fetchUsageStats(period);
    _usageFetchInFlight = fetch;
    try {
      await fetch;
    } finally {
      if (identical(_usageFetchInFlight, fetch)) _usageFetchInFlight = null;
    }
  }

  Future<void> _fetchUsageStats(String period) async {
    final generation = _sessionGeneration;
    await refreshUsageTimeZone();
    if (generation != _sessionGeneration) return;
    final timeZoneGeneration = _usageTimeZoneGeneration;
    final cacheKey = _periodKey(period);
    _isUsageLoading = true;
    _error = null;
    notifyListeners();

    try {
      final response = await _usageRequest(period: period, timeZone: _usageTimeZone);
      if (generation != _sessionGeneration || timeZoneGeneration != _usageTimeZoneGeneration) return;
      if (response != null) {
        switch (period) {
          case 'today':
            _todayUsage = response.today;
            _todayCacheKey = cacheKey;
            _todayHistory = response.history;
            break;
          case 'monthly':
            _monthlyUsage = response.monthly;
            _monthlyCacheKey = cacheKey;
            _monthlyHistory = response.history;
            break;
          case 'yearly':
            _yearlyUsage = response.yearly;
            _yearlyCacheKey = cacheKey;
            _yearlyHistory = response.history;
            break;
          case 'all_time':
            _allTimeUsage = response.allTime;
            _allTimeHistory = response.history;
            break;
        }
      } else {
        _error = 'Failed to load usage data. Please try again later.';
      }
    } catch (e) {
      if (generation != _sessionGeneration || timeZoneGeneration != _usageTimeZoneGeneration) return;
      _error = 'Failed to load usage data. Please try again later.';
      Logger.debug('Failed to fetch usage stats: $e');
    } finally {
      if (generation == _sessionGeneration) {
        _isUsageLoading = false;
        notifyListeners();
      }
    }
  }

  /// The server offers it (its switch, or any Google Play build) and no live paid plan: "Have a code?"
  /// redeems a prepaid code with no card. On a Play build it only redeems a code the reader already has,
  /// and never shows to a paid reader (Play or Stripe) or before Android knows its billing provider.
  bool get canRedeemPrepaidCode {
    final response = subscription;
    if (response == null || !response.prepaidCodeRedeem) return false;
    // Unknown provider, or the latest read failed after an earlier success: eligibility is stale. The cached
    // Play setup still governs purchases (buysThroughPlay); only redemption waits for a good read.
    if (billingProviderUnknown || _subscriptionReadFailed) return false;
    final sub = response.subscription;
    // A past-due Stripe agreement shows as Free but can still bill (the server would answer has_plan).
    if (response.paymentIssue != null && sub.stripeSubscriptionId != null) return false;
    if (buysThroughPlay && sub.plan.isPaid) return false;
    return !(sub.plan.isPaid && sub.status == SubscriptionStatus.active);
  }

  /// The backend maps both Stripe active and trialing to active. Stripe itself
  /// rechecks eligibility on redemption; this snapshot never grants a benefit.
  bool get canRedeemSubscriptionCode {
    final sub = _subscription?.subscription;
    return showSubscriptionUI &&
        sub != null &&
        sub.plan.isPaid &&
        sub.status == SubscriptionStatus.active &&
        !sub.cancelAtPeriodEnd &&
        sub.stripeSubscriptionId?.isNotEmpty == true;
  }

  Future<ApiResult<bool>> redeemUserSubscriptionCode(String code) async {
    if (_isPaymentLoading || !canRedeemSubscriptionCode) {
      return const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400));
    }
    final generation = _sessionGeneration;
    _isPaymentLoading = true;
    notifyListeners();
    try {
      final result = await _redeemCodeRequest(code, canSend: () => generation == _sessionGeneration);
      if (generation != _sessionGeneration) {
        return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
      }
      if (result is ApiSuccess<bool> && result.data) {
        // A pre-application read may be in flight: fresh waits for it, then reads post-application truth.
        await fetchSubscription(fresh: true); // also replaces authoritative allowance cache
        if (generation != _sessionGeneration) {
          return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
        }
      }
      return result;
    } finally {
      if (generation == _sessionGeneration) {
        _isPaymentLoading = false;
        notifyListeners();
      }
    }
  }

  // Payment-related methods
  Future<void> refreshAfterCancelOffer({required bool priceChanged}) async {
    final session = _sessionGeneration;
    await fetchSubscription(fresh: true);
    if (!priceChanged || session != _sessionGeneration) return;

    // Active badges come from the price catalog. Discard any read started before the switch.
    _plansRequest = null;
    _availablePlans = null;
    await loadAvailablePlans();
  }

  Future<void> loadAvailablePlans() async {
    if (isLoadingPlans) return;

    final request = Object();
    _plansRequest = request;
    _error = null;
    notifyListeners();

    try {
      final response = await _availablePlansRequest();
      if (_plansRequest != request) return;
      if (response != null) {
        _availablePlans = response;
      } else {
        _error = 'Failed to load available plans. Please try again later.';
      }
    } catch (e) {
      if (_plansRequest != request) return;
      _error = 'Failed to load available plans. Please try again later.';
      Logger.debug('Error loading available plans: $e');
    } finally {
      if (_plansRequest == request) {
        _plansRequest = null;
        notifyListeners();
      }
    }
  }

  Future<bool> cancelUserSubscription({String? reason, String? reasonDetails}) async {
    if (_isPaymentLoading) return false;

    final generation = _sessionGeneration;
    final canceledId = _subscription?.subscription.stripeSubscriptionId;
    _isPaymentLoading = true;
    _error = null;
    notifyListeners();

    try {
      final success = await cancelSubscription(reason: reason, reasonDetails: reasonDetails);
      if (generation != _sessionGeneration) return false;
      final current = _subscription;
      if (success && current != null && canceledId != null && current.subscription.stripeSubscriptionId == canceledId) {
        _subscriptionMutationGeneration++;
        _subscription = current.withCancellationConfirmed();
        notifyListeners();
      }
      await fetchSubscription(fresh: true);
      if (success) {
        await loadAvailablePlans();
      }
      return success;
    } catch (e) {
      _error = 'Failed to cancel subscription. Please try again later.';
      Logger.debug('Error canceling subscription: $e');
      return false;
    } finally {
      _isPaymentLoading = false;
      notifyListeners();
    }
  }

  Future<Map<String, dynamic>?> upgradeUserSubscription({required String priceId, String? promotionCode}) async {
    if (_isPaymentLoading) return null;

    _isPaymentLoading = true;
    _error = null;
    notifyListeners();

    try {
      final result = await upgradeSubscription(priceId: priceId, promotionCode: promotionCode);
      if (result != null && result['error'] != true) {
        await fetchSubscription(fresh: true);
        await loadAvailablePlans();
      }
      return result;
    } catch (e) {
      _error = 'Failed to upgrade subscription. Please try again later.';
      Logger.debug('Error upgrading subscription: $e');
      return null;
    } finally {
      _isPaymentLoading = false;
      notifyListeners();
    }
  }

  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    bool superwallPaywall = false,
  }) async {
    if (_isPaymentLoading) {
      CheckoutFailure(CheckoutFailureCode.busy, superwall: superwallPaywall).report();
      return null;
    }

    _isPaymentLoading = true;
    _error = null;
    notifyListeners();

    try {
      final sessionData = await createCheckoutSession(
          priceId: priceId,
          promotionCode: promotionCode,
          trialDays: trialDays,
          currency: currency,
          superwallPaywall: superwallPaywall);
      return sessionData;
    } catch (_) {
      _error = 'Failed to create checkout session. Please try again later.';
      CheckoutFailure(CheckoutFailureCode.unexpected, superwall: superwallPaywall).report();
      return null;
    } finally {
      _isPaymentLoading = false;
      notifyListeners();
    }
  }

  Future<Map<String, String>?> openCustomerPortal() async {
    if (_isPaymentLoading) return null;

    final session = _sessionGeneration;
    _isPaymentLoading = true;
    notifyListeners();

    try {
      final sessionData = await _portalRequest();
      return session == _sessionGeneration ? sessionData : null;
    } catch (e) {
      // Portal failures have their own retry. Keep usage errors and session URLs out of it.
      Logger.debug('Error opening customer portal: ${e.runtimeType}');
      return null;
    } finally {
      if (session == _sessionGeneration) {
        _isPaymentLoading = false;
        notifyListeners();
      }
    }
  }
}
