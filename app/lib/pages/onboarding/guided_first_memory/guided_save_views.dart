import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/widgets/extensions/string.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/pages/memories/widgets/memory_edit_sheet.dart';
import 'package:omi/pages/onboarding/guided_first_memory/first_memory_results.dart';
import 'package:omi/pages/onboarding/guided_first_memory/whole_word_text.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The guided recording after its questions: Saving, then What Omi saved (with Edit), or one of its
/// calm states. [watcher] is null when nothing was heard (nothing to save).
class GuidedSaveCard extends StatefulWidget {
  const GuidedSaveCard({
    super.key,
    required this.watcher,
    required this.accountName,
    required this.heard,
    required this.helpLabels,
    required this.showContinue,
    required this.onDone,
    this.onEditOpened,
  });

  final GuidedSaveWatcher? watcher;

  /// The reader's first name, or empty.
  final String accountName;

  /// What Omi heard, shown on Saving.
  final String heard;

  /// The chips picked on question 2, in order.
  final List<String> helpLabels;

  /// Saving has run long enough that the reader may leave it ([GuidedFirstMemoryStep.continueAfter]).
  final bool showContinue;

  /// [made] is true when the talk was handed over to become a conversation.
  final void Function({required bool made}) onDone;

  /// The reader opened Edit on a memory (for the step's events).
  final VoidCallback? onEditOpened;

  @override
  State<GuidedSaveCard> createState() => _GuidedSaveCardState();
}

class _GuidedSaveCardState extends State<GuidedSaveCard> {
  /// On Done, so "Memory deleted · Undo" can sit above it ([_footerHeight]).
  final _doneKey = GlobalKey();

  @override
  Widget build(BuildContext context) {
    final watcher = widget.watcher;
    if (watcher == null) return _card(context, GuidedSaveState.nothingSaved, const []);
    return ListenableBuilder(
      listenable: Listenable.merge([watcher, context.read<MemoriesProvider>()]),
      builder: (context, _) {
        final provider = context.read<MemoriesProvider>();
        // A delete waiting out its Undo hides the row; Undo brings it back.
        final shown = watcher.memories.where((m) => provider.isMemoryVisible(m.id)).toList();
        return _card(context, watcher.state, shown);
      },
    );
  }

  Widget _card(BuildContext context, GuidedSaveState state, List<Memory> shown) {
    final l10n = context.l10n;
    final GuidedSaveCard(:watcher, :accountName, :heard, :helpLabels, :showContinue, :onDone, :onEditOpened) = widget;
    final named = accountName.isNotEmpty;
    final (eyebrow, title, content, footer) = switch (state) {
      GuidedSaveState.saving => (
          null,
          l10n.guidedFirstMemorySavingTitle,
          [
            _hint(l10n.guidedFirstMemorySavingBody),
            if (heard.isNotEmpty) ...[
              const SizedBox(height: OmiSpacing.lg),
              _eyebrow(l10n.guidedFirstMemoryYouSaid),
              Text(heard, style: OmiType.subhead),
            ],
            const SizedBox(height: OmiSpacing.lg),
            const OmiSpinner(size: OmiSpinnerSize.small),
          ],
          [
            if (showContinue) ...[
              _hint(l10n.guidedFirstMemorySavingContinueHint),
              _primary(l10n.continueButton, () => onDone(made: true)),
            ],
          ],
        ),
      GuidedSaveState.found => (
          l10n.guidedFirstMemorySavedEyebrow,
          named ? l10n.guidedFirstMemoryGotItName(accountName) : l10n.guidedFirstMemoryGotIt,
          [
            // Every row deleted: say what happens next instead of showing an empty list.
            _hint(shown.isEmpty ? l10n.guidedFirstMemoryNothingBody : l10n.guidedFirstMemorySavedBody),
            const SizedBox(height: OmiSpacing.md),
            for (final memory in shown)
              _MemoryRow(memory: memory, watcher: watcher!, footerHeight: _footerHeight, onOpened: onEditOpened),
            if (helpLabels.isNotEmpty) _hint(l10n.guidedFirstMemoryHelpWith(helpLabels.join(', '))),
          ],
          [KeyedSubtree(key: _doneKey, child: _primary(l10n.done, () => onDone(made: true)))],
        ),
      GuidedSaveState.stillWriting => (
          l10n.guidedFirstMemoryStillEyebrow,
          named ? l10n.guidedFirstMemoryAlmostName(accountName) : l10n.guidedFirstMemoryAlmost,
          [
            _hint(l10n.guidedFirstMemoryStillBody),
            // The spinner and "If they arrive now, they'll show up here" only while still checking:
            // once it stops, nothing spins forever.
            if (watcher!.stillChecking) ...[
              const SizedBox(height: OmiSpacing.md),
              OmiSpinner(size: OmiSpinnerSize.small, label: l10n.saving),
              const SizedBox(height: OmiSpacing.md),
              _hint(l10n.guidedFirstMemoryStillNote),
            ],
          ],
          [_primary(l10n.continueButton, () => onDone(made: true))],
        ),
      GuidedSaveState.failed => (
          l10n.guidedFirstMemorySavedEyebrow,
          named ? l10n.guidedFirstMemoryGotItName(accountName) : l10n.guidedFirstMemoryGotIt,
          [
            _hint(l10n.guidedFirstMemoryLoadFailed),
            const SizedBox(height: OmiSpacing.xs),
            _hint(l10n.guidedFirstMemoryLoadFailedNote),
          ],
          [
            _primary(l10n.tryAgain, watcher!.retry),
            const SizedBox(height: OmiSpacing.xxs),
            OmiButton.tertiary(
              key: const Key('guided_first_memory_continue'),
              label: l10n.continueButton,
              expand: true,
              onPressed: () => onDone(made: true),
            ),
          ],
        ),
      GuidedSaveState.nothingSaved => (
          l10n.guidedFirstMemoryNothingEyebrow,
          named ? l10n.guidedFirstMemoryNoProblemName(accountName) : l10n.guidedFirstMemoryNoProblem,
          [_hint(l10n.guidedFirstMemoryNothingBody)],
          // Nothing heard, or Omi kept nothing: no conversation was made from this step.
          [_primary(l10n.continueButton, () => onDone(made: watcher != null))],
        ),
    };
    return OnboardingStep(
      card: OnboardingCard(
        key: ValueKey('guided_first_memory_${state.name}'),
        crossAxisAlignment: CrossAxisAlignment.start,
        content: [
          // Read the change out once (Saving → saved / still writing / couldn't load), not every rebuild.
          CaptureStateAnnouncement(
            message: _announcement(context, state, shown.length),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (eyebrow != null) _eyebrow(eyebrow),
                Semantics(header: true, child: WholeWordText(title, style: OmiType.title1)),
                const SizedBox(height: OmiSpacing.xs),
                ...content,
              ],
            ),
          ),
        ],
        footer: [const SizedBox(height: OmiSpacing.md), ...footer],
      ),
    );
  }

  /// From the top of Done down to the bottom safe area: how far "Memory deleted · Undo" is lifted, so it
  /// never covers Done.
  double _footerHeight() {
    final done = _doneKey.currentContext?.findRenderObject();
    if (done is! RenderBox || !done.hasSize) return 0;
    final media = MediaQuery.of(context);
    final below = media.size.height - done.localToGlobal(Offset.zero).dy - media.viewPadding.bottom;
    return below.clamp(0, media.size.height / 2).toDouble();
  }

  String _announcement(BuildContext context, GuidedSaveState state, int count) {
    final l10n = context.l10n;
    return switch (state) {
      GuidedSaveState.saving => l10n.guidedFirstMemorySavingTitle,
      GuidedSaveState.found => l10n.guidedFirstMemorySavedCount(count),
      GuidedSaveState.stillWriting => l10n.guidedFirstMemoryStillBody,
      GuidedSaveState.failed => l10n.guidedFirstMemoryLoadFailed,
      GuidedSaveState.nothingSaved => l10n.guidedFirstMemoryNothingBody,
    };
  }

  static Widget _primary(String label, VoidCallback onPressed) => OmiButton(
        key: const Key('guided_first_memory_primary'),
        label: label,
        expand: true,
        onPressed: onPressed,
      );

  static Widget _eyebrow(String text) => Padding(
        padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
        child: Text(text, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
      );

  static Widget _hint(String text) => Padding(
        padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
        child: Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45)),
      );
}

/// One saved memory in a soft card: its words and Edit (Omi's own edit sheet, with Delete and Undo
/// inside).
class _MemoryRow extends StatelessWidget {
  const _MemoryRow({required this.memory, required this.watcher, required this.footerHeight, this.onOpened});

  final Memory memory;
  final GuidedSaveWatcher watcher;

  /// How tall the buttons under the list are, so the sheet's toasts clear them.
  final double Function() footerHeight;
  final VoidCallback? onOpened;

  Future<void> _edit(BuildContext context) async {
    onOpened?.call();
    watcher.stopLooking();
    final provider = context.read<MemoriesProvider>();
    final before = memory.content;
    await showMemoryQuickEditSheet(context, memory, provider, feedbackClearance: footerHeight());
    // What the reader saved shows at once: Omi's edit changes this row, or saves a new row for it.
    final replacement = provider.editReplacementFor(memory.id);
    final saved = replacement != null || memory.content != before;
    if (saved) watcher.recordEdit(memory, replacement: replacement);
    await watcher.refresh();
    // Closed without saving: memories still being written keep joining the list.
    if (!saved) watcher.resumeLooking();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // Each memory in its own soft card: the saved memories are the payoff, so they read as things kept.
    return Container(
      margin: const EdgeInsets.only(bottom: OmiSpacing.sm),
      padding: const EdgeInsets.only(left: OmiSpacing.md, top: OmiSpacing.xs, bottom: OmiSpacing.xs),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.mdAll),
      child: Row(
        children: [
          Expanded(child: WholeWordText(memory.content.decodeString, style: OmiType.headline)),
          const SizedBox(width: OmiSpacing.sm),
          // "Edit: <memory>", so a screen reader knows which memory each Edit opens.
          Semantics(
            button: true,
            label: l10n.guidedFirstMemoryEditMemory(memory.content.decodeString),
            excludeSemantics: true,
            onTap: () => _edit(context),
            child: OmiButton.tertiary(
              key: ValueKey('guided_first_memory_edit_${memory.id}'),
              label: l10n.edit,
              onPressed: () => _edit(context),
            ),
          ),
        ],
      ),
    );
  }
}
