// Home's one prompt slot (SCA-5226): at most one card above the list, chosen by a pure order
// (payment, then firmware, then voice profile, then free minutes running out, then Review), so
// prompts never stack on Home. When none of those wants the slot, the quiet-payer row may take it;
// it decides for itself. Pairing a device is offered by the header's Connect pill, not by a prompt
// here.

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/capture/widgets/widgets.dart';
import 'package:omi/pages/home/widgets/free_minutes_row.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/pages/home/widgets/quiet_payer_row.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/review/widgets/review_entry_card.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/review_provider.dart';
import 'package:omi/providers/usage_provider.dart';

/// What can ask for the reader's attention above Home's list, most important first.
enum HomePrompt { payment, firmware, voiceProfile, freeMinutes, review }

/// The one prompt Home shows, or null. Pure, so the order is tested without widgets.
HomePrompt? homePrompt({
  required bool paymentIssue,
  required bool firmwareUpdate,
  required bool voiceProfileMissing,
  bool freeMinutesWarning = false,
  required bool reviewWaiting,
}) {
  if (paymentIssue) return HomePrompt.payment;
  if (firmwareUpdate) return HomePrompt.firmware;
  if (voiceProfileMissing) return HomePrompt.voiceProfile;
  // Dated and answered with one tap, so it goes before Review's standing queue.
  if (freeMinutesWarning) return HomePrompt.freeMinutes;
  if (reviewWaiting) return HomePrompt.review;
  return null;
}

/// One slot above Home's list holding at most one prompt, chosen by [homePrompt]. The others wait
/// their turn instead of stacking. With none of them, the slot holds [QuietPayerRow], which shows
/// only for a paying monthly reader whose Omi is offline and has recorded nothing for 5 days (it
/// reads the plan asynchronously, so it cannot be one of the pure answers; firmware and voice
/// profile need a connected Omi, so they never compete with it). Review questions are still fetched while another prompt shows,
/// so they appear as soon as the slot frees up.
class HomePromptSlot extends StatefulWidget {
  const HomePromptSlot({super.key, this.openFreeMinutesPlans});

  /// What the free-minutes row's Upgrade opens; tests swap in a fake. Defaults to the paywall.
  final Future<void> Function(BuildContext context)? openFreeMinutesPlans;

  @override
  State<HomePromptSlot> createState() => _HomePromptSlotState();
}

class _HomePromptSlotState extends State<HomePromptSlot> with WidgetsBindingObserver {
  /// The Review prompt hides when nothing is waiting, so it cannot be the only way new questions
  /// arrive: coming back to the app looks again, at most this often.
  static const _resumeRefreshInterval = Duration(minutes: 5);
  DateTime _lastLoad = DateTime.now();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    PaywallPacing.shown.addListener(_onPaywallShown);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final review = context.read<ReviewProvider?>();
      review?.reportReleaseChannel();
      if (review != null && review.availability == ReviewAvailability.unknown) review.load();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed || !mounted) return;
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

  @override
  void dispose() {
    PaywallPacing.shown.removeListener(_onPaywallShown);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final payment = context
        .select<UsageProvider?, bool>((u) => u?.showSubscriptionUI == true && u?.subscription?.paymentIssue != null);
    final (firmware, deviceReady) = context.select<DeviceProvider?, (bool, bool)>((d) => (
          d?.havingNewFirmware == true,
          d != null && d.pairedDevice != null && d.isConnected && d.pairedDevice?.firmwareRevision != '1.0.2',
        ));
    final voiceMissing =
        deviceReady && context.select<HomeProvider?, bool>((h) => h != null && !h.isLoading && !h.hasSpeakerProfile);
    final review = context.select<ReviewProvider?, bool>((r) => r != null && r.isOn && r.items.isNotEmpty);
    final minutes = context.select<UsageProvider?, FreeMinutesWarning?>(FreeMinutesWarning.of);
    final prompt = homePrompt(
      paymentIssue: payment,
      firmwareUpdate: firmware,
      voiceProfileMissing: voiceMissing,
      freeMinutesWarning: minutes != null && minutes.due,
      reviewWaiting: review,
    );
    return switch (prompt) {
      HomePrompt.payment => const PaymentIssueRow(),
      HomePrompt.firmware => const UpdateFirmwareCardWidget(),
      HomePrompt.voiceProfile => const SpeechProfileCardWidget(),
      HomePrompt.freeMinutes => FreeMinutesRow(
          warning: minutes!,
          onAnswered: () => setState(() {}),
          openPlans: widget.openFreeMinutesPlans,
        ),
      HomePrompt.review => const ReviewEntryCard(),
      null => const QuietPayerRow(),
    };
  }
}
