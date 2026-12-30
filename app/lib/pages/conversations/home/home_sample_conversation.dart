// Home's sample conversation: one row a new account sees while its list has loaded empty, so it can
// see what Omi makes before recording anything. The app draws it from fixed copy. It is never a
// ServerConversation, never in a provider, cache, count or request, and nothing about it reaches
// the server: the row and its page make no network request. It is gone for good on this device for
// the account once dismissed or once a real conversation arrives.

import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_chip.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_tabs.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

abstract final class HomeSampleConversation {
  static const emoji = '👋';

  /// Whether Home draws the sample. Pure, so the rules are tested without widgets. Only on Home's
  /// own view, after a read that succeeded with nothing in it, with nothing else listed and no
  /// recording that Home is explaining.
  static bool shows({
    required bool flagOn,
    required bool retired,
    required bool defaultView,
    required bool filtered,
    required bool loadedEmpty,
    required bool loading,
    required bool loadFailed,
    required bool hasListRows,
    required int conversations,
    required bool explainingRecording,
  }) =>
      flagOn &&
      !retired &&
      defaultView &&
      !filtered &&
      loadedEmpty &&
      !loading &&
      !loadFailed &&
      !hasListRows &&
      conversations == 0 &&
      !explainingRecording;

  static bool retired(String uid) => SharedPreferencesUtil().homeSampleConversationRetired(uid);

  /// A real conversation arrived, or the owner dismissed the row.
  static Future<void> retire(String uid) => SharedPreferencesUtil().retireHomeSampleConversation(uid);

  /// Where the sample's events go; tests listen here.
  @visibleForTesting
  static void Function(RegisteredEvent event) track = const TypedEvents().emit;

  static final Set<String> _shownThisSession = {};

  /// Sample Shown, at most once per account per app session.
  static void noteShown(String uid) {
    if (uid.isEmpty || !_shownThisSession.add(uid)) return;
    track(const HomeSampleConversationShown());
  }

  @visibleForTesting
  static void resetSession() => _shownThisSession.clear();
}

/// The sample's row: the shape every Home row has, a "Sample" label under the title, a tap that
/// opens [SampleConversationPage] and the swipe Home's prompts use to go away.
class HomeSampleConversationRow extends StatelessWidget {
  const HomeSampleConversationRow({super.key, required this.onDismiss});

  final VoidCallback onDismiss;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return HomeRowShell(
      key: const ValueKey('home_sample_conversation_row'),
      tile: HomeRowTile(
        // The tile stays 36pt: at large text sizes the emoji shrinks to fit it instead of clipping.
        child: FittedBox(
          fit: BoxFit.scaleDown,
          child: Text(HomeSampleConversation.emoji, style: OmiType.title3.copyWith(fontWeight: FontWeight.w500)),
        ),
      ),
      title: l10n.homeSampleConversationTitle,
      // Let longer translations wrap fully at the largest iOS text size.
      titleMaxLines: null,
      alignContentToTop: true,
      subtitleWidget: const Align(alignment: AlignmentDirectional.centerStart, child: SampleLabel()),
      semanticsLabel: '${l10n.homeSampleConversationTitle}, ${l10n.homeSampleConversationLabel}',
      onTap: () {
        HomeSampleConversation.track(const HomeSampleConversationOpened());
        routeToPage(context, const SampleConversationPage());
      },
      onDismiss: () {
        HomeSampleConversation.track(const HomeSampleConversationDismissed());
        onDismiss();
      },
    );
  }
}

/// "Sample", so the row and its page are never mistaken for the owner's own recording.
class SampleLabel extends StatelessWidget {
  const SampleLabel({super.key});

  @override
  Widget build(BuildContext context) => Container(
        key: const ValueKey('home_sample_conversation_label'),
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xs, vertical: 2),
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.pillAll),
        child: Text(
          context.l10n.homeSampleConversationLabel,
          style: OmiType.caption.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w600),
          maxLines: 1,
        ),
      );
}

/// The sample, read-only, laid out like a conversation page: title, a Sample chip, Summary and
/// Transcript. No share, reprocess, merge, delete, Ask Omi or task creation; the task's check is
/// this page's own state and goes nowhere.
class SampleConversationPage extends StatefulWidget {
  const SampleConversationPage({super.key});

  @override
  State<SampleConversationPage> createState() => _SampleConversationPageState();
}

class _SampleConversationPageState extends State<SampleConversationPage> with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 2, vsync: this);
  bool _taskDone = false;

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: const OmiPageBar(
        automaticallyImplyLeading: false,
        leading: Center(child: OmiBackButton.circled()),
        titleSpacing: 0,
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.md, OmiSpacing.sm),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(l10n.homeSampleConversationTitle,
                    style: OmiType.title1.copyWith(height: 1.15, letterSpacing: -0.4)),
                const SizedBox(height: 14),
                ConversationDetailChip(
                  key: const ValueKey('sample_conversation_chip'),
                  icon: const Text(HomeSampleConversation.emoji),
                  label: l10n.homeSampleConversationLabel,
                ),
              ],
            ),
          ),
          ConversationDetailTabs(controller: _tabs, onTap: _tabs.animateTo, showVisibility: false),
          Expanded(
            child: TabBarView(
              controller: _tabs,
              children: [_summary(context), _transcript(context)],
            ),
          ),
        ],
      ),
    );
  }

  Widget _summary(BuildContext context) {
    final l10n = context.l10n;
    return ListView(
      key: const ValueKey('sample_conversation_summary'),
      padding: const EdgeInsets.all(OmiSpacing.md),
      children: [
        Text(
          l10n.homeSampleConversationSummary,
          style: OmiType.body.copyWith(color: ConversationDetailInk.words, height: 1.5),
        ),
        const SizedBox(height: OmiSpacing.lg),
        Semantics(
          header: true,
          child: Row(
            children: [
              ExcludeSemantics(child: Icon(Icons.checklist_rounded, size: 18, color: OmiColors.textSecondary)),
              const SizedBox(width: OmiSpacing.xs),
              Text(l10n.tasks,
                  style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w600)),
            ],
          ),
        ),
        const SizedBox(height: OmiSpacing.sm),
        DecoratedBox(
          decoration: BoxDecoration(border: Border.all(color: OmiColors.border), borderRadius: OmiRadius.lgAll),
          child: Semantics(
            label: l10n.homeSampleConversationTask,
            value: _taskDone ? l10n.completedStatus : l10n.notCompletedStatus,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  IconButton(
                    key: const ValueKey('sample_conversation_task_toggle'),
                    tooltip: _taskDone ? l10n.reopenTask : l10n.completeTask,
                    onPressed: () => setState(() => _taskDone = !_taskDone),
                    icon: Icon(_taskDone ? Icons.check_circle : Icons.radio_button_unchecked),
                    color: _taskDone ? OmiColors.success : OmiColors.textTertiary,
                    constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                    padding: EdgeInsets.zero,
                  ),
                  const SizedBox(width: OmiSpacing.sm),
                  Expanded(
                    child: Padding(
                      padding: const EdgeInsets.only(top: 4),
                      child: Text(
                        l10n.homeSampleConversationTask,
                        style: OmiType.callout.copyWith(
                          color: _taskDone ? OmiColors.textSecondary : OmiColors.textPrimary,
                          decoration: _taskDone ? TextDecoration.lineThrough : null,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _transcript(BuildContext context) {
    final l10n = context.l10n;
    final other = l10n.speakerWithId('1');
    final lines = [
      (other, false, l10n.homeSampleConversationLine1),
      (l10n.you, true, l10n.homeSampleConversationLine2),
      (other, false, l10n.homeSampleConversationLine3),
    ];
    return ListView(
      key: const ValueKey('sample_conversation_transcript'),
      padding: const EdgeInsets.all(OmiSpacing.md),
      children: [
        for (final (speaker, isUser, words) in lines)
          Padding(
            padding: const EdgeInsets.only(bottom: OmiSpacing.md),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  speaker,
                  style: OmiType.footnote.copyWith(
                    color: isUser ? OmiColors.textPrimary : OmiColors.textTertiary,
                    fontWeight: FontWeight.w600,
                    height: 1.3,
                  ),
                ),
                const SizedBox(height: OmiSpacing.xxs),
                Text(
                  words,
                  style: OmiType.body.copyWith(
                    color: isUser ? OmiColors.textPrimary : OmiColors.textPrimary.withValues(alpha: 0.8),
                    height: 1.5,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}
