import 'dart:async';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Phone-first free tier and held cloud audio (SCA-6157 C, David 2026-12-01).
///
/// Two kinds of audio wait for transcription, and each card says where it is and what the reader
/// can do:
/// - [PhoneKeptAudioCard]: over this month's cloud minutes, kept on the phone; the phone
///   transcribes it for free while charging. Process on Phone Now, Use This Month's Minutes, or
///   Upgrade.
/// - [CloudHeldAudioCard]: already in the cloud (older apps, or before phone-first shipped). Never
///   processed on its own unless [HeldAutoProcessRow] is on; deleted at its expiry date. Process
///   (this month's minutes, newest first) or Upgrade.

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

String _shortDate(int epochSeconds, AppLocalizations l) {
  final parts = l.localeName.split(RegExp('[_-]'));
  final locale = OmiDateFormat.resolveIntlLocale(Locale(parts.first, parts.length > 1 ? parts[1] : null));
  return DateFormat.MMMd(locale).format(DateTime.fromMillisecondsSinceEpoch(epochSeconds * 1000));
}

/// A surface-1 card with a title, body lines and a wrap of actions.
class _HeldCard extends StatelessWidget {
  const _HeldCard({
    super.key,
    required this.icon,
    required this.title,
    required this.lines,
    required this.actions,
    this.busy = false,
    this.warning = false,
  });

  final IconData icon;
  final String title;
  final List<String> lines;
  final List<Widget> actions;
  final bool busy;

  /// Something is about to be lost: warning border and icon colour (colour for state, §3).
  final bool warning;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: warning ? OmiColors.warning : OmiColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 2),
                child: busy
                    ? const OmiSpinner(size: OmiSpinnerSize.small)
                    : Icon(icon, size: 20, color: warning ? OmiColors.warning : OmiColors.textSecondary),
              ),
              const SizedBox(width: OmiSpacing.sm),
              Expanded(child: Text(title, style: OmiType.headline)),
            ],
          ),
          for (final line in lines) ...[
            const SizedBox(height: OmiSpacing.xs),
            Text(line, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
          ],
          if (actions.isNotEmpty) ...[
            const SizedBox(height: OmiSpacing.md),
            Wrap(spacing: OmiSpacing.sm, runSpacing: OmiSpacing.sm, children: actions),
          ],
        ],
      ),
    );
  }
}

/// "2h 10m on your phone": what the server kept on this phone. Pure view; [PhoneKeptAudioCard]
/// supplies the state.
class PhoneKeptAudioCardView extends StatelessWidget {
  const PhoneKeptAudioCardView({
    super.key,
    required this.seconds,
    required this.engine,
    required this.canUseMinutes,
    required this.canUpgrade,
    this.onProcessOnPhone,
    this.onUseMinutes,
    this.onUpgrade,
    this.uploading = false,
  });

  final int seconds;
  final PhoneKeptEngineState engine;

  /// This month's minutes (or an unlimited plan) can pay for an upload now.
  final bool canUseMinutes;
  final bool canUpgrade;
  final VoidCallback? onProcessOnPhone;
  final FutureOr<void> Function()? onUseMinutes;
  final VoidCallback? onUpgrade;
  final bool uploading;

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final body = switch (engine) {
      PhoneKeptEngineState.ready => l.phoneKeptAudioSubtitle,
      PhoneKeptEngineState.transcribing => l.phoneKeptAudioTranscribing,
      PhoneKeptEngineState.settingUp => l.phoneKeptAudioSettingUp,
      PhoneKeptEngineState.waitingForWifi => l.phoneKeptAudioWaitingForWifi,
      PhoneKeptEngineState.unsupported => l.phoneKeptAudioUnsupported,
    };
    final phoneCanRun = engine == PhoneKeptEngineState.ready;
    return _HeldCard(
      key: const Key('phone_kept_audio_card'),
      icon: Icons.smartphone,
      title: l.phoneKeptAudioTitle(OmiDuration.compact(seconds, l)),
      lines: [
        if (engine != PhoneKeptEngineState.ready && engine != PhoneKeptEngineState.unsupported)
          l.phoneKeptAudioSubtitle,
        body,
      ],
      busy: engine == PhoneKeptEngineState.transcribing,
      actions: [
        if (phoneCanRun)
          OmiButton(
            key: const Key('phone_kept_process_on_phone'),
            label: l.processOnPhoneNow,
            size: OmiButtonSize.compact,
            maxLines: null,
            onPressed: onProcessOnPhone,
          ),
        if (canUseMinutes)
          OmiButton.secondary(
            key: const Key('phone_kept_use_minutes'),
            label: l.useThisMonthsMinutes,
            size: OmiButtonSize.compact,
            maxLines: null,
            isLoading: uploading,
            onPressed: engine == PhoneKeptEngineState.transcribing ? null : onUseMinutes,
          ),
        if (canUpgrade)
          OmiButton.tertiary(
            key: const Key('phone_kept_upgrade'),
            label: l.upgrade,
            size: OmiButtonSize.compact,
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
    final seconds = context.select<SyncProvider?, int>((p) => p == null ? 0 : phoneKeptSeconds(p.allWals));
    if (seconds <= 0) return const SizedBox.shrink();
    final usage = context.watch<UsageProvider?>();
    final paid = usage?.subscription?.subscription.plan.isPaid ?? false;
    return ListenableBuilder(
      listenable: _controller,
      builder: (context, _) => PhoneKeptAudioCardView(
        seconds: seconds,
        engine: _controller.runnerEnabled ? phoneKeptEngineState(_controller) : PhoneKeptEngineState.unsupported,
        canUseMinutes: usage?.hasAllowanceLeft ?? false,
        canUpgrade: (usage?.showSubscriptionUI ?? false) && !paid,
        uploading: _uploading,
        onProcessOnPhone: () => unawaited(_controller.transcribeNow(seconds: seconds)),
        onUseMinutes: _useMinutes,
        onUpgrade: () => openHeldAudioPlans(context),
      ),
    );
  }
}

/// "3h 5m waiting in the cloud": allowance-held audio from the subscription (contract §3).
class CloudHeldAudioCardView extends StatelessWidget {
  const CloudHeldAudioCardView({
    super.key,
    required this.held,
    required this.hasMinutes,
    required this.canUpgrade,
    this.processing = false,
    this.onProcess,
    this.onUpgrade,
    this.now,
  });

  final CloudHeldAudio held;
  final bool hasMinutes;
  final bool canUpgrade;
  final bool processing;
  final FutureOr<void> Function()? onProcess;
  final VoidCallback? onUpgrade;

  /// Injectable clock for tests and renders.
  final DateTime Function()? now;

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final busy = processing || held.processing;
    final expires = held.earliestExpiresAt;
    final nowSeconds = (now ?? DateTime.now)().millisecondsSinceEpoch ~/ 1000;
    final warning = cloudHeldExpiryWarning(expires, nowSeconds: nowSeconds);
    final duration = OmiDuration.compact(held.seconds, l);
    final String title;
    if (!warning) {
      title = l.cloudHeldAudioTitle(duration);
    } else if (expires! > nowSeconds) {
      title = l.cloudHeldAudioWarningTitle(duration, _shortDate(expires, l));
    } else {
      title = l.cloudHeldAudioWarningSoonTitle(duration);
    }
    return _HeldCard(
      key: Key(warning ? 'cloud_held_audio_card_warning' : 'cloud_held_audio_card'),
      icon: warning ? Icons.warning_amber_rounded : Icons.cloud_queue,
      warning: warning,
      title: title,
      busy: busy,
      lines: [
        // The date is in the title while warning; otherwise it always has its own line.
        if (expires != null && !warning) l.cloudHeldAudioExpires(_shortDate(expires, l)),
        busy
            ? l.cloudHeldAudioProcessing
            : warning
                ? (hasMinutes ? l.cloudHeldAudioWarningBody : l.cloudHeldAudioWarningNoMinutes)
                : hasMinutes
                    ? l.cloudHeldAudioBody
                    : l.cloudHeldAudioNoMinutes,
      ],
      actions: [
        if (hasMinutes && !held.processing)
          OmiButton(
            key: const Key('cloud_held_process'),
            label: l.process,
            size: OmiButtonSize.compact,
            isLoading: processing,
            onPressed: onProcess,
          ),
        if (canUpgrade)
          OmiButton.tertiary(
            key: const Key('cloud_held_upgrade'),
            label: l.upgrade,
            size: OmiButtonSize.compact,
            onPressed: onUpgrade,
          ),
      ],
    );
  }
}

/// How long before deletion the cloud card warns (David 2026-12-01, contract v3): held audio is
/// deleted 53 days after staging; the warning starts 30 days before that.
const cloudHeldWarningWindow = Duration(days: 30);

/// Whether held audio deleted at [expiresAt] (epoch seconds) is inside the warning window, which
/// includes a date already passed (stock not cleaned up yet).
bool cloudHeldExpiryWarning(int? expiresAt, {required int nowSeconds}) =>
    expiresAt != null && expiresAt - nowSeconds <= cloudHeldWarningWindow.inSeconds;

/// "Deleted on Jan 23 unless you process it" for one held conversation, when the server sent its
/// date; null otherwise.
String? heldConversationExpiryLine(BuildContext context, int? expiresAt) {
  if (expiresAt == null) return null;
  return context.l10n.cloudHeldAudioExpires(_shortDate(expiresAt, context.l10n));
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
  const CloudHeldAudioCard({super.key, this.now});

  final DateTime Function()? now;

  @override
  Widget build(BuildContext context) {
    final usage = context.watch<UsageProvider?>();
    final held = usage?.cloudHeldAudio;
    if (usage == null || held == null || held.isEmpty) return const SizedBox.shrink();
    final paid = usage.subscription?.subscription.plan.isPaid ?? false;
    return CloudHeldAudioCardView(
      held: held,
      hasMinutes: usage.hasAllowanceLeft,
      canUpgrade: usage.showSubscriptionUI && !paid,
      processing: usage.isProcessingCloudHeld(),
      onProcess: () => processHeldAudioWithMinutes(context),
      onUpgrade: () => openHeldAudioPlans(context),
      now: now,
    );
  }
}

/// The opt-in "Auto-process when minutes renew" toggle (contract §5). Shown only while audio is
/// held in the cloud, since that is all it affects.
class HeldAutoProcessRow extends StatelessWidget {
  const HeldAutoProcessRow({super.key});

  @override
  Widget build(BuildContext context) {
    final usage = context.watch<UsageProvider?>();
    final held = usage?.cloudHeldAudio;
    if (usage == null || held == null) return const SizedBox.shrink();
    final l = context.l10n;
    return OmiSettingsGroup(
      children: [
        OmiSettingsRow.toggle(
          key: const Key('held_auto_process_toggle'),
          title: l.heldAutoProcessTitle,
          subtitle: l.heldAutoProcessSubtitle,
          value: held.autoProcess,
          onChanged: (value) => unawaited(applyOmiSetting<bool>(
            context,
            setting: HeldAutoProcessRow,
            previous: held.autoProcess,
            next: value,
            show: usage.showAutoProcessHeldAudio,
            save: usage.saveAutoProcessHeldAudio,
          )),
        ),
      ],
    );
  }
}

/// Both cards and the toggle, stacked, for Plan & Usage and On the Way.
class HeldAudioSection extends StatelessWidget {
  const HeldAudioSection(
      {super.key, this.controller, this.padding = const EdgeInsets.only(top: OmiSpacing.sm), this.now});

  final OnDeviceTranscriptionController? controller;
  final DateTime Function()? now;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) {
    final kept = context.select<SyncProvider?, int>((p) => p == null ? 0 : phoneKeptSeconds(p.allWals));
    final held = context.select<UsageProvider?, CloudHeldAudio?>((p) => p?.cloudHeldAudio);
    if (kept <= 0 && held == null) return const SizedBox.shrink();
    return Padding(
      padding: padding,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (kept > 0) PhoneKeptAudioCard(controller: controller),
          if (kept > 0 && held != null) const SizedBox(height: OmiSpacing.sm),
          if (held != null) ...[
            CloudHeldAudioCard(now: now),
            const SizedBox(height: OmiSpacing.sm),
            const HeldAutoProcessRow(),
          ],
        ],
      ),
    );
  }
}
