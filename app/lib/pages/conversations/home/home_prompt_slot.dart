// Home shows one prompt. After payment (a declined charge, then the confirmation of an automatic
// move to monthly) and recordings at risk on this phone come the end of a new Omi's cloud week, the
// plan choice of a free account out of cloud minutes, voice setup, the device guide, the new-owner offer, free minutes, a locked row in
// Today and Review. Connect an Agent and the quiet-payer row fill an empty slot, after the
// switch-to-yearly row on its days. The pendant reconnect reminder takes only an unused slot.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/services/notifications/audio_cleanup_notice.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_setup_reminder.dart';
import 'package:omi/pages/conversations/home/home_row_render_observer.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/widgets/yearly_switch.dart';
import 'package:omi/pages/voice_profile/voice_profile_page.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/pages/capture/widgets/widgets.dart';
import 'package:omi/pages/home/widgets/cloud_window_ending_row.dart';
import 'package:omi/pages/home/widgets/free_minutes_row.dart';
import 'package:omi/pages/home/widgets/home_discovery_prompts.dart';
import 'package:omi/pages/home/widgets/monthly_move_row.dart';
import 'package:omi/pages/home/widgets/new_owner_offer_row.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/pages/home/widgets/pendant_reconnect_nudge_row.dart';
import 'package:omi/pages/home/widgets/phone_only_alert.dart';
import 'package:omi/pages/home/widgets/plan_choice_row.dart';
import 'package:omi/pages/home/widgets/quiet_payer_row.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/review/widgets/review_entry_card.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/review_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/retention_tuning.dart';

/// What can ask for the reader's attention in Today, most important first.
/// [lockedRow] leaves the slot empty: the locked row in Today's list is the prompt.
enum HomePrompt {
  payment,
  monthlyMove,
  phoneOnly,
  cloudWindowEnding,
  planChoice,
  voiceProfile,
  deviceGuide,
  newOwnerOffer,
  freeMinutes,
  lockedRow,
  review,
}

/// The prompts a tuning payload may reorder (`home_prompt_order`), by payload id, in shipped order.
/// The ones before them in [homePrompt] are about money or audio that can be lost and stay fixed.
const homePromptIds = {
  'voice_profile': HomePrompt.voiceProfile,
  'device_guide': HomePrompt.deviceGuide,
  'new_owner_offer': HomePrompt.newOwnerOffer,
  'free_minutes': HomePrompt.freeMinutes,
  'locked_row': HomePrompt.lockedRow,
  'review': HomePrompt.review,
};

/// The one prompt Home shows, or null. Pure, so the order is tested without widgets.
/// [order] names reorderable prompts ([homePromptIds]) to try first, in that order; the ones it
/// leaves out follow in shipped order, so no prompt is ever dropped.
HomePrompt? homePrompt({
  required bool paymentIssue,
  bool monthlyMove = false,
  bool phoneOnlyAlert = false,
  bool cloudWindowEnding = false,
  bool planChoice = false,
  bool planChoiceFirst = false,
  required bool voiceProfileMissing,
  bool deviceGuideDue = false,
  bool freeMinutesWarning = false,
  bool newOwnerReminder = false,
  bool lockedToday = false,
  required bool reviewWaiting,
  List<String> order = const [],
}) {
  // A trial whose first charge was declined never started a plan: how to continue (Omi Pro, where
  // Upgrade leads to the card, or this phone) is asked before the card row, which follows the answer.
  if (planChoice && planChoiceFirst) return HomePrompt.planChoice;
  if (paymentIssue) return HomePrompt.payment;
  // The server charged a new price by itself: said once, before anything else asks for attention.
  if (monthlyMove) return HomePrompt.monthlyMove;
  // Audio that exists only on this phone and is at risk (a failed send, near the 60-day limit, or a
  // full phone pausing recording): it can be lost, so it goes before every other prompt.
  if (phoneOnlyAlert) return HomePrompt.phoneOnly;
  // The new Omi's week of cloud transcription ends within a day: dated, and gone when it ends.
  if (cloudWindowEnding) return HomePrompt.cloudWindowEnding;
  // Out of cloud minutes with nothing chosen: it decides whether recordings become conversations.
  if (planChoice) return HomePrompt.planChoice;
  final waiting = {
    HomePrompt.voiceProfile: voiceProfileMissing,
    HomePrompt.deviceGuide: deviceGuideDue,
    // A dated, one-time price at the moment it matters (minutes used up, or its last day).
    HomePrompt.newOwnerOffer: newOwnerReminder,
    // Dated and answered with one tap, so it goes before Review's standing queue.
    HomePrompt.freeMinutes: freeMinutesWarning,
    // Recordings over the limit today: their Unlock row comes first under Today, nothing above it.
    HomePrompt.lockedRow: lockedToday,
    HomePrompt.review: reviewWaiting,
  };
  for (final id in order) {
    final prompt = homePromptIds[id];
    if (prompt != null && waiting[prompt] == true) return prompt;
  }
  for (final prompt in homePromptIds.values) {
    if (waiting[prompt] == true) return prompt;
  }
  return null;
}

/// One slot in Today holding at most one prompt, chosen by [homePrompt]. The others wait
/// their turn instead of stacking. With none of them, the slot holds [YearlySwitchHomeRow] on the few
/// days it shows (see `YearlySwitchHomeCadence`), otherwise [HomeDiscoveryPrompts]
/// and, when none apply, [QuietPayerRow], which shows
/// only for a paying monthly reader (and, behind its test, half of the other owners) whose Omi is
/// offline and has recorded nothing for 5 days (it
/// reads the plan asynchronously, so it cannot be one of the pure answers; voice profile needs a
/// connected Omi, so it never competes with it). Review questions are still fetched while another prompt shows,
/// so they appear as soon as the slot frees up.
class HomePromptSlot extends StatefulWidget {
  const HomePromptSlot({super.key, this.openFreeMinutesPlans, this.lockedToday = false});

  /// What the free-minutes row's Upgrade opens; tests swap in a fake. Defaults to the paywall.
  final Future<void> Function(BuildContext context)? openFreeMinutesPlans;

  /// Today lists a locked row (recordings over the plan's limit).
  final bool lockedToday;

  @override
  State<HomePromptSlot> createState() => _HomePromptSlotState();
}

class _HomePromptSlotState extends State<HomePromptSlot> with WidgetsBindingObserver {
  /// The Review prompt hides when nothing is waiting, so it cannot be the only way new questions
  /// arrive: coming back to the app looks again, at most this often.
  static const _resumeRefreshInterval = Duration(minutes: 5);
  DateTime _lastLoad = DateTime.now();

  // Discovery moves its fallback when the Home tab goes offstage. Keep the
  // same presentation across that move without spending a second impression.
  final _reconnectKey = GlobalKey();

  /// Fires when the usage month of the free-minutes row ends: its numbers are last month's then.
  HomeSetupReminder? _setup;
  bool _wasBackgrounded = false;
  Timer? _monthEnd;
  DateTime? _monthEndAt;
  Timer? _windowEnd;
  DateTime? _windowEndAt;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    PaywallPacing.shown.addListener(_onPaywallShown);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      // The new-owner price comes back on Home only while its window is open.
      unawaited(context.read<UsageProvider?>()?.loadNewOwnerOffer());
      final review = context.read<ReviewProvider?>();
      review?.reportReleaseChannel();
      if (review != null && review.availability == ReviewAvailability.unknown) review.load();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused) _wasBackgrounded = true;
    if (state != AppLifecycleState.resumed || !mounted) return;
    if (_wasBackgrounded) _setup?.endPresentation();
    _wasBackgrounded = false;
    // The month may have ended while the app was away (no timer runs then): look again.
    setState(() {});
    unawaited(context.read<UsageProvider?>()?.loadNewOwnerOffer());
    if (DateTime.now().difference(_lastLoad) < _resumeRefreshInterval) return;
    final review = context.read<ReviewProvider?>();
    if (review == null || review.availability == ReviewAvailability.off) return;
    _lastLoad = DateTime.now();
    review.load();
  }

  /// The free-minutes row yields to any paywall: it leaves when one appears. A paywall records
  /// itself while it builds, so the rebuild waits for that frame.
  void _onPaywallShown() {
    if (!mounted) return;
    if (SchedulerBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) setState(() {});
      });
    } else {
      setState(() {});
    }
  }

  /// Retires the free-minutes row when its month ends, then reads the new month once. Until that
  /// read succeeds the row stays away ([FreeMinutesWarning.of] refuses an ended month).
  void _watchMonthEnd(DateTime? resetsAt) {
    if (resetsAt == _monthEndAt) return;
    _monthEnd?.cancel();
    _monthEndAt = resetsAt;
    if (resetsAt == null) return;
    final wait = resetsAt.difference(clock.now());
    _monthEnd = Timer(wait.isNegative ? Duration.zero : wait, () {
      if (!mounted) return;
      _monthEndAt = null;
      setState(() {});
      // A moment later, so the server is in the new month too.
      _monthEnd = Timer(const Duration(seconds: 2), () {
        if (mounted) unawaited(context.read<UsageProvider?>()?.fetchSubscription(fresh: true));
      });
    });
  }

  /// Retires the cloud-window row the moment its window ends.
  void _watchWindowEnd(DateTime? endsAt) {
    if (endsAt == _windowEndAt) return;
    _windowEnd?.cancel();
    _windowEndAt = endsAt;
    if (endsAt == null) return;
    _windowEnd = Timer(endsAt.difference(clock.now()), () {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _monthEnd?.cancel();
    _windowEnd?.cancel();
    PaywallPacing.shown.removeListener(_onPaywallShown);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // The phone-only card also follows the capture monitor, on-device transcription and its snooze.
    return ListenableBuilder(
        listenable: Listenable.merge([phoneOnlyAlertListenable, AudioCleanupNotice.instance.pending]),
        builder: (context, _) => _buildSlot(context));
  }

  Widget _buildSlot(BuildContext context) {
    final phoneOnly = currentPhoneOnlyAlert(context);
    final payment = context
        .select<UsageProvider?, bool>((u) => u?.showSubscriptionUI == true && u?.subscription?.paymentIssue != null);
    // A firmware update is not a Home prompt (David, 2026-12-06): it is a Settings row and the gear's dot.
    final (deviceReady, tutorialReady) = context.select<DeviceProvider?, (bool, bool)>((d) => (
          d != null && d.pairedDevice != null && d.isConnected && d.pairedDevice?.firmwareRevision != '1.0.2',
          d?.pairedDevice != null && d!.isConnected && d.supportsInteractiveTutorial,
        ));
    final uid = SharedPreferencesUtil().uid;
    if (_setup?.uid != uid) _setup = uid.isEmpty ? null : HomeSetupReminder(uid);
    // Never on a build that sells through Google Play: the confirmation names a price.
    final moved = context.select<UsageProvider?, MonthlyMove?>(
        (u) => u?.showSubscriptionUI == true && u?.buysThroughPlay != true ? u?.subscription?.monthlyMove : null);
    final setup = _setup;
    final voice = context.select<HomeProvider?, bool?>((h) {
      if (!deviceReady || h == null || h.isLoading || !h.speakerProfileKnown) return null;
      return h.hasSpeakerProfile;
    });
    final answered = setup?.voiceAnswered ?? false;
    final voiceMissing = deviceReady && voice == false && !answered;
    final trial = context
        .select<UsageProvider?, DateTime?>((u) => u?.subscription?.subscription.homeGuideTrialStartedAtOn(clock.now()));
    final guide = tutorialReady && (answered || voice == true) ? setup?.guideFor(clock.now(), trial) : null;
    final review = context.select<ReviewProvider?, bool>((r) => r != null && r.isOn && r.items.isNotEmpty);
    final minutes = context.select<UsageProvider?, FreeMinutesWarning?>(FreeMinutesWarning.of);
    final newOwner = context.select<UsageProvider?, NewOwnerReminder?>(newOwnerReminderOf);
    final choice = context.select<UsageProvider?, PlanChoice?>(PlanChoice.of);
    final cloudWindow = context.select<UsageProvider?, CloudWindowEnding?>(CloudWindowEnding.of);
    _watchMonthEnd(minutes?.expiresAt);
    _watchWindowEnd(cloudWindow?.endsAt);
    // Coming back from another page rebuilds the slot, so a setting changed there (Custom STT, the
    // phone choice) is read again.
    final onTop = ModalRoute.of(context)?.isCurrent ?? true;
    final ownsOmi = minutes != null &&
        context.select<ConversationProvider?, bool>((c) => FreeMinutesWarning.ownsOmi(c?.conversations));
    final homeActive = context.select<HomeProvider?, bool>((h) => h == null || h.selectedIndex == HomeProvider.homeTab);
    final prompt = homePrompt(
      paymentIssue: payment,
      monthlyMove: monthlyMoveDue(moved, uid),
      phoneOnlyAlert: phoneOnly != null,
      cloudWindowEnding: cloudWindow != null,
      planChoice: choice != null,
      planChoiceFirst: choice != null && choice.kind == PlanChoiceKind.choose && choice.trialChargeDeclined,
      voiceProfileMissing: voiceMissing,
      deviceGuideDue: guide != null,
      freeMinutesWarning: minutes != null && minutes.due(ownsOmi: ownsOmi),
      newOwnerReminder: newOwner != null,
      lockedToday: widget.lockedToday,
      reviewWaiting: review,
      order: RetentionList.homePromptOrder.value,
    );
    void answerVoice() {
      if (!mounted || setup == null || SharedPreferencesUtil().uid != setup.uid) return;
      setState(setup.answerVoice);
    }

    void answerGuide() {
      if (!mounted || setup == null || guide == null || SharedPreferencesUtil().uid != setup.uid) return;
      setState(() => setup.answerGuide(guide));
    }

    final notice = AudioCleanupNotice.instance;
    if (notice.pending.value == uid &&
        uid.isNotEmpty &&
        prompt != HomePrompt.payment &&
        prompt != HomePrompt.monthlyMove &&
        prompt != HomePrompt.phoneOnly) {
      return HomeRowRenderObserver(
        shouldObserve: () => homeActive && onTop,
        onComposited: () => WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted &&
              (ModalRoute.of(context)?.isCurrent ?? true) &&
              (context.read<HomeProvider?>()?.selectedIndex ?? HomeProvider.homeTab) == HomeProvider.homeTab) {
            unawaited(notice.painted(uid));
          }
        }),
        child: HomeRowShell(
          key: const ValueKey('home-audio-cleanup'),
          title: context.l10n.autoRemoveSyncedCopiesTitle,
          titleMaxLines: 3,
          subtitle: context.l10n.audioCleanupTomorrow,
          subtitleMaxLines: 12,
          trailing: HomeRowShell.chevron(),
          onTap: () => openSettingsDestination(context, SettingsDestination.offlineSync),
        ),
      );
    }
    return switch (prompt) {
      HomePrompt.payment => const PaymentIssueRow(),
      HomePrompt.monthlyMove => MonthlyMoveRow(move: moved!, onAnswered: () => setState(() {})),
      HomePrompt.phoneOnly => PhoneOnlyAlertCard(alert: phoneOnly!),
      HomePrompt.cloudWindowEnding => CloudWindowEndingRow(window: cloudWindow!),
      HomePrompt.planChoice => PlanChoiceRow(choice: choice!, onAnswered: () => setState(() {})),
      HomePrompt.voiceProfile => HomePromptCardRow(
          key: const ValueKey('home-voice-setup'),
          label: context.l10n.teachOmiYourVoice,
          icon: Icons.multitrack_audio,
          badge: true,
          onDismiss: setup == null ? null : answerVoice,
          onTap: () async {
            PlatformManager.instance.analytics.pageOpened('Speech Profile Memories');
            if (await openVoiceProfile(context, entry: VoiceProfileEntry.home) != null) answerVoice();
          },
        ),
      HomePrompt.deviceGuide => HomeRowRenderObserver(
          shouldObserve: () => homeActive && onTop && !setup!.isShowing(guide!, clock.now()),
          onComposited: () => WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted && identical(setup, _setup) && (ModalRoute.of(context)?.isCurrent ?? true)) {
              setup!.shown(guide!, clock.now());
            }
          }),
          child: HomePromptCardRow(
            key: const ValueKey('home-device-guide'),
            label: context.l10n.deviceTutorial,
            icon: Icons.school_outlined,
            onDismiss: answerGuide,
            onTap: () {
              answerGuide();
              routeToPage(context, const InteractiveDeviceOnboardingWrapper(allowExit: true, source: 'home'),
                  fullWindow: true);
            },
          ),
        ),
      HomePrompt.newOwnerOffer => NewOwnerOfferRow(
          reminder: newOwner!,
          offer: context.read<UsageProvider>().newOwnerOffer!,
          freeMinutes: freeMinutesOf(context),
          onAnswered: () => setState(() {}),
        ),
      HomePrompt.freeMinutes => FreeMinutesRow(
          warning: minutes!,
          homeActive: homeActive,
          onAnswered: () => setState(() {}),
          openPlans: widget.openFreeMinutesPlans,
        ),
      HomePrompt.lockedRow => const SizedBox.shrink(),
      HomePrompt.review => const ReviewEntryCard(),
      null => YearlySwitchHomeRow(
          fallback: HomeDiscoveryPrompts(
            fallback: QuietPayerRow(fallback: HomePendantReconnectNudge(key: _reconnectKey, homeSelected: homeActive)),
          ),
        ),
    };
  }
}
