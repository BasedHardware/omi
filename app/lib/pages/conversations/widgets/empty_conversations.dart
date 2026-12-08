import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart' show ConversationSource;
import 'package:omi/pages/conversations/capture_state_labels.dart' show CaptureDisplayState;
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/experiments/home_empty_listening_hint.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The unfiltered Home empty state, shared by initial and typed empty results.
class NoConversationsHero extends StatelessWidget {
  const NoConversationsHero({super.key, this.message, this.listening = false, this.lift = defaultLift});

  /// How far above the centre of its space the hero sits.
  static const double defaultLift = 120;

  /// Why the list is empty after a recording that did not become a conversation.
  final String? message;

  /// Under Home's Listening row: says when the conversation shows up. [message] wins.
  final bool listening;

  /// Bottom padding that lifts the hero; [defaultLift] unless its space already excludes the bar.
  final double lift;

  @override
  Widget build(BuildContext context) {
    final hint = listening && message == null;
    return Padding(
      padding: EdgeInsets.only(bottom: lift),
      child: OmiEmptyState(
        icon: Icons.forum_rounded,
        title: hint ? context.l10n.homeListeningHintTitle : context.l10n.noConversationsYet,
        titleLayoutReference: context.l10n.noTasksYet,
        message: hint ? context.l10n.homeListeningHintMessage : message,
        // Guidance to act on: the light page's secondary grey is under 4.5:1, so use the darker grey
        // Home's row subtitles use. Dark keeps the shared colour.
        messageColor: hint && OmiColors.active == OmiPalette.light ? OmiColors.textTertiary : null,
        messageLayoutReference: message == null ? context.l10n.tasksEmptyStateMessage : null,
      ),
    );
  }
}

/// Home's body under an Omi's Listening row with nothing listed: the listening hero while the flag
/// is on and the Omi is listening right now, else nothing. Fills only the room the bottom clearance
/// leaves, so turning it on or off does not change how far an empty Home scrolls.
class HomeListeningHintSliver extends StatelessWidget {
  const HomeListeningHintSliver({super.key, required this.bottomClearance});

  /// The space Home keeps after its body for the floating bar.
  final double bottomClearance;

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
          ? const SliverToBoxAdapter(child: SizedBox.shrink())
          : SliverLayoutBuilder(
              builder: (context, constraints) {
                final room = constraints.viewportMainAxisExtent - constraints.precedingScrollExtent - bottomClearance;
                return SliverToBoxAdapter(
                  child: ConstrainedBox(
                    constraints: BoxConstraints(minHeight: math.max(0, room)),
                    // The room already leaves out the bar's clearance: lift only by the rest, so the
                    // hero sits where the full-height empty state puts it.
                    child: Center(
                      child: NoConversationsHero(
                        key: const Key('home_empty_listening_hint'),
                        listening: true,
                        lift: math.max(0, NoConversationsHero.defaultLift - bottomClearance),
                      ),
                    ),
                  ),
                );
              },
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
