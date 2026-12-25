import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/conversation_detail/widgets/live_summary_section.dart';
import 'package:omi/pages/conversation_detail/widgets/summary_generation.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/services/experiments/summary_generation_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show ConversationTab;

/// A server-side processing pass on the open conversation, under the tab row: a hairline progress
/// bar and one line saying so.
///
/// While the reader's own reprocess runs, the Summary tab's "Summarizing with …" state is the one
/// progress surface, so this draws only when another tab is on screen — a request started from the
/// Transcript tab (the ⋯ menu, the speaker refresh) still shows progress. Likewise, while the tab on
/// screen shows a processing surface of its own — the Summary tab's processing state, the v3 live
/// summary section, the Transcript tab before any lines arrive, or a failed read's Try Again — the
/// strip draws nothing: one loader, and nothing above it appears or disappears ([ProcessingSurface],
/// the one rule both read). It keeps polling; when the reads run out, "Still working on it" with Try
/// Again shows and the tab's loader slot empties, so nothing spins beside it. Over content (lines
/// shown while the summary is still written, a reprocess over an existing summary) the strip reports
/// the step still running.
///
/// While the server reports the conversation as processing, the strip re-reads it every
/// [pollInterval] (at most [maxPolls] times) so the result replaces the strip without the reader
/// leaving and coming back. When the reads run out it says it is still working, with Try Again, and
/// reads again when the app comes back to the front (X12). No read runs while the app is in the
/// background: the timer stops and restarts on resume, where the page's own re-read is the catch-up. On v3 it names the step, "Transcribing…"
/// then "Writing summary…"; the page's LiveConversationRefresher and the LiveSummarySection own
/// those reads, so the strip does not poll for them.
class ConversationActivityStrip extends StatefulWidget {
  const ConversationActivityStrip({
    super.key,
    this.pollInterval = const Duration(seconds: 5),
    this.maxPolls = 36,
    this.visibleTab = ConversationTab.summary,
  });

  final Duration pollInterval;
  final int maxPolls;

  /// The tab on screen. The Summary tab is the reprocess's primary progress surface; either tab can
  /// show a centred loader of its own, which makes this strip step aside.
  final ConversationTab visibleTab;

  @override
  State<ConversationActivityStrip> createState() => _ConversationActivityStripState();
}

class _ConversationActivityStripState extends State<ConversationActivityStrip> with WidgetsBindingObserver {
  Timer? _poll;
  String? _pollingId;
  int _polls = 0;
  bool _polling = false;

  /// A poll that stopped because the app left the front; it restarts on resume.
  bool _suspended = false;
  ConversationDetailProvider? _provider;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _poll?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) {
      if (_poll != null) _suspended = true;
      _poll?.cancel();
      _poll = null;
      return;
    }
    // The page re-reads the conversation on resume; the strip only polls again.
    if ((_provider?.processingReadsPaused ?? false) || _suspended) _resume(read: false);
  }

  /// Try Again, or back in the front: poll again with a fresh budget (Try Again also reads now).
  void _resume({bool read = true}) {
    _suspended = false;
    final provider = _provider;
    final id = _pollingId;
    if (provider == null || id == null || !mounted) return;
    provider.setProcessingReadsPaused(false);
    _start(provider, id);
    if (read) unawaited(provider.refreshConversation());
  }

  void _syncPolling(ConversationDetailProvider provider, ServerConversation? conversation) {
    _provider = provider;
    final processingId =
        conversation != null && conversation.status == ConversationStatus.processing ? conversation.id : null;
    if (processingId == _pollingId) return;
    _poll?.cancel();
    _poll = null;
    _pollingId = processingId;
    _suspended = false;
    // A new pass (or none) starts with a fresh budget; clear the old pause after this build.
    WidgetsBinding.instance.addPostFrameCallback((_) => provider.setProcessingReadsPaused(false));
    if (processingId == null) return;
    _start(provider, processingId);
  }

  void _start(ConversationDetailProvider provider, String processingId) {
    _poll?.cancel();
    _poll = null;
    _polls = 0;
    final state = WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.resumed;
    if (state != AppLifecycleState.resumed) {
      _suspended = true;
      return;
    }
    _poll = Timer.periodic(widget.pollInterval, (timer) async {
      if (!mounted || provider.conversationOrNull?.id != processingId) {
        timer.cancel();
        return;
      }
      if (_polls >= widget.maxPolls) {
        timer.cancel();
        provider.setProcessingReadsPaused(true);
        return;
      }
      // One read at a time: a slow read is not overtaken by the next tick.
      if (_polling) return;
      _polling = true;
      _polls++;
      try {
        await provider.refreshConversation();
      } finally {
        _polling = false;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    // Whether the Summary tab shows its processing state also turns on these, as it does there.
    return ListenableBuilder(
      listenable: Listenable.merge([SummaryGenerationV2Gate.listenable, TranscriptionPendingConversations.ids]),
      builder: (context, _) => _build(context),
    );
  }

  Widget _build(BuildContext context) {
    final provider = context.watch<ConversationDetailProvider>();
    final conversation = provider.conversationOrNull;
    final v3 = context.select<ConversationsV3Provider?, bool>((p) => p?.v3 ?? false);
    _syncPolling(provider, conversation);
    if (provider.processingReadsPaused && provider.detailLoad == ConversationDetailLoad.loading) {
      // A Try Again elsewhere on the page (after a failed read) started a read: resume with it.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && provider.processingReadsPaused) _resume(read: false);
      });
    }

    final l10n = context.l10n;
    String? label;
    if (provider.isReprocessingOpenConversation) {
      // Not on the tab that owns the primary progress surface: keep a global indicator so a
      // request started from this tab never runs invisibly.
      label = widget.visibleTab == ConversationTab.summary
          ? null
          : l10n.summarySummarizingWith(summarySourceName(provider, provider.reprocessingAppId, l10n));
    } else {
      label = conversationProgressLabel(l10n, conversation, v3: v3);
    }

    // One rule for the strip and the tab on screen: the strip draws only when the tab has no
    // processing surface of its own (a centred loader, a Try Again, a live summary section).
    final surface = switch (widget.visibleTab) {
      ConversationTab.summary => summaryProcessingSurface(
          provider,
          liveSection: conversation != null && v3 && LiveSummarySection.wants(conversation),
        ),
      ConversationTab.transcript => transcriptProcessingSurface(provider),
    };
    if (label != null &&
        provider.processingReadsPaused &&
        !provider.isReprocessingOpenConversation &&
        (surface == ProcessingSurface.strip || surface == ProcessingSurface.paused)) {
      // The reads ran out: no endless bar. Say it is still going, with Try Again (X12).
      return OmiPartialNotice(
        key: const Key('conversation_activity_paused'),
        message: l10n.stillWorkingOnIt,
        onRetry: _resume,
      );
    }
    if (surface != ProcessingSurface.strip) label = null;

    return AnimatedSize(
      duration: const Duration(milliseconds: 200),
      alignment: Alignment.topCenter,
      child: label == null
          ? const SizedBox(width: double.infinity)
          : Semantics(
              key: const Key('conversation_activity_strip'),
              liveRegion: true,
              label: label,
              child: ExcludeSemantics(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    LinearProgressIndicator(
                      minHeight: 2,
                      color: OmiColors.textSecondary,
                      backgroundColor: Colors.transparent,
                    ),
                    Padding(
                      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
                      child: Text(label, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                    ),
                  ],
                ),
              ),
            ),
    );
  }
}
