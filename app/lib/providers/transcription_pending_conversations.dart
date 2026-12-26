import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';

/// Whether a conversation's audio is still waiting for transcription past its deadline, so a
/// summary "Retry" cannot help and surfaces show a plain status instead ([shows]).
///
/// The server says so on the copy itself: list, Home and detail reads carry
/// `transcription_wait: overdue` exactly when a summary retry would be answered 409
/// `transcription_pending` (backend/utils/conversations/transcribing_hold.py `project`). Older
/// servers omit the field, so this also keeps a short-lived memory of that 409 answer.
///
/// Everything else comes from the server copy: a reprocess that answers 200 with Home step
/// `transcribing` is applied as that copy, and a row whose copy shows the transcript exists (or a
/// settled Home step, or a retryable summary) is cleared here. The memory also expires after
/// [ttl], so a stale answer can never hide a retry for long; a later 409 simply records it again.
class TranscriptionPendingConversations {
  TranscriptionPendingConversations._();

  static const Duration ttl = Duration(minutes: 10);

  /// Conversation id -> when the server last said its audio is not transcribed.
  static final ValueNotifier<Map<String, DateTime>> ids = ValueNotifier<Map<String, DateTime>>(const {});

  /// The session memory of a 409 answer only; surfaces holding a copy use [shows].
  static bool contains(String id) {
    final at = ids.value[id];
    return at != null && clock.now().difference(at) < ttl;
  }

  /// Whether [conversation] shows its transcription status ([title]) instead of a summary retry: the
  /// server copy says its wait expired or has a failure receipt, or a retry was just answered 409.
  static bool shows(ServerConversation conversation) =>
      conversation.transcriptionWait == overdueWait ||
      conversation.transcriptionWait == failedWait ||
      contains(conversation.id);

  /// `transcription_wait` on a server copy whose audio is kept and still awaiting transcription.
  static const overdueWait = 'overdue';
  static const failedWait = 'failed';

  /// Whether the server gave up on [conversation]'s audio, so no transcript or summary is coming.
  static bool gaveUp(ServerConversation conversation) => conversation.transcriptionWait == failedWait;

  /// What a surface says when it [shows] the status: late, or given up on.
  static String title(AppLocalizations l10n, ServerConversation conversation) =>
      gaveUp(conversation) ? l10n.summaryTranscriptionFailedTitle : l10n.summaryTranscriptionPendingTitle;

  /// The promise under [title]. Null when the server gave up: there is nothing to wait for.
  static String? body(AppLocalizations l10n, ServerConversation conversation) =>
      gaveUp(conversation) ? null : l10n.summaryTranscriptionPendingBody;

  /// The English title the server synthesizes on reads for an expired or failed hold:
  /// backend/utils/conversations/transcribing_hold.py `transcription_presentation` (~49), pinned by
  /// backend/tests/unit/test_transcription_pending_retry.py. The hold projection applies only to
  /// rows with no stored or user title, so on such a row this text is never a title someone gave it.
  static const serverHoldTitle = "Couldn't transcribe";
  static const serverTranscribingTitle = 'Transcribing…';

  /// Whether a server status placeholder should give way to the current recording state.
  static bool replacesTitle(ServerConversation conversation, {String? title}) {
    final value = (title ?? conversation.structured.title).trim();
    if (conversation.isTranscriptionAllowanceHeld && value == serverTranscribingTitle) return true;
    return value == serverHoldTitle &&
        (conversation.isTranscriptionAllowanceHeld || conversation.isAdmittedForTranscription || shows(conversation));
  }

  static Timer? _expiry;

  static void mark(String id) => _publish({...ids.value, id: clock.now()});

  static void unmark(String id) {
    if (ids.value.containsKey(id)) _publish({...ids.value}..remove(id));
  }

  /// Publishes [next] and arms one timer for its earliest expiry, so surfaces rebuild when an
  /// answer lapses rather than at their next unrelated rebuild.
  static void _publish(Map<String, DateTime> next) {
    ids.value = next;
    _expiry?.cancel();
    _expiry = null;
    if (next.isEmpty) return;
    final earliest = next.values.reduce((a, b) => a.isBefore(b) ? a : b);
    final wait = earliest.add(ttl).difference(clock.now());
    _expiry = Timer(wait.isNegative ? Duration.zero : wait, () {
      final now = clock.now();
      _publish({...ids.value}..removeWhere((_, at) => now.difference(at) >= ttl));
    });
  }

  /// Clears the status when an applied copy proves transcription is no longer pending. A copy with
  /// no Home step and no transcript (the list omits transcripts; the detail copy omits the Home
  /// step) proves nothing, so the status stays.
  static void observe(ServerConversation conversation) {
    final step = conversation.homeStep;
    if (conversation.isAdmittedForTranscription ||
        (step != null && step != 'failed') ||
        conversation.transcriptSegments.isNotEmpty ||
        conversation.summaryRetryable) {
      unmark(conversation.id);
    }
  }

  @visibleForTesting
  static void reset() => _publish(const {});
}
