/// The outcome of one pendant question, independent of the currently open chat.
enum VoiceQuestionFailure {
  noSpeech,
  busy,
  quota,
  unavailable,

  /// The account changed after the Lead Agent took the question, so it is not asked again.
  accountChanged,
}

class VoiceQuestionResult {
  const VoiceQuestionResult.answered(this.answer, {this.question})
      : failure = null,
        routedToAgent = false;

  /// The Lead Agent took the question and replies in its own chat, so there is no answer here.
  const VoiceQuestionResult.routed({this.question})
      : answer = null,
        failure = null,
        routedToAgent = true;
  const VoiceQuestionResult.failed(this.failure)
      : answer = null,
        question = null,
        routedToAgent = false;

  final String? answer;
  final String? question;
  final VoiceQuestionFailure? failure;
  final bool routedToAgent;
}
