// First-hour highlights come only from cited Omi notes in the current Home window.
// Resolve the transcript on a deliberate tap, never by hydrating history on Home.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/home/widgets/phone_mic_sheet.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/note_citations.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show ConversationTab;

typedef _Highlight = ({String text, String segmentId, bool promise});

class FirstHourRecap {
  const FirstHourRecap._(this._row, this._items, this.processing, this._from, this._until);

  final ServerConversation? _row;
  final List<_Highlight> _items;
  final bool processing;
  final DateTime _from;
  final DateTime _until;

  bool get hasHighlight => _items.isNotEmpty;
  String? get highlight => _items.firstOrNull?.text;

  static FirstHourRecap watch(BuildContext context, {required DateTime from, required DateTime until}) {
    final provider = context.watch<ConversationProvider?>();
    return select(
      [...?provider?.conversations.take(12), ...?provider?.processingConversations.take(4)],
      from: from,
      until: until,
    );
  }

  static bool _eligible(ServerConversation row, DateTime from, DateTime until) {
    final start = row.startedAt;
    return row.id.isNotEmpty &&
        !row.isHiddenFromDefaultList &&
        !row.isLocked &&
        (row.source == ConversationSource.omi || row.source == ConversationSource.sdcard) &&
        start != null &&
        start.isBefore(until) &&
        (!start.isBefore(from) || (row.finishedAt?.isAfter(from) ?? false));
  }

  static TranscriptSegment? _segment(ServerConversation row, String id, DateTime from, DateTime until) {
    final segment = row.transcriptSegments.where((s) => s.id == id).firstOrNull;
    if (segment == null ||
        !segment.start.isFinite ||
        !segment.end.isFinite ||
        segment.start < 0 ||
        segment.end <= segment.start ||
        segment.text.trim().isEmpty ||
        segment.start > until.difference(row.startedAt!).inMilliseconds / 1000) {
      return null;
    }
    final at = row.startedAt!.add(Duration(milliseconds: (segment.start * 1000).round()));
    return !at.isBefore(from) && at.isBefore(until) ? segment : null;
  }

  static FirstHourRecap select(Iterable<ServerConversation> rows, {required DateTime from, required DateTime until}) {
    var pending = false;
    for (final row in rows.take(16)) {
      if (!_eligible(row, from, until)) continue;
      if (row.status != ConversationStatus.completed) {
        if (row.status != ConversationStatus.failed) pending = true;
        continue;
      }
      // Compact list rows carry citation IDs but omit the transcript. Only trust
      // their time window when the entire recording fits inside it.
      final within = !row.startedAt!.isBefore(from) && (row.finishedAt?.isAfter(until) == false);
      // Large transcripts are resolved on tap rather than scanned on every Home build.
      final compact = !row.transcriptSegmentsLoaded || row.transcriptSegments.length > 128;
      final items = <_Highlight>[];
      bool add(String text, List<String> ids, bool promise) {
        if (ids.isEmpty) return false;
        final clean = repairNoteCitations(text, ids.take(8)).text.trim();
        if (clean.isEmpty) return false;
        for (final id in ids.take(8)) {
          if (id.isEmpty) continue;
          if (compact ? !within : _segment(row, id, from, until) == null) continue;
          items.add((text: clean, segmentId: id, promise: promise));
          return true;
        }
        return false;
      }

      for (final task in row.structured.actionItems.take(8)) {
        if (!task.deleted && task.captureOwner == 'user' && add(task.description, task.sourceSegmentIds, true)) break;
      }
      for (final section in row.structured.sections.take(8)) {
        if (add(section.bodyMarkdown, section.sourceSegmentIds ?? const [], false)) break;
      }
      if (items.isNotEmpty) return FirstHourRecap._(row, items, false, from, until);
    }
    return FirstHourRecap._(null, const [], pending, from, until);
  }

  Future<void> openSource(BuildContext context) async {
    if (hasHighlight) await _open(context, _items.first);
  }

  Future<void> _open(BuildContext context, _Highlight item) async {
    final row = _row!;
    if (row.isLocked || row.isHiddenFromDefaultList) return;
    final auth = context.read<AuthenticationProvider>();
    final owner = auth.user?.uid;
    if (owner == null) return;
    final full = row.transcriptSegmentsLoaded ? row : await getConversationById(row.id, userInitiated: true);
    if (!context.mounted || auth.user?.uid != owner) return;
    final segment = full != null && full.id == row.id && _eligible(full, _from, _until)
        ? _segment(full, item.segmentId, _from, _until)
        : null;
    if (segment == null || full == null) {
      OmiFeedback.error(context, context.l10n.transcriptReadUnavailable);
      return;
    }
    await routeToPage(
        context,
        ConversationDetailPage(
            conversation: full,
            initialTab: ConversationTab.transcript,
            initialSeekStart: segment.start,
            initialSeekEnd: segment.end));
  }

  Future<void> openRecap(BuildContext context) async {
    final row = _row;
    if (row == null) return;
    final owner = context.read<AuthenticationProvider>().user?.uid;
    if (owner == null) return;
    final choice = await showOmiSheet<int>(
        context: context,
        title: 'Your first recap',
        builder: (sheet) {
          if (sheet.watch<AuthenticationProvider>().user?.uid != owner || row.isLocked || row.isHiddenFromDefaultList) {
            return const SizedBox.shrink();
          }
          return SingleChildScrollView(
              child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            for (final (index, item) in _items.indexed) ...[
              Text(item.promise ? 'What you promised' : 'What mattered', style: OmiType.headline),
              const SizedBox(height: OmiSpacing.xs),
              Text(item.text, style: OmiType.body, maxLines: 6, overflow: TextOverflow.ellipsis),
              OmiButton(
                  label: _label(row, item),
                  variant: OmiButtonVariant.tertiary,
                  onPressed: () => Navigator.pop(sheet, index)),
              const SizedBox(height: OmiSpacing.md),
            ],
            OmiButton(expand: true, label: 'Ask Omi about this', onPressed: () => Navigator.pop(sheet, -1)),
          ]));
        });
    if (choice == null ||
        !context.mounted ||
        context.read<AuthenticationProvider>().user?.uid != owner ||
        row.isLocked ||
        row.isHiddenFromDefaultList) {
      return;
    }
    if (choice >= 0) return _open(context, _items[choice]);
    await openChatSheet<void>(context,
        ChatPage(initialChatContext: ChatPageContext(type: 'conversation', id: row.id, title: row.structured.title)));
  }

  String _label(ServerConversation row, _Highlight item) {
    final segment = _segment(row, item.segmentId, _from, _until);
    final title = row.structured.title.isEmpty ? 'Open source' : row.structured.title;
    return segment == null ? title : '$title · ${OmiDuration.offset(segment.start)}';
  }

  Future<void> openFallback(BuildContext context) => openNote(context);

  static Future<void> openNote(BuildContext context) =>
      showOmiSheet<void>(context: context, title: 'Tell Omi about tomorrow', builder: (_) => const _NotePrompt());
}

class _NotePrompt extends StatefulWidget {
  const _NotePrompt();
  @override
  State<_NotePrompt> createState() => _NotePromptState();
}

class _NotePromptState extends State<_NotePrompt> with WidgetsBindingObserver {
  Timer? _timer;
  int _remaining = 120;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (_timer == null || _remaining == 0) return;
    _timer?.cancel();
    if (state == AppLifecycleState.resumed) _runTimer();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    super.dispose();
  }

  static bool _live(CaptureProvider? capture) =>
      capture != null &&
      !capture.isPaused &&
      (capture.liveCaptureSource == 'omi' || capture.liveCaptureSource == 'phone');

  Future<void> _start() async {
    if (_timer != null) return;
    if (!_live(context.read<CaptureProvider?>()) && phoneMicSheetAvailable(context)) {
      await startPhoneMicFrom(context);
    }
    if (!mounted || _timer != null || !_live(context.read<CaptureProvider?>())) return;
    if (WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) return;
    setState(_runTimer);
  }

  void _runTimer() {
    // This is a speaking prompt. Never stop an existing recording on timer expiry.
    _timer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!_live(context.read<CaptureProvider?>())) return;
      setState(() => _remaining--);
      if (_remaining == 0) timer.cancel();
    });
  }

  @override
  Widget build(BuildContext context) {
    final live = context.select<CaptureProvider?, bool>(_live);
    final canStart = context.select<CaptureProvider?, bool>((capture) => capture?.showPhoneMicStart ?? false);
    return Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Text(
        // omi-ux-allow: hardcoded-text -- English internal trial
        'What do you want to get done? Who’s counting on you?',
        style: OmiType.body,
      ),
      const SizedBox(height: OmiSpacing.md),
      if (_timer != null)
        Text(
            _remaining == 0
                ? 'Time’s up. Recording continues until you finish it.'
                : live
                    ? OmiDuration.offset(_remaining)
                    : context.l10n.paused,
            style: OmiType.title3)
      else if (live || canStart)
        OmiButton(label: live ? 'Start a 2-minute timer' : context.l10n.recordWithPhoneMic, onPressed: _start)
      else
        Text(
          // omi-ux-allow: hardcoded-text -- English internal trial
          'Resume recording on your Omi to start.',
          style: OmiType.body,
        ),
      OmiButton(
          label: _timer == null ? context.l10n.skip : context.l10n.close,
          variant: OmiButtonVariant.tertiary,
          onPressed: () => Navigator.pop(context)),
    ]);
  }
}
