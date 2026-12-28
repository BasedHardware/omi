import 'package:flutter/widgets.dart';

import 'package:clock/clock.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/ui/format/omi_date_format.dart';
import 'package:omi/ui/format/omi_duration.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/note_citations.dart';

/// The server's deterministic title budget in code points (`TITLE_MAX_CHARS` in
/// `backend/utils/conversations/deterministic_minimum.py`).
const int conversationFallbackTitleMaxChars = 60;

const _sentenceTerminators = {'.', '!', '?'};

/// Recognize the server's first-sentence placeholder while it generates a title.
/// Only for comparison against an existing title. Never use it to name a row.
/// Matches the server vectors in `contracts/parity/deterministic_title.json`.
String? deterministicTranscriptTitle(ServerConversation conversation) {
  final joined = conversation.transcriptSegments.map((s) => s.text.trim()).where((t) => t.isNotEmpty).join(' ');
  final collapsed = joined.split(RegExp(r'\s+')).where((word) => word.isNotEmpty).join(' ');
  if (collapsed.isEmpty) return null;
  final runes = collapsed.runes.toList();
  var end = runes.length;
  for (var i = 0; i < runes.length; i++) {
    if (_sentenceTerminators.contains(String.fromCharCode(runes[i]))) {
      end = i + 1;
      break;
    }
  }
  final sentence = runes.sublist(0, end);
  if (sentence.length <= conversationFallbackTitleMaxChars) return String.fromCharCodes(sentence);
  final head = sentence.sublist(0, conversationFallbackTitleMaxChars);
  final boundary = head.lastIndexOf(' '.codeUnitAt(0));
  if (boundary <= 0) return String.fromCharCodes(head);
  return String.fromCharCodes(head.sublist(0, boundary)).trimRight();
}

/// A v3 conversation still in progress with no real title yet: its rows and its detail page read
/// "Listening", the same title as Home's live placeholder, never a transcript snippet or a recording
/// date, until the server names it.
bool awaitsLiveTitle(ServerConversation conversation, {String? title}) =>
    conversation.v3?.tileState == ConversationTileState.live &&
    presentableConversationTitle(conversation, title: title).isEmpty;

/// Display a real title or the local recording date. Keep the original untitled
/// telemetry limited to recordings without transcript text.
String conversationDisplayTitle(
  ServerConversation conversation,
  AppLocalizations l10n, {
  required ConversationUntitledRenderedSurface surface,
  String? title,
  OmiDateFormat? dates,
}) {
  final trimmed = presentableConversationTitle(conversation, title: title);
  if (trimmed.isNotEmpty) return trimmed;
  if (!conversation.transcriptSegments.any((segment) => segment.text.trim().isNotEmpty)) {
    UntitledConversationTelemetry.report(conversation, surface);
  }
  return recordingFallbackTitle(conversation, l10n, dates: dates);
}

/// [title] (default: the stored title) with citation debris repaired against the conversation's
/// transcript, trimmed. Display only: never save it as the user's title.
String presentableConversationTitle(ServerConversation conversation, {String? title}) {
  // Keep this lazy: citation repair materializes only matching IDs for an ordinary title.
  final knownIDs = conversation.transcriptSegments.map((segment) => segment.id);
  return presentableNoteTitle(title ?? conversation.structured.title, knownIDs).trim();
}

/// Secondary surfaces (search, person, synced rows and Siri) do not emit title telemetry.
String presentableConversationTitleOrFallback(
  ServerConversation conversation,
  AppLocalizations l10n, {
  OmiDateFormat? dates,
}) {
  final repaired = presentableConversationTitle(conversation);
  if (repaired.isNotEmpty) return repaired;
  if (awaitsLiveTitle(conversation)) return l10n.listening;
  return recordingFallbackTitle(conversation, l10n, dates: dates);
}

/// A presentation-only label; never save this placeholder as a user title.
String recordingFallbackTitle(ServerConversation conversation, AppLocalizations l10n, {OmiDateFormat? dates}) {
  return recordingDateTitle(conversation.startedAt ?? conversation.createdAt, l10n, dates: dates);
}

/// [recordingFallbackTitle] for a chat citation, which carries only the conversation's time.
String recordingDateTitle(DateTime at, AppLocalizations l10n, {OmiDateFormat? dates}) {
  final formatter = dates ?? OmiDateFormat(locale: Locale(l10n.localeName), use24HourFormat: false, l10n: l10n);
  return formatter.dateTime(at.toLocal());
}

/// A presentation-only title for a recording the server has not finished and has not named: when it
/// started and how long it is, "6:02 AM · 14m" today and "Tue 6:02 AM · 14m" on an earlier day
/// (then the feed [OmiDateFormat.timestamp]), so two unfinished rows never read alike. No length when
/// it is unknown.
String unfinishedRecordingTitle(ServerConversation conversation, AppLocalizations l10n, OmiDateFormat dates) {
  final start = (conversation.startedAt ?? conversation.createdAt).toLocal();
  final now = clock.now();
  // Calendar days in UTC, so a daylight-saving change never makes yesterday read as today.
  final daysAgo =
      DateTime.utc(now.year, now.month, now.day).difference(DateTime.utc(start.year, start.month, start.day)).inDays;
  final time = dates.time(start);
  final when = switch (daysAgo) {
    <= 0 => time,
    < 7 => '${dates.weekdayShort(start)} $time',
    _ => dates.timestamp(start),
  };
  final seconds = conversation.getDurationInSeconds();
  return [when, if (seconds > 0) OmiDuration.compact(seconds, l10n)].join(' · ');
}

/// Reports each missing-title/no-transcript fallback at most once per conversation, surface and
/// app session. Only bounded properties leave the device: surface, an age bucket and whether a
/// retry was offered — never the id, title or transcript.
class UntitledConversationTelemetry {
  UntitledConversationTelemetry._();

  /// Session budget: once this many distinct rows have reported, the session stops reporting.
  /// Nothing is evicted, so a revisited row can never report twice.
  @visibleForTesting
  static const int maxReportsPerSession = 512;
  static final Set<String> _reported = <String>{};

  /// Test seam: replaces the typed-event sink.
  @visibleForTesting
  static void Function(ConversationUntitledRendered event)? sinkOverride;

  @visibleForTesting
  static void resetForTest() {
    _reported.clear();
    sinkOverride = null;
  }

  static void report(ServerConversation conversation, ConversationUntitledRenderedSurface surface, {DateTime? now}) {
    if (_reported.length >= maxReportsPerSession) return;
    if (!_reported.add('${surface.wireName}:${conversation.id}')) return;
    final event = ConversationUntitledRendered(
      surface: surface,
      ageBucket: ageBucketFor(conversation.createdAt, now ?? DateTime.now()),
      summaryRetryable: conversation.summaryRetryable,
    );
    final sink = sinkOverride;
    if (sink != null) {
      sink(event);
      return;
    }
    const TypedEvents().emit(event);
  }

  static ConversationUntitledRenderedAgeBucket ageBucketFor(DateTime createdAt, DateTime now) {
    final age = now.difference(createdAt);
    if (age < const Duration(hours: 1)) return ConversationUntitledRenderedAgeBucket.under1h;
    if (age < const Duration(days: 1)) return ConversationUntitledRenderedAgeBucket.under1d;
    if (age < const Duration(days: 7)) return ConversationUntitledRenderedAgeBucket.under7d;
    if (age < const Duration(days: 30)) return ConversationUntitledRenderedAgeBucket.under30d;
    return ConversationUntitledRenderedAgeBucket.over30d;
  }
}
