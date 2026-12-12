import FluidAudio
import Foundation

// Owns on-device speech model preparation for the private coach.
// Models download only on explicit Prepare; recording loads them from disk only.

enum CoachSpeechModelError: Error, Equatable {
  case unsupportedLanguage
  /// The model was never prepared. Recording refuses to start rather than downloading.
  case notPrepared
}

/// Parakeet weights live inside the private data root and load from disk only.
/// `ModelHub.offlineMode` stays on except inside an explicit Prepare Speech Model action,
/// so a missing or corrupt file fails visibly instead of triggering a background download.
actor CoachSpeechModels {
  nonisolated let root: URL
  private var loaded: (version: AsrModelVersion, manager: AsrManager)?

  init(root: URL) {
    self.root = root
    ModelHub.offlineMode = true
  }

  nonisolated func directory(for version: AsrModelVersion) -> URL {
    root.appendingPathComponent(AsrModels.defaultCacheDirectory(for: version).lastPathComponent, isDirectory: true)
  }

  nonisolated func isPrepared(_ language: STTLanguageCapability.Selection) -> Bool {
    guard let version = LocalTranscriptionService.modelVersion(for: language) else { return false }
    return AsrModels.modelsExist(at: directory(for: version), version: version)
  }

  /// The one network path, started only by the user.
  func prepare(_ language: STTLanguageCapability.Selection) async throws {
    guard let version = LocalTranscriptionService.modelVersion(for: language) else {
      throw CoachSpeechModelError.unsupportedLanguage
    }
    try CoachStore.prepareDirectory(root)
    ModelHub.offlineMode = false
    defer { ModelHub.offlineMode = true }
    try await AsrModels.download(to: directory(for: version), version: version)
  }

  func transcriber(for language: STTLanguageCapability.Selection) async throws
    -> LocalTranscriptionService.WindowTranscriber
  {
    guard let version = LocalTranscriptionService.modelVersion(for: language) else {
      throw CoachSpeechModelError.unsupportedLanguage
    }
    let manager: AsrManager
    if let loaded, loaded.version == version {
      manager = loaded.manager
    } else {
      let directory = directory(for: version)
      guard AsrModels.modelsExist(at: directory, version: version) else { throw CoachSpeechModelError.notPrepared }
      let models = try await AsrModels.load(from: directory, version: version)
      manager = AsrManager()
      try await manager.loadModels(models)
      loaded = (version, manager)
    }
    let hint = language.decodeHint.flatMap(Language.init(rawValue:))
    return { samples in
      // Fresh decoder state per window prevents state drift across unrelated utterances.
      var state = try TdtDecoderState()
      let result = try await manager.transcribe(samples, decoderState: &state, language: hint)
      return LocalTranscriptionService.WindowTranscript(
        text: result.text, confidence: Double(result.confidence), rtfx: Double(result.rtfx))
    }
  }
}
