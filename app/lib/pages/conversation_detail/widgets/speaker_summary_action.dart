import 'package:flutter/material.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/ui/ui.dart';

/// An opt-in action after a saved attribution change, not a staleness claim. A real button, so it
/// reads as something to tap.
class SpeakerSummaryAction extends StatelessWidget {
  const SpeakerSummaryAction({super.key, required this.provider});
  final ConversationDetailProvider provider;
  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: provider,
        // Mid-pass, the labeling bar's Done is the one summary update.
        builder: (context, _) => !provider.offerSpeakerSummaryRefresh || provider.speakerLabelingSessionActive
            ? const SizedBox.shrink()
            : Padding(
                padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: OmiButton.secondary(
                    key: const ValueKey('speaker-summary-refresh'),
                    label: context.l10n.updateSummaryWithNewNames,
                    icon: Icons.refresh,
                    size: OmiButtonSize.compact,
                    pill: true,
                    // Disabled while it runs; the activity strip under the tabs shows the progress.
                    onPressed: provider.loadingReprocessConversation
                        ? null
                        : () {
                            OmiHaptics.light();
                            provider.reprocessConversation(
                                trigger: ConversationReprocessRequestedTrigger.speakerAction);
                          },
                  ),
                ),
              ),
      );
}
