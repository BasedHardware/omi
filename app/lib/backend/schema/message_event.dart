import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';

import 'audio_custody_event.dart';
import 'capture_committed_event.dart';

export 'audio_custody_event.dart';

abstract class MessageEvent {
  final String eventType;

  MessageEvent({required this.eventType});

  factory MessageEvent.fromJson(Map<String, dynamic> json) {
    switch (json['type']) {
      case 'capture_committed':
        return CaptureCommittedEvent.parse(json);
      case 'audio_custody':
        return AudioCustodyEvent.parse(json) ?? UnknownEvent(eventType: 'invalid_audio_custody');
      case 'conversation_session':
        final id = json['conversation_id'];
        final status = json['status'];
        final session = json['recording_session_id'];
        if (id is String &&
            id.isNotEmpty &&
            !id.contains('/') &&
            session is String &&
            session.isNotEmpty &&
            status is String) {
          return ConversationSessionEvent(
              recordingId: id, clientSessionId: session, inProgress: status == 'in_progress');
        }
        return UnknownEvent(eventType: 'conversation_session');
      case 'service_status':
        return MessageServiceStatusEvent.fromJson(json);
      case 'memory_processing_started':
        return ConversationProcessingStartedEvent.fromJson(json);
      case 'memory_created':
        return ConversationEvent.fromJson(json);
      case 'last_memory':
        return LastConversationEvent.fromJson(json);
      case 'translating':
        return TranslationEvent.fromJson(json);
      case 'photo_processing':
        return PhotoProcessingEvent.fromJson(json);
      case 'photo_described':
        return PhotoDescribedEvent.fromJson(json);
      case 'speaker_label_suggestion':
        return SpeakerLabelSuggestionEvent.fromJson(json);
      case 'onboarding_question':
        return OnboardingQuestionEvent.fromJson(json);
      case 'question_answered':
        return OnboardingQuestionAnsweredEvent.fromJson(json);
      case 'onboarding_complete':
        return OnboardingCompleteEvent.fromJson(json);
      case 'freemium_threshold_reached':
        return FreemiumThresholdReachedEvent.fromJson(json);
      case 'stt_cap_live_held':
        return SttCapLiveHeldEvent.fromJson(json);
      case 'segments_deleted':
        return SegmentsDeletedEvent.fromJson(json);
      default:
        // Return a generic event or throw an error if the type is unknown
        return UnknownEvent(eventType: json['type'] ?? 'unknown');
    }
  }
}

class UnknownEvent extends MessageEvent {
  UnknownEvent({required super.eventType});
}

/// The exact server recording bound to the authenticated listen connection.
class ConversationSessionEvent extends MessageEvent {
  ConversationSessionEvent({required this.recordingId, required this.clientSessionId, required this.inProgress})
      : super(eventType: 'conversation_session');

  final String recordingId;
  final String clientSessionId;
  final bool inProgress;
}

class MessageServiceStatusEvent extends MessageEvent {
  final String status;
  final String? statusText;
  final String? outcome;
  final String? provider;
  final bool? retryable;
  final String? reason;
  final Object? pendantJournal;
  final bool mobileStandardBatch;

  /// Mobile local-preview lane: the phone renders its own on-device preview and
  /// journals all pendant audio for batch. Only meaningful together with
  /// [mobileStandardBatch]; absent on old servers means today's live transcript.
  final bool localPreview;

  /// Whether the server only keeps this socket's audio for batch (true) or recognises it live (false).
  /// On `ready`, absent means live. On `mobile_batch_admission` it is present only from a server running
  /// reliability experiment one_capture_transport; null there means "not said", never "live".
  final bool? serverBatchOnly;

  /// Seconds without speech after which this phone may declare a silence end
  /// of the recording. Absent means: send no silence end.
  final int? endSilenceSeconds;

  MessageServiceStatusEvent({
    required this.status,
    this.statusText,
    this.outcome,
    this.provider,
    this.retryable,
    this.reason,
    this.pendantJournal,
    this.mobileStandardBatch = false,
    this.localPreview = false,
    this.serverBatchOnly,
    this.endSilenceSeconds,
  }) : super(eventType: 'service_status');

  factory MessageServiceStatusEvent.fromJson(Map<String, dynamic> json) {
    return MessageServiceStatusEvent(
      status: json['status'],
      statusText: json['status_text'] as String?,
      outcome: json['outcome'] as String?,
      provider: json['provider'] as String?,
      retryable: json['retryable'] as bool?,
      reason: json['reason'] as String?,
      pendantJournal: json['pendant_journal'],
      mobileStandardBatch: json['mobile_standard_batch'] == true,
      localPreview: json['mobile_standard_batch'] == true && json['local_preview'] == true,
      serverBatchOnly: json['server_batch_only'] is bool ? json['server_batch_only'] as bool : null,
      endSilenceSeconds: json['end_silence_seconds'] is int ? json['end_silence_seconds'] as int : null,
    );
  }
}

class ConversationProcessingStartedEvent extends MessageEvent {
  final ServerConversation memory;

  ConversationProcessingStartedEvent({required this.memory}) : super(eventType: 'memory_processing_started');

  factory ConversationProcessingStartedEvent.fromJson(Map<String, dynamic> json) {
    return ConversationProcessingStartedEvent(memory: ServerConversation.fromJson(json['memory']));
  }
}

class ConversationEvent extends MessageEvent {
  final ServerConversation memory;
  final List messages;

  ConversationEvent({required this.memory, required this.messages}) : super(eventType: 'memory_created');

  factory ConversationEvent.fromJson(Map<String, dynamic> json) {
    return ConversationEvent(memory: ServerConversation.fromJson(json['memory']), messages: json['messages'] ?? []);
  }
}

class LastConversationEvent extends MessageEvent {
  final String memoryId;

  LastConversationEvent({required this.memoryId}) : super(eventType: 'last_memory');

  factory LastConversationEvent.fromJson(Map<String, dynamic> json) {
    return LastConversationEvent(memoryId: json['memory_id']);
  }
}

class TranslationEvent extends MessageEvent {
  final List<TranscriptSegment> segments;

  TranslationEvent({required this.segments}) : super(eventType: 'translating');

  factory TranslationEvent.fromJson(Map<String, dynamic> json) {
    return TranslationEvent(
      segments: (json['segments'] as List<dynamic>).map((s) => TranscriptSegment.fromJson(s)).toList(),
    );
  }
}

class PhotoProcessingEvent extends MessageEvent {
  final String tempId;
  final String photoId;

  PhotoProcessingEvent({required this.tempId, required this.photoId}) : super(eventType: 'photo_processing');

  factory PhotoProcessingEvent.fromJson(Map<String, dynamic> json) {
    return PhotoProcessingEvent(tempId: json['temp_id'], photoId: json['photo_id']);
  }
}

class PhotoDescribedEvent extends MessageEvent {
  final String photoId;
  final String description;
  final bool discarded;

  PhotoDescribedEvent({required this.photoId, required this.description, this.discarded = false})
      : super(eventType: 'photo_described');

  factory PhotoDescribedEvent.fromJson(Map<String, dynamic> json) {
    return PhotoDescribedEvent(
      photoId: json['photo_id'],
      description: json['description'],
      discarded: json['discarded'] ?? false,
    );
  }
}

class SpeakerLabelSuggestionEvent extends MessageEvent {
  final int speakerId;
  final String personId;
  final String personName;
  final String segmentId;

  /// With an empty [personId]: a pinned person this voice nearly matched. A question, never a label.
  final String? suggestedPersonId;
  final bool retracted;
  final bool? isUser;
  bool get resolvesOwner => isUser ?? personId == 'user';

  SpeakerLabelSuggestionEvent({
    required this.speakerId,
    required this.personId,
    required this.personName,
    required this.segmentId,
    this.suggestedPersonId,
    this.retracted = false,
    this.isUser,
  }) : super(eventType: 'speaker_label_suggestion');

  factory SpeakerLabelSuggestionEvent.fromJson(Map<String, dynamic> json) {
    final retracted = json['retracted'] == true;
    if (json['speaker_id'] is! int ||
        (json['speaker_id'] as int) < 0 ||
        json['person_id'] is! String ||
        json['person_name'] is! String ||
        (!retracted && json['is_user'] != true && (json['person_name'] as String).trim().isEmpty) ||
        (retracted && (json['person_id'] != '' || json['person_name'] != '')) ||
        json['segment_id'] is! String ||
        (json['segment_id'] as String).isEmpty) {
      return SpeakerLabelSuggestionEvent.empty();
    }
    return SpeakerLabelSuggestionEvent(
      retracted: retracted,
      isUser: json['is_user'] is bool ? json['is_user'] as bool : null,
      speakerId: json['speaker_id'],
      personId: json['person_id'],
      personName: json['person_name'],
      segmentId: json['segment_id'],
      suggestedPersonId: json['suggested_person_id'] is String && (json['suggested_person_id'] as String).isNotEmpty
          ? json['suggested_person_id'] as String
          : null,
    );
  }

  static SpeakerLabelSuggestionEvent empty() {
    return SpeakerLabelSuggestionEvent(speakerId: -1, personId: '', personName: '', segmentId: '');
  }
}

class OnboardingQuestionEvent extends MessageEvent {
  final String question;
  final int questionIndex;
  final int totalQuestions;

  OnboardingQuestionEvent({required this.question, required this.questionIndex, required this.totalQuestions})
      : super(eventType: 'onboarding_question');

  factory OnboardingQuestionEvent.fromJson(Map<String, dynamic> json) {
    return OnboardingQuestionEvent(
      question: json['question'] ?? '',
      questionIndex: json['question_index'] ?? 0,
      totalQuestions: json['total_questions'] ?? 0,
    );
  }
}

class OnboardingQuestionAnsweredEvent extends MessageEvent {
  final int questionIndex;
  final bool answered;

  OnboardingQuestionAnsweredEvent({required this.questionIndex, required this.answered})
      : super(eventType: 'question_answered');

  factory OnboardingQuestionAnsweredEvent.fromJson(Map<String, dynamic> json) {
    return OnboardingQuestionAnsweredEvent(
      questionIndex: json['question_index'] ?? 0,
      answered: json['answered'] ?? false,
    );
  }
}

class OnboardingCompleteEvent extends MessageEvent {
  final String? conversationId;
  final int memoriesCreated;
  final String? error;

  OnboardingCompleteEvent({this.conversationId, this.memoriesCreated = 0, this.error})
      : super(eventType: 'onboarding_complete');

  factory OnboardingCompleteEvent.fromJson(Map<String, dynamic> json) {
    return OnboardingCompleteEvent(
      conversationId: json['conversation_id'],
      memoriesCreated: json['memories_created'] ?? 0,
      error: json['error'],
    );
  }
}

/// Freemium action types sent by backend
enum FreemiumAction {
  /// User needs to setup on-device transcription to continue after credits run out
  setupOnDeviceStt,

  /// No action required - backend handles fallback automatically (future use)
  none;

  static FreemiumAction fromString(String? value) {
    switch (value) {
      case 'setup_on_device_stt':
        return FreemiumAction.setupOnDeviceStt;
      default:
        return FreemiumAction.none;
    }
  }
}

/// Freemium: Sent when user's credits are approaching the limit (e.g., 3 minutes remaining)
/// Includes action type to tell the app what the user needs to do (if anything)
class FreemiumThresholdReachedEvent extends MessageEvent {
  final int remainingSeconds;
  final FreemiumAction action;

  FreemiumThresholdReachedEvent({required this.remainingSeconds, required this.action})
      : super(eventType: 'freemium_threshold_reached');

  /// Whether user action is required
  bool get requiresUserAction => action == FreemiumAction.setupOnDeviceStt;

  factory FreemiumThresholdReachedEvent.fromJson(Map<String, dynamic> json) {
    return FreemiumThresholdReachedEvent(
      remainingSeconds: json['remaining_seconds'] ?? 0,
      action: FreemiumAction.fromString(json['action']),
    );
  }
}

/// UI acknowledgement of audio durably saved by this listen connection.
class SttCapLiveHeldEvent extends MessageEvent {
  final String sessionId;
  final int heldSeconds;
  final int resetAt;
  final bool paused;

  SttCapLiveHeldEvent({required this.sessionId, required this.heldSeconds, required this.paused, this.resetAt = 0})
      : super(eventType: 'stt_cap_live_held');

  factory SttCapLiveHeldEvent.fromJson(Map<String, dynamic> json) {
    return SttCapLiveHeldEvent(
      sessionId: json['session_id'] as String,
      heldSeconds: json['held_seconds'] as int,
      resetAt: json['reset_at'] as int? ?? 0,
      paused: json['paused'] as bool,
    );
  }
}

class SegmentsDeletedEvent extends MessageEvent {
  final List<String> segmentIds;

  SegmentsDeletedEvent({required this.segmentIds}) : super(eventType: 'segments_deleted');

  factory SegmentsDeletedEvent.fromJson(Map<String, dynamic> json) {
    return SegmentsDeletedEvent(segmentIds: (json['segment_ids'] as List<dynamic>).map((e) => e.toString()).toList());
  }
}
