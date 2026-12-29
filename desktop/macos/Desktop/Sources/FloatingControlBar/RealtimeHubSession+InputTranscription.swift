// Owns the `audio.input.transcription` block of OpenAI realtime session.update payloads, shared by
// the push-to-talk hub session and the omni relay session so the transcription model lives in one place.
// Constraint: `whisper-1` shuts down on 2027-02-26, so the model is `gpt-transcribe`, the one OpenAI
// documents for committed audio over WebSocket (PTT commits turns with `turn_detection: null`). It takes
// `languages` (an array of ISO-639-1 codes), never `language`; sending both is rejected.

extension RealtimeHubSession {
  nonisolated static func openAIInputTranscription(language: String?) -> [String: Any] {
    var transcription: [String: Any] = ["model": "gpt-transcribe"]
    if let language, !language.isEmpty {
      transcription["languages"] = [language]
    }
    return transcription
  }
}
