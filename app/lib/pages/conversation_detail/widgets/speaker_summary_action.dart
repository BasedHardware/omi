import 'package:flutter/material.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/ui/ui.dart';

/// An opt-in action after a saved attribution change, not a staleness claim.
class SpeakerSummaryAction extends StatelessWidget {
  const SpeakerSummaryAction({super.key, required this.provider});
  final ConversationDetailProvider provider;
  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: provider,
        // Mid-pass, the labeling bar's Done is the one summary update.
        builder: (context, _) => !provider.offerSpeakerSummaryRefresh || provider.speakerLabelingSessionActive
            ? const SizedBox.shrink()
            : Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  key: const ValueKey('speaker-summary-refresh'),
                  onPressed: provider.loadingReprocessConversation
                      ? null
                      : () =>
                          provider.reprocessConversation(trigger: ConversationReprocessRequestedTrigger.speakerAction),
                  icon: provider.loadingReprocessConversation
                      ? const SizedBox(width: 16, height: 16, child: OmiSpinner(size: OmiSpinnerSize.small))
                      : Icon(Icons.refresh, color: OmiColors.textSecondary),
                  label: Text(context.l10n.updateSummaryWithNewNames, style: TextStyle(color: OmiColors.textPrimary)),
                )),
      );
}
