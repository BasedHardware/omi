import 'dart:convert';
import 'dart:math';

import 'package:flutter/material.dart';

import 'package:collection/collection.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/backend/schema/capture_group.dart';
import 'package:omi/backend/schema/conversation_speakers.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/gen/conversation_wire.g.dart' as wire;
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/utils/audio/audio_timeline_mapper.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/ui/omi_tokens.dart';

/// Grep-style transcript hit from conversation search (seek-to-moment).
class TranscriptMatchSnippet {
  final String text;
  final String? segmentId;
  final double? start;
  final double? end;
  final int? startMs;
  final int? endMs;
  final int? speakerId;

  const TranscriptMatchSnippet({
    required this.text,
    this.segmentId,
    this.start,
    this.end,
    this.startMs,
    this.endMs,
    this.speakerId,
  });

  factory TranscriptMatchSnippet.fromJson(Map<String, dynamic> json) {
    return TranscriptMatchSnippet(
      text: (json['text'] ?? '').toString(),
      segmentId: json['segment_id']?.toString(),
      start: (json['start'] as num?)?.toDouble(),
      end: (json['end'] as num?)?.toDouble(),
      startMs: (json['start_ms'] as num?)?.toInt(),
      endMs: (json['end_ms'] as num?)?.toInt(),
      speakerId: (json['speaker_id'] as num?)?.toInt(),
    );
  }
}

/// Seek-to-moment args derived from search hit snippets (find-and-play).
class SearchMomentSeek {
  final double start;
  final double end;

  const SearchMomentSeek({required this.start, required this.end});
}

/// When search returned a timed transcript snippet, open the transcript tab at that moment.
SearchMomentSeek? searchMomentSeekFromSnippets({
  required List<TranscriptMatchSnippet> snippets,
  required String searchQuery,
}) {
  if (searchQuery.trim().isEmpty || snippets.isEmpty) return null;
  final snippet = snippets.firstWhereOrNull((candidate) => candidate.start != null);
  if (snippet == null) return null;
  final start = snippet.start!;
  return SearchMomentSeek(start: start, end: snippet.end ?? start);
}

class CreateConversationResponse {
  final List<ServerMessage> messages;
  final ServerConversation? conversation;

  CreateConversationResponse({required this.messages, required this.conversation});

  factory CreateConversationResponse.fromJson(Map<String, dynamic> json) {
    return CreateConversationResponse.fromGeneratedWireJson(json);
  }

  factory CreateConversationResponse.fromGeneratedWireJson(Map<String, dynamic> json) {
    return CreateConversationResponse(
      messages: ((json['messages'] ?? []) as List<dynamic>)
          .map((message) => ServerMessage.fromGeneratedWireJson(message as Map<String, dynamic>))
          .toList(),
      conversation: json['conversation'] != null
          ? ServerConversation.fromJson(json['conversation'] as Map<String, dynamic>)
          : (json['memory'] != null ? ServerConversation.fromJson(json['memory'] as Map<String, dynamic>) : null),
    );
  }
}

enum ConversationSource {
  friend,
  omi,
  workflow,
  openglass,
  screenpipe,
  sdcard,
  fieldy,
  bee,
  xor,
  frame,
  friend_com,
  apple_watch,
  phone,
  desktop,
  limitless,
  rayban_meta,
}

class ConversationExternalData {
  final String text;

  ConversationExternalData({required this.text});

  factory ConversationExternalData.fromJson(Map<String, dynamic> json) =>
      ConversationExternalData(text: json['text'] ?? '');

  Map<String, dynamic> toJson() => {'text': text};
}

// ignore: constant_identifier_names
enum ConversationVisibility {
  private_('private'),
  shared('shared');

  final String value;
  const ConversationVisibility(this.value);

  static ConversationVisibility fromString(String? s) {
    if (s == private_.value) return private_;
    if (s == shared.value) return shared;
    if (s == 'public') return shared;
    return private_;
  }
}

enum ConversationPostProcessingStatus { not_started, in_progress, completed, canceled, failed }

enum ConversationPostProcessingModel { fal_whisperx, custom_whisperx }

enum ConversationStatus { in_progress, processing, merging, completed, failed }

class ConversationPostProcessing {
  final ConversationPostProcessingStatus status;
  final ConversationPostProcessingModel? model;
  final String? failReason;

  ConversationPostProcessing({required this.status, required this.model, this.failReason});

  factory ConversationPostProcessing.fromJson(Map<String, dynamic> json) {
    return ConversationPostProcessing(
      status: ConversationPostProcessingStatus.values.asNameMap()[json['status']] ??
          ConversationPostProcessingStatus.in_progress,
      model: ConversationPostProcessingModel.values.asNameMap()[json['model']] ??
          ConversationPostProcessingModel.fal_whisperx,
      failReason: json['fail_reason'],
    );
  }

  toJson() => {'status': status.toString().split('.').last, 'model': model.toString().split('.').last};
}

enum ServerProcessingConversationStatus {
  capturing('capturing'),
  processing('processing'),
  done('done'),
  unknown('unknown');

  final String value;

  const ServerProcessingConversationStatus(this.value);

  static ServerProcessingConversationStatus valuesFromString(String value) {
    return ServerProcessingConversationStatus.values.firstWhereOrNull((e) => e.value == value) ??
        ServerProcessingConversationStatus.unknown;
  }
}

class ConversationPhoto {
  String id;
  final String base64;
  String? description;
  final String? contentType;
  final String? storageId;
  final DateTime createdAt;
  bool discarded;

  ConversationPhoto({
    required this.id,
    required this.base64,
    this.description,
    this.contentType,
    this.storageId,
    required this.createdAt,
    this.discarded = false,
  });

  factory ConversationPhoto.fromJson(Map<String, dynamic> json) {
    final generated = wire.GeneratedConversationPhoto.fromJson(json);
    return ConversationPhoto.fromGenerated(generated);
  }

  factory ConversationPhoto.fromGenerated(wire.GeneratedConversationPhoto generated) {
    return ConversationPhoto(
      id: generated.id ?? '',
      base64: generated.base64,
      description: generated.description,
      contentType: generated.contentType,
      storageId: generated.storageId,
      createdAt: generated.createdAt ?? DateTime.now(),
      discarded: generated.discarded,
    );
  }

  wire.GeneratedConversationPhoto toGenerated() {
    return wire.GeneratedConversationPhoto(
      id: id,
      base64: base64,
      description: description,
      contentType: contentType,
      createdAt: createdAt,
      discarded: discarded,
      storageId: storageId,
    );
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

/// Links a conversation to a Google Calendar event.
class CalendarEventLink {
  final String eventId;
  final String title;
  final List<String> attendees;
  final List<String> attendeeEmails;
  final DateTime startTime;
  final DateTime endTime;
  final String? htmlLink;

  CalendarEventLink({
    required this.eventId,
    required this.title,
    this.attendees = const [],
    this.attendeeEmails = const [],
    required this.startTime,
    required this.endTime,
    this.htmlLink,
  });

  factory CalendarEventLink.fromJson(Map<String, dynamic> json) {
    final generated = wire.GeneratedCalendarEventLink.fromJson(json);
    return CalendarEventLink.fromGenerated(generated);
  }

  factory CalendarEventLink.fromGenerated(wire.GeneratedCalendarEventLink generated) {
    return CalendarEventLink(
      eventId: generated.eventId,
      title: generated.title,
      attendees: generated.attendees,
      attendeeEmails: generated.attendeeEmails,
      startTime: generated.startTime,
      endTime: generated.endTime,
      htmlLink: generated.htmlLink,
    );
  }

  wire.GeneratedCalendarEventLink toGenerated() {
    return wire.GeneratedCalendarEventLink(
      eventId: eventId,
      title: title,
      attendees: attendees,
      attendeeEmails: attendeeEmails,
      startTime: startTime,
      endTime: endTime,
      htmlLink: htmlLink,
    );
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

class AudioFile {
  final String id;
  final String uid;
  final String conversationId;
  final List<double> chunkTimestamps;
  final String provider;
  final DateTime? startedAt;
  final double duration;

  AudioFile({
    required this.id,
    required this.uid,
    required this.conversationId,
    required this.chunkTimestamps,
    this.provider = 'gcp',
    this.startedAt,
    required this.duration,
  });

  factory AudioFile.fromJson(Map<String, dynamic> json) {
    final generated = wire.GeneratedAudioFile.fromJson(json);
    return AudioFile.fromGenerated(generated);
  }

  factory AudioFile.fromGenerated(wire.GeneratedAudioFile generated) {
    return AudioFile(
      id: generated.id,
      uid: generated.uid,
      conversationId: generated.conversationId,
      chunkTimestamps: generated.chunkTimestamps,
      provider: generated.provider,
      startedAt: generated.startedAt,
      duration: generated.duration,
    );
  }

  wire.GeneratedAudioFile toGenerated() {
    return wire.GeneratedAudioFile(
      id: id,
      uid: uid,
      conversationId: conversationId,
      chunkTimestamps: chunkTimestamps,
      provider: provider,
      startedAt: startedAt,
      duration: duration,
    );
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}

TranscriptSegment _transcriptSegmentFromGenerated(wire.GeneratedTranscriptSegment generated) {
  return TranscriptSegment.fromGenerated(generated);
}

/// Conversation-level dense playback artifact stamp: one MP3 per conversation
/// (inter-part gaps collapsed) + the spans manifest for wall-clock mapping.
class ConversationAudioInfo {
  final double duration; // wall-clock seconds
  final double capturedDuration; // seconds of actual audio
  final List<ConversationAudioSpan> spans;

  ConversationAudioInfo({required this.duration, required this.capturedDuration, this.spans = const []});

  factory ConversationAudioInfo.fromGenerated(wire.GeneratedConversationAudio generated) {
    return ConversationAudioInfo(
      duration: generated.duration,
      capturedDuration: generated.capturedDuration,
      spans: generated.spans
          .map(
            (s) => ConversationAudioSpan(
              fileId: s.fileId,
              wallOffset: s.wallOffset,
              artifactOffset: s.artifactOffset,
              len: s.len,
            ),
          )
          .toList(),
    );
  }
}

/// Transcript-derived Home presentation. Detail still hydrates the real transcript.
class HomeListTranscriptEvidence {
  const HomeListTranscriptEvidence(this.hasOwnerSpeech, this.durationSeconds, this.previewPrefix);

  final bool hasOwnerSpeech;
  final int durationSeconds;
  final String? previewPrefix;

  static HomeListTranscriptEvidence? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) return null;
    final owner = json['has_owner_speech'];
    final duration = json['duration_seconds'];
    final preview = json['preview_prefix'];
    if (owner is! bool || duration is! int || duration < 0 || (preview != null && preview is! String)) {
      return null;
    }
    return HomeListTranscriptEvidence(owner, duration, preview as String?);
  }

  Map<String, dynamic> toJson() => {
        'has_owner_speech': hasOwnerSpeech,
        'duration_seconds': durationSeconds,
        if (previewPrefix != null) 'preview_prefix': previewPrefix,
      };
}

class ServerConversation {
  final String id;
  final Map<String, dynamic>? onDeviceProvenance;
  final Map<String, dynamic>? clientProcessing;
  final DateTime createdAt;
  final DateTime? startedAt;
  final DateTime? finishedAt;

  final Structured structured;
  final List<TranscriptSegment> transcriptSegments;
  final bool transcriptSegmentsLoaded;
  final HomeListTranscriptEvidence? homeListTranscriptEvidence;

  bool? get hasOwnerSpeech => transcriptSegmentsLoaded
      ? transcriptSegments.any((segment) => segment.isUser)
      : homeListTranscriptEvidence?.hasOwnerSpeech;
  final Geolocation? geolocation;
  final List<ConversationPhoto> photos;
  final List<AudioFile> audioFiles;
  final ConversationAudioInfo? conversationAudio;

  final List<AppResponse> appResults;
  final List<String> suggestedSummarizationApps;
  final ConversationSource? source;
  final String? language; // applies to friend/omi only

  final ConversationExternalData? externalIntegration;

  /// Calendar event link - set when conversation overlaps with a Google Calendar event
  final CalendarEventLink? calendarEvent;

  ConversationStatus status;
  bool discarded;
  final bool deleted;
  final String? syncMergedInto;

  /// The server's content classification ('conversation', 'media', 'noise'); noise and media
  /// rows the server discarded are the clips Home folds into one line per day.
  final String? contentKind;
  bool get isFoldedNoise => discarded && (contentKind == 'media' || contentKind == 'noise');
  bool get isMergedDonor => syncMergedInto != null && syncMergedInto!.isNotEmpty;
  bool get isHiddenFromDefaultList => discarded || deleted || isMergedDonor;
  final bool isLocked;

  /// Why the server answered this row as locked; null for the plan's recording limit.
  final String? lockReason;

  /// Hidden only because the free plan shows recent notes. Nothing waits to be processed.
  bool get isOlderThanPlan => isLocked && lockReason == 'history';
  bool starred;
  String? folderId;
  ConversationVisibility visibility;

  /// The app keeps its historical private fallback for unknown wire values;
  /// Siri excludes that row instead of inferring the owner's visibility.
  final bool siriVisibilityValid;

  /// Search-only transcript evidence for find-and-play.
  final List<TranscriptMatchSnippet> matchSnippets;

  /// The event this recording belongs to when other devices recorded it too;
  /// null for a conversation captured by one surface.
  final CaptureGroup? captureGroup;

  /// Whether and which speaker ids are people; null on conversations processed before it existed.
  final ConversationSpeakers? speakerResolution;

  /// Server-authored: summarization failed on a transient error after its retries and a
  /// reprocess can still succeed. Absent (false) on every other row, including rows where the
  /// model ran and found nothing to summarize.
  final bool summaryRetryable;
  final bool processingDeferred;

  /// Server-authored Home step for a row still being processed: 'transcribing',
  /// 'writing_notes' or 'failed'. Null on finished rows and from older servers.
  final String? homeStep;

  /// Server-authored read projection: 'overdue' for an expired wait without a failure receipt,
  /// or 'failed' for a failure receipt that blocks summary retry.
  final String? transcriptionWait;

  /// Server-authored admission for this recording. Older servers omit it.
  final String? transcriptionAdmission;

  bool get isTranscriptionAllowanceHeld => transcriptionAdmission == 'allowance_held';
  bool get isAdmittedForTranscription => transcriptionAdmission == 'processing';

  /// Authoritative episode membership, including before the episode list arrives.
  final String? episodeId;

  /// Recordings-and-conversations (v3) fields; null from older servers and one-to-one conversations.
  final ConversationV3Fields? v3;

  /// Coverage projected from the server capture receipt; absent on legacy rows.
  final String? captureCoverage;

  /// Voices whose whole-voice `not_a_person` decision still wins the server's
  /// manual speaker receipt. Server-authored receipt authority; null when the
  /// conversation carries no manual speaker decision.
  final List<int>? excludedSpeakers;

  // local label
  bool isNew = false;

  /// Local, never serialized: the transcript was kept from an earlier detail read because a list
  /// refresh carried none (see [keepingTranscriptOf]). It may be out of date, so the detail page
  /// re-reads the conversation instead of trusting it.
  bool transcriptCarried = false;

  ServerConversation({
    required this.id,
    required this.createdAt,
    this.onDeviceProvenance,
    this.clientProcessing,
    required this.structured,
    this.startedAt,
    this.finishedAt,
    this.transcriptSegments = const [],
    this.transcriptSegmentsLoaded = true,
    this.homeListTranscriptEvidence,
    this.appResults = const [],
    this.suggestedSummarizationApps = const [],
    this.geolocation,
    this.photos = const [],
    this.audioFiles = const [],
    this.conversationAudio,
    this.discarded = false,
    this.deleted = false,
    this.syncMergedInto,
    this.contentKind,
    this.source,
    this.language,
    this.externalIntegration,
    this.calendarEvent,
    this.status = ConversationStatus.completed,
    this.isLocked = false,
    this.lockReason,
    this.starred = false,
    this.folderId,
    this.visibility = ConversationVisibility.private_,
    this.siriVisibilityValid = true,
    this.matchSnippets = const [],
    this.captureGroup,
    this.speakerResolution,
    this.summaryRetryable = false,
    this.processingDeferred = false,
    this.captureCoverage,
    this.excludedSpeakers,
    this.homeStep,
    this.transcriptionWait,
    this.transcriptionAdmission,
    this.episodeId,
    this.v3,
  });

  /// List rows omit transcript_segments ("unknown/not loaded, not an empty transcript"), while the
  /// detail page loads the transcript once and reads it back from the provider's list. A refreshed
  /// row with no transcript therefore keeps the one [loaded] already has. A locked row is redacted
  /// on purpose and keeps nothing.
  ServerConversation keepingTranscriptOf(ServerConversation? loaded) {
    if (transcriptSegments.isNotEmpty || isLocked) return this;
    if (loaded == null || loaded.transcriptSegments.isEmpty) return this;
    return withTranscriptSegments(loaded.transcriptSegments)..transcriptCarried = true;
  }

  /// This conversation with [segments] as its transcript; every other field is carried over.
  ServerConversation withTranscriptSegments(List<TranscriptSegment> segments) =>
      _copy(transcriptSegments: segments, transcriptSegmentsLoaded: true);

  /// Carry Home's list-only presentation through a detail refresh without losing its content.
  ServerConversation withHomeStep(String step) => _copy(homeStep: step)..transcriptCarried = transcriptCarried;

  ServerConversation _copy({
    List<TranscriptSegment>? transcriptSegments,
    bool? transcriptSegmentsLoaded,
    String? homeStep,
  }) =>
      ServerConversation(
        id: id,
        createdAt: createdAt,
        onDeviceProvenance: onDeviceProvenance,
        clientProcessing: clientProcessing,
        structured: structured,
        startedAt: startedAt,
        finishedAt: finishedAt,
        transcriptSegments: transcriptSegments ?? this.transcriptSegments,
        transcriptSegmentsLoaded: transcriptSegmentsLoaded ?? this.transcriptSegmentsLoaded,
        homeListTranscriptEvidence: homeListTranscriptEvidence,
        appResults: appResults,
        suggestedSummarizationApps: suggestedSummarizationApps,
        geolocation: geolocation,
        photos: photos,
        audioFiles: audioFiles,
        conversationAudio: conversationAudio,
        discarded: discarded,
        deleted: deleted,
        syncMergedInto: syncMergedInto,
        contentKind: contentKind,
        source: source,
        language: language,
        externalIntegration: externalIntegration,
        calendarEvent: calendarEvent,
        status: status,
        isLocked: isLocked,
        lockReason: lockReason,
        starred: starred,
        folderId: folderId,
        visibility: visibility,
        siriVisibilityValid: siriVisibilityValid,
        matchSnippets: matchSnippets,
        captureGroup: captureGroup,
        speakerResolution: speakerResolution,
        summaryRetryable: summaryRetryable,
        processingDeferred: processingDeferred,
        captureCoverage: captureCoverage,
        homeStep: homeStep ?? this.homeStep,
        transcriptionWait: transcriptionWait,
        transcriptionAdmission: transcriptionAdmission,
        episodeId: episodeId,
        v3: v3,
      )..isNew = isNew;

  factory ServerConversation.fromJson(Map<String, dynamic> json) {
    final normalized = Map<String, dynamic>.from(json);
    final captureEvidence = json['capture_evidence'];
    if (captureEvidence is Map && captureEvidence['coverage'] is String) {
      normalized['capture_coverage'] = captureEvidence['coverage'];
    }
    final structured = json['structured'] is Map<String, dynamic> ? Structured.fromJson(json['structured']) : null;
    if (structured != null) {
      normalized['structured'] = structured.toGenerated().toJson();
    }
    // Legacy caches (< toJson wire-format fix) wrote plugins_results entries as
    // {'appId', 'content'}; the wire parser requires the plugin_id key.
    final rawPluginResults = normalized['plugins_results'];
    if (rawPluginResults is List) {
      normalized['plugins_results'] = rawPluginResults.map((entry) {
        if (entry is Map<String, dynamic> && !entry.containsKey('plugin_id')) {
          return {...entry, 'plugin_id': entry['appId'] ?? entry['app_id']};
        }
        return entry;
      }).toList();
    }
    final generated = wire.GeneratedConversation.fromJson(normalized);
    final rawSnippets = json['match_snippets'];
    final snippets = rawSnippets is List
        ? rawSnippets
            .whereType<Map>()
            .map((e) => TranscriptMatchSnippet.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <TranscriptMatchSnippet>[];
    return ServerConversation.fromGenerated(
      generated,
      structured: structured,
      geolocation: json['geolocation'] is Map<String, dynamic> ? Geolocation.fromJson(json['geolocation']) : null,
      deleted: json['deleted'] ?? false,
      syncMergedInto: json['sync_merged_into'] as String?,
      siriVisibilityValid: json['siri_visibility_valid'] != false &&
          (json['visibility'] == null || const ['private', 'shared', 'public'].contains(json['visibility'])),
      matchSnippets: snippets,
      processingDeferred: json['processing_deferred'] == true,
      transcriptSegmentsLoaded: json['transcript_segments'] is List,
      homeListTranscriptEvidence: HomeListTranscriptEvidence.fromJson(json['home_list_transcript_evidence']),
      homeStep: json['home_step'] is String ? json['home_step'] as String : null,
      lockReason: json['lock_reason'] is String ? json['lock_reason'] as String : null,
      transcriptionWait: json['transcription_wait'] is String ? json['transcription_wait'] as String : null,
      transcriptionAdmission:
          json['transcription_admission'] is String ? json['transcription_admission'] as String : null,
      onDeviceProvenance:
          json['on_device_provenance'] is Map ? Map<String, dynamic>.from(json['on_device_provenance']) : null,
      clientProcessing: json['client_processing'] is Map ? Map<String, dynamic>.from(json['client_processing']) : null,
      v3: ConversationV3Fields.fromJson(json),
    );
  }

  factory ServerConversation.fromGenerated(
    wire.GeneratedConversation generated, {
    Structured? structured,
    Geolocation? geolocation,
    bool deleted = false,
    String? syncMergedInto,
    bool siriVisibilityValid = true,
    bool? processingDeferred,
    bool transcriptSegmentsLoaded = true,
    HomeListTranscriptEvidence? homeListTranscriptEvidence,
    List<TranscriptMatchSnippet>? matchSnippets,
    Map<String, dynamic>? onDeviceProvenance,
    Map<String, dynamic>? clientProcessing,
    String? homeStep,
    String? lockReason,
    String? transcriptionWait,
    String? transcriptionAdmission,
    ConversationV3Fields? v3,
  }) {
    final snippets = matchSnippets ?? const <TranscriptMatchSnippet>[];
    return ServerConversation(
      id: generated.id,
      onDeviceProvenance: onDeviceProvenance,
      clientProcessing: clientProcessing ?? generated.clientProcessing?.toJson(),
      createdAt: generated.createdAt,
      structured: structured ?? Structured.fromGenerated(generated.structured),
      startedAt: generated.startedAt,
      finishedAt: generated.finishedAt,
      transcriptSegments: generated.transcriptSegments.map(_transcriptSegmentFromGenerated).toList(),
      transcriptSegmentsLoaded: transcriptSegmentsLoaded,
      homeListTranscriptEvidence: homeListTranscriptEvidence,
      appResults: generated.appsResults.isNotEmpty
          ? generated.appsResults.map(AppResponse.fromGenerated).toList()
          : generated.pluginsResults.map((result) => AppResponse(result.content, appId: result.pluginId)).toList(),
      suggestedSummarizationApps: generated.suggestedSummarizationApps,
      geolocation:
          geolocation ?? (generated.geolocation == null ? null : Geolocation.fromGenerated(generated.geolocation!)),
      photos: generated.photos.map(ConversationPhoto.fromGenerated).toList(),
      audioFiles: generated.audioFiles.map(AudioFile.fromGenerated).toList(),
      conversationAudio: generated.conversationAudio == null
          ? null
          : ConversationAudioInfo.fromGenerated(generated.conversationAudio!),
      discarded: generated.discarded,
      contentKind: generated.contentKind,
      source:
          generated.source != null ? ConversationSource.values.asNameMap()[generated.source] : ConversationSource.omi,
      language: generated.language,
      deleted: deleted,
      syncMergedInto: syncMergedInto,
      externalIntegration:
          generated.externalData != null ? ConversationExternalData.fromJson(generated.externalData!) : null,
      calendarEvent: generated.calendarEvent == null ? null : CalendarEventLink.fromGenerated(generated.calendarEvent!),
      status: generated.status != null
          ? ConversationStatus.values.asNameMap()[generated.status] ?? ConversationStatus.completed
          : ConversationStatus.completed,
      isLocked: generated.isLocked,
      lockReason: lockReason,
      starred: generated.starred,
      folderId: generated.folderId,
      visibility: ConversationVisibility.fromString(generated.visibility),
      siriVisibilityValid: siriVisibilityValid,
      matchSnippets: snippets,
      captureGroup: generated.captureGroup == null ? null : CaptureGroup.fromGenerated(generated.captureGroup!),
      speakerResolution:
          generated.speakerResolution == null ? null : ConversationSpeakers.fromGenerated(generated.speakerResolution!),
      summaryRetryable: generated.summaryRetryable == true,
      processingDeferred: processingDeferred ?? generated.toJson()['processing_deferred'] == true,
      captureCoverage: generated.captureCoverage,
      excludedSpeakers: generated.excludedSpeakers,
      homeStep: homeStep,
      transcriptionWait: transcriptionWait,
      transcriptionAdmission: transcriptionAdmission,
      episodeId: generated.episodeId,
      v3: v3,
    );
  }

  Map<String, dynamic> toJson() {
    return {
      'id': id,
      if (onDeviceProvenance != null) 'on_device_provenance': onDeviceProvenance,
      if (clientProcessing != null) 'client_processing': clientProcessing,
      'created_at': createdAt.toUtc().toIso8601String(),
      'structured': structured.toJson(),
      'started_at': startedAt?.toUtc().toIso8601String(),
      'finished_at': finishedAt?.toUtc().toIso8601String(),
      if (transcriptSegmentsLoaded)
        'transcript_segments': transcriptSegments.map((segment) => segment.toJson()).toList(),
      if (homeListTranscriptEvidence != null) 'home_list_transcript_evidence': homeListTranscriptEvidence!.toJson(),
      'apps_results': appResults.map((result) => result.toGenerated().toJson()).toList(),
      'plugins_results': appResults.map((result) {
        return wire.GeneratedPluginResult(pluginId: result.appId, content: result.content).toJson();
      }).toList(),
      'suggested_summarization_apps': suggestedSummarizationApps,
      'geolocation': geolocation?.toJson(),
      'photos': photos.map((photo) => photo.toJson()).toList(),
      'discarded': discarded,
      'sync_merged_into': syncMergedInto,
      'deleted': deleted,
      // Cache/webhook payloads use the wire value (for example `sdcard`),
      // not Dart's enum rendering (`ConversationSource.sdcard`).
      'source': source?.name,
      'language': language,
      'external_data': externalIntegration?.toJson(),
      'calendar_event': calendarEvent?.toJson(),
      'status': status.toString().split('.').last,
      'is_locked': isLocked,
      if (lockReason != null) 'lock_reason': lockReason,
      'starred': starred,
      'folder_id': folderId,
      'visibility': visibility.value,
      if (!siriVisibilityValid) 'siri_visibility_valid': false,
      'capture_group': captureGroup?.toJson(),
      'speaker_resolution': speakerResolution?.toJson(),
      if (summaryRetryable) 'summary_retryable': true,
      if (processingDeferred) 'processing_deferred': true,
      // home_step belongs to the fetch that produced it; never persist a stale projection.
      if (episodeId != null) 'episode_id': episodeId,
      if (captureCoverage != null) 'capture_coverage': captureCoverage,
      if (excludedSpeakers != null) 'excluded_speakers': excludedSpeakers,
      ...?v3?.toJson(),
    };
  }

  wire.GeneratedConversation toGenerated() {
    return wire.GeneratedConversation(
      episodeId: episodeId,
      id: id,
      createdAt: createdAt,
      startedAt: startedAt,
      finishedAt: finishedAt,
      structured: structured.toGenerated(),
      transcriptSegments: transcriptSegments.map((segment) => segment.toGenerated()).toList(),
      appsResults: appResults.map((result) => result.toGenerated()).toList(),
      pluginsResults: appResults.map((result) {
        return wire.GeneratedPluginResult(pluginId: result.appId, content: result.content);
      }).toList(),
      suggestedSummarizationApps: suggestedSummarizationApps,
      geolocation: geolocation?.toGenerated(),
      photos: photos.map((photo) => photo.toGenerated()).toList(),
      audioFiles: audioFiles.map((audioFile) => audioFile.toGenerated()).toList(),
      discarded: discarded,
      contentKind: contentKind,
      source: source?.name,
      language: language,
      externalData: externalIntegration?.toJson(),
      calendarEvent: calendarEvent?.toGenerated(),
      status: status.name,
      isLocked: isLocked,
      starred: starred,
      folderId: folderId,
      visibility: visibility.value,
      captureGroup: captureGroup?.toGenerated(),
      speakerResolution: speakerResolution?.toGenerated(),
      summaryRetryable: summaryRetryable ? true : null,
      captureCoverage: captureCoverage,
      excludedSpeakers: excludedSpeakers,
    );
  }

  int unassignedSegmentsLength() {
    return transcriptSegments.where((element) => (element.personId == null && !element.isUser)).length;
  }

  int speakerWithMostUnassignedSegments() {
    var speakers = transcriptSegments
        .where((element) => element.personId == null && !element.isUser)
        .map((e) => e.speakerId)
        .toList();
    if (speakers.isEmpty) return -1;
    var segmentsBySpeakers = groupBy(
      speakers,
      (e) => e,
    ).entries.reduce((a, b) => a.value.length > b.value.length ? a : b).key;
    return segmentsBySpeakers;
  }

  int firstSegmentIndexForSpeaker(int speakerId) {
    return transcriptSegments.indexWhere((element) => element.speakerId == speakerId);
  }

  String getTag() {
    if (source == ConversationSource.screenpipe) return 'Screenpipe';
    if (source == ConversationSource.openglass) return 'OmiGlass';
    if (source == ConversationSource.rayban_meta) return 'Ray-Ban Meta';
    if (source == ConversationSource.sdcard) return 'SD Card';
    if (discarded) return 'Discarded';
    if (structured.category.isEmpty) return 'Other';
    return structured.category.substring(0, 1).toUpperCase() + structured.category.substring(1);
  }

  Color getTagTextColor() {
    if (source == ConversationSource.screenpipe) return Colors.deepPurple;
    return OmiColors.textPrimary;
  }

  Color getTagColor() {
    if (source == ConversationSource.screenpipe) return Colors.white;
    return OmiColors.categorySurface;
  }

  VoidCallback? onTagPressed(BuildContext context) {
    if (source == ConversationSource.screenpipe) return () => launchUrl(Uri.parse('https://screenpi.pe/'));
    return null;
  }

  String getTranscript({int? maxCount, bool generate = false}) {
    var transcript = TranscriptSegment.segmentsAsString(
      transcriptSegments,
      includeTimestamps: true,
      unresolved: speakerResolution?.status == 'unavailable',
    );
    if (maxCount != null && transcript.isNotEmpty) {
      transcript = transcript.substring(max(transcript.length - maxCount, 0));
    }
    try {
      return utf8.decode(transcript.codeUnits);
    } catch (e) {
      return transcript;
    }
  }

  int getDurationInSeconds() {
    final compactDuration = homeListTranscriptEvidence?.durationSeconds;
    if (!transcriptSegmentsLoaded && compactDuration != null) return compactDuration;
    // started_at is the streaming-session origin, not this conversation's start,
    // so finishedAt - startedAt over-counts; prefer the transcript span (#4056).
    if (transcriptSegments.isEmpty && finishedAt != null && startedAt != null) {
      return finishedAt!.difference(startedAt!).inSeconds;
    }
    return _getDurationInSecondsByTranscripts();
  }

  /// Calculates the conversation duration in seconds based on transcript segments.
  ///
  /// Computes the speech span (lastEndTime - firstStartTime) so that speech
  /// recorded late in an ongoing continuous audio stream is not inflated by the
  /// stream's session start offset (#18520).
  int _getDurationInSecondsByTranscripts() {
    if (transcriptSegments.isEmpty) return 0;

    double firstStartTime = transcriptSegments.first.start;
    double lastEndTime = transcriptSegments.first.end;

    for (var segment in transcriptSegments) {
      if (segment.start < firstStartTime) {
        firstStartTime = segment.start;
      }
      if (segment.end > lastEndTime) {
        lastEndTime = segment.end;
      }
    }

    if (firstStartTime < 0) firstStartTime = 0;
    final duration = lastEndTime - firstStartTime;
    return duration > 0 ? duration.toInt() : 0;
  }

  /// Show "Summary failed · Retry" only when the server says a reprocess can succeed
  /// ([summaryRetryable]). Discarded, locked and in-flight rows stay quiet.
  bool get showsSummaryRetry {
    if (discarded || isLocked) return false;
    if (status != ConversationStatus.completed) return false;
    return summaryRetryable;
  }

  /// Check if this conversation has audio files available
  bool hasAudio() => audioFiles.isNotEmpty;

  /// Get the primary audio file (first one)
  AudioFile? getPrimaryAudioFile() => audioFiles.isNotEmpty ? audioFiles.first : null;
}

bool _audioProved(String? value) => const {'stored', 'covered', 'silence_proved'}.contains(value);

// Only an absent field can identify a legacy server. Explicit null is not a receipt.
Map<String, dynamic> normalizeAudioDisposition(Map<String, dynamic> json) =>
    json.containsKey('audio_disposition') && json['audio_disposition'] == null
        ? {...json, 'audio_disposition': 'unproved'}
        : json;

class SyncLocalFilesResponse {
  final String? reasonCode;
  bool get conversationDeleted => reasonCode == 'conversation_deleted';
  final String? audioDisposition;
  bool get audioProved => _audioProved(audioDisposition);
  bool get hasConversations => [...newConversationIds, ...updatedConversationIds].any((id) => id.trim().isNotEmpty);
  bool get canAcknowledge =>
      !heldAudio &&
      failedSegments == 0 &&
      errors.isEmpty &&
      (conversationDeleted || audioProved || (audioDisposition == null && hasConversations));

  final bool heldAudio;
  final List<wire.GeneratedFrameProcessingRange>? frameOutcomes;
  final bool speechDetectedNoText;
  List<String> newConversationIds = [];
  List<String> updatedConversationIds = [];
  int failedSegments;
  int totalSegments;
  List<String> errors;

  /// Failed local batches require foreground recovery.
  int localUploadFailures;

  /// Permanent [localUploadFailures] (HTTP 400/413, etc.) prevent soft retry.
  int localUploadPermanentFailures;

  /// Last permanent upload error message for SyncStatus.error surfacing.
  String? localUploadPermanentError;

  /// Every eligible local WAL was waiting for its mobile batch hold to release.
  bool localUploadHeldOnly;

  SyncLocalFilesResponse({
    this.reasonCode,
    this.audioDisposition,
    this.heldAudio = false,
    this.frameOutcomes,
    this.speechDetectedNoText = false,
    required this.newConversationIds,
    required this.updatedConversationIds,
    this.failedSegments = 0,
    this.totalSegments = 0,
    this.errors = const [],
    this.localUploadFailures = 0,
    this.localUploadPermanentFailures = 0,
    this.localUploadPermanentError,
    this.localUploadHeldOnly = false,
  });

  bool get hasPartialFailure => failedSegments > 0;

  factory SyncLocalFilesResponse.fromJson(Map<String, dynamic> json) {
    return SyncLocalFilesResponse.fromGenerated(
        wire.GeneratedSyncLocalFilesResultResponse.fromJson(normalizeAudioDisposition(json)));
  }

  factory SyncLocalFilesResponse.fromGenerated(wire.GeneratedSyncLocalFilesResultResponse generated) {
    return SyncLocalFilesResponse(
      reasonCode: generated.reasonCode,
      audioDisposition: generated.audioDisposition,
      heldAudio: generated.heldAudio == true,
      frameOutcomes: generated.frameOutcomesV1,
      speechDetectedNoText: generated.speechDetectedNoText == true,
      newConversationIds: generated.newMemories ?? [],
      updatedConversationIds: generated.updatedMemories ?? [],
      failedSegments: generated.failedSegments,
      totalSegments: generated.totalSegments,
      errors: generated.errors ?? [],
    );
  }
}

class SyncJobStartResponse {
  final String jobId;
  final String status;
  final int totalFiles;
  final int totalSegments;
  final int pollAfterMs;

  SyncJobStartResponse({
    required this.jobId,
    required this.status,
    required this.totalFiles,
    required this.totalSegments,
    required this.pollAfterMs,
  });

  factory SyncJobStartResponse.fromJson(Map<String, dynamic> json) {
    return SyncJobStartResponse.fromGenerated(wire.GeneratedSyncJobStartResponse.fromJson(json));
  }

  factory SyncJobStartResponse.fromGenerated(wire.GeneratedSyncJobStartResponse generated) {
    return SyncJobStartResponse(
      jobId: generated.jobId,
      status: generated.status,
      totalFiles: generated.totalFiles,
      totalSegments: generated.totalSegments,
      pollAfterMs: generated.pollAfterMs,
    );
  }
}

class SyncJobStatusResponse {
  final String? audioDisposition;

  bool get audioProved {
    final nested = result?.audioDisposition;
    if (audioDisposition != null && nested != null && audioDisposition != nested) return false;
    return _audioProved(audioDisposition ?? nested);
  }

  bool get conversationDeleted =>
      isSuccess &&
      (reasonCode == 'conversation_deleted' || (reasonCode == null && result?.conversationDeleted == true));

  bool get canAcknowledgeAudio =>
      isSuccess &&
      failedSegments == 0 &&
      error == null &&
      result?.heldAudio != true &&
      (result?.failedSegments ?? 0) == 0 &&
      result?.errors.isNotEmpty != true &&
      (conversationDeleted ||
          audioProved ||
          (audioDisposition == null && result?.audioDisposition == null && result?.hasConversations == true));

  final String jobId;
  final String status;
  final int totalFiles;
  final int totalSegments;
  final int processedSegments;
  final int successfulSegments;
  final int failedSegments;
  final SyncLocalFilesResponse? result;
  final String? error;
  final String? lane;
  final String? reasonCode;
  final int? retryAfter;
  final int? pollAfterMs;

  SyncJobStatusResponse({
    this.audioDisposition,
    required this.jobId,
    required this.status,
    this.totalFiles = 0,
    this.totalSegments = 0,
    this.processedSegments = 0,
    this.successfulSegments = 0,
    this.failedSegments = 0,
    this.result,
    this.error,
    this.lane,
    this.reasonCode,
    this.retryAfter,
    this.pollAfterMs,
  });

  bool get isTerminal => status == 'completed' || status == 'partial_failure' || status == 'failed';

  /// Phone-first (SCA-6157 C): the server kept nothing for this upload; the phone keeps the
  /// recording and transcribes it on device.
  bool get keptOnDevice => status == 'kept_on_device' || reasonCode == 'keep_on_device';

  /// A held partial upload stays processing so the phone keeps its copy until settlement.
  bool get serverHeld => status == 'processing' && reasonCode == 'batch_unit_held';

  /// A receipt wait returns terminal statuses and keep-on-device decisions.
  bool get isSettled => isTerminal || keptOnDevice;
  bool get isSuccess => status == 'completed';
  bool get isPartialFailure => status == 'partial_failure';

  factory SyncJobStatusResponse.fromJson(Map<String, dynamic> json) =>
      SyncJobStatusResponse.fromGenerated(wire.GeneratedSyncJobStatusResponse.fromJson({
        ...normalizeAudioDisposition(json),
        if (json['result'] is Map<String, dynamic>) 'result': normalizeAudioDisposition(json['result']),
      }));

  factory SyncJobStatusResponse.fromGenerated(wire.GeneratedSyncJobStatusResponse generated) {
    return SyncJobStatusResponse(
      audioDisposition: generated.audioDisposition,
      jobId: generated.jobId,
      status: generated.status,
      totalFiles: generated.totalFiles,
      totalSegments: generated.totalSegments,
      processedSegments: generated.processedSegments,
      successfulSegments: generated.successfulSegments,
      failedSegments: generated.failedSegments,
      result: generated.result == null ? null : SyncLocalFilesResponse.fromGenerated(generated.result!),
      error: generated.error,
      lane: generated.lane,
      reasonCode: generated.reasonCode,
      retryAfter: generated.retryAfter,
      pollAfterMs: generated.pollAfterMs,
    );
  }
}

enum SyncedConversationType { newConversation, updatedConversation }

class SyncedConversationPointer {
  final SyncedConversationType type;
  final int index;
  final DateTime key;
  final ServerConversation conversation;

  SyncedConversationPointer({required this.type, required this.index, required this.key, required this.conversation});

  factory SyncedConversationPointer.fromJson(Map<String, dynamic> json) {
    return SyncedConversationPointer(
      type: SyncedConversationType.values.asNameMap()[json['type']] ?? SyncedConversationType.newConversation,
      index: json['index'],
      key: DateTime.parse(json['key']).toLocal(),
      conversation: ServerConversation.fromJson(json['memory']),
    );
  }

  SyncedConversationPointer copyWith({
    SyncedConversationType? type,
    int? index,
    DateTime? key,
    ServerConversation? conversation,
  }) {
    return SyncedConversationPointer(
      type: type ?? this.type,
      index: index ?? this.index,
      key: key ?? this.key,
      conversation: conversation ?? this.conversation,
    );
  }
}
