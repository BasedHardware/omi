import 'package:omi/models/voice_question_result.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';

abstract interface class CaptureExternalActions {
  bool? get isOutOfCredits;

  String? get topConversationId;

  /// [onDispatch] hears true as the first byte of the question leaves the phone (if it throws, none does),
  /// and false once the server has refused that try.
  Future<VoiceQuestionResult> sendVoiceMessageStreamToServer(
    List<List<int>> data, {
    required VoidCallback onFirstChunkRecived,
    required Future<void> Function() onNoSpeech,
    required BleAudioCodec codec,
    required bool playResponseAudio,
    String? source,
    AuthSessionSnapshot? session,
    void Function(bool leaving)? onDispatch,
  });

  void addProcessingConversation(ServerConversation conversation);

  void removeProcessingConversation(String conversationId);

  void upsertConversation(ServerConversation conversation);

  bool hasConversation(String conversationId);

  /// Home should explain that the last recording was too short to keep.
  void showEmptyRecordingExplanation();

  /// Home should explain a discarded-only list.
  ///
  /// [DiscardedOnlyClaim.shown] is the first announcement.
  /// [DiscardedOnlyClaim.alreadyShown] means the Home line was already shown,
  /// and the capture should still emit analytics once.
  /// [DiscardedOnlyClaim.notDiscardedOnly] means there is nothing to explain.
  DiscardedOnlyClaim claimDiscardedOnlyExplanation();

  void clearEmptyRecordingExplanation();

  /// The person ended the live conversation (Wrap up, a pendant double-tap, Finish). The live
  /// episode closes and a fresh one starts counting from now (David 2026-10-23).
  void onLiveFinalized();

  bool get v3FinishFeedbackEnabled;

  void onManualFinishStarted(
    ServerConversation placeholder,
    String? recordingId, {
    String? liveConversationId,
    String? captureId,
  });

  void onManualFinishSettled(
    ServerConversation placeholder,
    InProgressProcessOutcome? outcome, {
    required bool showFailure,
  });

  /// The server accepted an End for [saved] (any way of ending: End Conversation, Finish, Wrap Up,
  /// the record button's stop, a pendant double-tap). Reliability experiment `fast_end_feedback`
  /// starts its waiting requests here; the baseline does nothing.
  void onEndAccepted(ServerConversation saved, {String? liveConversationId});

  Future<Person?> createPerson(String name);

  int get lastSpeakerAppliedCount;

  bool get lastSpeakerCoverageComplete;

  Future<bool> assignSpeaker(String conversationId, List<String> segmentIds, String personId,
      {int? speakerId, (String, String)? voice, String? tappedSegmentId});

  Future<void> refreshPeople();

  Future<void> markAsOutOfCreditsAndRefresh();

  Future<void> refreshSubscription();

  Future<void> fetchSubscription();
}

class NoopCaptureExternalActions implements CaptureExternalActions {
  const NoopCaptureExternalActions();

  @override
  bool? get isOutOfCredits => null;

  @override
  String? get topConversationId => null;

  @override
  Future<VoiceQuestionResult> sendVoiceMessageStreamToServer(
    List<List<int>> data, {
    required VoidCallback onFirstChunkRecived,
    required Future<void> Function() onNoSpeech,
    required BleAudioCodec codec,
    required bool playResponseAudio,
    String? source,
    AuthSessionSnapshot? session,
    void Function(bool leaving)? onDispatch,
  }) async =>
      const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable, notSent: true);

  @override
  void addProcessingConversation(ServerConversation conversation) {}

  @override
  void removeProcessingConversation(String conversationId) {}

  @override
  void upsertConversation(ServerConversation conversation) {}

  @override
  bool hasConversation(String conversationId) => false;

  @override
  void showEmptyRecordingExplanation() {}

  @override
  DiscardedOnlyClaim claimDiscardedOnlyExplanation() => DiscardedOnlyClaim.notDiscardedOnly;

  @override
  void clearEmptyRecordingExplanation() {}

  @override
  void onLiveFinalized() {}

  @override
  bool get v3FinishFeedbackEnabled => false;

  @override
  void onManualFinishStarted(
    ServerConversation placeholder,
    String? recordingId, {
    String? liveConversationId,
    String? captureId,
  }) {}

  @override
  void onManualFinishSettled(
    ServerConversation placeholder,
    InProgressProcessOutcome? outcome, {
    required bool showFailure,
  }) {}

  @override
  void onEndAccepted(ServerConversation saved, {String? liveConversationId}) {}

  @override
  Future<Person?> createPerson(String name) async => null;

  @override
  int get lastSpeakerAppliedCount => 0;

  @override
  bool get lastSpeakerCoverageComplete => false;

  @override
  Future<bool> assignSpeaker(String conversationId, List<String> segmentIds, String personId,
          {int? speakerId, (String, String)? voice, String? tappedSegmentId}) async =>
      false;

  @override
  Future<void> refreshPeople() async {}

  @override
  Future<void> markAsOutOfCreditsAndRefresh() async {}

  @override
  Future<void> refreshSubscription() async {}

  @override
  Future<void> fetchSubscription() async {}
}
