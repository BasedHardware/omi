/// The outcome of one pendant question, independent of the currently open chat.
///
/// [unanswered]: the server could not answer this time and said so in the chat; asking again may work.
/// [closed]: the server will never answer this question again. Its owner deleted it, or it broke too often.
enum VoiceQuestionFailure { noSpeech, busy, quota, unavailable, unanswered, closed }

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
