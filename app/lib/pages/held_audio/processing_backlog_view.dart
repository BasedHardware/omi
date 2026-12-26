import 'dart:async';

import 'package:flutter/material.dart';

import 'package:intl/intl.dart';
import 'package:provider/provider.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

NumberFormat _percentFormat(BuildContext context) => NumberFormat.decimalPattern(
      Localizations.localeOf(context).toLanguageTag(),
    )..maximumFractionDigits = 0;

/// "About 20 minutes, 5% of this month's time.", or only the time when the share is unknown (0).
String _estimate(BuildContext context, ProcessingBacklog backlog) {
  final l10n = context.l10n;
  final minutes = backlog.estimatedHours * 60;
  final tenths = (backlog.estimatedHours * 10).round() / 10;
  final duration = minutes < 1
      ? l10n.lessThanAMinute
      : minutes.round() < 60
          ? l10n.processingAboutMinutes(minutes.round())
          : l10n.processingAboutHours(
              tenths, NumberFormat.decimalPattern(Localizations.localeOf(context).toLanguageTag()).format(tenths));
  final percent = backlog.estimatedPercent.round();
  return percent > 0 ? l10n.processingEstimate(duration, _percentFormat(context).format(percent)) : duration;
}

/// A paying reader with no allowance left this month. A free reader at the cap needs a plan instead.
bool paidLimitUsed(UserSubscriptionResponse? subscription) =>
    subscription != null &&
    subscription.subscription.plan.isPaid &&
    subscription.processingBacklog?.isLimitUsed == true;

/// Says the month's limit is used up and offers the plans where this build sells them.
Future<void> showProcessingLimitUsed(BuildContext context) async {
  final l10n = context.l10n;
  // The surface that asked may leave the screen with its choice, so the answer lives on the navigator.
  final host = Navigator.of(context, rootNavigator: true).context;
  if (context.read<UsageProvider?>()?.showSubscriptionUI != true) {
    return showOmiAlert(host, title: l10n.processingLimitReached, message: l10n.processingStored);
  }
  final seePlans = await showOmiConfirm(
    host,
    title: l10n.processingLimitReached,
    message: l10n.processingStored,
    confirmLabel: l10n.paywallComparePlans,
    cancelLabel: l10n.paywallNotNow,
  );
  if (seePlans && host.mounted) await openHeldAudioPlansAsync(host);
}

/// The one confirmation for waiting recordings, opened from Activity and from Home.
Future<void> confirmProcessingBacklog(BuildContext context) async {
  if (!context.mounted) return;
  final label = context.l10n.processingAction;
  try {
    await _confirm(context);
  } catch (error, stack) {
    OmiButton.reportOnPressedError(error, stack, label: label);
  }
}

Future<void> _confirm(BuildContext context) async {
  final usage = context.read<UsageProvider>();
  final session = usage.accountSession;
  bool isCurrent() =>
      context.mounted && identical(context.read<UsageProvider?>(), usage) && usage.accountSession == session;
  final l10n = context.l10n;
  // Compared before processing starts: a changed estimate asks again.
  (String title, String message) question(ProcessingBacklog backlog) => (
        l10n.processingConfirmTitle(backlog.heldAudioCount + backlog.deferredConversations),
        [_estimate(context, backlog), if (backlog.exceedsRemaining) l10n.processingNewestFirst].join('\n\n'),
      );

  while (!usage.isProcessingBacklog) {
    if (paidLimitUsed(usage.subscription)) return showProcessingLimitUsed(context);
    final backlog = usage.subscription?.processingBacklog;
    if (backlog == null || !backlog.isWaitingChoice) return;
    final asked = question(backlog);
    final confirmed = await showOmiConfirm(
      context,
      title: asked.$1,
      message: asked.$2,
      confirmLabel: l10n.process,
      cancelLabel: l10n.paywallNotNow,
    );
    if (!context.mounted || !isCurrent()) return;
    if (!confirmed) {
      usage.cancelBacklogDecision();
      return;
    }
    final latest = usage.subscription?.processingBacklog;
    if (latest != null && latest.isWaitingChoice && !latest.isLimitUsed && question(latest) == asked) break;
  }
  if (usage.isProcessingBacklog) return;
  final success = await usage.processBacklog();
  if (!context.mounted || !isCurrent()) return;
  if (success && usage.subscription?.processingBacklog?.isProcessing == true) {
    OmiFeedback.confirm(context, l10n.processingProgress);
  } else if (paidLimitUsed(usage.subscription)) {
    await showProcessingLimitUsed(context);
  } else if (!success && usage.subscription?.processingBacklog?.isWaitingChoice == true) {
    OmiFeedback.error(
      context,
      l10n.somethingWentWrong,
      actionLabel: l10n.tryAgain,
      onAction: () {
        if (isCurrent()) unawaited(confirmProcessingBacklog(context));
      },
    );
  }
}

/// Activity offers the choice only when the server reports room for waiting recordings.
class ProcessingBacklogChoiceCard extends StatelessWidget {
  const ProcessingBacklogChoiceCard({super.key});

  static bool hasContent(UsageProvider? usage) => usage?.subscription?.processingBacklog?.isWaitingChoice == true;

  @override
  Widget build(BuildContext context) {
    final (backlog, submitting) = context.select<UsageProvider?, (ProcessingBacklog?, bool)>(
      (usage) => (
        usage?.subscription?.processingBacklog,
        usage?.isProcessingBacklog ?? false,
      ),
    );
    if (backlog == null || !backlog.isWaitingChoice) {
      return const SizedBox.shrink();
    }
    final l10n = context.l10n;
    final percent = _percentFormat(
      context,
    ).format(backlog.estimatedPercent.round());
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.sm),
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: OmiColors.surface1,
          borderRadius: OmiRadius.mdAll,
        ),
        child: Padding(
          padding: const EdgeInsets.all(OmiSpacing.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                l10n.processingWaiting(
                  OmiDuration.long(backlog.waitingSeconds, l10n),
                  percent,
                ),
                style: OmiType.subhead,
              ),
              const SizedBox(height: OmiSpacing.sm),
              OmiButton.secondary(
                key: const Key('processing_backlog_process'),
                label: l10n.processingAction,
                expand: true,
                isLoading: submitting,
                maxLines: null,
                onPressed: submitting ? null : () => unawaited(confirmProcessingBacklog(context)),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class ProcessingDeferredMarker extends StatelessWidget {
  const ProcessingDeferredMarker({super.key});

  @override
  Widget build(BuildContext context) => Text(
        context.l10n.processingDeferred,
        key: const Key('processing_deferred_marker'),
        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
      );
}
