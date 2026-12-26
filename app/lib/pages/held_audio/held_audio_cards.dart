import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/held_audio/allowance_block_observation.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/held_audio/phone_transcription_help_sheet.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/sync_confirmation.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Phone-first free tier and held cloud audio (SCA-6157 C, David 2026-12-01).
///
/// Two kinds of audio wait for transcription, and each card says where it is and what the reader
/// can do:
/// - [PhoneKeptAudioCard]: over this month's cloud minutes, kept on the phone; the phone
///   transcribes it for free while charging, or now on a tap. Audio linked to a saved conversation
///   needs Omi Pro: transcribing it here would make a second conversation. Use This Month's Minutes
///   shows only while the free plan still has minutes for uploads.
/// - [UploadsNeedPlanCard]: this phone cannot transcribe and the plan has no cloud transcription.
/// - [CloudHeldAudioCard]: already in the cloud (older apps, or before phone-first shipped). It
///   waits for Process Now (this month's minutes, newest first) or Upgrade. Unclaimed audio
///   expires from the server after 60 days.

/// What the phone's speech engine can do for kept audio right now.
enum PhoneKeptEngineState { ready, transcribing, settingUp, waitingForWifi, unsupported }

PhoneKeptEngineState phoneKeptEngineState(OnDeviceTranscriptionController controller) {
  if (controller.isTranscribing) return PhoneKeptEngineState.transcribing;
  final model = controller.model;
  if (model.detectionFailed || !model.status.isSupported) {
    return model.engineResolved || model.detectionFailed
        ? PhoneKeptEngineState.unsupported
        : PhoneKeptEngineState.settingUp;
  }
  return switch (model.status.phase) {
    OnDeviceModelPhase.installed => PhoneKeptEngineState.ready,
    OnDeviceModelPhase.waitingForWifi => PhoneKeptEngineState.waitingForWifi,
    _ => PhoneKeptEngineState.settingUp,
  };
}

/// A surface-1 card with a title, body lines and a wrap of actions. It is as tall as its content:
/// the column is [MainAxisSize.min], so a parent with a loose or tight bounded height (an `Align`,
/// a sheet, a sized box) never stretches it into empty space below the buttons.
class _HeldCard extends StatelessWidget {
  const _HeldCard({
    super.key,
    required this.icon,
    required this.title,
    required this.lines,
    required this.actions,
    this.busy = false,
    this.onWhy,
    this.onInfo,
  });

  final IconData icon;
  final String title;
  final List<String> lines;
  final List<Widget> actions;
  final bool busy;

  /// Adds "Why?" to the first of [lines].
  final VoidCallback? onWhy;

  /// Shows the (i) in the top corner.
  final VoidCallback? onInfo;

  @override
  Widget build(BuildContext context) {
    final lineStyle = OmiType.subhead.copyWith(color: OmiColors.textSecondary);
    final onWhy = this.onWhy;
    final card = Container(
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: OmiColors.border),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 2),
                child: busy
                    ? const OmiSpinner(size: OmiSpinnerSize.small)
                    : Icon(icon, size: 20, color: OmiColors.textSecondary),
              ),
              const SizedBox(width: OmiSpacing.sm),
              Expanded(child: Text(title, style: OmiType.headline)),
              // Room for the (i), whose 44pt target reaches into the card's corner.
              if (onInfo != null) const SizedBox(width: kOmiMinTapTarget - OmiSpacing.md),
            ],
          ),
          for (final (index, line) in lines.indexed) ...[
            const SizedBox(height: OmiSpacing.xs),
            if (index == 0 && onWhy != null)
              WhyLine(text: line, style: lineStyle, onWhy: onWhy)
            else
              Text(line, style: lineStyle),
          ],
          if (actions.isNotEmpty) ...[
            const SizedBox(height: OmiSpacing.md),
            Wrap(spacing: OmiSpacing.sm, runSpacing: OmiSpacing.sm, children: actions),
          ],
        ],
      ),
    );
    if (onInfo == null) return card;
    return Stack(
      children: [
        card,
        PositionedDirectional(
          top: OmiSpacing.xxs,
          end: OmiSpacing.xxs,
          child: OmiIconButton(
            key: const Key('phone_kept_info'),
            icon: const Icon(Icons.info_outline_rounded, size: 18),
            label: context.l10n.phoneHelpHowTitle,
            color: OmiColors.textTertiary,
            onPressed: onInfo,
          ),
        ),
      ],
    );
  }
}

/// Whether an Upgrade button has somewhere to lead: a free plan on a build that shows plans.
bool canUpgradePlan(UsageProvider? usage) =>
    (usage?.showSubscriptionUI ?? false) && !(usage?.subscription?.subscription.plan.isPaid ?? false);

/// Seconds of audio on this phone that only a paid plan can transcribe. 0 on a paid plan, which
/// sends it by itself.
int linkedAudioNeedingPlan(BuildContext context) {
  final paid = context.select<UsageProvider?, bool>((u) => u?.subscription?.subscription.plan.isPaid ?? false);
  final linked = context.select<SyncProvider?, int>((p) => p?.derivedWals.linkedKeptSeconds ?? 0);
  return paid ? 0 : linked;
}

/// "2h 10m on your phone": what the server kept on this phone. Pure view; [PhoneKeptAudioCard]
/// supplies the state.
class PhoneKeptAudioCardView extends StatelessWidget {
  const PhoneKeptAudioCardView({
    super.key,
    required this.seconds,
    this.linkedSeconds = 0,
    required this.engine,
    required this.canUseMinutes,
    required this.canUpgrade,
    this.onProcessOnPhone,
    this.onUseMinutes,
    this.onUpgrade,
    this.onHelp,
    this.uploading = false,
  });

  final int seconds;

  /// The part of [seconds] only the cloud can transcribe, because it belongs to a saved conversation.
  final int linkedSeconds;
  final PhoneKeptEngineState engine;

  /// This month's minutes (or an unlimited plan) can pay for an upload now.
  final bool canUseMinutes;
  final bool canUpgrade;
  final VoidCallback? onProcessOnPhone;
  final FutureOr<void> Function()? onUseMinutes;
  final VoidCallback? onUpgrade;

  /// Opens an explanation. The view says which one the reader asked for; [PhoneTranscriptionHelp.unavailable]
  /// stands for "why this phone cannot", whose exact reason the caller knows.
  final ValueChanged<PhoneTranscriptionHelp>? onHelp;
  final bool uploading;

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final body = switch (engine) {
      PhoneKeptEngineState.ready => null,
      PhoneKeptEngineState.transcribing => l.phoneKeptAudioTranscribing,
      PhoneKeptEngineState.settingUp => l.phoneKeptAudioSettingUp,
      PhoneKeptEngineState.waitingForWifi => l.phoneKeptAudioWaitingForWifi,
      PhoneKeptEngineState.unsupported => l.phoneKeptAudioUnsupported,
    };
    final unsupported = engine == PhoneKeptEngineState.unsupported;
    final onlyLinked = linkedSeconds >= seconds;
    final why = linkedSeconds > 0
        ? l.phoneKeptAudioMixedSubtitle(
            OmiDuration.compact(seconds - linkedSeconds, l), OmiDuration.compact(linkedSeconds, l))
        : l.phoneKeptAudioSubtitle;
    final transcribing = engine == PhoneKeptEngineState.transcribing && !onlyLinked;
    final canTranscribe = engine == PhoneKeptEngineState.ready && !onlyLinked;
    final canSpendMinutes = canUseMinutes && !onlyLinked;
    final alone = !canTranscribe && !canSpendMinutes;
    final onHelp = this.onHelp;
    final whyHelp = unsupported
        ? PhoneTranscriptionHelp.unavailable
        : linkedSeconds > 0
            ? PhoneTranscriptionHelp.linked
            : null;
    return _HeldCard(
      key: const Key('phone_kept_audio_card'),
      icon: Icons.smartphone,
      title: l.phoneKeptAudioTitle(OmiDuration.compact(seconds, l)),
      lines: [
        if (!unsupported) onlyLinked ? l.phoneKeptAudioLinkedSubtitle : why,
        if (body != null && (unsupported || !onlyLinked)) body,
      ],
      busy: transcribing,
      onWhy: onHelp == null || whyHelp == null ? null : () => onHelp(whyHelp),
      onInfo: onHelp == null || unsupported || onlyLinked ? null : () => onHelp(PhoneTranscriptionHelp.howItWorks),
      actions: [
        if (canTranscribe)
          OmiButton(
            key: const Key('phone_kept_process_on_phone'),
            label: l.processOnPhoneNow,
            size: OmiButtonSize.compact,
            maxLines: null,
            onPressed: onProcessOnPhone,
          ),
        if (canSpendMinutes)
          OmiButton.secondary(
            key: const Key('phone_kept_use_minutes'),
            label: l.useThisMonthsMinutes,
            size: OmiButtonSize.compact,
            maxLines: null,
            isLoading: uploading,
            onPressed: transcribing ? null : onUseMinutes,
          ),
        // As on the cloud card: quiet beside another choice, the card's button when alone.
        if (canUpgrade)
          (alone ? OmiButton.secondary : OmiButton.tertiary)(
            key: const Key('phone_kept_upgrade'),
            label: l.upgradeToPro,
            size: OmiButtonSize.compact,
            maxLines: null,
            onPressed: onUpgrade,
          ),
      ],
    );
  }
}

/// Live [PhoneKeptAudioCardView]: renders nothing while nothing is kept on this phone.
class PhoneKeptAudioCard extends StatefulWidget {
  const PhoneKeptAudioCard({super.key, this.controller});

  final OnDeviceTranscriptionController? controller;

  @override
  State<PhoneKeptAudioCard> createState() => _PhoneKeptAudioCardState();
}

class _PhoneKeptAudioCardState extends State<PhoneKeptAudioCard> {
  bool _uploading = false;

  OnDeviceTranscriptionController get _controller => widget.controller ?? OnDeviceTranscriptionController.instance;

  @override
  void initState() {
    super.initState();
    unawaited(_controller.ensureLoaded());
  }

  Future<void> _useMinutes() async {
    final sync = context.read<SyncProvider?>();
    if (sync == null || _uploading) return;
    setState(() => _uploading = true);
    try {
      final kept = sync.allWals.where(isPhoneKeptWaiting).toList();
      if (!await confirmSyncForCustomStt(context, only: kept) || !mounted) return;
      final moved = await sync.uploadPhoneKeptAudio();
      if (mounted && moved > 0) OmiFeedback.confirm(context, context.l10n.phoneKeptUploadStarted);
    } catch (_) {
      if (mounted) {
        OmiFeedback.error(context, context.l10n.somethingWentWrong,
            actionLabel: context.l10n.tryAgain, onAction: () => unawaited(_useMinutes()));
      }
    } finally {
      if (mounted) setState(() => _uploading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final forPhone = context.select<SyncProvider?, int>((p) => p?.derivedWals.phoneKeptSeconds ?? 0);
    final linked = linkedAudioNeedingPlan(context);
    if (forPhone + linked <= 0) return const SizedBox.shrink();
    final usage = context.watch<UsageProvider?>();
    return ListenableBuilder(
      listenable: _controller,
      builder: (context, _) => PhoneKeptAudioCardView(
        seconds: forPhone + linked,
        linkedSeconds: linked,
        engine: _controller.runnerEnabled ? phoneKeptEngineState(_controller) : PhoneKeptEngineState.unsupported,
        canUseMinutes: (usage?.hasAllowanceLeft ?? false) && (usage?.subscription?.uploadsUseCloudMinutes ?? true),
        canUpgrade: canUpgradePlan(usage),
        uploading: _uploading,
        onProcessOnPhone: () => unawaited(_controller.transcribeNow(seconds: forPhone)),
        onUseMinutes: _useMinutes,
        onUpgrade: () => openHeldAudioPlans(context),
        onHelp: (help) => unawaited(_openHelp(context,
            help == PhoneTranscriptionHelp.unavailable ? PhoneTranscriptionHelp.unsupportedReason(_controller) : help,
            canUpgrade: canUpgradePlan(usage))),
      ),
    );
  }
}

/// The explanation, then the plans if the reader chose Upgrade there.
Future<void> _openHelp(BuildContext context, PhoneTranscriptionHelp help, {required bool canUpgrade}) async {
  final upgrade = await showPhoneTranscriptionHelp(context, help, canUpgrade: canUpgrade);
  if (upgrade && context.mounted) await openHeldAudioPlansAsync(context);
}

/// "3h 5m waiting": allowance-held cloud audio from the subscription (contract §3). A status, not
/// a warning: it waits until Process Now spends this month's minutes on it or a plan upgrade.
class CloudHeldAudioCardView extends StatelessWidget {
  const CloudHeldAudioCardView({
    super.key,
    required this.held,
    required this.hasMinutes,
    required this.canUpgrade,
    this.freePlan = false,
    this.processing = false,
    this.onProcess,
    this.onUpgrade,
  });

  final CloudHeldAudio held;
  final bool hasMinutes;
  final bool canUpgrade;

  /// Free plan: Process Now makes a transcript of one conversation, with no summary.
  final bool freePlan;

  final bool processing;
  final FutureOr<void> Function()? onProcess;
  final VoidCallback? onUpgrade;

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final busy = processing || held.processing;
    final canProcess = hasMinutes && !held.processing;
    return _HeldCard(
      key: const Key('cloud_held_audio_card'),
      icon: Icons.cloud_queue,
      title: l.cloudHeldAudioTitle(OmiDuration.compact(held.seconds, l)),
      busy: busy,
      lines: [
        busy ? l.cloudHeldAudioProcessing : l.heldAudioKeptNotice,
        if (!busy && hasMinutes) freePlan ? l.cloudHeldAudioBodyFree : l.cloudHeldAudioBody,
      ],
      actions: [
        if (canProcess)
          OmiButton(
            key: const Key('cloud_held_process'),
            label: l.processNow,
            size: OmiButtonSize.compact,
            isLoading: processing,
            onPressed: onProcess,
          ),
        // Beside Process Now, Upgrade is the quiet second choice; alone, it is the card's button.
        if (canUpgrade && canProcess)
          OmiButton.tertiary(
            key: const Key('cloud_held_upgrade'),
            label: l.upgrade,
            size: OmiButtonSize.compact,
            onPressed: onUpgrade,
          )
        else if (canUpgrade)
          // Alone, the button says what upgrading does for this audio.
          OmiButton.secondary(
            key: const Key('cloud_held_upgrade'),
            label: busy ? l.upgrade : l.heldAudioUpgradeToProcess,
            size: OmiButtonSize.compact,
            onPressed: onUpgrade,
          ),
      ],
    );
  }
}

/// Shows what a Process answer means, as a toast.
void showCloudHeldProcessOutcome(BuildContext context, CloudHeldProcessOutcome outcome, {VoidCallback? onRetry}) {
  final l = context.l10n;
  switch (outcome) {
    case CloudHeldProcessReleased(:final releasedSeconds, :final leftSeconds, :final releasedCount):
      if (releasedCount == 0) {
        OmiFeedback.info(context, l.heldProcessNoMinutes);
      } else if (leftSeconds > 0) {
        OmiFeedback.info(context,
            l.heldProcessPartial(OmiDuration.compact(releasedSeconds, l), OmiDuration.compact(leftSeconds, l)));
      } else {
        OmiFeedback.confirm(context, l.heldProcessStarted(OmiDuration.compact(releasedSeconds, l)));
      }
    case CloudHeldProcessNoMinutes():
      OmiFeedback.info(context, l.heldProcessNoMinutes);
    case CloudHeldProcessNothingHeld():
      OmiFeedback.info(context, l.heldProcessNothingWaiting);
    case CloudHeldProcessInProgress():
      OmiFeedback.info(context, l.cloudHeldAudioProcessing);
    case CloudHeldProcessFailed():
      OmiFeedback.error(context, l.somethingWentWrong,
          actionLabel: onRetry == null ? null : l.tryAgain, onAction: onRetry);
  }
}

/// Process this conversation's (or, with null, all) held cloud audio and show the answer.
Future<void> processHeldAudioWithMinutes(BuildContext context, {String? conversationId}) async {
  final usage = context.read<UsageProvider?>();
  if (usage == null) return;
  final outcome = await usage.processCloudHeldAudio(conversationId: conversationId);
  if (context.mounted) {
    showCloudHeldProcessOutcome(context, outcome,
        onRetry: () => unawaited(processHeldAudioWithMinutes(context, conversationId: conversationId)));
  }
}

/// Live [CloudHeldAudioCardView]: renders nothing while nothing is held in the cloud.
class CloudHeldAudioCard extends StatelessWidget {
  const CloudHeldAudioCard({super.key});

  // Duplicate mounts within one route present the same allowance block.
  // The weak route key lets a reopened page start a new presentation.
  static final _presentations = Expando<AllowanceBlockPresentation>();

  @override
  Widget build(BuildContext context) {
    final usage = context.watch<UsageProvider?>();
    final held = usage?.cloudHeldAudio;
    if (usage == null || held == null || held.isEmpty) return const SizedBox.shrink();
    final subscription = usage.subscription;
    final paid = subscription?.subscription.plan.isPaid ?? false;
    final hasMinutes = usage.hasAllowanceLeft;
    final canUpgrade = usage.showSubscriptionUI && !paid;
    final processing = usage.isProcessingCloudHeld();
    final blocked = canUpgrade && !hasMinutes && !processing && !held.processing;
    final route = ModalRoute.of(context);
    final presentation = route == null ? null : (_presentations[route] ??= AllowanceBlockPresentation());
    return AllowanceBlockObservation(
      subscription: blocked ? subscription : null,
      source: AllowanceBlockShownSource.heldAudio,
      presentation: presentation,
      child: CloudHeldAudioCardView(
        held: held,
        hasMinutes: hasMinutes,
        canUpgrade: canUpgrade,
        freePlan: !paid,
        processing: processing,
        onProcess: () => processHeldAudioWithMinutes(context),
        onUpgrade: () => openHeldAudioPlans(context),
      ),
    );
  }
}

/// The server refuses uploads for this plan and this phone cannot transcribe them: what ends the
/// pause, instead of a retry that would be refused again. Pure view.
class UploadsNeedPlanCard extends StatelessWidget {
  const UploadsNeedPlanCard({super.key, required this.canUpgrade, this.onUpgrade, this.onWhy});

  final bool canUpgrade;
  final VoidCallback? onUpgrade;
  final VoidCallback? onWhy;

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    return _HeldCard(
      key: const Key('uploads_need_plan_card'),
      icon: Icons.smartphone,
      title: l.syncCardBackendBusy,
      lines: [l.phoneKeptAudioUnsupported],
      onWhy: onWhy,
      actions: [
        if (canUpgrade)
          OmiButton.secondary(
            key: const Key('uploads_need_plan_upgrade'),
            label: l.upgradeToPro,
            size: OmiButtonSize.compact,
            maxLines: null,
            onPressed: onUpgrade,
          ),
      ],
    );
  }
}

/// The cards, stacked, for Plan & Usage and On the Way.
class HeldAudioSection extends StatelessWidget {
  const HeldAudioSection({super.key, this.controller, this.padding = const EdgeInsets.only(top: OmiSpacing.sm)});

  final OnDeviceTranscriptionController? controller;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) {
    final kept = context.select<SyncProvider?, int>((p) => p?.derivedWals.phoneKeptSeconds ?? 0) +
        linkedAudioNeedingPlan(context);
    final refused = kept <= 0 &&
        context.select<SyncProvider?, bool>(
            (p) => p != null && p.isRateLimited && p.rateLimitReason == RateLimitReason.planRefused);
    final held = context.select<UsageProvider?, CloudHeldAudio?>((p) => p?.cloudHeldAudio);
    if (kept <= 0 && held == null && !refused) return const SizedBox.shrink();
    return Padding(
      padding: padding,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (kept > 0) PhoneKeptAudioCard(controller: controller),
          if (refused)
            UploadsNeedPlanCard(
              canUpgrade: canUpgradePlan(context.watch<UsageProvider?>()),
              onUpgrade: () => openHeldAudioPlans(context),
              onWhy: () => unawaited(_openHelp(context,
                  PhoneTranscriptionHelp.unsupportedReason(controller ?? OnDeviceTranscriptionController.instance),
                  canUpgrade: canUpgradePlan(context.read<UsageProvider?>()))),
            ),
          if ((kept > 0 || refused) && held != null) const SizedBox(height: OmiSpacing.sm),
          if (held != null) const CloudHeldAudioCard(),
        ],
      ),
    );
  }
}
