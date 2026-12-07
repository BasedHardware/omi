import 'dart:async';

import 'package:flutter/material.dart';

import 'package:intl/intl.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/settings/widgets/plans/contextual_plans.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Contract v5 §5 (David 2026-12-01): cloud-held audio is processed free once its capture month has
/// closed, that is from the 1st of the next UTC month, when the monthly minutes renew.
DateTime heldFreeProcessingDate(DateTime capturedAt) {
  final utc = capturedAt.toUtc();
  return DateTime.utc(utc.year, utc.month + 1);
}

/// "Jan 1": the UTC calendar day of [date], in [localeName].
String heldFreeDateLabel(String localeName, DateTime date) => DateFormat.MMMd(localeName).format(date.toUtc());

/// Whether audio captured at [capturedAt] already waits in the free idle lane at [now].
bool heldFreeProcessingStarted(DateTime capturedAt, DateTime now) =>
    !now.toUtc().isBefore(heldFreeProcessingDate(capturedAt));

/// One-line status for a held recording captured at [capturedAt]: "Processes free after Jan 1", or
/// "Processing" once its month has closed and the idle lane can take it.
String heldRecordingStatus(AppLocalizations l, String localeName, DateTime capturedAt, DateTime now) =>
    heldFreeProcessingStarted(capturedAt, now)
        ? l.cloudHeldAudioProcessing
        : l.heldProcessesFreeAfter(heldFreeDateLabel(localeName, heldFreeProcessingDate(capturedAt)));

/// Same eligibility as the on-device overflow offer: this phone can run the engine.
bool heldAudioPhoneEligible(OnDeviceTranscriptionController controller) {
  if (!controller.storefrontActive || !controller.model.engineResolved || controller.model.detectionFailed) {
    return false;
  }
  return controller.model.status.isSupported;
}

/// Unlock on held audio opens what the free-cap sheet's Upgrade opens: the router's paywall (the
/// trial offer for a reader who can still get one), else the plans sheet for this usage entry.
void openHeldAudioPlans(BuildContext context) => unawaited(_openHeldAudioPlans(context));

/// True while a tap waits for the plan read: a second tap then must not open a second paywall.
bool _heldAudioPlanWait = false;

Future<void> _openHeldAudioPlans(BuildContext context) async {
  if (_heldAudioPlanWait) return;
  // Held as the one paywall on its way from the tap until it appears: the cap offer this row queues
  // waits on the same plan read and stands down instead of opening a second paywall.
  await PaywallPacing.present(() async {
    final usage = context.read<UsageProvider>();
    // Right after app start the plan may not be read yet, and the router offers the trial only to a
    // reader it knows is eligible. Join that read briefly; without it the plans sheet opens as before.
    if (usage.subscription == null) {
      _heldAudioPlanWait = true;
      try {
        await usage.fetchSubscription().timeout(const Duration(seconds: 3), onTimeout: () {});
      } finally {
        _heldAudioPlanWait = false;
      }
      if (!context.mounted || ModalRoute.of(context)?.isCurrent == false) return;
    }
    if (await PaywallRouter.openVariant(context, source: 'held_audio')) return;
    if (!context.mounted) return;
    await openContextualPlans(context, source: 'held_audio', trigger: 'usage_budget');
  });
}

/// The current Basic limit is useful for the Upgrade action on a confirmed hold.
/// A recording stays held until its own admission changes, even when the plan has minutes again.
int? heldRecordingUpgradeLimitMinutes(ServerConversation conversation, UsageProvider? usage) {
  if (!conversation.isTranscriptionAllowanceHeld || usage == null || !usage.showSubscriptionUI) return null;
  final subscription = usage.subscription;
  if (subscription == null || subscription.subscription.plan != PlanType.basic) return null;
  final limitMinutes = (subscription.transcriptionSecondsLimit / 60).round();
  final allowance = subscription.transcriptionAllowance;
  if (limitMinutes <= 0 || allowance == null || allowance.isManaged || allowance.reason != 'plan_allowance_exhausted') {
    return null;
  }
  return limitMinutes;
}

/// Recordings still waiting for a plan or an allowance, as locked rows. A running release shows none.
List<HeldAudioRecording> lockedHeldRecordings(HeldAudioSummary? held, ProcessingBacklog? backlog) {
  if (held == null || held.seconds <= 0 || backlog?.isProcessing == true) return const [];
  return held.recordings;
}

/// Waiting recordings the server counted but did not list, under the same gate as
/// [lockedHeldRecordings]: a running release shows none of them either.
int lockedHeldMore(HeldAudioSummary? held, ProcessingBacklog? backlog) {
  if (held == null || held.seconds <= 0 || backlog?.isProcessing == true) return 0;
  final more = held.count - held.recordings.length;
  return more > 0 ? more : 0;
}

class HeldRecordingLockedRow extends StatelessWidget {
  const HeldRecordingLockedRow({super.key, required this.recording, this.more = 0, this.onPressed});

  final HeldAudioRecording recording;

  /// Waiting recordings the server did not list; shown under the last row.
  final int more;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final started = DateTime.fromMillisecondsSinceEpoch(recording.startedAt * 1000);
    return Padding(
      padding: const EdgeInsets.only(top: 8, left: 16, right: 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Material(
            color: OmiColors.surface1,
            borderRadius: OmiRadius.lgAll,
            child: InkWell(
              key: Key('held_recording_locked_${recording.id}'),
              borderRadius: OmiRadius.lgAll,
              onTap: onPressed ?? () => openHeldAudioPlans(context),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
                child: Row(
                  children: [
                    Icon(Icons.lock_outline, size: 20, color: OmiColors.textPrimary),
                    const SizedBox(width: OmiSpacing.sm),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(l10n.heldAudioRecordingTitle(OmiDateFormat.of(context).timestamp(started)),
                              style: OmiType.body),
                          const SizedBox(height: 2),
                          Text('${OmiDuration.compact(recording.seconds, l10n)} · ${l10n.saved}',
                              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                        ],
                      ),
                    ),
                    const SizedBox(width: OmiSpacing.sm),
                    OmiButton(
                      key: Key('held_recording_unlock_${recording.id}'),
                      label: l10n.unlock,
                      size: OmiButtonSize.compact,
                      onPressed: onPressed ?? () => openHeldAudioPlans(context),
                    ),
                  ],
                ),
              ),
            ),
          ),
          if (more > 0)
            Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.xs, left: OmiSpacing.xxs),
              child: Text(l10n.heldAudioAndMore(more),
                  key: const Key('held_audio_more'), style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
            ),
        ],
      ),
    );
  }
}

/// The one held-audio control left on Plan & Usage: a paid owner on a phone that can run the engine.
class SaveLiveHoursRow extends StatelessWidget {
  const SaveLiveHoursRow({super.key, this.controller, this.paid, this.onChanged});

  final OnDeviceTranscriptionController? controller;
  final bool? paid;
  final ValueChanged<bool>? onChanged;

  @override
  Widget build(BuildContext context) {
    final resolved = controller ?? OnDeviceTranscriptionController.instance;
    return ListenableBuilder(
      listenable: resolved,
      builder: (context, _) {
        final paidPlan =
            paid ?? context.select<UsageProvider, bool>((p) => p.subscription?.subscription.plan.isPaid ?? false);
        if (!paidPlan || !heldAudioPhoneEligible(resolved)) return const SizedBox.shrink();
        final l10n = context.l10n;
        return Padding(
          padding: const EdgeInsets.only(top: OmiSpacing.sm),
          child: OmiSettingsGroup(
            children: [
              OmiSettingsRow.toggle(
                key: const Key('held_audio_usage_toggle'),
                title: l10n.onDeviceSaveLiveHours,
                subtitle: l10n.onDeviceSaveLiveHoursSubtitle,
                value: resolved.settings.saveLiveHours,
                onChanged: onChanged ??
                    (value) => unawaited(resolved.updateSettings(resolved.settings.copyWith(saveLiveHours: value))),
              ),
            ],
          ),
        );
      },
    );
  }
}
