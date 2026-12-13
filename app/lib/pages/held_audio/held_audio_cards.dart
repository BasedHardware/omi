import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/sync_confirmation.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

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
  });

  final IconData icon;
  final String title;
  final List<String> lines;
  final List<Widget> actions;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    return Container(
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
      if (!await confirmSyncForCustomStt(context) || !mounted) return;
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
    final seconds = context.select<SyncProvider?, int>((p) => p?.derivedWals.phoneKeptSeconds ?? 0);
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

class HeldAudioSection extends StatelessWidget {
  const HeldAudioSection({super.key, this.controller, this.padding = const EdgeInsets.only(top: OmiSpacing.sm)});

  final OnDeviceTranscriptionController? controller;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) {
    final kept = context.select<SyncProvider?, int>((p) => p?.derivedWals.phoneKeptSeconds ?? 0);
    if (kept <= 0) return const SizedBox.shrink();
    return Padding(padding: padding, child: PhoneKeptAudioCard(controller: controller));
  }
}
