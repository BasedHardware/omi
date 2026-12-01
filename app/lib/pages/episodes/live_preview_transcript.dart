import 'dart:io';

import 'package:flutter/material.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/pages/conversation_detail/widgets/conversation_scrolling_header.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_engine.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The live transcript surface for a local-preview session: final transcript
/// segments first (when any arrived), then the "Live on this phone" divider,
/// then the preview lines it does not already cover — provisional, on-device
/// text that the batch transcript replaces. Words the recognizer may still
/// revise are drawn in secondary text; settled words in primary text. No
/// speaker labels: preview text has no speaker attribution.
///
/// With no on-device engine it is a calm line of text, not an error and not a
/// setup prompt, with a settings link only where the platform can deep-link to
/// its speech settings.
class LivePreviewTranscript extends StatelessWidget {
  const LivePreviewTranscript({
    super.key,
    required this.preview,
    this.bottomInset = 84,
    this.headerInset = false,
  });

  final LivePreviewController preview;

  /// The page's header is drawn over this view and scrolls away with the lines
  /// ([ConversationScrollingHeader]): the list starts below it, and a notice is centred under it.
  final bool headerInset;

  /// Room kept clear below the newest line for the page's floating controls.
  final double bottomInset;

  @override
  Widget build(BuildContext context) {
    final top = headerInset ? ConversationScrollingHeader.insetOf(context) : 0.0;
    Widget under(Widget notice) => top == 0 ? notice : Padding(padding: EdgeInsets.only(top: top), child: notice);
    return ListenableBuilder(
      listenable: preview,
      builder: (context, _) => switch (preview.phase) {
        LivePreviewPhase.unavailable => under(_NoEngine(reason: preview.selected?.reason)),
        LivePreviewPhase.starting => under(_Waiting(text: context.l10n.livePreviewStarting)),
        _ => preview.lines.isEmpty
            ? under(_Waiting(text: context.l10n.livePreviewListening, spinner: false))
            : _Lines(lines: preview.lines, bottomInset: bottomInset, topInset: top),
      },
    );
  }
}

class _Lines extends StatefulWidget {
  const _Lines({required this.lines, required this.bottomInset, this.topInset = 0});

  final List<LivePreviewLine> lines;
  final double bottomInset;
  final double topInset;

  @override
  State<_Lines> createState() => _LinesState();
}

/// Reads top-down and follows the newest words while the reader is at the
/// bottom; scrolling up to reread stops the follow until they return.
class _LinesState extends State<_Lines> {
  final ScrollController _scroll = ScrollController();
  bool _following = true;

  @override
  void initState() {
    super.initState();
    _scroll.addListener(() {
      final position = _scroll.position;
      _following = position.pixels >= position.maxScrollExtent - 48;
    });
  }

  @override
  void didUpdateWidget(covariant _Lines oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_following) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
    });
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final lines = widget.lines;
    return ListView.builder(
      controller: _scroll,
      padding: EdgeInsets.fromLTRB(OmiSpacing.md, widget.topInset + OmiSpacing.xs, OmiSpacing.md,
          MediaQuery.paddingOf(context).bottom + widget.bottomInset + OmiSpacing.md),
      itemCount: lines.length,
      itemBuilder: (context, index) {
        final line = lines[index];
        if (ExperimentalDesign.of(context)) {
          return LiveWordsSavedLine(
            key: ValueKey('live_preview_line_${line.id}'),
            line: line,
            showTime: LiveWordsSavedLine.startsMinute(line, index > 0 ? lines[index - 1] : null),
          );
        }
        return Padding(
          key: ValueKey('live_preview_line_${line.id}'),
          padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
          child: Text(
            line.text,
            style: OmiType.body.copyWith(
              height: 1.4,
              color: line.isFinal ? OmiColors.textPrimary : OmiColors.textSecondary,
            ),
          ),
        );
      },
    );
  }
}

class _Waiting extends StatelessWidget {
  const _Waiting({required this.text, this.spinner = true});

  final String text;
  final bool spinner;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (spinner) ...[
              const OmiSpinner(size: OmiSpinnerSize.small),
              const SizedBox(height: OmiSpacing.sm),
            ],
            Text(
              text,
              textAlign: TextAlign.center,
              style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            ),
          ],
        ),
      ),
    );
  }
}

/// Admitted, but this phone has no on-device engine: a quiet line that says when
/// words arrive and — only where the platform can deep-link to its speech
/// settings (a denied speech permission is the one case both platforms
/// can open) — the link that turns live text on.
class _NoEngine extends StatelessWidget {
  const _NoEngine({this.reason});

  final LivePreviewReason? reason;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final canOpenSpeechSettings = !Platform.isIOS && reason == LivePreviewReason.speechPermissionDenied;
    // Where the transcript will start: not an error, not a setup prompt.
    return Center(
      key: const Key('live_preview_no_engine'),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              l10n.livePreviewNoEngineBody,
              textAlign: TextAlign.center,
              style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45),
            ),
            if (canOpenSpeechSettings) ...[
              const SizedBox(height: OmiSpacing.xxs),
              OmiButton.tertiary(
                key: const Key('live_preview_turn_on_live_text'),
                label: l10n.livePreviewTurnOnLiveText,
                size: OmiButtonSize.compact,
                onPressed: () => openAppSettings(),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Experimental design: a line of live words drawn as a line of a saved conversation's transcript
/// (`TranscriptWidget`'s detail line): when it was said in the 13 pt tertiary label, then the words
/// at 17 pt on a 1.5 line, 20 between lines. Live words carry no speaker, so the label is the time
/// alone, shown where the minute changes (a saved line likewise labels only the start of a turn).
///
/// The ink says where the words come from, not how sure the recogniser is: every live word (the
/// phone's recogniser or the display stream, settled or still being revised) is grey, and only the
/// stored transcript, which replaces these lines, is drawn in the saved line's ink.
class LiveWordsSavedLine extends StatelessWidget {
  const LiveWordsSavedLine({super.key, required this.line, this.horizontalInset = 0, this.showTime = true});

  final LivePreviewLine line;
  final double horizontalInset;
  final bool showTime;

  /// Whether [line] begins a new clock minute after [previous] (or is the first line).
  static bool startsMinute(LivePreviewLine line, LivePreviewLine? previous) {
    final at = line.startedAt?.toLocal();
    final before = previous?.startedAt?.toLocal();
    if (at == null) return false;
    if (before == null) return true;
    return at.minute != before.minute || at.difference(before).inMinutes.abs() >= 1;
  }

  @override
  Widget build(BuildContext context) {
    final startedAt = line.startedAt;
    return Padding(
      padding: EdgeInsets.symmetric(horizontal: horizontalInset, vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          if (startedAt != null && showTime) ...[
            Text(
              OmiDateFormat.of(context).time(startedAt.toLocal()),
              style: OmiType.footnote.copyWith(
                color: OmiColors.textTertiary,
                fontWeight: FontWeight.w400,
                height: 1.3,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
            const SizedBox(height: 3),
          ],
          // As the saved line's words are drawn (`TranscriptWidget._buildSegmentText`): a bare RichText,
          // which does not follow the system text size, so both kinds of line stay the same size.
          RichText(
            textAlign: TextAlign.left,
            text: TextSpan(
              text: line.text,
              style: OmiType.body.copyWith(
                color: OmiColors.textTertiary,
                letterSpacing: 0.0,
                height: 1.5,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
