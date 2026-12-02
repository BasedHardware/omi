import 'package:flutter/material.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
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
                  // Disabled while it runs; the activity strip under the tabs shows the progress.
                  onPressed: provider.loadingReprocessConversation ? null : () => provider.reprocessConversation(),
                  icon: Icon(Icons.refresh,
                      color: provider.loadingReprocessConversation ? OmiColors.textDisabled : OmiColors.textSecondary),
                  label: Text(context.l10n.updateSummaryWithNewNames,
                      style: TextStyle(
                          color:
                              provider.loadingReprocessConversation ? OmiColors.textDisabled : OmiColors.textPrimary)),
                )),
      );
}
