// Provider powering conversation detail: transcript/summary/action-item state,
// speaker edits, calendar linking, and on-device transcription wiring.
//
// Speaker edits are generation-fenced per conversation so a stale edit response
// cannot overwrite a newer one, and summary regeneration deliberately waits for
// Done (or leaving the page) instead of running per keystroke.
import 'package:omi/pages/conversation_detail/conversation_recording_speakers.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'dart:async';
import 'package:omi/backend/http/api/recording_speakers.dart';
import 'package:omi/backend/schema/recording_speakers.dart';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:collection/collection.dart';
import 'package:flutter_provider_utilities/flutter_provider_utilities.dart';

import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api/conversations.dart'
    hide unlinkCalendarEvent, autoLinkCalendarEvent, linkCalendarEvent;
import 'package:omi/backend/http/api/conversations.dart' as conv_api
    show unlinkCalendarEvent, autoLinkCalendarEvent, linkCalendarEvent;
import 'package:omi/backend/http/api/speaker_labels.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/siri_integration.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_generation.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_upstream.dart';

export 'package:omi/pages/conversation_detail/conversation_summary_generation.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';

part 'conversation_speaker_restore.dart';

typedef SpeakerAssignmentCall = Future<bool> Function(String, List<String>,
    {bool? isUser, String? personId, int? speakerId});
typedef ConversationReprocessCall = Future<ReprocessResult> Function(String,
    {String? appId, bool requireSpeakerReceipt, bool forceOmi});
typedef ConversationReprocessStreamCall = Future<ReprocessResult?> Function(String,
    {String? appId, bool forceOmi, required void Function(SummaryStreamEvent event) onEvent});
typedef ConversationDetailFetchCall = Future<ServerConversation?> Function(String);

/// Where the open conversation's full detail fetch stands. The page renders the list's copy first;
/// a tab with nothing to show yet uses this to say "loading" or "couldn't load" instead of blank.
enum ConversationDetailLoad { idle, loading, failed }

/// Whether the owner changed the title field's text from the title it last took from the server (or a
/// save). Unknown (null) counts as edited, so a field never initialised from a read still saves.
bool titleEditedByOwner({required String text, required String? shownServerTitle}) =>
    shownServerTitle == null || text.trim() != shownServerTitle.trim();

/// The text the detail title field should take after a server re-read, or null to leave it. The field
/// follows a changed server title only while it still shows the previous server title and the owner is
/// not editing it: a typed, just-saved or in-progress title differs and is kept.
String? followedServerTitle({
  required String? previousServerTitle,
  required String nextServerTitle,
  required String fieldText,
  required bool editing,
}) {
  if (previousServerTitle == null || nextServerTitle == previousServerTitle) return null;
  if (editing || fieldText != previousServerTitle) return null;
  return nextServerTitle;
}

/// One summary: an app's result, or the first-party one when [appId] is null.
typedef _SummaryKey = ({String conversationId, String? appId});

/// Text that did not save: the summary it is for, and the summary text it was written over.
typedef UnsavedSummaryEdit = ({String conversationId, String? appId, String content, String over});

/// The saves under way for one summary, and what the server last confirmed for it.
class _SummarySaves {
  _SummarySaves(this.target, this.savedText, this.savedContent, this.savedSections);

  final Object target;

  /// The summary as the reader sees it, which can be [savedSections] rendered.
  String savedText;
  String savedContent;
  List<Section> savedSections;
  int pending = 0;
}

class ConversationDetailProvider extends ChangeNotifier
    with MessageNotifierMixin, ConversationSummaryGeneration, ConversationRecordingSpeakers {
  static final RegExp _syncConversationId = RegExp(r'^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-');
  static const Duration _speakerSummaryQuietPeriod = Duration(seconds: 4);
  ConversationDetailProvider({
    SpeakerAssignmentCall? assignSpeaker,
    RecordingAssignmentCall? assignRecording,
    Future<RecordingTranscript?> Function(String)? fetchRecording,
    ConversationReprocessCall? reprocess,
    ConversationReprocessStreamCall? reprocessStream,
    ConversationDetailFetchCall? fetchConversation,
    Future<ConversationByIdResult> Function(String)? fetchConversationResult,
    Future<ConversationByIdResult> Function(String)? backgroundFetchConversationResult,
    SpeakerRejectionCall? rejectSpeaker,
    SpeakerLineRejectionCall? rejectLine,
    EnabledSummaryAppsFetch? fetchEnabledSummaryApps,
    SuggestedSummaryAppsFetch? fetchSuggestedSummaryApps,
    PreferredSummaryAppWrite? writePreferredSummaryApp,
    Future<bool> Function(String)? unlinkCalendar,
    Future<CalendarEventLink?> Function(String, String)? linkCalendar,
    Future<CalendarEventLink?> Function(String)? autoLinkCalendar,
  })  : _assignSpeaker = assignSpeaker ?? assignBulkConversationTranscriptSegments,
        _assignRecording = assignRecording ?? (assignSpeaker == null ? correctRecordingLabels : null),
        _fetchRecording = fetchRecording ??
            (assignSpeaker == null
                ? (id) async {
                    final result = await getRecordingTranscript(id);
                    if (result is ApiFailure<RecordingTranscript> && result.problem.statusCode == 413) {
                      throw const RecordingSpeakerLimitException();
                    }
                    if (result is ApiFailure<RecordingTranscript> && result.problem.statusCode == 404) {
                      return RecordingTranscript([], enabled: false);
                    }
                    return switch (result) { ApiSuccess(:final data) => data, ApiFailure() => null };
                  }
                : (_) async => null),
        _rejectSpeaker = rejectSpeaker ?? rejectConversationSpeaker,
        _rejectLine = rejectLine ?? rejectConversationLine,
        _reprocess = reprocess ?? reProcessConversationServer,
        // A caller that supplies only the blocking call gets only that call.
        _reprocessStream = reprocessStream ?? (reprocess == null ? streamReprocessConversation : null),
        _fetchConversationResult = fetchConversationResult ??
            (fetchConversation == null
                ? ((id) => getConversationDetailReadResult(id, userInitiated: true))
                : ((id) async {
                    final value = await fetchConversation(id);
                    return (item: value, ok: value != null, inaccessible: false, transcriptUnavailable: false);
                  })),
        // A read after the reader left carries no open mark (conversation_detail_intent.dart).
        _backgroundReadResult = backgroundFetchConversationResult ??
            fetchConversationResult ??
            (fetchConversation == null
                ? getConversationDetailReadResult
                : ((id) async {
                    final value = await fetchConversation(id);
                    return (item: value, ok: value != null, inaccessible: false, transcriptUnavailable: false);
                  })),
        enabledSummaryAppsFetch = fetchEnabledSummaryApps ?? fetchInstalledSummaryApps,
        suggestedSummaryAppsFetch = fetchSuggestedSummaryApps ?? fetchConversationSuggestedSummaryApps,
        preferredSummaryAppWrite = writePreferredSummaryApp ?? writeServerPreferredSummaryApp,
        _unlinkCalendar = unlinkCalendar ?? conv_api.unlinkCalendarEvent,
        _linkCalendar = linkCalendar ?? conv_api.linkCalendarEvent,
        _autoLinkCalendar = autoLinkCalendar ?? conv_api.autoLinkCalendarEvent;
  final Future<bool> Function(String) _unlinkCalendar;
  final Future<CalendarEventLink?> Function(String, String) _linkCalendar;
  final Future<CalendarEventLink?> Function(String) _autoLinkCalendar;
  final SpeakerAssignmentCall _assignSpeaker;
  final RecordingAssignmentCall? _assignRecording;
  final Future<RecordingTranscript?> Function(String) _fetchRecording;
  bool speakerAssignmentStale = false;
  int lastSpeakerAppliedCount = 0;
  @override
  bool get recordingSpeakersDisposed => _isDisposed;
  @override
  bool get recordingAssignmentEnabled => _assignRecording != null;
  @override
  Future<RecordingTranscript?> fetchRecordingTranscript(String id) => _fetchRecording(id);
  final ConversationReprocessCall _reprocess;
  final ConversationReprocessStreamCall? _reprocessStream;

  /// Off, every reprocess is the one blocking request it was before streaming.
  static bool streamReprocess = true;
  @override
  final EnabledSummaryAppsFetch enabledSummaryAppsFetch;
  @override
  final SuggestedSummaryAppsFetch suggestedSummaryAppsFetch;
  @override
  final PreferredSummaryAppWrite preferredSummaryAppWrite;
  final Future<ConversationByIdResult> Function(String) _fetchConversationResult;
  final Future<ConversationByIdResult> Function(String) _backgroundReadResult;
  final SpeakerRejectionCall _rejectSpeaker;
  final SpeakerLineRejectionCall _rejectLine;
  String? _speakerSummaryConversationId;
  int _speakerEditGeneration = 0;
  final Expando<int> _segmentLabelGeneration = Expando<int>();
  final Expando<int> _segmentPendingSaves = Expando<int>();
  final Expando<(bool, String?, String?)> _confirmedSpeakerLabels = Expando<(bool, String?, String?)>();
  final Map<String, int> _speakerEditGenerationByConversation = {};
  int _pendingSpeakerSaves = 0;
  final Map<String, int> _pendingSpeakerSavesByConversation = {};
  String? _speakerRefreshId;
  Timer? _speakerSummaryRefreshTimer;
  final Set<String> _automaticSpeakerSummaryRefreshIds = {};
  final Set<String> _endedSpeakerLabelingSessionIds = {};
  bool get _savingSpeaker => _pendingSpeakerSaves > 0;
  Future<void> _speakerSaveTail = Future.value();

  /// The open conversation while the reader is labeling speakers in one pass. Its labels still save
  /// one by one; only the summary regeneration waits for Done (or leaving the page) and runs once.
  String? _labelingSessionId;
  final List<_SpeakerLabelUndo> _labelingUndo = [];

  /// Sessions confirmed while a label save was still in flight: regenerate as soon as they drain.
  final Set<String> _confirmedSpeakerLabelingSessionIds = {};

  /// Sync-donor IDs a bridge retired while the open conversation stayed on screen, mapped to the
  /// survivor. The page keeps the donor ID, so its page-scoped Done and exit calls resolve here.
  final Map<String, String> _bridgedConversationIds = {};

  String _bridgedId(String conversationId) {
    var id = conversationId;
    final seen = {id};
    for (var next = _bridgedConversationIds[id]; next != null && seen.add(next); next = _bridgedConversationIds[id]) {
      id = next;
    }
    return id;
  }

  /// Whether the open conversation is the one a page opened as [conversationId], also after a sync
  /// bridge gave it another id.
  bool isOpen(String conversationId) => conversationOrNull?.id == _bridgedId(conversationId);

  @visibleForTesting
  Set<String> get trackedSpeakerConversationIds => {
        ..._speakerEditGenerationByConversation.keys,
        ..._pendingSpeakerSavesByConversation.keys,
        ..._automaticSpeakerSummaryRefreshIds,
        ..._endedSpeakerLabelingSessionIds,
        ..._confirmedSpeakerLabelingSessionIds,
      };

  bool get speakerLabelingSessionActive => _labelingSessionId != null && _labelingSessionId == conversationOrNull?.id;

  /// Distinct lines this session relabeled, net of undone actions.
  int get speakerLabelingSessionLineCount =>
      !speakerLabelingSessionActive ? 0 : {for (final undo in _labelingUndo) ...undo.changedIds}.length;

  bool get canUndoSpeakerLabel => speakerLabelingSessionActive && _labelingUndo.isNotEmpty;

  /// Starts a labeling pass on the open conversation; a no-op while one is already running.
  void beginSpeakerLabelingSession() {
    final target = conversationOrNull;
    if (target == null || _labelingSessionId == target.id) return;
    _labelingSessionId = target.id;
    _labelingUndo.clear();
    _endedSpeakerLabelingSessionIds.remove(target.id);
    _confirmedSpeakerLabelingSessionIds.remove(target.id);
    _speakerSummaryRefreshTimer?.cancel();
    _speakerSummaryRefreshTimer = null;
    notifyListeners();
  }

  void _endLabelingSession() {
    _labelingSessionId = null;
    _labelingUndo.clear();
  }

  /// Done: ends the pass and regenerates the summary once, now or as soon as in-flight saves land.
  /// A pass that changed nothing regenerates nothing. With [conversationId], only that
  /// conversation's pass (a page under another detail page must not end the top one's).
  void confirmSpeakerLabelingSession({String? conversationId}) {
    if (!speakerLabelingSessionActive || (conversationId != null && _bridgedId(conversationId) != _labelingSessionId)) {
      return;
    }
    final sessionId = _labelingSessionId!;
    _endLabelingSession();
    if ((_pendingSpeakerSavesByConversation[sessionId] ?? 0) != 0) {
      _confirmedSpeakerLabelingSessionIds.add(sessionId);
    } else if (_automaticSpeakerSummaryRefreshIds.contains(sessionId) && offerSpeakerSummaryRefresh) {
      _confirmedSpeakerLabelingSessionIds.add(sessionId);
      _scheduleAutomaticSpeakerSummaryRefresh(sessionId);
    }
    notifyListeners();
  }

  /// The detail page went away mid-pass: auto-confirm through the page-exit path, whose result never
  /// touches whatever the provider shows next.
  void leaveSpeakerLabelingSession(String conversationId) {
    if (speakerLabelingSessionActive && _labelingSessionId == _bridgedId(conversationId)) {
      _finishSpeakerLabelingSession();
    }
  }

  /// Puts back the labels the last action in this pass replaced, and saves them again. Best effort:
  /// lines whose restore failed roll forward to what the server still has.
  Future<bool> undoLastSpeakerLabel() {
    final target = conversationOrNull;
    if (target == null || !canUndoSpeakerLabel) return Future.value(false);
    final undo = _labelingUndo.removeLast();
    final byId = {for (final segment in recordingSegments) segment.id: segment};
    final restore = {
      for (final entry in undo.before.entries)
        if (byId[entry.key] case final segment?) segment: entry.value,
    };
    if (restore.isEmpty) {
      notifyListeners();
      return Future.value(false);
    }
    final current = {
      for (final segment in restore.keys) segment: (segment.isUser, segment.personId, segment.speakerLabelSource),
    };
    final generation = ++_speakerEditGeneration;
    _speakerEditGenerationByConversation[target.id] = generation;
    _pendingSpeakerSaves++;
    _pendingSpeakerSavesByConversation.update(target.id, (count) => count + 1, ifAbsent: () => 1);
    for (final MapEntry(key: segment, value: original) in restore.entries) {
      _segmentLabelGeneration[segment] = generation;
      segment.isUser = original.$1;
      segment.personId = original.$2;
      segment.speakerLabelSource = original.$3;
    }
    conversationProvider?.updateConversation(target);
    notifyListeners();
    final pending = _persistSpeakerRestore(target, restore, current, generation, _speakerSaveTail);
    _speakerSaveTail = pending.then((_) {});
    _speakerSaveTail.ignore();
    return pending;
  }

  void _notifySpeakerRestore() => notifyListeners();

  void _dropSpeakerRefreshState(String conversationId) {
    _automaticSpeakerSummaryRefreshIds.remove(conversationId);
    _endedSpeakerLabelingSessionIds.remove(conversationId);
    _confirmedSpeakerLabelingSessionIds.remove(conversationId);
    if (_speakerSummaryConversationId == conversationId) _speakerSummaryConversationId = null;
    _pruneSpeakerSessionState(conversationId);
  }

  void _pruneSpeakerSessionState(String conversationId) {
    if ((_pendingSpeakerSavesByConversation[conversationId] ?? 0) != 0) return;
    _speakerEditGenerationByConversation.remove(conversationId);
    _endedSpeakerLabelingSessionIds.remove(conversationId);
  }

  bool get offerSpeakerSummaryRefresh =>
      _speakerSummaryConversationId != null && _speakerSummaryConversationId == conversationOrNull?.id;

  Future<bool> assignSpeaker(
    List<String> segmentIds,
    String personId, {
    int? speakerId,
    String? expectedConversationId,
  }) =>
      startSpeakerAssignment(
        segmentIds,
        personId,
        speakerId: speakerId,
        expectedConversationId: expectedConversationId,
      ) ??
      Future.value(false);

  /// Applies the visible edit before returning. The future reports persistence for feedback.
  Future<bool>? startSpeakerAssignment(
    List<String> segmentIds,
    String personId, {
    int? speakerId,
    String? expectedConversationId,
    String? tappedSegmentId,
    Future<String?> Function()? createPerson,
    void Function(String)? onReconciled,
    VoidCallback? onFailed,
  }) {
    final target = conversationOrNull;
    if (target == null ||
        segmentIds.isEmpty ||
        (expectedConversationId != null && target.id != expectedConversationId)) {
      return null;
    }
    speakerAssignmentStale = speakerAssignmentLimited = speakerAssignmentPartial = false;
    final selectedIds = segmentIds.toSet();
    final anchor = recordingSegments.where((line) => selectedIds.contains(line.id)).firstOrNull;
    final voice = recordingVoiceFor(anchor?.id);
    final anchorOwner = recordingLine(anchor?.id)?.conversationId ?? target.id;
    final tapped = speakerId == null ? null : recordingSegments.where((line) => line.id == tappedSegmentId).firstOrNull;
    final selected = recordingSegments
        .where((line) => speakerId == null
            ? selectedIds.contains(line.id)
            : voice != null
                ? (recordingLine(line.id)?.voice ?? line.recordingVoice) == voice
                : line.speakerId == speakerId && (recordingLine(line.id)?.conversationId ?? target.id) == anchorOwner)
        .where((line) => tapped == null || line.wholeVoiceRelabels(tapped, personId))
        .toList();
    if (selected.isEmpty) return null;
    // A new edit extends the labeling session even if its save is still in
    // flight. Keep a previously acknowledged change pending if this one fails.
    _speakerSummaryRefreshTimer?.cancel();
    _speakerSummaryRefreshTimer = null;
    final self = personId == 'user';
    final person = self ? null : personId;
    final before = {
      for (final segment in selected) segment: (segment.isUser, segment.personId, segment.speakerLabelSource),
    };
    final changed = selected.any((s) => s.isUser != self || s.personId != person);
    final generation = ++_speakerEditGeneration;
    _speakerEditGenerationByConversation[target.id] = generation;
    if (changed && _labelingSessionId == target.id) {
      _labelingUndo.add(_SpeakerLabelUndo(
        generation: generation,
        before: {for (final MapEntry(key: segment, value: original) in before.entries) segment.id: original},
        changedIds: {
          for (final segment in selected)
            if (segment.isUser != self || segment.personId != person) segment.id,
        },
      ));
    }
    _pendingSpeakerSaves++;
    _pendingSpeakerSavesByConversation.update(target.id, (count) => count + 1, ifAbsent: () => 1);
    for (final segment in selected) {
      if ((_segmentPendingSaves[segment] ?? 0) == 0) _confirmedSpeakerLabels[segment] = before[segment];
      _segmentPendingSaves[segment] = (_segmentPendingSaves[segment] ?? 0) + 1;
      _segmentLabelGeneration[segment] = generation;
      segment.isUser = self;
      segment.personId = person;
      segment.speakerLabelSource = 'manual';
    }
    conversationProvider?.updateConversation(target);
    notifyListeners();
    final previousSave = _speakerSaveTail;
    final pending = _persistSpeakerAssignment(
      target,
      selected,
      before,
      generation,
      changed,
      segmentIds,
      personId,
      speakerId,
      createPerson,
      onReconciled,
      onFailed,
      previousSave,
      tappedSegmentId: tappedSegmentId,
    );
    _speakerSaveTail = pending.then((_) {});
    _speakerSaveTail.ignore();
    return pending;
  }

  Future<bool> _persistSpeakerAssignment(
    ServerConversation target,
    List<TranscriptSegment> selected,
    Map<TranscriptSegment, (bool, String?, String?)> before,
    int generation,
    bool changed,
    List<String> segmentIds,
    String personId,
    int? speakerId,
    Future<String?> Function()? createPerson,
    void Function(String)? onReconciled,
    VoidCallback? onFailed,
    Future<void> previousSave, {
    String? tappedSegmentId,
  }) async {
    try {
      await previousSave;
      // Coalesce a queued edit only when every one of its lines has a newer edit.
      if (selected.every((line) => _segmentLabelGeneration[line] != generation)) return false;
      String resolvedId = personId;
      if (createPerson != null) {
        String? createdId;
        try {
          createdId = await createPerson();
        } catch (_) {
          createdId = null;
        }
        if (createdId == null || createdId.isEmpty) {
          _rollbackSpeakerAssignment(target, selected, before, generation, onFailed);
          return false;
        }
        resolvedId = createdId;
        if (_speakerEditGenerationByConversation[target.id] == generation) {
          for (final segment in selected) {
            segment.personId = resolvedId;
          }
          if (!_isDisposed && identical(conversationOrNull, target)) {
            onReconciled?.call(resolvedId);
            notifyListeners();
          }
        }
      }
      final self = resolvedId == 'user';
      var committed = selected;
      var partial = false;
      try {
        final bool saved;
        if (_assignRecording != null) {
          final result = await persistRecordingLabel(_assignRecording!, target.id, segmentIds, resolvedId, speakerId,
              tappedSegmentId: tappedSegmentId);
          if (result is ApiFailure<int> && result.problem.statusCode == 413) {
            throw const RecordingSpeakerLimitException();
          }
          if (result is ApiFailure<int> && result.problem.statusCode == 409) throw const StaleSpeakerException();
          lastSpeakerAppliedCount = result is ApiSuccess<int> ? result.data : 0;
          saved = result is ApiSuccess<int>;
        } else {
          saved = await _assignSpeaker(target.id, List.of(segmentIds),
              isUser: self, personId: self ? null : resolvedId, speakerId: speakerId);
          lastSpeakerAppliedCount = saved ? selected.length : 0;
        }
        if (!saved) {
          _rollbackSpeakerAssignment(target, selected, before, generation, onFailed);
          return false;
        }
      } on PartialSpeakerAssignmentException catch (error) {
        speakerAssignmentPartial = partial = true;
        speakerAssignmentStale = error.stale;
        lastSpeakerAppliedCount = error.appliedCount;
        committed = selected.where((line) => error.succeeded.contains(recordingOwner(line))).toList();
        _rollbackSpeakerAssignment(
            target, selected.where((line) => !committed.contains(line)).toList(), before, generation, onFailed);
      } catch (error) {
        speakerAssignmentLimited = error is RecordingSpeakerLimitException;
        speakerAssignmentStale = error is StaleSpeakerException;
        _rollbackSpeakerAssignment(target, selected, before, generation, onFailed);
        return false;
      }
      for (final segment in committed) {
        _confirmedSpeakerLabels[segment] = (self, self ? null : resolvedId, 'manual');
      }
      // A sync bridge may have retired the ID while this detail page stayed
      // open. Refresh after the queued edits drain so each edit still targets
      // the same optimistic conversation, then adopt the survivor ID.
      if (_syncConversationId.hasMatch(target.id)) _speakerRefreshId = target.id;
      if (_speakerConversationDeleted(target.id) || target.deleted) {
        _dropSpeakerRefreshState(target.id);
      } else if (committed.isNotEmpty &&
          changed &&
          target.status == ConversationStatus.completed &&
          target.structured.overview.trim().isNotEmpty) {
        _automaticSpeakerSummaryRefreshIds.add(target.id);
        if (!_isDisposed && identical(conversationOrNull, target)) _speakerSummaryConversationId = target.id;
      }
      if (!_isDisposed && identical(conversationOrNull, target)) {
        notifyListeners();
      }
      return !partial;
    } finally {
      for (final segment in selected) {
        _segmentPendingSaves[segment] = (_segmentPendingSaves[segment] ?? 1) - 1;
      }
      await _finishSpeakerSave(target);
    }
  }

  Future<void> _finishSpeakerSave(ServerConversation target) async {
    _pendingSpeakerSaves--;
    final remaining = _pendingSpeakerSavesByConversation[target.id]! - 1;
    if (remaining == 0) {
      _pendingSpeakerSavesByConversation.remove(target.id);
    } else {
      _pendingSpeakerSavesByConversation[target.id] = remaining;
    }
    if (_pendingSpeakerSaves == 0) {
      final refreshId = _speakerRefreshId;
      _speakerRefreshId = null;
      if (!_isDisposed && refreshId != null && refreshId == conversationOrNull?.id) await refreshConversation();
    }
    if (remaining == 0) {
      // The refresh above may have moved this conversation's pass onto a bridged survivor.
      _scheduleAutomaticSpeakerSummaryRefresh(_bridgedId(target.id));
      _pruneSpeakerSessionState(target.id);
    }
  }

  void _scheduleAutomaticSpeakerSummaryRefresh(String conversationId) {
    if (_speakerConversationDeleted(conversationId)) {
      _dropSpeakerRefreshState(conversationId);
      return;
    }
    if (loadingReprocessConversation) return;
    final confirmed = _confirmedSpeakerLabelingSessionIds.remove(conversationId);
    if (!_automaticSpeakerSummaryRefreshIds.contains(conversationId)) return;
    if (_endedSpeakerLabelingSessionIds.contains(conversationId) || _isDisposed) {
      _flushEndedSpeakerLabelingSession(conversationId);
      return;
    }
    // Mid-pass, the pass's end regenerates once; a pause between labels is not the end.
    if (_labelingSessionId == conversationId) return;
    if (conversationId != conversationOrNull?.id || !offerSpeakerSummaryRefresh) return;
    if (confirmed && !_savingSpeaker) {
      unawaited(reprocessConversation());
      return;
    }
    _speakerSummaryRefreshTimer?.cancel();
    _speakerSummaryRefreshTimer = Timer(_speakerSummaryQuietPeriod, () {
      _speakerSummaryRefreshTimer = null;
      if (_speakerConversationDeleted(conversationId)) {
        _dropSpeakerRefreshState(conversationId);
        return;
      }
      if (_isDisposed || _savingSpeaker || !offerSpeakerSummaryRefresh) return;
      // A failed or unverified regeneration remains an explicit retry only.
      _automaticSpeakerSummaryRefreshIds.remove(conversationId);
      unawaited(reprocessConversation());
    });
  }

  void _finishSpeakerLabelingSession() {
    _speakerSummaryRefreshTimer?.cancel();
    _speakerSummaryRefreshTimer = null;
    _endLabelingSession();
    final conversationId = conversationOrNull?.id;
    if (conversationId == null) return;
    _confirmedSpeakerLabelingSessionIds.remove(conversationId);
    if (_speakerConversationDeleted(conversationId)) {
      _dropSpeakerRefreshState(conversationId);
      return;
    }
    _endedSpeakerLabelingSessionIds.add(conversationId);
    _flushEndedSpeakerLabelingSession(conversationId);
    _pruneSpeakerSessionState(conversationId);
  }

  void _flushEndedSpeakerLabelingSession(String conversationId) {
    if (loadingReprocessConversation && reprocessConversationId == conversationId) return;
    if (_speakerConversationDeleted(conversationId)) {
      _dropSpeakerRefreshState(conversationId);
      return;
    }
    if ((_pendingSpeakerSavesByConversation[conversationId] ?? 0) != 0 ||
        !_automaticSpeakerSummaryRefreshIds.remove(conversationId)) {
      return;
    }
    // Leaving the detail page before the quiet period should still make one
    // best-effort request. The response belongs to the retired view, so it
    // must never overwrite the next conversation's cached detail.
    unawaited(_regenerateSpeakerSummaryAfterExit(conversationId));
  }

  Future<void> _regenerateSpeakerSummaryAfterExit(String conversationId) async {
    try {
      if (_speakerConversationDeleted(conversationId)) {
        _dropSpeakerRefreshState(conversationId);
        return;
      }
      // This also follows a safety-WAL donor's bridge redirect. Reprocess
      // itself does not follow that redirect or accept a deleted conversation.
      final current = (await _backgroundReadResult(conversationId)).item;
      if (current == null ||
          current.deleted ||
          _speakerConversationDeleted(conversationId) ||
          _speakerConversationDeleted(current.id)) {
        _dropSpeakerRefreshState(conversationId);
        return;
      }
      await _reprocess(current.id, requireSpeakerReceipt: true);
    } catch (error) {
      Logger.debug('Speaker summary refresh after detail exit failed: ${error.runtimeType}');
    } finally {
      _pruneSpeakerSessionState(conversationId);
    }
  }

  /// Tells Omi the label on [segment]'s voice is wrong: every line of that voice carrying the same
  /// label is cleared at once, and restored if the server did not accept the rejection. Speech placed
  /// with no voice is only its own line, even when a real voice carries the same speaker id.
  Future<bool> rejectSpeakerLabel(TranscriptSegment segment, SpeakerRejection kind) async {
    final target = conversationOrNull;
    if (target == null) return false;
    final source = target.transcriptSegments.where((line) => line.id == segment.id).firstOrNull;
    if (source == null) return false;
    segment = source;
    final rejectedPerson = segment.personId;
    final wasUser = segment.isUser;
    final selected = target.transcriptSegments
        .where((s) => source.isUnplacedSpeech
            ? s.id == source.id
            : s.speakerId == source.speakerId && s.isUser == wasUser && s.personId == rejectedPerson)
        .toList();
    if (selected.isEmpty) return false;
    final before = {for (final s in selected) s: (s.isUser, s.personId, s.speakerLabelSource)};
    final generation = ++_speakerEditGeneration;
    _speakerEditGenerationByConversation[target.id] = generation;
    _speakerSummaryRefreshTimer?.cancel();
    _speakerSummaryRefreshTimer = null;
    _pendingSpeakerSaves++;
    _pendingSpeakerSavesByConversation.update(target.id, (count) => count + 1, ifAbsent: () => 1);
    for (final s in selected) {
      s.isUser = false;
      s.personId = null;
      s.speakerLabelSource = null;
    }
    conversationProvider?.updateConversation(target);
    notifyListeners();
    final pending = _persistSpeakerRejection(
      target,
      selected,
      before,
      generation,
      source,
      kind,
      rejectedPerson,
      _speakerSaveTail,
    );
    _speakerSaveTail = pending.then((_) {});
    _speakerSaveTail.ignore();
    return pending;
  }

  Future<bool> _persistSpeakerRejection(
    ServerConversation target,
    List<TranscriptSegment> selected,
    Map<TranscriptSegment, (bool, String?, String?)> before,
    int generation,
    TranscriptSegment source,
    SpeakerRejection kind,
    String? rejectedPerson,
    Future<void> previousSave,
  ) async {
    try {
      await previousSave;
      final result = source.isUnplacedSpeech
          ? await _rejectLine(target.id, source, kind)
          : await _rejectSpeaker(
              target.id,
              source.speakerId,
              kind,
              personId: kind == SpeakerRejection.notPerson ? rejectedPerson : null,
              segmentIds: [for (final s in selected) s.id],
            );
      if (result case ApiSuccess<ServerConversation>(:final data)) {
        if (!_isDisposed &&
            _speakerEditGenerationByConversation[target.id] == generation &&
            identical(conversationOrNull, target)) {
          if (data.id == target.id) {
            conversationProvider?.updateConversation(data);
          } else {
            _adoptBridgedConversation(target.id, data);
          }
          setCachedConversation(data);
        }
        return true;
      }
      _rollbackSpeakerAssignment(target, selected, before, generation, null);
      return false;
    } catch (_) {
      _rollbackSpeakerAssignment(target, selected, before, generation, null);
      return false;
    } finally {
      await _finishSpeakerSave(target);
    }
  }

  void _rollbackSpeakerAssignment(
    ServerConversation target,
    List<TranscriptSegment> selected,
    Map<TranscriptSegment, (bool, String?, String?)> before,
    int generation,
    VoidCallback? onFailed,
  ) {
    // An action that never saved has nothing to undo.
    final failedIds = selected.map((line) => line.id).toSet();
    for (final undo in _labelingUndo.where((undo) => undo.generation == generation)) {
      undo.before.removeWhere((id, _) => failedIds.contains(id));
      undo.changedIds.removeAll(failedIds);
    }
    _labelingUndo.removeWhere((undo) => undo.generation == generation && undo.changedIds.isEmpty);
    if (_isDisposed || !identical(conversationOrNull, target)) return;
    for (final segment in selected) {
      if (_segmentLabelGeneration[segment] != null && _segmentLabelGeneration[segment] != generation) continue;
      final original = (_segmentPendingSaves[segment] ?? 0) > 0
          ? (_confirmedSpeakerLabels[segment] ?? before[segment]!)
          : before[segment]!;
      segment.isUser = original.$1;
      segment.personId = original.$2;
      segment.speakerLabelSource = original.$3;
    }
    _speakerEditGeneration++;
    conversationProvider?.updateConversation(target);
    notifyListeners();
    onFailed?.call();
  }

  @override
  AppProvider? appProvider;
  @override
  ConversationProvider? conversationProvider;

  // late ServerConversation memory;

  DateTime selectedDate = clock.now();
  String? _cachedConversationId;

  bool isLoading = false;
  bool loadingReprocessConversation = false;
  String reprocessConversationId = '';

  /// The last [refreshConversation] that the page asked to track ([trackLoad]).
  ConversationDetailLoad detailLoad = ConversationDetailLoad.idle;
  // A failed background refresh must not replace cached text. Keep the guard during a retry.
  bool _transcriptUnavailable = false;
  bool get transcriptUnavailable => _transcriptUnavailable && conversationOrNull?.transcriptSegments.isEmpty == true;
  bool _detailAccessUnavailable = false;
  bool get detailAccessUnavailable => _detailAccessUnavailable;
  ({String owner, ServerConversation row})? _hydratedDetail;

  String? _processingReadsPausedId;

  /// The activity strip's re-reads ran out while the open conversation is still processing. Its
  /// "Still working on it" with Try Again is then the page's one surface, so no tab spins beside it
  /// ([processingSurface]).
  bool get processingReadsPaused =>
      _processingReadsPausedId != null &&
      _processingReadsPausedId == conversationOrNull?.id &&
      conversationOrNull?.status == ConversationStatus.processing;

  /// Set by the activity strip, which owns those re-reads.
  void setProcessingReadsPaused(bool paused) {
    final id = paused ? conversationOrNull?.id : null;
    if (_isDisposed || id == _processingReadsPausedId) return;
    _processingReadsPausedId = id;
    notifyListeners();
  }

  bool hasHydratedDetail(String id) {
    final detail = _hydratedDetail;
    return !_detailAccessUnavailable &&
        detail != null &&
        detail.owner == SharedPreferencesUtil().uid &&
        detail.row.id == id &&
        identical(detail.row, conversationOrNull);
  }

  /// Whether the open conversation is being reprocessed right now.
  bool get isReprocessingOpenConversation =>
      loadingReprocessConversation &&
      reprocessConversationId.isNotEmpty &&
      reprocessConversationId == conversationOrNull?.id;

  /// The last reprocess that failed — which conversation, and with which app — so its error and
  /// "Try Again" apply to that conversation only, even if the reader has opened another since.
  String? lastFailedReprocessConversationId;
  String? lastFailedReprocessAppId;

  /// The conversation the last successful reprocess replaced.
  String? reprocessedConversationId;

  /// The template the running reprocess asked for; null while it runs Omi's own summary.
  String? reprocessingAppId;

  String? _reprocessStage;
  String? _reprocessTitle;
  String _reprocessMarkdown = '';
  Timer? _reprocessTextNotify;

  /// Streamed text repaints the page at most this often.
  static const Duration _streamedTextInterval = Duration(milliseconds: 100);

  /// The running reprocess answers all at once, so there is no text or stage to show.
  bool reprocessUsesFallback = false;

  /// What the open conversation's running reprocess streamed so far: the server's step (`reading`,
  /// `writing`, `finalizing`), the early title, and the summary text.
  String? get reprocessStreamStage => isReprocessingOpenConversation ? _reprocessStage : null;
  String? get reprocessStreamTitle => isReprocessingOpenConversation ? _reprocessTitle : null;
  String get reprocessStreamMarkdown => isReprocessingOpenConversation ? _reprocessMarkdown : '';

  ({String id, String? title, bool settled})? _liveSummaryTitle;

  /// The live summary section's own stream: the early title of conversation [id], and whether the
  /// section stopped writing ([settled]). A null [title] keeps the one already reported.
  void reportLiveSummaryTitle(String id, {String? title, required bool settled}) {
    final known = _liveSummaryTitle;
    final next = (id: id, title: title ?? (known?.id == id ? known?.title : null), settled: settled);
    if (_isDisposed || next == known) return;
    _liveSummaryTitle = next;
    notifyListeners();
  }

  /// The open conversation's live summary section has nothing more to write.
  bool get liveSummarySettled =>
      _liveSummaryTitle != null && _liveSummaryTitle!.id == conversationOrNull?.id && _liveSummaryTitle!.settled;

  /// The name streamed for the open conversation before its summary is stored. Display only.
  String? get generatingTitle {
    if (isReprocessingOpenConversation) return _reprocessTitle;
    final live = _liveSummaryTitle;
    return live != null && live.id == conversationOrNull?.id ? live.title : null;
  }

  /// Bumped by every detail read, by opening another conversation and by a reprocess landing. A
  /// read applies only while it is still the latest, so a slow earlier response (an older poll, the
  /// previous conversation's fetch) can never replace newer data or another conversation's state.
  int _refreshGeneration = 0;
  App? selectedAppForReprocessing;

  final scaffoldKey = GlobalKey<ScaffoldState>();

  List<App> get appsList => appProvider?.apps ?? [];

  Structured get structured {
    return conversation.structured;
  }

  ServerConversation? _cachedConversation;

  /// Non-throwing variant of [conversation]. Build paths must use this so a
  /// transient miss (conversation deleted under us, day-group emptied) returns
  /// null instead of throwing from inside a Consumer's builder.
  ///
  /// Once a conversation is selected this only ever resolves to that same id.
  /// Substituting another conversation would silently retarget the page, and
  /// destructive actions (delete, visibility, rename) act on whatever this
  /// returns.
  @override
  ServerConversation? get conversationOrNull {
    final list = conversationProvider?.groupedConversations[selectedDate];
    final id = _cachedConversationId;

    ServerConversation? result;

    if (list != null && list.isNotEmpty) {
      if (id != null) {
        result = list.firstWhereOrNull((c) => c.id == id);
      } else {
        result = list.first;
        _cachedConversationId = result.id;
      }
    }

    result ??= _cachedConversation;
    if (result != null && id != null && result.id != id) return null;
    if (result != null) {
      // Validate with the *same* key function the list groups by
      // (`conversationLocalDayKey` over startedAt ?? createdAt). Comparing the
      // raw UTC year/month/day instead made this getter reject a conversation
      // that is actually present in the selected day-group whenever the
      // viewer's local day differs from the UTC day — an evening conversation
      // for any UTC+ viewer, a post-UTC-midnight one for any UTC- viewer —
      // blanking the detail page it was opened from (#10976).
      final effectiveDate = result.startedAt ?? result.createdAt;
      if (conversationLocalDayKey(effectiveDate) == conversationLocalDayKey(selectedDate)) {
        return _cachedConversation = result;
      }
    }

    return null;
  }

  /// Non-null accessor for call sites that already know the conversation is
  /// valid (gestures, async handlers). Build paths use [conversationOrNull].
  @override
  ServerConversation get conversation {
    final c = conversationOrNull;
    if (c == null) throw StateError("No valid conversation found");
    return c;
  }

  List<bool> appResponseExpanded = [];

  TextEditingController? titleController;
  FocusNode? titleFocusNode;

  bool isTranscriptExpanded = false;

  bool canDisplaySeconds = true;

  bool hasAudioRecording = false;

  bool editSegmentLoading = false;

  bool showUnassignedFloatingButton = true;

  void toggleEditSegmentLoading(bool value) {
    editSegmentLoading = value;
    notifyListeners();
  }

  void setShowUnassignedFloatingButton(bool value) {
    showUnassignedFloatingButton = value;
    notifyListeners();
  }

  /// [segmentId], never a row number: the transcript can be read again while the edit sheet is open.
  Future<void> saveEditingSegmentText(String segmentId, String newText) async {
    TranscriptSegment? line() =>
        conversationOrNull?.transcriptSegments.firstWhereOrNull((segment) => segment.id == segmentId);
    final segment = line();
    if (segment == null) {
      notifyError('SEGMENT_EDIT_GONE');
      return;
    }
    final conversationId = conversation.id;
    final oldText = segment.text;
    final text = newText.trim();

    if (text.isEmpty || text == oldText) return;

    // Optimistic update
    segment.text = text;
    notifyListeners();

    final result = await persistSegmentEdit(conversationId, segmentId, text);
    if (result != SegmentTextEditResult.saved && !_isDisposed) {
      final shown = conversationOrNull?.id == conversationId ? line() : null;
      if (shown?.text == text) shown!.text = oldText;
      notifyError(result == SegmentTextEditResult.historyFull ? 'SEGMENT_EDIT_LIMIT' : 'SEGMENT_EDIT_FAILED');
      notifyListeners();
    }
  }

  @visibleForTesting
  Future<SegmentTextEditResult> persistSegmentEdit(String conversationId, String segmentId, String text) =>
      updateConversationSegmentText(conversationId, segmentId, text);

  /// Summary edits that could not be saved, one per summary, kept so their text is not lost. They
  /// live as long as this provider, which is replaced when the account changes.
  final Map<_SummaryKey, UnsavedSummaryEdit> _unsavedSummaryEdits = {};

  /// Summaries with a save under way.
  final Map<_SummaryKey, _SummarySaves> _summarySaves = {};

  /// Counts the saves of each summary, so that a late failure knows whether a newer one replaced it.
  final Map<_SummaryKey, int> _summarySaveTurns = {};

  static _SummaryKey _keyOf(UnsavedSummaryEdit edit) => (conversationId: edit.conversationId, appId: edit.appId);

  Iterable<UnsavedSummaryEdit> _unsavedEditsOf(String conversationId) =>
      _unsavedSummaryEdits.values.where((edit) => edit.conversationId == conversationId);

  bool hasUnsavedSummaryEdit(String conversationId) => _unsavedEditsOf(conversationId).isNotEmpty;

  /// The edit a message about the open conversation is for: the one that failed last.
  UnsavedSummaryEdit? get lastUnsavedSummaryEdit {
    final open = conversationOrNull;
    return open == null ? null : _unsavedEditsOf(open.id).lastOrNull;
  }

  /// Text to put back in the editor when [appId]'s summary is edited again after a failed save. Text
  /// written for a summary that is no longer there comes back in the one that took its place.
  UnsavedSummaryEdit? unsavedSummaryEdit(String conversationId, String? appId) {
    final edits = _unsavedEditsOf(conversationId);
    return edits.firstWhereOrNull((edit) => edit.appId == appId) ??
        edits.firstWhereOrNull((edit) => _summaryText(_keyOf(edit)) == null);
  }

  bool _isKept(UnsavedSummaryEdit edit) => _unsavedSummaryEdits[_keyOf(edit)] == edit;

  /// Lets go of [edit], and of no other text.
  void discardUnsavedSummaryEdit(UnsavedSummaryEdit edit) {
    if (_isKept(edit)) _unsavedSummaryEdits.remove(_keyOf(edit));
  }

  /// Whether Try Again can save [edit]: it is still the kept text of a summary in the open conversation,
  /// which reads as it did when the edit was written. Otherwise the reader decides in the editor.
  bool canRetryUnsavedSummaryEdit(UnsavedSummaryEdit edit) => _isKept(edit) && _summaryText(_keyOf(edit)) == edit.over;

  /// Saves [edit] again, and nothing else. Another kept edit of the conversation then gets its own message.
  Future<void> retryUnsavedSummaryEdit(UnsavedSummaryEdit edit) async {
    if (!canRetryUnsavedSummaryEdit(edit)) return;
    await _saveEditingSummary(edit.appId, edit.over, edit.content);
    if (_isDisposed || _isKept(edit) || conversationOrNull?.id != edit.conversationId) return;
    announceUnsavedSummaryEdit(edit.conversationId);
  }

  /// Says so when the conversation being opened still has a summary edit that never saved: the save
  /// can fail after the reader has left the page.
  void announceUnsavedSummaryEdit(String conversationId) {
    if (hasUnsavedSummaryEdit(conversationId)) notifyError('SUMMARY_EDIT_FAILED');
  }

  void _keepSummaryEdit(UnsavedSummaryEdit edit) {
    final key = _keyOf(edit);
    // Removed first, so that the last entry is the one that failed last.
    _unsavedSummaryEdits.remove(key);
    _unsavedSummaryEdits[key] = edit;
    if (key.conversationId == conversationOrNull?.id) notifyError('SUMMARY_EDIT_FAILED');
    notifyListeners();
  }

  static AppResponse? _appResult(ServerConversation conversation, String? appId) =>
      conversation.appResults.firstWhereOrNull((result) => result.appId == appId);

  /// What [key]'s summary reads now in the open conversation, as [ConversationSummarySelection] shows
  /// it. Null when a save cannot reach it: gone, ambiguous, or behind an app's summary.
  String? _summaryText(_SummaryKey key) {
    final open = conversationOrNull;
    if (open == null || open.id != key.conversationId) return null;
    if (key.appId == null) {
      final selection = ConversationSummarySelection.select(open);
      return selection.isApp ? null : selection.content;
    }
    final results = open.appResults.where((result) => result.appId == key.appId).toList();
    return results.length == 1 ? results.single.content.trim() : null;
  }

  /// Saves [newContent], written over the summary text [over]. If the summary reads differently by now
  /// nothing is sent, on Save and on Try Again alike: the text is kept for the reader to decide.
  Future<void> _saveEditingSummary(String? appId, String over, String newContent) async {
    final trimmed = newContent.trim();
    if (trimmed.isEmpty) return;

    final ownerUid = SharedPreferencesUtil().uid;
    final edited = conversation;
    final key = (conversationId: edited.id, appId: appId);
    // Written over text of the reader's own that failed to save meanwhile: that text's base counts.
    final kept = _unsavedSummaryEdits[key];
    final base = kept != null && kept.content == over ? kept.over : over;
    if (_summaryText(key) != base) {
      return _keepSummaryEdit((conversationId: edited.id, appId: appId, content: trimmed, over: base));
    }

    final structured = edited.structured;
    final result = appId == null ? null : _appResult(edited, appId);
    String shown() => result?.content ?? structured.overview;
    void show(String content, List<Section> sections) {
      if (result != null) {
        result.content = content;
      } else {
        structured.overview = content;
        structured.sections = sections;
      }
    }

    // This save replaces any kept text: the reader has just chosen these words over it.
    _unsavedSummaryEdits.remove(key);
    if (trimmed == shown()) return;

    // While an earlier save is still under way, the text on screen is not on the server yet. A
    // rollback must return to what the server has, not to that text.
    final target = result ?? structured;
    final current = _summarySaves[key];
    final saves = current != null && identical(current.target, target)
        ? current
        : _summarySaves[key] = _SummarySaves(target, base, shown(), List<Section>.from(structured.sections));
    final turn = _summarySaveTurns[key] = (_summarySaveTurns[key] ?? 0) + 1;
    saves.pending++;

    // The first-party summary PATCH replaces the compatibility overview and
    // clears generated sections on the server. Keep the local projection in
    // the same state while the request is in flight.
    show(trimmed, []);
    notifyListeners();

    final success = await persistSummaryEdit(edited.id, appId, trimmed);
    if (--saves.pending == 0 && identical(_summarySaves[key], saves)) _summarySaves.remove(key);
    if (success) {
      saves
        ..savedText = trimmed
        ..savedContent = trimmed
        ..savedSections = [];
      if (appId == null && ownerUid.isNotEmpty && ownerUid == SharedPreferencesUtil().uid) {
        SiriIntegration.current.queueUpsertConversations([edited], expectedUid: ownerUid);
      }
      return;
    }
    if (_isDisposed) return;

    // A refresh or a newer edit may have replaced this state while the
    // request was pending. Roll back only the exact optimistic snapshot
    // that this request still owns.
    final owned = identical(result == null ? edited.structured : _appResult(edited, appId), target);
    if (owned && shown() == trimmed) show(saves.savedContent, saves.savedSections);

    // A newer save of the same summary replaced this text on purpose. Anything else is kept, also
    // when a refresh replaced the conversation or the reader opened another one.
    if (turn != _summarySaveTurns[key]) return notifyListeners();
    if (_summaryText(key) == trimmed) return notifyListeners(); // the server has it after all
    _keepSummaryEdit((conversationId: edited.id, appId: appId, content: trimmed, over: saves.savedText));
  }

  /// The persistence seam keeps optimistic summary state testable without
  /// sending a request. Production delegates to the summary PATCH endpoint.
  @visibleForTesting
  Future<bool> persistSummaryEdit(String conversationId, String? appId, String content) {
    return updateConversationSummary(conversationId, appId, content);
  }

  /// Save an edit against the same summary identity used for display. App output without an id is
  /// read-only because the current mutation API addresses results by app id.
  Future<void> saveEditingSummarySelection(ConversationSummarySelection selection, String newContent) async {
    if (selection.isApp && selection.appId == null) return;
    await _saveEditingSummary(selection.appId, selection.content, newContent);
  }

  void toggleIsTranscriptExpanded() {
    isTranscriptExpanded = !isTranscriptExpanded;
    notifyListeners();
  }

  // The open detail page derives its conversation from ConversationProvider
  // (conversationOrNull); this notify is how it sees server updates. A tick that
  // changes nothing the page reads (detailUpstreamFingerprint) notifies no one.
  // omi-perf-allow: proxy-hook-notify -- the open detail page derives its conversation from upstream
  void setProviders(AppProvider provider, ConversationProvider conversationProvider) {
    final sameProviders =
        identical(this.conversationProvider, conversationProvider) && identical(appProvider, provider);
    this.conversationProvider = conversationProvider;
    appProvider = provider;
    final fingerprint = detailUpstreamFingerprint(conversationOrNull,
        speakerRevision: conversationProvider.speakerIdentityRevision,
        apps: provider.apps,
        pendingDeletes: conversationProvider.memoriesToDelete.length);
    if (sameProviders && fingerprint == _upstreamFingerprint && !detailVmCacheOff()) return;
    _upstreamFingerprint = fingerprint;
    notifyListeners();
  }

  Object? _upstreamFingerprint;

  updateLoadingState(bool loading) {
    isLoading = loading;
    notifyListeners();
  }

  void setSelectedAppForReprocessing(App app) {
    selectedAppForReprocessing = app;
    notifyListeners();
  }

  void clearSelectedAppForReprocessing() {
    selectedAppForReprocessing = null;
    notifyListeners();
  }

  void updateConversation(String conversationId, DateTime date) {
    final list = conversationProvider?.groupedConversations[date];
    if (list != null) {
      final conv = list.firstWhereOrNull((c) => c.id == conversationId);
      if (conv != null) {
        if (_cachedConversationId != conv.id) resetSuggestedSummaryApps();
        selectedDate = date;
        _cachedConversationId = conv.id;
        _cachedConversation = conv;
        appResponseExpanded = List.filled(conv.appResults.length, false);
        notifyListeners();
      }
    }
  }

  void updateEventState(bool state, int i) {
    conversation.structured.events[i].created = state;
    notifyListeners();
  }

  void updateActionItemState(bool state, int i) {
    conversation.structured.actionItems[i].completed = state;
    notifyListeners();
  }

  /// Saves an edited title. Resolves null when nothing changed (blank or identical text keeps the
  /// current title), true when the server accepted it, false when it did not (the old title is
  /// restored).
  Future<bool?> saveTitle(String text) async {
    final target = conversationOrNull;
    if (target == null) return null;
    final title = text.trim();
    final previous = target.structured.title;
    final ownerUid = SharedPreferencesUtil().uid;
    // Leaving the field untouched never saves: if the server renamed the conversation while the field
    // was focused, the field still holds the title it showed, which is stale; adopt the server's.
    if (title.isEmpty ||
        title == previous.trim() ||
        !titleEditedByOwner(text: text, shownServerTitle: _fieldServerTitle)) {
      _fieldServerTitle = previous;
      if (titleController != null && titleController!.text != previous) titleController!.text = previous;
      return null;
    }
    target.structured.title = title;
    notifyListeners();
    final saved = await persistTitleEdit(target.id, title);
    if (saved) _fieldServerTitle = title;
    if (saved && ownerUid.isNotEmpty && ownerUid == SharedPreferencesUtil().uid) {
      SiriIntegration.current.queueUpsertConversations([target], expectedUid: ownerUid);
    }
    if (!saved && !_isDisposed) {
      target.structured.title = previous;
      if (_cachedConversationId == target.id && titleController != null) titleController!.text = previous;
      notifyListeners();
    }
    return saved;
  }

  @visibleForTesting
  Future<bool> persistTitleEdit(String conversationId, String title) => updateConversationTitle(conversationId, title);

  /// Folds an edit made in the shared task editor back into this conversation's task list.
  void applyTaskEdit(ActionItem item, {String? description, bool? completed, bool deleted = false}) {
    final items = conversationOrNull?.structured.actionItems;
    if (items == null || !items.contains(item)) return;
    if (deleted) {
      item.deleted = true;
    } else {
      if (description != null && description.trim().isNotEmpty) item.description = description;
      if (completed != null) item.completed = completed;
    }
    notifyListeners();
  }

  List<ActionItem> deletedActionItems = [];

  void deleteActionItem(int i) {
    deletedActionItems.add(conversation.structured.actionItems[i]);
    conversation.structured.actionItems.removeAt(i);
    notifyListeners();
  }

  void undoDeleteActionItem(int idx) {
    conversation.structured.actionItems.insert(idx, deletedActionItems.removeLast());
    notifyListeners();
  }

  void deleteActionItemPermanently(ActionItem item, int itemIdx) {
    deletedActionItems.removeWhere((element) => element == item);
    deleteConversationActionItem(conversation.id, item);
    notifyListeners();
  }

  void updateAppResponseExpanded(int index) {
    appResponseExpanded[index] = !appResponseExpanded[index];
    notifyListeners();
  }

  Future initConversation() async {
    // updateLoadingState(true);
    titleController?.dispose();
    titleFocusNode?.dispose();

    titleController = TextEditingController();
    titleFocusNode = FocusNode();

    showUnassignedFloatingButton = true;

    titleController!.text = conversation.structured.title;
    _lastServerTitle = conversation.structured.title;
    _fieldServerTitle = conversation.structured.title;
    // The title saves when editing ends (Done or leaving the field); the title field calls
    // [saveTitle] and reports the outcome.

    canDisplaySeconds = TranscriptSegment.canDisplaySeconds(conversation.transcriptSegments);

    loadPreferredSummarizationApp();

    fetchAndCacheEnabledConversationApps();

    // Pre-cache audio files in background
    if (conversation.hasAudio()) {
      precacheConversationAudio(conversation.id);
    }

    // updateLoadingState(false);
    notifyListeners();
  }

  /// False when [reprocessConversation] would leave without asking the server.
  bool get canReprocess =>
      !transcriptUnavailable &&
      !conversation.id.startsWith('ondevice-') &&
      !loadingReprocessConversation &&
      !_savingSpeaker;

  /// Regenerates the open conversation's summary, with [appId]'s template or Omi's own. Resolves
  /// false without doing anything while another reprocess or a speaker save is in flight.
  ///
  /// A failure is kept in [summaryFailure] (and announced as `REPROCESS_FAILED`): busy (409), the
  /// hourly limit (429), the template returning nothing — including a 200 whose conversation still
  /// has no summary for the request, which an older backend sends when another writer held the
  /// claim — or anything else.
  ///
  /// [forceOmi] (with a null [appId]) asks for Omi's own notes only: the server runs neither the
  /// preferred template nor a suggestion. Without it a null [appId] keeps the legacy meaning.
  Future<bool> reprocessConversation({String? appId, bool forceOmi = false}) async {
    if (!canReprocess) return false;
    _speakerSummaryRefreshTimer?.cancel();
    _speakerSummaryRefreshTimer = null;
    final target = conversation;
    _automaticSpeakerSummaryRefreshIds.remove(target.id);
    _confirmedSpeakerLabelingSessionIds.remove(target.id);
    // Any regeneration rewrites the summary from every saved label, so it also ends a labeling pass.
    if (_labelingSessionId == target.id) _endLabelingSession();
    final generation = _speakerEditGeneration;
    final requireSpeakerReceipt = offerSpeakerSummaryRefresh;
    Logger.debug('_reProcessConversation with appId: $appId');
    lastFailedReprocessConversationId = null;
    lastFailedReprocessAppId = null;
    recordSummaryFailure(null);
    reprocessingAppId = appId;
    loadingReprocessConversation = true;
    reprocessConversationId = target.id;
    // The receipt is a response header, known only after the pipeline ran: a stream cannot carry it.
    final stream = streamReprocess && !requireSpeakerReceipt ? _reprocessStream : null;
    reprocessUsesFallback = stream == null;
    notifyListeners();
    try {
      final omiOnly = forceOmi && appId == null;
      ReprocessResult? result;
      if (stream != null) {
        result = await stream(
          target.id,
          appId: appId,
          forceOmi: omiOnly,
          onEvent: (event) => _onReprocessEvent(target.id, event),
        );
      }
      if (result == null) {
        if (!reprocessUsesFallback && !_isDisposed) {
          reprocessUsesFallback = true;
          notifyListeners();
        }
        result = await _reprocess(
          target.id,
          appId: appId,
          requireSpeakerReceipt: requireSpeakerReceipt,
          forceOmi: omiOnly,
        );
      }
      if (_isDisposed) {
        _finishReprocessLoading();
        _flushEndedSpeakerLabelingSession(target.id);
        return false;
      }
      if (generation != _speakerEditGeneration) {
        _finishReprocessLoading();
        if (_automaticSpeakerSummaryRefreshIds.contains(target.id)) _scheduleAutomaticSpeakerSummaryRefresh(target.id);
        notifyListeners();
        return false;
      }
      PlatformManager.instance.analytics.reProcessConversation(target);
      final updatedConversation = result.conversation;
      if (result is ReprocessTranscriptionPending) {
        // A 409 has no copy, so remember it; a 200 copy is the server's own waiting state, shown as is.
        final waiting = result.conversation;
        if (waiting == null) TranscriptionPendingConversations.mark(target.id);
        if (waiting != null) conversationProvider?.updateConversation(waiting, preserveHomeStep: false);
        if (waiting != null && conversationOrNull?.id == target.id) {
          _cachedConversation = waiting;
          _refreshGeneration++;
        }
      }
      if (updatedConversation == null ||
          result is ReprocessTranscriptionPending ||
          !conversationHasRequestedSummary(updatedConversation, appId)) {
        _failReprocess(
          target,
          appId,
          switch (result) {
            ReprocessBusy() => SummaryFailureKind.busy,
            ReprocessRateLimited() => SummaryFailureKind.rateLimited,
            ReprocessProviderAccountFailure() => SummaryFailureKind.providerAccount,
            ReprocessTranscriptionPending() => SummaryFailureKind.transcriptionPending,
            _ when appId != null => SummaryFailureKind.template,
            _ => SummaryFailureKind.generic,
          },
          providerAccountFailure: result is ReprocessProviderAccountFailure ? result : null,
        );
        return false;
      }

      TranscriptionPendingConversations.unmark(target.id);
      conversationProvider?.updateConversation(updatedConversation, preserveHomeStep: false);
      SharedPreferencesUtil().modifiedConversationDetails = updatedConversation;

      // Update the cached conversation to ensure we have the latest data. Reads already in
      // flight predate this result; drop them.
      if (conversationOrNull?.id == target.id) {
        // The title field takes the new name now; it otherwise waits for the next detail read.
        _followServerTitle(updatedConversation);
        _cachedConversation = updatedConversation;
        _refreshGeneration++;
      }
      if (generation == _speakerEditGeneration && _speakerSummaryConversationId == target.id) {
        _speakerSummaryConversationId = null;
      }
      _finishReprocessLoading();
      // Show what the reader asked for, even when the server kept other templates' results first.
      showRequestedSummarySource(target.id, appId);
      notifyListeners();

      // Check if the selected app summary is in the apps list.
      final summarySelection = conversationOrNull == null ? null : getSummarySelection();
      if (summarySelection != null && summarySelection.isApp && summarySelection.appId != null && appProvider != null) {
        String appId = summarySelection.appId!;
        bool appExists = appProvider!.apps.any((app) => app.id == appId);
        if (!appExists) {
          await appProvider!.getApps();
          if (_isDisposed) return false;
        }
      }
      reprocessedConversationId = target.id;
      notifyInfo('REPROCESS_SUCCESS');
      notifyListeners();
      return true;
    } catch (err, stacktrace) {
      Logger.debug('reprocessConversation failed: ${err.runtimeType}');
      if (generation != _speakerEditGeneration) {
        _finishReprocessLoading();
        _scheduleAutomaticSpeakerSummaryRefresh(target.id);
        notifyListeners();
        return false;
      }
      // Settle the page first: crash reporting is best effort and must never leave it loading.
      if (!_isDisposed && loadingReprocessConversation && reprocessConversationId == target.id) {
        _failReprocess(target, appId, appId != null ? SummaryFailureKind.template : SummaryFailureKind.generic);
      }
      try {
        await reportReprocessCrash(err, stacktrace, target);
      } catch (reportError) {
        Logger.debug('reprocess crash report failed: ${reportError.runtimeType}');
      }
      return false;
    }
  }

  /// Crash-reporting seam for [reprocessConversation]; tests override it.
  @visibleForTesting
  Future<void> reportReprocessCrash(Object error, StackTrace stackTrace, ServerConversation target) async {
    final conversationReporting = PlatformManager.instance.analytics.getConversationEventProperties(target);
    await PlatformManager.instance.crashReporter.reportCrash(
      error,
      stackTrace,
      userAttributes: {
        'conversation_transcript_length': conversationReporting['transcript_length'].toString(),
        'conversation_transcript_word_count': conversationReporting['transcript_word_count'].toString(),
      },
    );
  }

  void _onReprocessEvent(String id, SummaryStreamEvent event) {
    if (_isDisposed || !loadingReprocessConversation || reprocessConversationId != id) return;
    switch (event) {
      case SummaryStage(:final stage):
        _reprocessStage = stage;
        // A retried request starts over.
        if (stage == 'reading') _reprocessMarkdown = '';
      case SummaryTitle(:final title) when title.trim().isNotEmpty:
        _reprocessTitle = title.trim();
      case SummarySection(:final markdown) when markdown.trim().isNotEmpty:
        _reprocessMarkdown = _reprocessMarkdown.isEmpty ? markdown : '$_reprocessMarkdown\n\n$markdown';
        _notifyStreamedText();
        return;
      case SummaryChunk(:final delta) when delta.isNotEmpty:
        _reprocessMarkdown += delta;
        _notifyStreamedText();
        return;
      default:
        return;
    }
    notifyListeners();
  }

  void _notifyStreamedText() => _reprocessTextNotify ??= Timer(_streamedTextInterval, () {
        _reprocessTextNotify = null;
        if (!_isDisposed) notifyListeners();
      });

  void _finishReprocessLoading() {
    _reprocessTextNotify?.cancel();
    _reprocessTextNotify = null;
    _reprocessStage = null;
    _reprocessTitle = null;
    _reprocessMarkdown = '';
    reprocessUsesFallback = false;
    loadingReprocessConversation = false;
    selectedAppForReprocessing = null;
    reprocessingAppId = null;
    reprocessConversationId = '';
  }

  void _failReprocess(ServerConversation target, String? appId, SummaryFailureKind kind,
      {ReprocessProviderAccountFailure? providerAccountFailure}) {
    _finishReprocessLoading();
    lastFailedReprocessConversationId = target.id;
    lastFailedReprocessAppId = appId;
    recordSummaryFailure(
      SummaryFailure(
        conversationId: target.id,
        kind: kind,
        appId: appId,
        providerAccountCode: providerAccountFailure?.code,
        providerAccountGatewayMessage: providerAccountFailure?.gatewayMessage,
      ),
    );
    // Not transcribed is not an error: a summary retry cannot change it.
    kind == SummaryFailureKind.transcriptionPending
        ? notifyInfo('REPROCESS_TRANSCRIPTION_PENDING')
        : notifyError('REPROCESS_FAILED');
    notifyListeners();
  }

  /// Returns the explicit source and body used by every summary surface.
  ConversationSummarySelection getSummarySelection() {
    return ConversationSummarySelection.select(conversation);
  }

  /// Returns the list of suggested summarization apps for this conversation
  List<String> getSuggestedApps() {
    return conversation.suggestedSummarizationApps;
  }

  /// Returns the list of suggested apps that are available in the current apps list
  List<App> getAvailableSuggestedApps() {
    final suggestedAppIds = getSuggestedApps();
    if (suggestedAppIds.isEmpty || appProvider == null) return [];

    return appProvider!.apps
        .where((app) => suggestedAppIds.contains(app.id) && app.worksWithMemories() && app.enabled)
        .toList();
  }

  /// Checks if an app is in the suggested apps list
  bool isAppSuggested(String appId) {
    return getSuggestedApps().contains(appId);
  }

  void setCachedConversation(ServerConversation conversation) {
    if (_cachedConversation?.id != conversation.id) {
      _finishSpeakerLabelingSession();
      _bridgedConversationIds.clear();
      resetRecordingTranscript();
    }
    if (_cachedConversationId != conversation.id) {
      detailLoad = ConversationDetailLoad.idle;
      _detailAccessUnavailable = false;
      _transcriptUnavailable = false;
      _refreshGeneration++;
      resetSuggestedSummaryApps();
    }
    _cachedConversation = conversation;
    _cachedConversationId = conversation.id;
    _hydratedDetail = null;
    _endedSpeakerLabelingSessionIds.remove(conversation.id);
    notifyListeners();
  }

  /// Re-reads the open conversation. With [trackLoad] the outcome is kept in [detailLoad] so a tab
  /// with nothing to show can say it is loading or offer Try Again; untracked refreshes stay
  /// silent and never overwrite a tracked failure with "loading".
  /// [read] replaces the detail read for this one refresh. Reliability experiment `fast_end_feedback`
  /// passes the conversation its waiting request already returned, so it lands through the same
  /// checks as any other read. Omitted (the baseline), this is the ordinary detail read.
  Future<bool> refreshConversation(
      {bool trackLoad = false, Future<ConversationByIdResult> Function(String)? read}) async {
    final openedId = conversationOrNull?.id;
    final ownerUid = SharedPreferencesUtil().uid;
    if (openedId == null) return false;
    if (openedId.startsWith('ondevice-')) {
      detailLoad = ConversationDetailLoad.idle;
      notifyListeners();
      return false;
    }
    final generation = ++_refreshGeneration;
    final speakerGeneration = _speakerEditGeneration;
    if (trackLoad) {
      detailLoad = ConversationDetailLoad.loading;
      notifyListeners();
    }
    ServerConversation? updatedConversation;
    var inaccessible = false;
    var unreadable = false;
    try {
      final result = await (read ?? _fetchConversationResult)(openedId);
      updatedConversation = result.item;
      inaccessible = result.inaccessible;
      unreadable = result.transcriptUnavailable;
      if (updatedConversation != null) {
        updatedConversation = OnDeviceTranscriptionController.instance.displayConversation(updatedConversation);
      }
    } catch (e) {
      Logger.debug('Error refreshing conversation: $e');
    }
    // A newer read, another conversation or a reprocess result superseded this one: it owns the
    // page now, including [detailLoad].
    if (_isDisposed ||
        SharedPreferencesUtil().uid != ownerUid ||
        generation != _refreshGeneration ||
        speakerGeneration != _speakerEditGeneration ||
        conversationOrNull?.id != openedId) {
      return false;
    }
    if (updatedConversation != null || inaccessible || unreadable) _transcriptUnavailable = unreadable;
    if (updatedConversation != null || inaccessible) _detailAccessUnavailable = inaccessible;
    if (updatedConversation != null) {
      if (updatedConversation.id != openedId) {
        if (!_syncConversationId.hasMatch(openedId)) return false;
        _adoptBridgedConversation(openedId, updatedConversation);
      } else {
        if (updatedConversation.isAdmittedForTranscription && updatedConversation.homeStep != 'transcribing') {
          updatedConversation = updatedConversation.withHomeStep('transcribing');
        } else if (updatedConversation.homeStep == null &&
            conversation.homeStep == 'failed' &&
            (updatedConversation.status == ConversationStatus.processing ||
                updatedConversation.status == ConversationStatus.merging)) {
          updatedConversation = updatedConversation.withHomeStep('failed');
        }
        // A transcript in the detail copy proves transcription finished; a missing Home step proves nothing.
        TranscriptionPendingConversations.observe(updatedConversation);
        conversationProvider?.updateConversation(updatedConversation);
        _followServerTitle(updatedConversation);
        _cachedConversation = updatedConversation;
        _hydratedDetail = (owner: ownerUid, row: conversationOrNull ?? updatedConversation);
        clearSettledSummaryFailure(updatedConversation);
        resetRecordingTranscript();
      }
    }
    if (detailLoad == ConversationDetailLoad.loading) {
      detailLoad = updatedConversation != null ? ConversationDetailLoad.idle : ConversationDetailLoad.failed;
    } else if (updatedConversation != null && detailLoad == ConversationDetailLoad.failed) {
      detailLoad = ConversationDetailLoad.idle;
    }
    notifyListeners();
    // True only when a fresh read actually landed, so callers (the busy failure card's
    // "Check Again") can keep their retry action instead of dismissing on a failed read.
    return updatedConversation != null;
  }

  /// The open sync donor was bridged into [survivor]: it becomes the open conversation, and every
  /// piece of speaker state follows it, so a labeling pass in progress stays open (bar, Undo, Done)
  /// and its single regeneration targets the survivor.
  void _adoptBridgedConversation(String donorId, ServerConversation survivor) {
    final survivorId = survivor.id;
    _bridgedConversationIds[donorId] = survivorId;
    _cachedConversationId = survivorId;
    selectedDate = conversationLocalDayKey(survivor.startedAt ?? survivor.createdAt);
    if (_speakerSummaryConversationId == donorId) _speakerSummaryConversationId = survivorId;
    // The undo stack is keyed by segment, not conversation, so it carries over as is.
    if (_labelingSessionId == donorId) _labelingSessionId = survivorId;
    for (final ids in [
      _automaticSpeakerSummaryRefreshIds,
      _confirmedSpeakerLabelingSessionIds,
      _endedSpeakerLabelingSessionIds,
    ]) {
      if (ids.remove(donorId)) ids.add(survivorId);
    }
    conversationProvider?.replaceBridgedConversation(donorId, survivor);
    _followServerTitle(survivor);
    _cachedConversation = survivor;
  }

  /// The title the last server read carried (not the cached conversation, which a save mutates).
  String? _lastServerTitle;

  /// The server (or saved) title the title field last took; text equal to it was not edited by the owner.
  String? _fieldServerTitle;

  /// A re-read (a live conversation's 15 s refresh, or its bridge survivor) whose server title changed
  /// updates the title field, which [initConversation] filled once. The field follows only while it
  /// still shows the previous server title: an edit in progress, a typed title or a just-saved one
  /// differs from it and is never overwritten, including by a re-read that predates the save.
  @visibleForTesting
  void followServerTitle(ServerConversation next) => _followServerTitle(next);

  void _followServerTitle(ServerConversation next) {
    final previous = _lastServerTitle;
    _lastServerTitle = next.structured.title;
    final controller = titleController;
    if (controller == null) return;
    final followed = followedServerTitle(
      previousServerTitle: previous,
      nextServerTitle: next.structured.title,
      fieldText: controller.text,
      editing: titleFocusNode?.hasFocus == true,
    );
    if (followed != null) {
      controller.text = followed;
      _fieldServerTitle = followed;
    }
  }

  void updateFolderIdLocally(String? newFolderId) {
    if (_cachedConversation != null) {
      _cachedConversation!.folderId = newFolderId;
      conversationProvider?.updateConversation(_cachedConversation!);
      notifyListeners();
    }
  }

  void updateVisibilityLocally(ConversationVisibility newVisibility) {
    if (_cachedConversation != null) {
      _cachedConversation!.visibility = newVisibility;
      conversationProvider?.updateConversation(_cachedConversation!);
      notifyListeners();
    }
  }

  /// Unlinks the calendar event from the current conversation
  Future<bool> unlinkCalendarEvent() async {
    try {
      final success = await _unlinkCalendar(conversation.id);
      if (success) {
        _updateLocalConversationWithCalendarEvent(null);
        notifyListeners();
        return true;
      }
      return false;
    } catch (e) {
      return false;
    }
  }

  /// Helper method to update the local conversation state with a calendar event
  void _updateLocalConversationWithCalendarEvent(CalendarEventLink? calendarEvent) {
    if (_cachedConversation != null) {
      final updatedConversation = ServerConversation(
        id: _cachedConversation!.id,
        createdAt: _cachedConversation!.createdAt,
        structured: _cachedConversation!.structured,
        startedAt: _cachedConversation!.startedAt,
        finishedAt: _cachedConversation!.finishedAt,
        transcriptSegments: _cachedConversation!.transcriptSegments,
        appResults: _cachedConversation!.appResults,
        suggestedSummarizationApps: _cachedConversation!.suggestedSummarizationApps,
        geolocation: _cachedConversation!.geolocation,
        photos: _cachedConversation!.photos,
        audioFiles: _cachedConversation!.audioFiles,
        discarded: _cachedConversation!.discarded,
        deleted: _cachedConversation!.deleted,
        source: _cachedConversation!.source,
        language: _cachedConversation!.language,
        externalIntegration: _cachedConversation!.externalIntegration,
        calendarEvent: calendarEvent,
        status: _cachedConversation!.status,
        homeStep: _cachedConversation!.homeStep,
        isLocked: _cachedConversation!.isLocked,
        lockReason: _cachedConversation!.lockReason,
        starred: _cachedConversation!.starred,
        folderId: _cachedConversation!.folderId,
        visibility: _cachedConversation!.visibility,
        captureGroup: _cachedConversation!.captureGroup,
        speakerResolution: _cachedConversation!.speakerResolution,
        captureCoverage: _cachedConversation!.captureCoverage,
      );
      _cachedConversation = updatedConversation;
      conversationProvider?.updateConversation(updatedConversation);
    }
    notifyListeners();
  }

  /// Auto-links the conversation to the best overlapping calendar event
  Future<CalendarEventLink?> autoLinkCalendarEvent() async {
    try {
      final calendarEvent = await _autoLinkCalendar(conversation.id);
      if (calendarEvent != null) {
        _updateLocalConversationWithCalendarEvent(calendarEvent);
      }
      return calendarEvent;
    } catch (e) {
      debugPrint('Error auto-linking calendar event: $e');
      return null;
    }
  }

  /// Links the conversation to a specific calendar event by event ID
  Future<CalendarEventLink?> linkCalendarEvent(String eventId) async {
    try {
      final calendarEvent = await _linkCalendar(conversation.id, eventId);
      if (calendarEvent != null) {
        _updateLocalConversationWithCalendarEvent(calendarEvent);
      }
      return calendarEvent;
    } catch (e) {
      debugPrint('Error linking calendar event: $e');
      return null;
    }
  }

  /// Lists Google Calendar events around the conversation time for the picker UI; null when the
  /// calendar could not be read.
  Future<List<CalendarEventLink>?> listCalendarEventsForPicker() async {
    try {
      final conversationStart = conversation.startedAt ?? conversation.createdAt;
      final conversationEnd = conversation.finishedAt ?? conversationStart.add(const Duration(hours: 1));

      final timeMin = conversationStart.subtract(const Duration(hours: 2));
      final timeMax = conversationEnd.add(const Duration(hours: 2));

      return await listGoogleCalendarEvents(timeMin: timeMin, timeMax: timeMax, maxResults: 30);
    } catch (e) {
      debugPrint('Error listing calendar events: $e');
      return null;
    }
  }

  bool _isDisposed = false;

  @override
  bool get summaryGenerationDisposed => _isDisposed;

  @override
  void dispose() {
    _finishSpeakerLabelingSession();
    _isDisposed = true;
    _reprocessTextNotify?.cancel();
    super.dispose();
  }
}

/// One labeling action in a pass: the labels its lines had before, for Undo.
class _SpeakerLabelUndo {
  const _SpeakerLabelUndo({required this.generation, required this.before, required this.changedIds});

  final int generation;
  final Map<String, (bool, String?, String?)> before;
  final Set<String> changedIds;
}
