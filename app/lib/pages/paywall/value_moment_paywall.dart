import 'dart:async';

import 'package:flutter/foundation.dart' show defaultTargetPlatform;
import 'package:flutter/widgets.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/home_prompt_gate.dart' show kPromptBlockingCallStates;
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/app_review_service.dart';
import 'package:omi/services/experiments/server_experiments.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

/// A moment a free Omi owner has just felt what the paid plan keeps.
enum PaywallMoment {
  /// Back from reading the summary of their own conversation.
  ahaFirstSummary('aha_first_summary', Duration(milliseconds: 400)),

  /// The free allowance locked a conversation they can see in their list.
  freeCap('free_cap', Duration(milliseconds: 1200));

  const PaywallMoment(this.source, this.beat);

  /// The paywall `source` analytics see.
  final String source;

  /// How long the screen settles before the offer slides up.
  final Duration beat;
}

/// A feature a free reader reached for, where Omi Pro is shown before (or, for the ones with a [beat],
/// just after) the feature does exactly what it does today. Nothing here is locked by it.
enum ProMoment {
  speakerNaming('speaker_naming', beat: _settle),

  /// The plan has no call left (free accounts have none at all): offered on every tap, not once.
  phoneCalls('phone_calls'),
  summaryTemplate('summary_template'),
  regenerateSummary('regenerate_summary'),
  export('export'),
  chatAttachment('chat_attachment'),
  taskIntegration('task_integration'),
  calendar('calendar'),
  dailyRecap('daily_recap', beat: _settle),
  transcriptTab('transcript_tab', beat: _settle);

  const ProMoment(this.source, {this.beat = Duration.zero});

  static const _settle = Duration(milliseconds: 400);

  /// The paywall `source` that analytics and Superwall see.
  final String source;

  /// How long the screen settles after the reader left something, before the offer opens.
  final Duration beat;
}

/// Offers the paywall at a [PaywallMoment]: once per moment per account, never within
/// [PaywallPacing.window] of any other paywall, only to a free reader who owns an Omi, and never
/// with the subscription UI hidden. The first-summary offer is a trial offer, so only a
/// trial-eligible reader gets it; at the cap anyone else gets the plans sheet. The live
/// `paywall-variant` arm still owns the design: the offer opens through [PaywallRouter], and the
/// plans sheet is what the router's openers fall back to.
abstract final class ValueMomentPaywall {
  /// How long a summary stays on screen before leaving it counts as having read it.
  static const summaryDwell = Duration(seconds: 3);

  /// Queues the offer for [moment] about [conversation]. Returns true when it was queued. The
  /// moment is spent only when an offer actually opens, so a paced or not-yet-eligible reader gets
  /// it at the next such moment. With [usage], a reader known not to qualify queues nothing.
  /// [queue], [open] and [reviewRequested] replace the app queue, the paywall and the store-review
  /// latch in tests.
  static bool offer(
    PaywallMoment moment, {
    required ServerConversation conversation,
    UsageProvider? usage,
    PromptQueue? queue,
    Future<void> Function(BuildContext context, String source)? open,
    bool Function()? reviewRequested,
  }) {
    if (_spent(moment) || _paced(moment) || !ownsOmi(conversation)) return false;
    if (_yieldsToHomeOffer(moment)) return false;
    if (moment == PaywallMoment.ahaFirstSummary && !_summarized(conversation)) return false;
    if (usage != null && !mayOffer(usage, moment)) return false;
    // At the cloud cap the free plan's own sheet (upgrade first, this phone second) is the offer.
    if (moment == PaywallMoment.freeCap && usage != null && FreemiumSwitchHandler.freeCapEligible(usage)) return false;
    return (queue ?? PromptQueue.instance).enqueue(
      'value-moment-${moment.source}',
      PromptPriority.low,
      show: (context) => _show(
        context,
        moment,
        open ?? _open,
        reviewRequested ?? () => AppReviewService().requestedThisSession,
      ),
    );
  }

  /// Paired an Omi on this phone, or [conversation] was captured by one.
  static bool ownsOmi(ServerConversation conversation) => pairedOmi() || capturedByOmi(conversation);

  /// An Omi is saved on this phone.
  static bool pairedOmi() {
    final device = SharedPreferencesUtil().btDevice;
    return device.id.isNotEmpty && device.type.analyticsVendor == 'omi';
  }

  /// [conversation] came from an Omi, whichever phone it was paired to.
  static bool capturedByOmi(ServerConversation conversation) => switch (conversation.source) {
        ConversationSource.omi ||
        ConversationSource.friend ||
        ConversationSource.openglass ||
        ConversationSource.sdcard =>
          true,
        _ => false,
      };

  /// One offer a session: after Home's free-minutes row was seen, an automatic offer waits. The
  /// offer at the cap is not held back.
  static bool _yieldsToHomeOffer(PaywallMoment moment) =>
      moment != PaywallMoment.freeCap && PaywallPacing.homeOfferSeen;

  /// Another paywall was too recent for [moment]. In the experiment the onboarding paywall alone does
  /// not end the first-summary offer here, so both arms reach the point where it would open.
  static bool _paced(PaywallMoment moment) =>
      PaywallPacing.shownRecently() &&
      !(moment == PaywallMoment.ahaFirstSummary &&
          PaywallPacing.onlyOnboardingShownRecently() &&
          FirstSummaryTest._arm != null);

  static bool _summarized(ServerConversation conversation) =>
      conversation.status == ConversationStatus.completed &&
      !conversation.isLocked &&
      !conversation.discarded &&
      !conversation.deleted;

  /// The server-assigned experiment that turns Pro moments on (`product/experiments/pro-moments.md`).
  static const enabledFlag = 'pro-moments';

  /// No Pro moment within this of any other paywall, so there is at most one a day.
  static const proMomentGap = Duration(hours: 24);

  /// At most this many Pro moments in [proMomentSpan]. The phone-call limit is outside both.
  static const proMomentCap = 4;
  static const proMomentSpan = Duration(days: 30);

  static ProMoment? _proMomentInHand;

  /// Shows Omi Pro at [moment] when this account may see it, and completes when the reader is back
  /// and their action should go on: at once for everyone else, and after any error or slow answer.
  /// False only for a second tap while the first one's paywall is still on its way.
  /// With [liveScreen] (the live transcript) even background wear holds the offer back.
  static Future<bool> proMoment(BuildContext context, ProMoment moment, {bool liveScreen = false}) async {
    if (_proMomentInHand == moment) return false;
    if (_proMomentInHand != null || !mayShowPro(context, moment, liveScreen: liveScreen)) return true;
    _proMomentInHand = moment;
    try {
      final navigator = Navigator.of(context);
      if (moment.beat > Duration.zero) await Future<void>.delayed(Duration.zero);
      final screen = _topRoute(navigator);
      if (moment.beat > Duration.zero) await Future<void>.delayed(moment.beat);
      bool stillAllowed() =>
          context.mounted &&
          navigator.mounted &&
          identical(_topRoute(navigator), screen) &&
          mayShowPro(context, moment, liveScreen: liveScreen);
      if (!context.mounted || !stillAllowed()) return true;
      final capture = context.read<CaptureProvider?>();
      await PaywallRouter.openProMoment(
        context,
        source: moment.source,
        stillAllowed: stillAllowed,
        hasOmi: pairedOmi(),
        omiRecording: () => capture?.recordingState == RecordingState.deviceRecord,
        onShown: () => _proMomentShown(moment),
      );
    } catch (error) {
      // omi-ux-allow: silent-catch -- the reader asked for their action, which goes on; the failure is counted
      Logger.warning('Pro moment ${moment.source} skipped: $error');
      recordFallback(const ProMomentFallbackEvent());
    } finally {
      _proMomentInHand = null;
    }
    return true;
  }

  /// Whether [moment] would open a paywall for this account right now. Every unknown answer is no.
  static bool mayShowPro(BuildContext context, ProMoment moment, {bool liveScreen = false}) {
    final prefs = SharedPreferencesUtil();
    if (ServerExperiments.instance.arm(enabledFlag, fallback: 'control', known: const {'control', 'test'}) != 'test') {
      return false;
    }
    if (prefs.uid.isEmpty || !prefs.onboardingCompleted) return false;
    final usage = context.read<UsageProvider?>();
    final subscription = usage?.subscription;
    if (usage == null || subscription == null || !usage.showSubscriptionUI || usage.billingProviderUnknown) {
      return false;
    }
    if (subscription.subscription.plan != PlanType.basic ||
        subscription.subscription.prepaid ||
        !subscription.trialEligible) {
      return false;
    }
    if (_recording(context, liveScreen: liveScreen) || _deleting(context)) return false;
    // A store review asked for while they read is never stacked with a paywall.
    if (moment.beat > Duration.zero && AppReviewService().requestedThisSession) return false;
    if (moment == ProMoment.phoneCalls) return !PaywallPacing.shownRecently(within: Duration.zero);
    if (PaywallPacing.shownRecently(within: proMomentGap)) return false;
    final since = DateTime.now().subtract(proMomentSpan).millisecondsSinceEpoch;
    final shown = _proMomentsShown();
    return !shown.any((entry) => entry.source == moment.source) &&
        shown.where((entry) => entry.at >= since).length < proMomentCap;
  }

  /// Counts a "Regenerate" and returns whether this account had regenerated a summary before.
  static bool regeneratedBefore() {
    final key = 'summaryRegenerated:${SharedPreferencesUtil().uid}';
    if (SharedPreferencesUtil().getBool(key)) return true;
    unawaited(SharedPreferencesUtil().saveBool(key, true));
    return false;
  }

  /// The payload field of the arm with the platforms (`ios`, `android`) where an Omi worn in the
  /// background does not hold an offer back. Absent: it does.
  static const backgroundWearField = 'allow_background_wear';

  /// Something records, is paused or is unknown, a call is on, or a pendant update is installing.
  /// Only an Omi worn in the background does not count, where the server allows that platform.
  static bool _recording(BuildContext context, {required bool liveScreen}) {
    final capture = context.read<CaptureProvider?>();
    final device = context.read<DeviceProvider?>();
    if (capture == null || device == null) return true;
    if (PromptQueue.instance.blocked() ||
        device.isFirmwareUpdateInProgress ||
        capture.isCallActive ||
        kPromptBlockingCallStates.contains(PhoneCallProvider.callStateListenable.value)) {
      return true;
    }
    final idle = capture.liveCaptureSource == null &&
        !capture.isPendantBatchRecording &&
        const {RecordingState.stop, RecordingState.error}.contains(capture.recordingState);
    return !idle && (liveScreen || !_wornInBackground(capture) || !_backgroundWearAllowed);
  }

  /// A pendant that records because it is worn. Not one its wearer resumed, paused or starts with a
  /// double tap, and not a recording kept on the pendant.
  static bool _wornInBackground(CaptureProvider capture) =>
      capture.recordingState == RecordingState.deviceRecord &&
      (capture.liveCaptureSource == ConversationSource.omi.name ||
          capture.liveCaptureSource == ConversationSource.friend.name) &&
      !capture.isPendantBatchRecording &&
      !capture.isPaused &&
      !capture.pendantResumedByHand &&
      !SharedPreferencesUtil().doubleTapPausesMuting;

  static bool get _backgroundWearAllowed =>
      ServerExperiments.instance.value<List<dynamic>>(enabledFlag, backgroundWearField,
          fallback: const []).contains(defaultTargetPlatform.name.toLowerCase());

  /// A deleted conversation, task or memory can still be undone or is on its way to the server.
  static bool _deleting(BuildContext context) =>
      (context.read<ConversationProvider?>()?.hasPendingDeletes ?? false) ||
      (context.read<ActionItemsProvider?>()?.hasStagedDeletes ?? false) ||
      context.read<MemoriesProvider?>()?.lastDeletedMemory != null;

  static Route<dynamic>? _topRoute(NavigatorState navigator) {
    Route<dynamic>? top;
    navigator.popUntil((route) {
      top = route;
      return true;
    });
    return top;
  }

  static String get _proMomentsShownKey => 'proMomentsShown:${SharedPreferencesUtil().uid}';

  /// The Pro moments this account has seen on this phone, as `source:ms`.
  static List<({String source, int at})> _proMomentsShown() => [
        for (final entry in SharedPreferencesUtil().getStringList(_proMomentsShownKey))
          if (entry.split(':') case [final source, final at]) (source: source, at: int.tryParse(at) ?? 0),
      ];

  static void _proMomentShown(ProMoment moment) {
    if (moment == ProMoment.phoneCalls) return;
    final shown = SharedPreferencesUtil().getStringList(_proMomentsShownKey);
    unawaited(SharedPreferencesUtil()
        .saveStringList(_proMomentsShownKey, [...shown, '${moment.source}:${DateTime.now().millisecondsSinceEpoch}']));
  }

  static String _spentKey(PaywallMoment moment) => 'paywallMomentSpent:${moment.source}:${SharedPreferencesUtil().uid}';

  static bool _spent(PaywallMoment moment) => SharedPreferencesUtil().getBool(_spentKey(moment));

  static Future<void> _show(
    BuildContext context,
    PaywallMoment moment,
    Future<void> Function(BuildContext context, String source) open,
    bool Function() reviewRequested,
  ) async {
    await Future<void>.delayed(moment.beat);
    if (!context.mounted) return;
    // Another paywall may have opened while this one waited in the queue. A store-review sheet
    // asked for this session (it fires while a summary is read) is never stacked with a paywall.
    if (_spent(moment) || _paced(moment) || reviewRequested()) return;
    if (_yieldsToHomeOffer(moment)) return;
    final usage = context.read<UsageProvider>();
    if (usage.subscription == null) {
      await usage.fetchSubscription().timeout(const Duration(seconds: 6), onTimeout: () {});
      // A tapped Upgrade (e.g. "Processing paused") may have opened the plans sheet meanwhile.
      if (!context.mounted || _paced(moment)) return;
    }
    if (!eligible(usage, moment)) return;
    // Decided and opened in one step. Everything above may have waited (the beat, the plan read)
    // while Home showed its own offer or another paywall opened, so the checks run again here and
    // nothing is awaited between them and the paywall, which holds the screen from this line until
    // it appears. The moment is spent when it appears, not before.
    if (_spent(moment) || _paced(moment) || reviewRequested() || _yieldsToHomeOffer(moment)) return;
    // Only the onboarding paywall is recent: both arms are counted here, and control still waits.
    if (PaywallPacing.shownRecently() && !FirstSummaryTest._opensNow()) return;
    await PaywallPacing.present(
      () => open(context, moment.source),
      onShown: () => unawaited(SharedPreferencesUtil().saveBool(_spentKey(moment), true)),
    );
  }

  /// The arm's paywall, else the plans sheet (control, or a reader the trial page can't serve).
  static Future<void> _open(BuildContext context, String source) async {
    if (await PaywallRouter.openVariant(context, source: source)) return;
    if (!context.mounted) return;
    await showPlansSheetPrompt(context, source: source);
  }

  /// False only for a reader known not to qualify; an unloaded subscription is checked when the
  /// offer opens.
  static bool mayOffer(UsageProvider usage, PaywallMoment moment) =>
      usage.subscription == null || eligible(usage, moment);

  /// A free reader with the subscription UI on; for the first-summary offer, one who can still
  /// start a trial.
  @visibleForTesting
  static bool eligible(UsageProvider usage, PaywallMoment moment) {
    final subscription = usage.subscription;
    if (!usage.showSubscriptionUI || subscription == null) return false;
    if (subscription.subscription.plan != PlanType.basic) return false;
    return moment == PaywallMoment.freeCap || subscription.trialEligible;
  }
}

/// The server-assigned experiment that lets the first-summary offer open although the onboarding
/// paywall was recent (`product/experiments/aha-after-onboarding.md`).
abstract final class FirstSummaryTest {
  static const enabledFlag = 'aha-after-onboarding';

  /// The account's arm, null outside the experiment.
  static String? get _arm {
    final arm = ServerExperiments.instance.arm(enabledFlag, fallback: '', known: const {'control', 'test'});
    return arm.isEmpty ? null : arm;
  }

  /// Records the account's arm the first time the offer would have opened. True when it opens.
  static bool _opensNow() {
    final arm = _arm;
    if (arm == null) return false;
    final key = 'firstSummaryArmCounted:${SharedPreferencesUtil().uid}';
    if (!SharedPreferencesUtil().getBool(key) &&
        PlatformManager.instance.analytics.experimentReached(
          enabledFlag,
          arm,
          source: PaywallMoment.ahaFirstSummary.source,
        )) {
      unawaited(SharedPreferencesUtil().saveBool(key, true));
    }
    return arm == 'test';
  }
}

/// A Pro moment whose paywall failed, so the tapped action went on without it.
class ProMomentFallbackEvent extends FallbackEvent {
  const ProMomentFallbackEvent();
  @override
  Map<String, String> toFields() => {
        'component': 'other',
        'area': 'other',
        'from': 'pro_moment',
        'to': 'none',
        'reason': 'error',
        'outcome': ApiFallbackOutcome.recovered.name,
      };
}
