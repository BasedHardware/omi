import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/l10n_extensions.dart';

class CustomVocabularyPage extends StatefulWidget {
  const CustomVocabularyPage({super.key});

  @override
  State<CustomVocabularyPage> createState() => _CustomVocabularyPageState();
}

class _CustomVocabularyPageState extends State<CustomVocabularyPage> {
  final TextEditingController _vocabularyController = TextEditingController();

  // Debounced deletion
  final Set<String> _pendingDeletions = {};
  Timer? _deletionDebounceTimer;
  VoidCallback? _runDeletionBatch;
  bool _isDeletingBatch = false;

  @override
  void dispose() {
    _vocabularyController.dispose();
    // Leaving the page within the debounce window must still delete the queued words, not drop them. The batch starts
    // in a microtask because removing a word notifies listeners, which must not happen while the tree is torn down.
    if (_deletionDebounceTimer?.isActive ?? false) {
      _deletionDebounceTimer!.cancel();
      scheduleMicrotask(_runDeletionBatch!);
    }
    super.dispose();
  }

  Widget _buildVocabularyCard(UserProvider userProvider) {
    final l10n = context.l10n;
    final isDisabled = _isDeletingBatch || userProvider.isUpdatingVocabulary;
    final isAdding = userProvider.isUpdatingVocabulary && !_isDeletingBatch;
    final words = userProvider.transcriptionVocabulary;

    return Container(
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Header row with icon
          Row(
            children: [
              Container(
                width: 40,
                height: 40,
                decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.mdAll),
                child: Center(child: FaIcon(FontAwesomeIcons.book, color: OmiColors.textSecondary, size: 16)),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Flexible(
                          child: Text(l10n.addWords, style: OmiType.callout.copyWith(fontWeight: FontWeight.w500)),
                        ),
                        const SizedBox(width: OmiSpacing.xs),
                        Semantics(
                          label: l10n.vocabularyWordCount(words.length),
                          excludeSemantics: true,
                          child: Container(
                            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xs, vertical: OmiSpacing.xxs),
                            decoration: BoxDecoration(color: OmiColors.surface3, borderRadius: OmiRadius.smAll),
                            child: Text(
                              '${words.length}',
                              style: OmiType.caption.copyWith(
                                color: OmiColors.textSecondary,
                                fontWeight: FontWeight.w500,
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 2),
                    Text(l10n.addWordsDesc, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: OmiSpacing.lg),

          // Input field
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _vocabularyController,
                  enabled: !isAdding,
                  // A single-line field strips pasted newlines before we can split the list.
                  minLines: 1,
                  maxLines: 2,
                  textInputAction: TextInputAction.done,
                  style: OmiType.subhead,
                  decoration: InputDecoration(
                    hintText: l10n.vocabularyHint,
                    hintStyle: OmiType.subhead.copyWith(color: OmiColors.textTertiary),
                    filled: true,
                    fillColor: OmiColors.surface2,
                    contentPadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: 14),
                    border: const OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide.none),
                    enabledBorder: const OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide.none),
                    focusedBorder: OutlineInputBorder(
                      borderRadius: OmiRadius.mdAll,
                      borderSide: BorderSide(color: OmiColors.border),
                    ),
                  ),
                  onSubmitted: isAdding ? null : (value) => _addWord(userProvider),
                ),
              ),
              const SizedBox(width: OmiSpacing.xs),
              if (isAdding)
                const SizedBox(
                  width: kOmiMinTapTarget,
                  height: kOmiMinTapTarget,
                  child: Center(child: OmiSpinner(size: OmiSpinnerSize.small)),
                )
              else
                OmiIconButton.filled(
                  icon: const FaIcon(FontAwesomeIcons.plus, size: 16),
                  label: l10n.add,
                  fillColor: OmiColors.surface2,
                  diameter: kOmiMinTapTarget,
                  onPressed: userProvider.isUpdatingVocabulary ? null : () => _addWord(userProvider),
                ),
            ],
          ),

          // Words chips section
          if (words.isNotEmpty) ...[
            const SizedBox(height: OmiSpacing.lg),
            Divider(height: 1, color: OmiColors.border),
            const SizedBox(height: OmiSpacing.md),
            Wrap(
              spacing: OmiSpacing.xs,
              runSpacing: OmiSpacing.xs,
              children: words.map((word) {
                final isPendingDelete = _pendingDeletions.contains(word);

                return Container(
                  padding: const EdgeInsetsDirectional.only(start: 14),
                  decoration: BoxDecoration(
                    color: isPendingDelete ? OmiColors.surface1 : OmiColors.surface2,
                    borderRadius: OmiRadius.xlAll,
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      Flexible(
                        child: Padding(
                          padding: const EdgeInsets.symmetric(vertical: OmiSpacing.sm),
                          child: Text(
                            word,
                            style: OmiType.subhead.copyWith(
                              color: isPendingDelete ? OmiColors.textTertiary : OmiColors.textPrimary,
                              fontWeight: FontWeight.w500,
                            ),
                          ),
                        ),
                      ),
                      if (isPendingDelete)
                        SizedBox(
                          width: kOmiMinTapTarget,
                          height: kOmiMinTapTarget,
                          child: Center(child: OmiSpinner(size: OmiSpinnerSize.small, color: OmiColors.textTertiary)),
                        )
                      else
                        OmiIconButton.filled(
                          icon: const Icon(Icons.close, size: 12),
                          label: l10n.removeVocabularyWord(word),
                          color: OmiColors.textSecondary,
                          fillColor: OmiColors.surface3,
                          diameter: 20,
                          onPressed: isDisabled ? null : () => _queueWordDeletion(userProvider, word),
                        ),
                    ],
                  ),
                );
              }).toList(),
            ),
          ],
        ],
      ),
    );
  }

  Future<void> _addWord(UserProvider userProvider) async {
    final input = _vocabularyController.text;
    if (input.trim().isEmpty) return;

    final words = input.split(RegExp(r'[,，、\r\n]')).map((w) => w.trim()).where((w) => w.isNotEmpty).toList();

    if (words.isEmpty) return;

    final success = await userProvider.addVocabularyWords(words);
    if (!mounted) return;

    // Keep the typed words until they are saved, so a failed save can be retried. False with every word already in
    // the list only means there was nothing new to save.
    if (!success && !words.every(userProvider.transcriptionVocabulary.contains)) {
      OmiFeedback.error(context, context.l10n.failedToSaveCheckConnection);
      return;
    }

    _vocabularyController.clear();
    if (success) {
      context.read<CaptureProvider>().onTranscriptionSettingsChanged();
    }
  }

  void _queueWordDeletion(UserProvider userProvider, String word) {
    setState(() {
      _pendingDeletions.add(word);
    });

    // Cancel existing timer and start new one (debounce)
    _deletionDebounceTimer?.cancel();
    // Read now: dispose() may run the batch once the page can no longer look providers up.
    final captureProvider = context.read<CaptureProvider>();
    _runDeletionBatch = () => _executeBatchDeletion(userProvider, captureProvider);
    _deletionDebounceTimer = Timer(const Duration(seconds: 1), _runDeletionBatch!);
  }

  Future<void> _executeBatchDeletion(UserProvider userProvider, CaptureProvider captureProvider) async {
    if (_pendingDeletions.isEmpty) return;

    // After dispose() the words are still removed; only the page updates are skipped.
    if (mounted) {
      setState(() {
        _isDeletingBatch = true;
      });
    }

    final wordsToDelete = List<String>.from(_pendingDeletions);
    bool anySuccess = false;
    bool anyFailed = false;

    for (final word in wordsToDelete) {
      final success = await userProvider.removeVocabularyWord(word);
      if (success) {
        anySuccess = true;
      } else {
        anyFailed = true;
      }
    }

    if (anySuccess) {
      captureProvider.onTranscriptionSettingsChanged();
    }

    if (mounted) {
      setState(() {
        _pendingDeletions.clear();
        _isDeletingBatch = false;
      });

      // A word that could not be removed shows its chip again; say why instead of restoring it silently.
      if (anyFailed) {
        OmiFeedback.error(context, context.l10n.failedToSaveCheckConnection);
      }
    } else if (anyFailed) {
      // The page is gone, so report the failure over whatever is showing now.
      final l10n = globalNavigatorKey.currentContext?.l10n;
      if (l10n != null) AppSnackbar.showSnackbarError(l10n.failedToSaveCheckConnection);
    }
  }

  @override
  Widget build(BuildContext context) {
    PlatformManager.instance.analytics.pageOpened('Custom Vocabulary');

    return GestureDetector(
      onTap: () => FocusScope.of(context).unfocus(),
      child: Scaffold(
        appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(context.l10n.customVocabularyTitle)),
        body: Consumer<UserProvider>(
          builder: (context, userProvider, _) {
            return SingleChildScrollView(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg, vertical: OmiSpacing.xs),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const SizedBox(height: OmiSpacing.md),
                  _buildVocabularyCard(userProvider),
                  const SizedBox(height: OmiSpacing.xxl),
                ],
              ),
            );
          },
        ),
      ),
    );
  }
}
