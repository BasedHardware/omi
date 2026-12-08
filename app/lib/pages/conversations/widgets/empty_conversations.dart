import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart' show ConversationSource;
import 'package:omi/pages/conversations/capture_state_labels.dart' show CaptureDisplayState;
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/experiments/home_empty_listening_hint.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The unfiltered Home empty state, shared by initial and typed empty results.
class NoConversationsHero extends StatelessWidget {
  const NoConversationsHero({super.key, this.message});

  /// Why the list is empty after a recording that did not become a conversation.
  final String? message;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 120),
      child: OmiEmptyState(
        icon: Icons.forum_rounded,
        title: context.l10n.noConversationsYet,
        titleLayoutReference: context.l10n.noTasksYet,
        message: message,
        messageLayoutReference: message == null ? context.l10n.tasksEmptyStateMessage : null,
      ),
    );
  }
}

/// One plain line right under an Omi's Listening row while nothing real is listed: when the
/// conversation shows up. Only while the flag is on and the Omi is listening right now, else nothing.
/// Drawn in Today's box between the Listening row and any prompt, so it never reads as the prompt's.
class HomeListeningHint extends StatelessWidget {
  const HomeListeningHint({super.key});

  @override
  Widget build(BuildContext context) {
    final listening = context.select<CaptureProvider, bool>((c) =>
        c.liveCaptureSource == ConversationSource.omi.name &&
        EpisodePresentation.displayState(c) == CaptureDisplayState.listening);
    // Only here could Home show the hint, so only here does it ask (bounded by the gate). Home
    // rebuilds on opening, on coming back to the front and once a minute.
    if (listening) WidgetsBinding.instance.addPostFrameCallback((_) => HomeEmptyListeningHint.refreshIfDue());
    return ValueListenableBuilder<bool>(
      valueListenable: HomeEmptyListeningHint.listenable,
      builder: (context, on, _) => !(on && listening)
          ? const SizedBox.shrink()
          : Padding(
              // Lined up with the row's text: the row's side margin plus its card padding.
              padding: const EdgeInsets.fromLTRB(30, OmiSpacing.xxs, 30, 0),
              child: Align(
                alignment: AlignmentDirectional.centerStart,
                child: Text(
                  context.l10n.homeListeningHintMessage,
                  key: const Key('home_empty_listening_hint'),
                  style: HomeRowShell.subtitleStyle,
                ),
              ),
            ),
    );
  }
}

/// The conversation list with nothing to show under the current filters.
class EmptyConversationsWidget extends StatelessWidget {
  final bool isStarredFilterActive;
  final String? dateFilterLabel;

  const EmptyConversationsWidget({super.key, this.isStarredFilterActive = false, this.dateFilterLabel});

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Padding(
      padding: const EdgeInsets.only(top: 48),
      child: dateFilterLabel != null
          ? OmiEmptyState(icon: Icons.forum_rounded, title: l10n.noConversationsOnDate(dateFilterLabel!))
          : isStarredFilterActive
              ? OmiEmptyState(
                  glyph: const FaIcon(FontAwesomeIcons.star),
                  title: l10n.noStarredConversations,
                  message: l10n.starConversationHint,
                )
              : OmiEmptyState(icon: Icons.forum_rounded, title: l10n.noConversationsYet),
    );
  }
}
