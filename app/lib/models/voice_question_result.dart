/// The outcome of one pendant question, independent of the currently open chat.
enum VoiceQuestionFailure { noSpeech, busy, quota, unavailable }

class VoiceQuestionResult {
  const VoiceQuestionResult.answered(this.answer, {this.question})
      : failure = null,
        notSent = false,
        routedToAgent = false;

  /// The Lead Agent took the question and replies in its own chat, so there is no answer here.
  const VoiceQuestionResult.routed({this.question})
      : answer = null,
        failure = null,
        notSent = false,
        routedToAgent = true;
  const VoiceQuestionResult.failed(this.failure, {this.notSent = false})
      : answer = null,
        question = null,
        routedToAgent = false;

  final String? answer;
  final String? question;
  final VoiceQuestionFailure? failure;

  /// The server certainly did not take the question, so sending it again cannot ask it twice.
  final bool notSent;
  final bool routedToAgent;
}
