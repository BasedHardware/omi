import 'dart:async';

import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:cached_network_image/cached_network_image.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/pages/apps/app_detail/app_detail.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';
import 'package:omi/pages/conversations/home_rows.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_markdown_widget.dart';
import 'package:omi/pages/conversation_detail/widgets/note_sections_sliver.dart';
import 'package:omi/pages/conversation_detail/widgets/summarized_apps_sheet.dart';
import 'package:omi/pages/conversation_detail/widgets/summary_generation.dart';
import 'package:omi/services/experiments/summary_generation_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/widgets/extensions/string.dart';
import 'package:omi/widgets/omi_map_preview.dart';
import 'maps_util.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/pages/held_audio/allowance_block_observation.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

/// The detail page's length label: the same rule and format as the conversation list row
/// ([ServerConversation.getDurationInSeconds], [OmiDuration.compact]), so both always agree.
/// Empty when there is no measurable length.
String conversationDurationLabel(ServerConversation conversation, [AppLocalizations? l10n]) {
  final seconds = conversation.getDurationInSeconds();
  if (seconds <= 0) return '';
  return OmiDuration.compact(seconds, l10n);
}

/// The conversation title, edited in place.
///
/// Up to three lines at the page's title size, with a Done key; a longer title ends in an ellipsis
/// until it is edited (a text field would cut it off mid-line); an empty title shows the "Untitled
/// Conversation" placeholder. The edit is saved when editing ends — Done, or tapping away — and the
/// outcome is announced ("Saved" / an error that restores the old title). Blank or unchanged text is
/// not saved.
class ConversationTitleField extends StatefulWidget {
  final TextStyle style;
  final TextEditingController? controller;
  final FocusNode? focusNode;

  /// Shown while the title is empty; "Untitled Conversation" when null.
  final String? hintText;

  /// Maps the stored title to the text drawn at rest (citation debris repaired). Editing and
  /// saving always use the controller's stored text.
  final String Function(String)? displayText;

  /// For the stored title, what stands in its place at rest while the conversation is being named
  /// ("Generating title…"); null when it has a title to show.
  final String? Function(String)? generatingLabel;

  const ConversationTitleField({
    super.key,
    required this.style,
    required this.controller,
    required this.focusNode,
    this.hintText,
    this.displayText,
    this.generatingLabel,
  });

  @override
  State<ConversationTitleField> createState() => _ConversationTitleFieldState();
}

class _ConversationTitleFieldState extends State<ConversationTitleField> {
  @override
  void initState() {
    super.initState();
    widget.focusNode?.addListener(_onFocusChanged);
    widget.controller?.addListener(_onTextChanged);
  }

  @override
  void didUpdateWidget(ConversationTitleField oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.focusNode != widget.focusNode) {
      oldWidget.focusNode?.removeListener(_onFocusChanged);
      widget.focusNode?.addListener(_onFocusChanged);
    }
    if (oldWidget.controller != widget.controller) {
      oldWidget.controller?.removeListener(_onTextChanged);
      widget.controller?.addListener(_onTextChanged);
    }
  }

  @override
  void dispose() {
    widget.focusNode?.removeListener(_onFocusChanged);
    widget.controller?.removeListener(_onTextChanged);
    super.dispose();
  }

  void _onTextChanged() {
    if (mounted) setState(() {});
  }

  void _onFocusChanged() {
    if (mounted) setState(() {});
    if (widget.focusNode?.hasFocus ?? true) return;
    _save();
  }

  Future<void> _save() async {
    final controller = widget.controller;
    if (controller == null) return;
    final l10n = context.l10n;
    final saved = await context.read<ConversationDetailProvider>().saveTitle(controller.text);
    if (!mounted || saved == null) return;
    if (saved) {
      OmiFeedback.confirm(context, l10n.saved);
    } else {
      OmiFeedback.error(context, l10n.failedToUpdateConversationTitle);
    }
  }

  String _atRestText(String stored) {
    final shown = widget.displayText?.call(stored) ?? stored;
    // A stored title that was only citation debris reads as untitled, never as the raw debris.
    return shown.isNotEmpty ? shown : (widget.hintText ?? context.l10n.untitledConversation);
  }

  @override
  Widget build(BuildContext context) {
    final text = widget.controller?.text ?? '';
    // At rest the title is drawn as text so a long one ends in "…" instead of being cut off; the
    // field stays underneath (invisible) so a tap still lands in it and starts editing.
    final preview = widget.displayText?.call(text) ?? text;
    final focused = widget.focusNode?.hasFocus ?? false;
    final generating = focused ? null : widget.generatingLabel?.call(text);
    final atRest = !focused && (text.isNotEmpty || preview.isNotEmpty || generating != null);
    final field = _buildField(context, atRest: atRest);
    if (!atRest) return field;
    return Stack(
      children: [
        SizedBox(
          width: double.infinity,
          child: IgnorePointer(
            child: ExcludeSemantics(
              child: OmiCrossFade(
                child: generating != null
                    ? Align(
                        key: const Key('conversation_title_generating'),
                        alignment: AlignmentDirectional.centerStart,
                        heightFactor: 1,
                        child: OmiLightSweepText(generating, style: widget.style, maxLines: 1),
                      )
                    : Text(
                        _atRestText(text),
                        key: const Key('conversation_title_at_rest'),
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: widget.style,
                      ),
              ),
            ),
          ),
        ),
        Positioned.fill(
          child: Semantics(
            label: generating ?? (text.isEmpty ? preview : null),
            child: Opacity(opacity: 0, alwaysIncludeSemantics: true, child: field),
          ),
        ),
      ],
    );
  }

  Widget _buildField(BuildContext context, {required bool atRest}) {
    return TextField(
      keyboardType: TextInputType.text,
      textInputAction: TextInputAction.done,
      minLines: 1,
      maxLines: 3,
      // At rest a drag that starts on the title scrolls the page, not the title inside its box.
      scrollPhysics: atRest ? const NeverScrollableScrollPhysics() : null,
      focusNode: widget.focusNode,
      controller: widget.controller,
      onSubmitted: (_) => widget.focusNode?.unfocus(),
      decoration: InputDecoration(
        border: const OutlineInputBorder(borderSide: BorderSide.none),
        contentPadding: EdgeInsets.zero,
        isDense: true,
        hintText: widget.hintText ?? context.l10n.untitledConversation,
        hintMaxLines: 1,
        hintStyle: widget.style.copyWith(color: OmiColors.textTertiary),
      ),
      style: widget.style,
    );
  }
}

class ReprocessDiscardedWidget extends StatelessWidget {
  const ReprocessDiscardedWidget({super.key});

  @override
  Widget build(BuildContext context) {
    return Consumer<ConversationDetailProvider>(
      builder: (context, provider, child) {
        if (provider.loadingReprocessConversation && provider.reprocessConversationId == provider.conversation.id) {
          return Padding(
            padding: const EdgeInsets.only(top: 18.0),
            child: OmiLoadingState(
              label: provider.conversation.discarded
                  ? context.l10n.summarizingConversation
                  : context.l10n.resummarizingConversation,
            ),
          );
        }
        return _SummaryCallToAction(
          message: context.l10n.nothingInterestingRetry,
          actionLabel: context.l10n.summarize,
          onPressed: () => provider.reprocessConversation(),
        );
      },
    );
  }
}

/// Whether an empty Summary tab shows the failed-processing slot: Retry, or the not-transcribed
/// notice once the server said a summary retry cannot help. The held detail copy carries no
/// Home step and is not retryable, so the not-transcribed answer itself must open the slot;
/// otherwise the tab would offer "Generate Summary", which can only be answered 409 again.
bool summaryRetrySlotApplies(ServerConversation conversation) {
  if (conversation.isTranscriptionAllowanceHeld || conversation.isAdmittedForTranscription) return false;
  return TranscriptionPendingConversations.shows(conversation) ||
      (isFailedConversation(conversation) && !conversation.discarded && !conversation.isLocked) ||
      conversation.showsSummaryRetry ||
      (conversation.status == ConversationStatus.failed && !conversation.discarded && !conversation.isLocked);
}

/// The step a server-side processing pass is on, as one line: on v3 the step itself
/// ("Transcribing…", then "Writing summary…"), otherwise "Processing conversation…". Null when the
/// conversation is not being worked on.
String? conversationProgressLabel(AppLocalizations l10n, ServerConversation? conversation, {required bool v3}) {
  final tile = v3 ? conversation?.v3?.tileState : null;
  if (tile == ConversationTileState.transcribing) return l10n.homeStepTranscribing;
  if (tile == ConversationTileState.writing) return l10n.writingSummaryStatus;
  if (conversation?.status == ConversationStatus.processing) return l10n.processingConversationProgress;
  return null;
}

/// Who shows the open conversation's processing on the tab on screen. The activity strip and the
/// tab bodies all read this one answer, so the page shows one loader, the strip or the tab's centred
/// one and never both, and nothing spins beside a Try Again.
enum ProcessingSurface {
  /// The tab shows content, a failure or nothing of its own: the strip reports any processing.
  strip,

  /// The tab's centred loader names the step; the strip stays out.
  loader,

  /// The detail read failed: the tab offers Try Again and nothing spins until it is tapped.
  readFailed,

  /// The strip's re-reads ran out: its "Still working on it" with Try Again is the one surface, and
  /// the tab's loader slot stays empty until it is tapped.
  paused,

  /// The v3 live section stands in for the summary with its own progress, Try Again or text; the
  /// strip stays out.
  liveSection,
}

/// [ProcessingSurface] for the Summary tab. [liveSection] says the v3 `LiveSummarySection` stands in
/// for the summary (the Summary tab's `liveWanted`); it shows the centred loader exactly while the
/// transcript is still arriving, whatever summary is stored.
ProcessingSurface summaryProcessingSurface(ConversationDetailProvider provider, {required bool liveSection}) {
  final conversation = provider.conversationOrNull;
  if (conversation == null || conversation.discarded) return ProcessingSurface.strip;
  if (liveSection) {
    if (provider.detailAccessUnavailable) return ProcessingSurface.strip;
    if (conversation.v3?.tileState != ConversationTileState.transcribing) return ProcessingSurface.liveSection;
    return _processingSlot(provider);
  }
  if (provider.isReprocessingOpenConversation) return ProcessingSurface.strip;
  if (provider.getDisplayedSummarySelection().kind != ConversationSummaryKind.empty) return ProcessingSurface.strip;
  if (conversation.isTranscriptionAllowanceHeld) return ProcessingSurface.strip;
  final failure = SummaryGenerationV2Gate.isEnabled ? provider.summaryFailure : null;
  if (failure != null && !conversation.isAdmittedForTranscription) return ProcessingSurface.strip;
  if (summaryRetrySlotApplies(conversation)) return ProcessingSurface.strip;
  if (!conversation.isAdmittedForTranscription && conversation.status != ConversationStatus.processing) {
    return ProcessingSurface.strip;
  }
  return _processingSlot(provider);
}

/// [ProcessingSurface] for the Transcript tab: a centred loader while no lines, photos or imported
/// text are here yet and they load or the server still works on the conversation; Try Again when
/// the read failed.
ProcessingSurface transcriptProcessingSurface(ConversationDetailProvider provider) {
  final conversation = provider.conversationOrNull;
  if (conversation == null || conversation.transcriptSegments.isNotEmpty || conversation.photos.isNotEmpty) {
    return ProcessingSurface.strip;
  }
  if ((conversation.externalIntegration?.text ?? '').trim().isNotEmpty) return ProcessingSurface.strip;
  return switch (provider.detailLoad) {
    ConversationDetailLoad.loading => ProcessingSurface.loader,
    ConversationDetailLoad.failed => ProcessingSurface.readFailed,
    ConversationDetailLoad.idle =>
      transcriptStillProcessing(provider, conversation) ? _processingSlot(provider) : ProcessingSurface.strip,
  };
}

/// A tab that would spin: Try Again after a failed read, the empty slot under the strip's paused
/// notice, or the loader.
ProcessingSurface _processingSlot(ConversationDetailProvider provider) {
  if (provider.detailLoad == ConversationDetailLoad.loading) return ProcessingSurface.loader;
  if (provider.detailLoad == ConversationDetailLoad.failed) return ProcessingSurface.readFailed;
  if (provider.processingReadsPaused) return ProcessingSurface.paused;
  return ProcessingSurface.loader;
}

/// The Summary tab's processing slot for [surface]: the centred loader naming the step, Try Again
/// after a failed read, or nothing under the strip's paused notice. Null for the other surfaces.
Widget? summaryProcessingSlot(
  BuildContext context,
  ProcessingSurface surface, {
  required String label,
  required FutureOr<void> Function() onRetry,
}) {
  return switch (surface) {
    ProcessingSurface.loader => Padding(
        key: const Key('summary_processing_state'),
        padding: const EdgeInsets.only(top: 18.0),
        child: OmiLoadingState(label: label),
      ),
    ProcessingSurface.readFailed => Padding(
        key: const Key('summary_load_failed'),
        padding: const EdgeInsets.only(top: OmiSpacing.xxl),
        child: OmiErrorState(message: context.l10n.couldNotLoadPage, onRetry: onRetry),
      ),
    ProcessingSurface.paused => const SizedBox.shrink(key: Key('summary_processing_paused')),
    ProcessingSurface.strip || ProcessingSurface.liveSection => null,
  };
}

/// Whether the server is still working on the open conversation, so its transcript may yet come.
bool transcriptStillProcessing(ConversationDetailProvider provider, ServerConversation conversation) =>
    conversation.status == ConversationStatus.processing ||
    conversation.status == ConversationStatus.in_progress ||
    provider.isReprocessingOpenConversation;

/// "Summary failed" with Retry, for a row the server marked retryable: its summary pass failed on
/// a transient error, so a reprocess can still succeed. Success replaces the conversation, which
/// clears the marker and removes this widget.
class SummaryRetryWidget extends StatelessWidget {
  const SummaryRetryWidget({super.key});

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<Map<String, DateTime>>(
      valueListenable: TranscriptionPendingConversations.ids,
      builder: (context, _, __) => _build(context),
    );
  }

  Widget _build(BuildContext context) {
    return Consumer<ConversationDetailProvider>(
      builder: (context, provider, child) {
        if (provider.loadingReprocessConversation && provider.reprocessConversationId == provider.conversation.id) {
          return Padding(
            padding: const EdgeInsets.only(top: 18.0),
            child: OmiLoadingState(label: context.l10n.summarizingConversation),
          );
        }
        if (TranscriptionPendingConversations.shows(provider.conversation)) {
          return _SummaryWaitingNotice(
            key: const Key('conversation_detail_transcription_pending'),
            title: TranscriptionPendingConversations.title(context.l10n, provider.conversation),
            body: TranscriptionPendingConversations.body(context.l10n, provider.conversation),
          );
        }
        return _SummaryCallToAction(
          key: const Key('conversation_detail_summary_retry'),
          message: context.l10n.conversationSummaryFailed,
          actionLabel: context.l10n.retry,
          onPressed: () => provider.reprocessConversation(),
        );
      },
    );
  }
}

/// A centred status: the server is still transcribing or gave up, so there is nothing to retry. A
/// recording held by the free allowance adds its one action (Upgrade).
class _SummaryWaitingNotice extends StatelessWidget {
  const _SummaryWaitingNotice({
    super.key,
    required this.title,
    this.body,
    this.actionLabel,
    this.onAction,
    this.secondaryLabel,
    this.onSecondary,
  });

  final String title;
  final String? body;
  final String? actionLabel;
  final Future<void> Function()? onAction;
  final String? secondaryLabel;
  final Future<void> Function()? onSecondary;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xxl),
      child: Column(
        children: [
          Text(title, style: OmiType.title3, textAlign: TextAlign.center),
          if (body != null) ...[
            const SizedBox(height: OmiSpacing.xs),
            Text(
              body!,
              style: OmiType.subhead.copyWith(color: OmiColors.textTertiary),
              textAlign: TextAlign.center,
            ),
          ],
          if (actionLabel != null && onAction != null) ...[
            const SizedBox(height: OmiSpacing.xl),
            OmiButton.secondary(key: const Key('summary_waiting_action'), label: actionLabel!, onPressed: onAction),
          ],
          if (secondaryLabel != null && onSecondary != null) ...[
            const SizedBox(height: OmiSpacing.sm),
            OmiButton.tertiary(
                key: const Key('summary_waiting_secondary'), label: secondaryLabel!, onPressed: onSecondary),
          ],
        ],
      ),
    );
  }
}

/// A centred sentence with one secondary button under it ("Summarize", "Generate Summary").
class _SummaryCallToAction extends StatelessWidget {
  const _SummaryCallToAction({super.key, required this.message, required this.actionLabel, required this.onPressed});

  final String message;
  final String actionLabel;
  final Future<void> Function() onPressed;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xxl),
      child: Column(
        children: [
          Text(message, style: OmiType.title3, textAlign: TextAlign.center),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton.secondary(label: actionLabel, onPressed: onPressed),
        ],
      ),
    );
  }
}

class AppResultDetailWidget extends StatefulWidget {
  final ConversationSummarySelection summarySelection;
  final App? app;
  final ServerConversation conversation;
  final String searchQuery;
  final int currentResultIndex;
  final void Function(ConversationSummarySelection selection, String newContent)? onSaveSummarySelection;
  final void Function(ConversationSummarySelection selection)? onEditStarted;
  final void Function(ConversationSummarySelection selection)? onEditCancelled;
  final bool Function()? canStartEditing;
  final ValueChanged<String>? onOpenSource;
  final bool asSliver;

  const AppResultDetailWidget({
    super.key,
    required this.summarySelection,
    required this.app,
    required this.conversation,
    this.searchQuery = '',
    this.currentResultIndex = -1,
    this.onSaveSummarySelection,
    this.onEditStarted,
    this.onEditCancelled,
    this.canStartEditing,
    this.onOpenSource,
    this.asSliver = false,
  });

  @override
  State<AppResultDetailWidget> createState() => _AppResultDetailWidgetState();
}

class _AppResultDetailWidgetState extends State<AppResultDetailWidget> {
  bool _isEditing = false;
  TextEditingController? _controller;
  FocusNode? _focusNode;
  ConversationSummarySelection? _editingSelection;
  String? _editingOriginalContent;

  /// The failed save whose text this editor opened with.
  UnsavedSummaryEdit? _restoredEdit;

  /// The store app the attribution row opens. The built-in template ("The Best Summarizer") is a
  /// local stand-in with no store entry, so its detail page could only fail; it gets no row.
  App? get _attributionApp {
    final app = widget.app;
    return app == null || app.id == builtInSummaryTemplateAppId ? null : app;
  }

  @override
  void dispose() {
    _controller?.dispose();
    _focusNode?.dispose();
    super.dispose();
  }

  void _startEditing(String currentContent) {
    final selection = widget.summarySelection;
    if (!selection.canEdit(widget.conversation)) return;
    if (widget.canStartEditing != null && !widget.canStartEditing!()) return;
    OmiHaptics.medium();
    // Text whose save failed comes back into the editor instead of being typed again.
    final unsaved =
        context.read<ConversationDetailProvider?>()?.unsavedSummaryEdit(widget.conversation.id, selection.appId);
    final controller = TextEditingController(text: unsaved?.content ?? currentContent);
    final focusNode = FocusNode();
    setState(() {
      _controller = controller;
      _focusNode = focusNode;
      _isEditing = true;
      _editingSelection = selection;
      _editingOriginalContent = currentContent;
      _restoredEdit = unsaved;
    });
    widget.onEditStarted?.call(selection);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      focusNode.requestFocus();
    });
  }

  void _exitEditing({bool cancelled = false}) {
    final controller = _controller;
    final focusNode = _focusNode;
    final selection = _editingSelection ?? widget.summarySelection;
    final restored = _restoredEdit;
    setState(() {
      _isEditing = false;
      _controller = null;
      _focusNode = null;
      _editingSelection = null;
      _editingOriginalContent = null;
      _restoredEdit = null;
    });
    controller?.dispose();
    focusNode?.dispose();
    if (cancelled) {
      _letGoOfRestoredEdit(restored);
      widget.onEditCancelled?.call(selection);
    }
  }

  /// Drops the kept text this editor showed, once the reader has decided. Text that failed to save
  /// for another summary, or while this editor was open, was never shown here and stays kept.
  void _letGoOfRestoredEdit(UnsavedSummaryEdit? restored) {
    if (restored == null) return;
    context.read<ConversationDetailProvider?>()?.discardUnsavedSummaryEdit(restored);
  }

  void _save() {
    final newContent = _controller?.text.trim() ?? '';
    final selection = _editingSelection ?? widget.summarySelection;
    final original = _editingOriginalContent ?? selection.content;
    if (newContent.isNotEmpty) {
      _letGoOfRestoredEdit(_restoredEdit);
      // Unchanged text still needs saving when its own save failed while the editor was open.
      final failed =
          context.read<ConversationDetailProvider?>()?.unsavedSummaryEdit(widget.conversation.id, selection.appId);
      if (newContent != original.trim() || newContent == failed?.content) {
        widget.onSaveSummarySelection?.call(selection, newContent);
      }
    }
    _exitEditing();
  }

  Widget _buildNoSummaryForApp(BuildContext context) {
    return Semantics(
      button: true,
      child: GestureDetector(
        onTap: () => showSummarizedAppsSheet(context),
        child: Text(context.l10n.noSummaryForApp, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final selection = widget.summarySelection;
    final String content = selection.content.decodeString;

    if (widget.asSliver) {
      return _buildSliver(context, content, selection);
    }

    return Container(
      margin: const EdgeInsets.only(bottom: OmiSpacing.lg),
      child: Column(
        mainAxisAlignment: MainAxisAlignment.start,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
            child: content.isEmpty
                ? _buildNoSummaryForApp(context)
                : _isEditing
                    ? _buildEditor(context)
                    : GestureDetector(
                        onDoubleTap: widget.onSaveSummarySelection == null || !selection.canEdit(widget.conversation)
                            ? null
                            : () => _startEditing(content),
                        child: ConversationMarkdownWidget(
                          content: content,
                          searchQuery: widget.searchQuery,
                          currentResultIndex: widget.currentResultIndex,
                        ),
                      ),
          ),
          if (content.isNotEmpty && !_isEditing && _attributionApp != null)
            _buildAppAttribution(context, _attributionApp!),
        ],
      ),
    );
  }

  Widget _buildEditor(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        TextField(
          controller: _controller,
          focusNode: _focusNode,
          minLines: 6,
          maxLines: 12,
          maxLength: 10000,
          style: OmiType.callout.copyWith(height: 1.5),
          decoration: InputDecoration(
            filled: true,
            fillColor: OmiColors.surface1,
            border: const OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide.none),
            contentPadding: const EdgeInsets.all(14),
            counterStyle: OmiType.caption.copyWith(color: OmiColors.textTertiary),
          ),
        ),
        const SizedBox(height: OmiSpacing.sm),
        Row(
          mainAxisAlignment: MainAxisAlignment.end,
          children: [
            OmiButton.tertiary(
              label: context.l10n.cancel,
              size: OmiButtonSize.compact,
              onPressed: () => _exitEditing(cancelled: true),
            ),
            const SizedBox(width: OmiSpacing.xs),
            OmiButton(label: context.l10n.save, size: OmiButtonSize.compact, onPressed: _save),
          ],
        ),
      ],
    );
  }
}

class GetAppsWidgets extends StatelessWidget {
  final String searchQuery;
  final int currentResultIndex;
  final void Function(ConversationSummarySelection selection, String newContent)? onSaveSummarySelection;
  final void Function(ConversationSummarySelection selection)? onEditStarted;
  final void Function(ConversationSummarySelection selection)? onEditCancelled;
  final bool Function()? canStartEditing;
  final ValueChanged<String>? onOpenSource;

  /// Switches the page to the Transcript tab (the empty state's "Read Full Transcript").
  final VoidCallback? onOpenTranscript;
  const GetAppsWidgets({
    super.key,
    this.searchQuery = '',
    this.currentResultIndex = -1,
    this.onSaveSummarySelection,
    this.onEditStarted,
    this.onEditCancelled,
    this.canStartEditing,
    this.onOpenSource,
    this.onOpenTranscript,
  });

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      // The not-transcribed answer changes which empty state applies, including when it expires.
      listenable: Listenable.merge([SummaryGenerationV2Gate.listenable, TranscriptionPendingConversations.ids]),
      builder: (context, _) => Consumer<ConversationDetailProvider>(
        builder: (context, provider, child) {
          final redesign = SummaryGenerationV2Gate.isEnabled;
          // One progress surface: while a summary is being written, the tab shows that, never the
          // summary it is about to replace (and never a second "Generate Summary").
          if (provider.isReprocessingOpenConversation) {
            return const SummaryGeneratingState();
          }
          final failure = redesign ? provider.summaryFailure : null;
          final selection = provider.getDisplayedSummarySelection();
          if (selection.kind == ConversationSummaryKind.empty) {
            final conversation = provider.conversation;
            if (conversation.isTranscriptionAllowanceHeld) {
              final l = context.l10n;
              final usage = context.watch<UsageProvider?>();
              final upgradeMinutes = heldRecordingUpgradeLimitMinutes(conversation, usage);
              Future<void> upgrade() =>
                  FreemiumSwitchHandler.openHeldRecordingUpgrade(context, source: 'held_recording_detail');
              // SCA-6157 C: this month's minutes can process this conversation now (§4, by
              // conversation). It stays waiting, in any month, until minutes or a plan process it.
              if (usage != null && usage.hasAllowanceLeft) {
                final plan = usage.subscription?.subscription.plan;
                final canUpgrade = upgradeMinutes != null ||
                    (usage.showSubscriptionUI && plan != null && !plan.isPaid && !plan.isUnknown);
                return SliverToBoxAdapter(
                  child: _SummaryWaitingNotice(
                    key: const Key('conversation_detail_held_recording'),
                    title: l.heldAudioWaitingTitle,
                    body: l.heldAudioKeptNotice,
                    actionLabel: l.processNow,
                    onAction: () => processHeldAudioWithMinutes(context, conversationId: conversation.id),
                    secondaryLabel: canUpgrade ? l.upgrade : null,
                    onSecondary: canUpgrade ? upgrade : null,
                  ),
                );
              }
              final offersUpgrade = upgradeMinutes != null;
              return SliverToBoxAdapter(
                child: AllowanceBlockObservation(
                  key: ValueKey(conversation.id),
                  subscription: offersUpgrade ? usage?.subscription : null,
                  source: AllowanceBlockShownSource.heldRecordingDetail,
                  child: _SummaryWaitingNotice(
                    key: const Key('conversation_detail_held_recording'),
                    title: l.heldAudioWaitingTitle,
                    body: l.heldAudioKeptNotice,
                    actionLabel: offersUpgrade ? l.heldAudioUpgradeToProcess : null,
                    onAction: offersUpgrade ? upgrade : null,
                  ),
                ),
              );
            }
            if (failure != null && !conversation.isAdmittedForTranscription) {
              return SliverToBoxAdapter(child: SummaryFailureCard(failure: failure));
            }
            // A failed processing pass can be retried the same way as a failed summary.
            if (summaryRetrySlotApplies(conversation)) {
              return const SliverToBoxAdapter(child: SummaryRetryWidget());
            }
            // The page's one progress surface while the server works: it names the step, and the
            // activity strip above the tabs stays out so nothing above it appears or moves. This
            // body shows only while no live section stands in for the summary.
            final v3 = context.select<ConversationsV3Provider?, bool>((p) => p?.v3 ?? false);
            final processing = summaryProcessingSlot(
              context,
              summaryProcessingSurface(provider, liveSection: false),
              label: conversationProgressLabel(context.l10n, conversation, v3: v3) ??
                  context.l10n.processingConversationProgress,
              onRetry: () => provider.refreshConversation(trackLoad: true),
            );
            if (processing != null) return SliverToBoxAdapter(child: processing);
            if (redesign) return SliverToBoxAdapter(child: SummaryEmptyState(onOpenTranscript: onOpenTranscript));
            return SliverToBoxAdapter(child: child!);
          }

          return SliverMainAxisGroup(
            slivers: [
              if (failure != null) SliverToBoxAdapter(child: SummaryFailureCard(failure: failure)),
              if (redesign && !provider.conversation.discarded)
                SliverToBoxAdapter(child: SummarySourceChips(selection: selection)),
              if (!provider.conversation.discarded)
                AppResultDetailWidget(
                  summarySelection: selection,
                  app: selection.isApp ? provider.findAppById(selection.appId) : null,
                  conversation: provider.conversation,
                  searchQuery: searchQuery,
                  currentResultIndex: currentResultIndex,
                  canStartEditing: canStartEditing,
                  onOpenSource: onOpenSource,
                  onEditStarted: onEditStarted == null ? null : (_) => onEditStarted!(selection),
                  onEditCancelled: onEditCancelled == null ? null : (_) => onEditCancelled!(selection),
                  onSaveSummarySelection: onSaveSummarySelection,
                  asSliver: true,
                ),
              const SliverToBoxAdapter(child: SizedBox(height: OmiSpacing.xs)),
            ],
          );
        },
        child: _SummaryCallToAction(
          message: context.l10n.noSummaryForConversation,
          actionLabel: context.l10n.generateSummary,
          onPressed: () {
            final provider = context.read<ConversationDetailProvider>();
            return startSummary(provider, resolvedDefaultSummaryTemplateId(provider));
          },
        ),
      ),
    );
  }
}

class GetGeolocationWidgets extends StatelessWidget {
  const GetGeolocationWidgets({super.key});

  // Helper function to shorten address - show only neighborhood/area and city
  String _getShortAddress(BuildContext context, String? fullAddress) {
    if (fullAddress == null || fullAddress.isEmpty) {
      return context.l10n.unknownLocation;
    }

    // Split address by commas
    final parts = fullAddress.split(',').map((e) => e.trim()).toList();

    // If address has multiple parts, take the last 2-3 meaningful parts
    if (parts.length >= 3) {
      // Take neighborhood/area and city (skip street address and zip code)
      return '${parts[parts.length - 3]}, ${parts[parts.length - 2]}';
    } else if (parts.length == 2) {
      return '${parts[0]}, ${parts[1]}';
    }

    return fullAddress;
  }

  @override
  Widget build(BuildContext context) {
    return Selector<ConversationDetailProvider, Geolocation?>(
      selector: (context, provider) {
        if (provider.conversation.discarded) return null;
        final geolocation = provider.conversation.geolocation;
        // Experimental design: a place with no name is not shown at all, instead of a map
        // captioned "Unknown location".
        if (ExperimentalDesign.enabled && (geolocation?.address ?? '').trim().isEmpty) return null;
        return geolocation;
      },
      builder: (context, geolocation, child) {
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: geolocation == null
              ? []
              : [
                  const SizedBox(height: 12),
                  GestureDetector(
                    onTap: () async {
                      MapsUtil.launchMap(geolocation.latitude!, geolocation.longitude!);
                    },
                    child: ClipRRect(
                      borderRadius: OmiRadius.lgAll,
                      child: SizedBox(
                        height: 200,
                        child: Stack(
                          children: [
                            // Map Image — served by the backend static-map
                            // proxy through the shared preview widget; offline
                            // or on failure it renders the pin-dot canvas.
                            OmiMapPreview(
                              key: const ValueKey('conversation_location_map'),
                              pins: [OmiMapPin(latitude: geolocation.latitude!, longitude: geolocation.longitude!)],
                              backgroundColor: OmiColors.surface2,
                            ),
                            // Gradient blur overlay from bottom
                            Positioned(
                              bottom: 0,
                              left: 0,
                              right: 0,
                              child: Container(
                                height: 80,
                                decoration: BoxDecoration(
                                  gradient: LinearGradient(
                                    begin: Alignment.bottomCenter,
                                    end: Alignment.topCenter,
                                    colors: [Colors.black.withValues(alpha: 0.6), Colors.black.withValues(alpha: 0.0)],
                                  ),
                                ),
                              ),
                            ),
                            // Location text at bottom left
                            Positioned(
                              bottom: 16,
                              left: 16,
                              right: 16,
                              child: Text(
                                _getShortAddress(context, geolocation.address?.decodeString),
                                style: OmiType.subhead.copyWith(
                                  fontWeight: FontWeight.w500,
                                  shadows: const [Shadow(offset: Offset(0, 1), blurRadius: 2, color: Colors.black)],
                                ),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                ],
        );
      },
    );
  }
}

extension _AppResultDetailWidgetSliver on _AppResultDetailWidgetState {
  Widget _buildSliver(BuildContext context, String content, ConversationSummarySelection selection) {
    if (content.isEmpty || _isEditing) {
      return SliverMainAxisGroup(
        slivers: [
          SliverToBoxAdapter(
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
              child: content.isEmpty ? _buildNoSummaryForApp(context) : _buildEditor(context),
            ),
          ),
          const SliverToBoxAdapter(child: SizedBox(height: OmiSpacing.lg)),
        ],
      );
    }

    if (selection.sections.isNotEmpty && widget.searchQuery.isEmpty) {
      return NoteSectionsSliver(
        sections: selection.sections,
        transcriptSegments: widget.conversation.transcriptSegments,
        onOpenSource: widget.onOpenSource,
        onDoubleTap: widget.onSaveSummarySelection == null || !selection.canEdit(widget.conversation)
            ? null
            : () => _startEditing(content),
      );
    }

    return SliverMainAxisGroup(
      slivers: [
        SliverPadding(
          padding: const EdgeInsets.only(bottom: OmiSpacing.lg),
          sliver: ConversationMarkdownSliver(
            content: content,
            searchQuery: widget.searchQuery,
            currentResultIndex: widget.currentResultIndex,
            onDoubleTap: widget.onSaveSummarySelection == null || !selection.canEdit(widget.conversation)
                ? null
                : () => _startEditing(content),
          ),
        ),
        if (_attributionApp != null) SliverToBoxAdapter(child: _buildAppAttribution(context, _attributionApp!)),
      ],
    );
  }

  /// The app that wrote this summary, opening its page. Omi's own summary, the built-in template and an
  /// app the catalog no longer knows have nowhere to go, so they show no row; the bottom pill names the source either way.
  Widget _buildAppAttribution(BuildContext context, App app) {
    const avatarRadius = 12.0;
    // An app without an image has nothing to fetch.
    final avatar = app.image.trim().isEmpty
        ? CircleAvatar(
            backgroundColor: OmiColors.surface3,
            radius: avatarRadius,
            child: Text(
              app.name.decodeString.characters.firstOrNull?.toUpperCase() ?? '',
              style: OmiType.caption.copyWith(fontWeight: FontWeight.w600),
            ),
          )
        : CachedNetworkImage(
            imageUrl: app.getImageUrl(),
            imageBuilder: (context, imageProvider) => CircleAvatar(
                backgroundColor: OmiColors.textPrimary, radius: avatarRadius, backgroundImage: imageProvider),
            errorWidget: (context, url, error) => CircleAvatar(
              backgroundColor: OmiColors.textPrimary,
              radius: avatarRadius,
              child: const Icon(Icons.error_outline_rounded, size: 12),
            ),
            progressIndicatorBuilder: (context, url, progress) => CircleAvatar(
              backgroundColor: OmiColors.surface2,
              radius: avatarRadius,
              child: const OmiSpinner(size: OmiSpinnerSize.small),
            ),
          );

    return Semantics(
      button: true,
      child: GestureDetector(
        onTap: () async {
          PlatformManager.instance.analytics.pageOpened('App Detail');
          await routeToPage(context, AppDetailPage(app: app));
        },
        child: Padding(
          padding: const EdgeInsets.only(top: OmiSpacing.sm, left: OmiSpacing.xxs),
          child: Row(
            children: [
              avatar,
              const SizedBox(width: OmiSpacing.xs),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      app.name.decodeString,
                      maxLines: 1,
                      style: OmiType.footnote.copyWith(fontWeight: FontWeight.w500),
                    ),
                    Text(
                      app.description.decodeString,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
                    ),
                  ],
                ),
              ),
              SizedBox(width: 42, child: Icon(Icons.arrow_forward_ios, color: OmiColors.textPrimary, size: 20)),
            ],
          ),
        ),
      ),
    );
  }
}
