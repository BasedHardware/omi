import Foundation

/// Manages shared settings for all Proactive Assistants stored in UserDefaults
@MainActor
class AssistantSettings {
  static let shared = AssistantSettings()

  /// The one user-owned policy for ambient audio recording.
  /// Runtime permission/provider failures may prevent the selected policy from running, but no
  /// second preference is allowed to override it.
  enum AudioRecordingMode: String, CaseIterable {
    case off
    case always
    case onlyMeetings
  }

  nonisolated static let audioRecordingModeDefaultsKey = "audioRecordingMode"
  /// The last mode that was not off. It is put aside with the mode itself when its account leaves.
  nonisolated static let lastEnabledAudioRecordingModeDefaultsKey = "lastEnabledAudioRecordingMode"

  // MARK: - UserDefaults Keys

  private let cooldownIntervalKey = "assistantsCooldownInterval"
  private let glowOverlayEnabledKey = "assistantsGlowOverlayEnabled"
  private let analysisDelayKey = "assistantsAnalysisDelay"
  private let screenAnalysisEnabledKey = "screenAnalysisEnabled"
  private let transcriptionLanguageKey = "transcriptionLanguage"
  private let transcriptionAutoDetectKey = "transcriptionAutoDetect"
  private let voiceLanguagesKey = "voiceAssistantLanguages"
  private let transcriptionVocabularyKey = "transcriptionVocabulary"
  private let batchTranscriptionEnabledKey = "batchTranscriptionEnabled"
  private let legacyTranscriptionEnabledKey = "transcriptionEnabled"
  private let legacySystemAudioCaptureModeKey = "systemAudioCaptureMode"
  private let wakeWordEnabledKey = "wakeWordEnabled"
  private let wakeWordPhraseKey = "wakeWordPhrase"
  private let wakeWordCooldownKey = "wakeWordCooldown"
  private let wakeWordUsesRealtimeKey = "wakeWordUsesRealtime"
  private let wakeWordPrefersCloudSTTKey = "wakeWordPrefersCloudSTT"

  // MARK: - Default Values

  private let defaultCooldownInterval = 10  // minutes
  private let defaultGlowOverlayEnabled = false
  private let defaultAnalysisDelay = 60  // seconds (1 minute)
  private let defaultScreenAnalysisEnabled = true
  private let defaultTranscriptionLanguage = "en"
  private let defaultTranscriptionAutoDetect = true
  private let defaultTranscriptionVocabulary: [String] = []
  private let defaultBatchTranscriptionEnabled = false
  private let defaultAudioRecordingMode: AudioRecordingMode = .onlyMeetings
  private(set) var transcriptionVocabularyRevision: UInt64 = 0
  private var announcedAudioRecordingMode: AudioRecordingMode?
  private var audioRecordingModeDefaultsObserver: UserDefaultsKeyObserver?
  private let defaultWakeWordEnabled = false
  private let defaultWakeWordPhrase = "Omi"
  private let defaultWakeWordCooldown: TimeInterval = 30

  private init() {
    migrateLegacyAudioRecordingSettings()
    // Register defaults
    UserDefaults.standard.register(defaults: [
      cooldownIntervalKey: defaultCooldownInterval,
      glowOverlayEnabledKey: defaultGlowOverlayEnabled,
      analysisDelayKey: defaultAnalysisDelay,
      screenAnalysisEnabledKey: defaultScreenAnalysisEnabled,
      Self.audioRecordingModeDefaultsKey: defaultAudioRecordingMode.rawValue,
      transcriptionLanguageKey: defaultTranscriptionLanguage,
      transcriptionAutoDetectKey: defaultTranscriptionAutoDetect,
      transcriptionVocabularyKey: defaultTranscriptionVocabulary,
      batchTranscriptionEnabledKey: defaultBatchTranscriptionEnabled,
      wakeWordEnabledKey: defaultWakeWordEnabled,
      wakeWordPhraseKey: defaultWakeWordPhrase,
      wakeWordCooldownKey: defaultWakeWordCooldown,
      wakeWordUsesRealtimeKey: false,
      wakeWordPrefersCloudSTTKey: false,
    ])
    noteAudioRecordingMode(audioRecordingMode)
    audioRecordingModeDefaultsObserver = UserDefaultsKeyObserver(key: Self.audioRecordingModeDefaultsKey) {
      Task { @MainActor in AssistantSettings.shared.announcePersistedAudioRecordingModeIfNeeded() }
    }
  }

  /// Collapses the former enable switch + system-audio picker into one policy. A user who had
  /// system audio disabled but ambient microphone recording enabled remains in Always rather than
  /// being silently turned off; system-audio permission is now a runtime capability, not a mode.
  static func migratedAudioRecordingMode(
    legacyTranscriptionEnabled: Bool?,
    legacySystemAudioModeRaw: String?
  ) -> AudioRecordingMode {
    if legacyTranscriptionEnabled == false { return .off }
    switch legacySystemAudioModeRaw {
    case "always", "never": return .always
    case "onlyDuringMeetings": return .onlyMeetings
    default: return .onlyMeetings
    }
  }

  private func migrateLegacyAudioRecordingSettings() {
    let defaults = UserDefaults.standard
    if defaults.object(forKey: Self.audioRecordingModeDefaultsKey) == nil {
      let legacyEnabled = defaults.object(forKey: legacyTranscriptionEnabledKey) as? Bool
      let legacyMode = defaults.string(forKey: legacySystemAudioCaptureModeKey)
      defaults.set(
        Self.migratedAudioRecordingMode(
          legacyTranscriptionEnabled: legacyEnabled,
          legacySystemAudioModeRaw: legacyMode
        ).rawValue,
        forKey: Self.audioRecordingModeDefaultsKey
      )
    }
    defaults.removeObject(forKey: legacyTranscriptionEnabledKey)
    defaults.removeObject(forKey: legacySystemAudioCaptureModeKey)
  }

  // MARK: - Properties

  /// Cooldown interval between notifications in minutes
  var cooldownInterval: Int {
    get {
      let value = UserDefaults.standard.integer(forKey: cooldownIntervalKey)
      return value > 0 ? value : defaultCooldownInterval
    }
    set {
      UserDefaults.standard.set(newValue, forKey: cooldownIntervalKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  /// Cooldown interval in seconds (for NotificationService)
  var cooldownIntervalSeconds: TimeInterval {
    return TimeInterval(cooldownInterval * 60)
  }

  /// Whether the glow overlay effect is enabled
  var glowOverlayEnabled: Bool {
    get { UserDefaults.standard.bool(forKey: glowOverlayEnabledKey) }
    set {
      UserDefaults.standard.set(newValue, forKey: glowOverlayEnabledKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  /// Delay in seconds before analyzing after an app switch (0 = instant, 60 = 1 min, 300 = 5 min)
  ///
  /// Zero is a real setting here — "Instant" — so the floor is `0`, not `1`. Below it there is no
  /// meaning, and a negative value is refused on write and healed on read for the reason spelled out
  /// on `TaskAssistantSettings.extractionInterval`: normalising only on read let the store hold a
  /// number the app never honoured, which the next push to the account then overwrote.
  var analysisDelay: Int {
    get {
      let stored = UserDefaults.standard.integer(forKey: analysisDelayKey)
      guard stored >= 0 else {
        UserDefaults.standard.set(defaultAnalysisDelay, forKey: analysisDelayKey)
        return defaultAnalysisDelay
      }
      return stored
    }
    set {
      let delay = newValue >= 0 ? newValue : defaultAnalysisDelay
      UserDefaults.standard.set(delay, forKey: analysisDelayKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  /// Whether screen analysis (proactive monitoring) should be enabled
  var screenAnalysisEnabled: Bool {
    get { UserDefaults.standard.bool(forKey: screenAnalysisEnabledKey) }
    set {
      UserDefaults.standard.set(newValue, forKey: screenAnalysisEnabledKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  /// The single persisted source of truth for whether and when ambient audio is recorded.
  var audioRecordingMode: AudioRecordingMode {
    get {
      let raw = UserDefaults.standard.string(forKey: Self.audioRecordingModeDefaultsKey)
      return AudioRecordingMode(rawValue: raw ?? "") ?? defaultAudioRecordingMode
    }
    set {
      // Any choice after a skipped microphone in setup stands. Only the skip itself can be undone there.
      UserDefaults.standard.removeObject(forKey: .onboardingMicTurnedRecordingOff)
      noteAudioRecordingMode(newValue)
      UserDefaults.standard.set(newValue.rawValue, forKey: Self.audioRecordingModeDefaultsKey)
      NotificationCenter.default.post(name: .audioRecordingModeDidChange, object: nil)
    }
  }

  /// What an on/off control turns on: the current mode, or the one in use before it was turned
  /// off. Someone who never chose Always On gets Only Meetings.
  var audioRecordingModeWhenEnabled: AudioRecordingMode {
    guard audioRecordingMode == .off else { return audioRecordingMode }
    let raw = UserDefaults.standard.string(forKey: Self.lastEnabledAudioRecordingModeDefaultsKey)
    return AudioRecordingMode(rawValue: raw ?? "") ?? defaultAudioRecordingMode
  }

  private func noteAudioRecordingMode(_ mode: AudioRecordingMode) {
    announcedAudioRecordingMode = mode
    guard mode != .off else { return }
    UserDefaults.standard.set(mode.rawValue, forKey: Self.lastEnabledAudioRecordingModeDefaultsKey)
  }

  /// Puts the mode of another account in place without announcing it. Without one, the default applies.
  func replaceAudioRecordingMode(_ mode: AudioRecordingMode?, lastEnabled: String?) {
    announcedAudioRecordingMode = mode ?? defaultAudioRecordingMode
    UserDefaults.standard.set(lastEnabled, forKey: Self.lastEnabledAudioRecordingModeDefaultsKey)
    if let mode {
      UserDefaults.standard.set(mode.rawValue, forKey: Self.audioRecordingModeDefaultsKey)
    } else {
      UserDefaults.standard.removeObject(forKey: Self.audioRecordingModeDefaultsKey)
    }
  }

  /// Announces a mode written around the setter, such as `defaults write` from an automation, so
  /// capture follows the same value the UI shows. Removing the key is a reset, not a
  /// choice to record, so it is noted without starting capture.
  private func announcePersistedAudioRecordingModeIfNeeded() {
    let mode = audioRecordingMode
    guard mode != announcedAudioRecordingMode else { return }
    noteAudioRecordingMode(mode)
    // Reads the app's own domain only; `UserDefaults` would also return the registered default.
    let persisted = CFPreferencesCopyValue(
      Self.audioRecordingModeDefaultsKey as CFString, kCFPreferencesCurrentApplication,
      kCFPreferencesCurrentUser, kCFPreferencesAnyHost)
    guard persisted != nil else { return }
    NotificationCenter.default.post(name: .audioRecordingModeDidChange, object: nil)
  }

  var wakeWordEnabled: Bool {
    get { UserDefaults.standard.bool(forKey: wakeWordEnabledKey) }
    set {
      UserDefaults.standard.set(newValue, forKey: wakeWordEnabledKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  var wakeWordPhrase: String {
    get {
      let stored = UserDefaults.standard.string(forKey: wakeWordPhraseKey) ?? defaultWakeWordPhrase
      let trimmed = stored.trimmingCharacters(in: .whitespacesAndNewlines)
      return trimmed.isEmpty ? defaultWakeWordPhrase : trimmed
    }
    set {
      UserDefaults.standard.set(newValue, forKey: wakeWordPhraseKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  var wakeWordCooldown: TimeInterval {
    get {
      let stored = UserDefaults.standard.double(forKey: wakeWordCooldownKey)
      return stored > 0 ? stored : defaultWakeWordCooldown
    }
    set {
      UserDefaults.standard.set(newValue, forKey: wakeWordCooldownKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  /// Transcribe ambient audio in the cloud while the wake word is on, so the recognizer can
  /// be told the wake phrase.
  ///
  /// Default off, and only consulted when the wake word is enabled. See
  /// `STTSessionState.resolveMode` for the measurement behind it.
  var wakeWordPrefersCloudSTT: Bool {
    get { UserDefaults.standard.bool(forKey: wakeWordPrefersCloudSTTKey) }
    set {
      UserDefaults.standard.set(newValue, forKey: wakeWordPrefersCloudSTTKey)
      NotificationCenter.default.post(name: .transcriptionSettingsDidChange, object: nil)
    }
  }

  /// Whether the wake word currently needs a recognizer that can be told its name.
  ///
  /// Both halves matter: the opt-in only means anything while the wake word is on, and
  /// leaving it off keeps ambient transcription on-device exactly as today.
  var wakeWordNeedsRecognizableName: Bool {
    wakeWordEnabled && wakeWordPrefersCloudSTT
  }

  /// Route a fired wake word into the realtime session instead of the text chat path.
  ///
  /// Default off. The text path is what has live measurement behind it; this is the
  /// alternative under evaluation — the model speaks its own answer, barge-in is native
  /// rather than text-matched, and a follow-up continues in the same session. Detection is
  /// unchanged either way: both read the same ambient transcript.
  var wakeWordUsesRealtime: Bool {
    get { UserDefaults.standard.bool(forKey: wakeWordUsesRealtimeKey) }
    set {
      UserDefaults.standard.set(newValue, forKey: wakeWordUsesRealtimeKey)
      NotificationCenter.default.post(name: .assistantSettingsDidChange, object: nil)
    }
  }

  /// The language code for transcription (e.g., "en", "uk", "ru")
  var transcriptionLanguage: String {
    get {
      let value = UserDefaults.standard.string(forKey: transcriptionLanguageKey) ?? defaultTranscriptionLanguage
      let normalized = Self.normalizeTranscriptionLanguageCode(value)
      if normalized != value {
        UserDefaults.standard.set(normalized, forKey: transcriptionLanguageKey)
      }
      return normalized
    }
    set {
      UserDefaults.standard.set(Self.normalizeTranscriptionLanguageCode(newValue), forKey: transcriptionLanguageKey)
      NotificationCenter.default.post(name: .transcriptionSettingsDidChange, object: nil)
    }
  }

  /// Ordered languages the user speaks to the VOICE ASSISTANT (push-to-talk), primary
  /// first, as normalized codes (e.g. ["ru", "en"]). Drives per-turn language
  /// identification for the realtime hub only — the ambient transcription pipeline
  /// (transcriptionLanguage/transcriptionAutoDetect) is intentionally not coupled to it.
  /// Empty storage falls back to [transcriptionLanguage] so existing users keep behavior.
  var voiceLanguages: [String] {
    get {
      let stored = UserDefaults.standard.stringArray(forKey: voiceLanguagesKey) ?? []
      let normalized = Self.dedupedNormalizedLanguageCodes(stored)
      if !normalized.isEmpty { return normalized }
      return [Self.normalizeTranscriptionLanguageCode(transcriptionLanguage)]
    }
    set {
      let normalized = Self.dedupedNormalizedLanguageCodes(newValue)
      UserDefaults.standard.set(normalized, forKey: voiceLanguagesKey)
      // Dedicated notification: posting transcriptionSettingsDidChange here would
      // restart the AMBIENT transcription pipeline, which this setting must never touch.
      NotificationCenter.default.post(name: .voiceLanguagesDidChange, object: nil)
    }
  }

  /// True only when the user has explicitly picked voice languages (onboarding or
  /// Settings). Everything the feature does — system-instruction language pinning,
  /// whisper hints, per-turn language ID — is gated on this, so default-config users
  /// keep exactly today's provider auto-detect behavior (forcing "speaks ONLY English"
  /// on someone who merely never opened the setting would be a regression).
  var hasExplicitVoiceLanguages: Bool {
    !Self.dedupedNormalizedLanguageCodes(
      UserDefaults.standard.stringArray(forKey: voiceLanguagesKey) ?? []
    ).isEmpty
  }

  /// Base ISO-639-1 codes of `voiceLanguages` (region stripped: "en-US" → "en"),
  /// order-preserving and deduped. This is the candidate set for PTT language ID.
  /// EMPTY unless the user explicitly configured voice languages.
  var voiceBaseLanguages: [String] {
    guard hasExplicitVoiceLanguages else { return [] }
    var seen = Set<String>()
    return voiceLanguages.map { Self.baseLanguageCode($0) }.filter { seen.insert($0).inserted }
  }

  nonisolated static func baseLanguageCode(_ code: String) -> String {
    code.split(separator: "-").first.map(String.init)?.lowercased() ?? code.lowercased()
  }

  nonisolated static func dedupedNormalizedLanguageCodes(_ raw: [String]) -> [String] {
    var seen = Set<String>()
    return
      raw
      .map { normalizeTranscriptionLanguageCode($0) }
      .filter { !$0.isEmpty && seen.insert($0.lowercased()).inserted }
  }

  /// Whether auto-detect (multi-language) mode is enabled
  /// When true, DeepGram will auto-detect the language
  /// When false, uses the specific language set in transcriptionLanguage
  var transcriptionAutoDetect: Bool {
    get { UserDefaults.standard.bool(forKey: transcriptionAutoDetectKey) }
    set {
      UserDefaults.standard.set(newValue, forKey: transcriptionAutoDetectKey)
      NotificationCenter.default.post(name: .transcriptionSettingsDidChange, object: nil)
    }
  }

  /// Returns the effective language to send to DeepGram
  /// If auto-detect is enabled and the language supports multi-language mode, returns "multi"
  /// Otherwise returns the specific language code
  var effectiveTranscriptionLanguage: String {
    if transcriptionAutoDetect && Self.supportsAutoDetect(transcriptionLanguage) {
      return "multi"
    }
    return transcriptionLanguage
  }

  /// Effective + selected language together; on-device model routing needs both (`STTLanguageCapability`).
  var transcriptionLanguageSelection: STTLanguageCapability.Selection {
    STTLanguageCapability.Selection(effective: effectiveTranscriptionLanguage, primary: transcriptionLanguage)
  }

  /// Custom vocabulary for improved transcription accuracy
  /// Array of words/terms that DeepGram should recognize (Nova-3 limit: 500 tokens total)
  var transcriptionVocabulary: [String] {
    get {
      let value = UserDefaults.standard.stringArray(forKey: transcriptionVocabularyKey)
      return value ?? defaultTranscriptionVocabulary
    }
    set {
      UserDefaults.standard.set(newValue, forKey: transcriptionVocabularyKey)
      transcriptionVocabularyRevision &+= 1
      NotificationCenter.default.post(name: .transcriptionSettingsDidChange, object: nil)
    }
  }

  func shouldApplyTranscriptionVocabularyHydration(startedAtRevision: UInt64) -> Bool {
    transcriptionVocabularyRevision == startedAtRevision
  }

  /// Returns vocabulary as comma-separated string for display
  var transcriptionVocabularyString: String {
    get {
      return transcriptionVocabulary.joined(separator: ", ")
    }
    set {
      let terms =
        newValue
        .split(separator: ",")
        .map { $0.trimmingCharacters(in: .whitespaces) }
        .filter { !$0.isEmpty }
      transcriptionVocabulary = terms
    }
  }

  /// Whether batch transcription mode is enabled (transcribes audio in chunks at silence boundaries)
  var batchTranscriptionEnabled: Bool {
    get { UserDefaults.standard.bool(forKey: batchTranscriptionEnabledKey) }
    set {
      UserDefaults.standard.set(newValue, forKey: batchTranscriptionEnabledKey)
      NotificationCenter.default.post(name: .transcriptionSettingsDidChange, object: nil)
    }
  }

  /// Returns vocabulary with "Omi" always included (for DeepGram)
  var effectiveVocabulary: [String] {
    var vocab = Set(transcriptionVocabulary)
    vocab.insert("Omi")
    return Array(vocab)
  }

  /// Reset all settings to defaults
  func resetToDefaults() {
    cooldownInterval = defaultCooldownInterval
    glowOverlayEnabled = defaultGlowOverlayEnabled
    analysisDelay = defaultAnalysisDelay
    SettingsSyncManager.shared.setUserScreenAnalysisEnabled(defaultScreenAnalysisEnabled, push: false)
    audioRecordingMode = defaultAudioRecordingMode
    transcriptionLanguage = defaultTranscriptionLanguage
    transcriptionAutoDetect = defaultTranscriptionAutoDetect
    transcriptionVocabulary = defaultTranscriptionVocabulary
    batchTranscriptionEnabled = defaultBatchTranscriptionEnabled
  }

  // MARK: - Supported Languages

  /// Canonical backend-supported DeepGram Nova-3 language options for single-language transcription.
  nonisolated static let supportedLanguages: [(code: String, name: String)] = [
    ("ar", "Arabic"),
    ("ar-AE", "Arabic (United Arab Emirates)"),
    ("ar-SA", "Arabic (Saudi Arabia)"),
    ("ar-QA", "Arabic (Qatar)"),
    ("ar-KW", "Arabic (Kuwait)"),
    ("ar-SY", "Arabic (Syria)"),
    ("ar-LB", "Arabic (Lebanon)"),
    ("ar-PS", "Arabic (Palestine)"),
    ("ar-JO", "Arabic (Jordan)"),
    ("ar-EG", "Arabic (Egypt)"),
    ("ar-SD", "Arabic (Sudan)"),
    ("ar-TD", "Arabic (Chad)"),
    ("ar-MA", "Arabic (Morocco)"),
    ("ar-DZ", "Arabic (Algeria)"),
    ("ar-TN", "Arabic (Tunisia)"),
    ("ar-IQ", "Arabic (Iraq)"),
    ("ar-IR", "Arabic (Iran)"),
    ("be", "Belarusian"),
    ("bn", "Bengali"),
    ("bs", "Bosnian"),
    ("en", "English"),
    ("en-US", "English (US)"),
    ("en-GB", "English (UK)"),
    ("en-AU", "English (Australia)"),
    ("en-IN", "English (India)"),
    ("en-NZ", "English (New Zealand)"),
    ("bg", "Bulgarian"),
    ("ca", "Catalan"),
    ("zh-CN", "Chinese (Simplified)"),
    ("zh-HK", "Chinese (Hong Kong)"),
    ("zh-TW", "Chinese (Taiwan)"),
    ("cs", "Czech"),
    ("da", "Danish"),
    ("da-DK", "Danish (Denmark)"),
    ("nl", "Dutch"),
    ("nl-BE", "Dutch (Belgium)"),
    ("et", "Estonian"),
    ("fa", "Persian"),
    ("fi", "Finnish"),
    ("fr", "French"),
    ("fr-CA", "French (Canada)"),
    ("de", "German"),
    ("de-CH", "German (Switzerland)"),
    ("el", "Greek"),
    ("he", "Hebrew"),
    ("hi", "Hindi"),
    ("hr", "Croatian"),
    ("hu", "Hungarian"),
    ("id", "Indonesian"),
    ("it", "Italian"),
    ("ja", "Japanese"),
    ("kn", "Kannada"),
    ("ko", "Korean"),
    ("ko-KR", "Korean (South Korea)"),
    ("lv", "Latvian"),
    ("lt", "Lithuanian"),
    ("mk", "Macedonian"),
    ("mr", "Marathi"),
    ("ms", "Malay"),
    ("no", "Norwegian"),
    ("pl", "Polish"),
    ("pt", "Portuguese"),
    ("pt-BR", "Portuguese (Brazil)"),
    ("pt-PT", "Portuguese (Portugal)"),
    ("ro", "Romanian"),
    ("ru", "Russian"),
    ("sk", "Slovak"),
    ("sl", "Slovenian"),
    ("sr", "Serbian"),
    ("es", "Spanish"),
    ("es-419", "Spanish (Latin America)"),
    ("sv", "Swedish"),
    ("sv-SE", "Swedish (Sweden)"),
    ("ta", "Tamil"),
    ("te", "Telugu"),
    ("th", "Thai"),
    ("th-TH", "Thai (Thailand)"),
    ("tl", "Tagalog"),
    ("tr", "Turkish"),
    ("uk", "Ukrainian"),
    ("ur", "Urdu"),
    ("vi", "Vietnamese"),
  ]

  /// Languages that support multi-language (auto-detect) mode in DeepGram Nova-3
  nonisolated static let multiLanguageSupported: Set<String> = [
    "en", "en-US", "en-AU", "en-GB", "en-IN", "en-NZ",
    "es", "es-419",
    "fr", "fr-CA",
    "de",
    "hi",
    "ru",
    "pt", "pt-BR", "pt-PT",
    "ja",
    "it",
    "nl",
  ]

  /// Check if a language supports auto-detect mode
  nonisolated static func supportsAutoDetect(_ languageCode: String) -> Bool {
    return multiLanguageSupported.contains(normalizeTranscriptionLanguageCode(languageCode))
  }

  nonisolated static func normalizeTranscriptionLanguageCode(_ rawValue: String) -> String {
    let trimmed = rawValue.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "en" }

    let normalizedSeparator = trimmed.replacingOccurrences(of: "_", with: "-")
    let lookupKey = normalizedSeparator.lowercased()

    if let alias = transcriptionLanguageAliases[lookupKey] {
      return alias
    }

    if let supported = supportedLanguages.first(where: {
      $0.code.compare(normalizedSeparator, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame
    }) {
      return supported.code
    }

    // A typed language NAME ("Russian", "portuguese", "español") — not a code. Without
    // this, onboarding saved the literal word (e.g. language="russian"), which every
    // ISO-code consumer (Deepgram, backend) rejects.
    if let supported = supportedLanguages.first(where: {
      $0.name.compare(trimmed, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame
    }) {
      return supported.code
    }
    if let code = localizedNameToCode[trimmed.lowercased()] {
      return code
    }

    return normalizedSeparator
  }

  /// Language names (in every locale the OS knows) → ISO 639-1 code, restricted to codes
  /// we support. Lets "русский", "español", or "german" resolve to ru/es/de.
  nonisolated private static let localizedNameToCode: [String: String] = {
    var map: [String: String] = [:]
    let baseCodes = Set(supportedLanguages.map { baseLanguageCode($0.code) })
    for code in baseCodes {
      for localeID in ["en", code] {
        if let name = Locale(identifier: localeID)
          .localizedString(forLanguageCode: code)?.lowercased()
        {
          map[name] = map[name] ?? code
        }
      }
    }
    return map
  }()

  /// Normalizes legacy, backend, and user-entered aliases into codes accepted by `/v4/listen`.
  nonisolated private static let transcriptionLanguageAliases: [String: String] = [
    "br": "pt-BR",
    "chinese": "zh-CN",
    "chinese simplified": "zh-CN",
    "chinese (simplified)": "zh-CN",
    "mandarin": "zh-CN",
    "mandarin chinese": "zh-CN",
    "pt-br": "pt-BR",
    "simplified chinese": "zh-CN",
    "zh": "zh-CN",
    "zh-cn": "zh-CN",
    "zh-hans": "zh-CN",
    "zh-tw": "zh-TW",
    "zh-hant": "zh-TW",
    "zh-hk": "zh-HK",
    "中文": "zh-CN",
    "普通话": "zh-CN",
    "汉语": "zh-CN",
    "国语": "zh-CN",
    "简体中文": "zh-CN",
    "繁体中文": "zh-TW",
    "粤语": "zh-HK",
  ]
}

// MARK: - Notification Names

extension Notification.Name {
  static let assistantSettingsDidChange = Notification.Name("assistantSettingsDidChange")
  /// Posted after server-authoritative assistant settings have been applied.
  /// Runtime services use this to restore or stop work from the persisted intent.
  static let assistantSettingsDidSyncFromServer = Notification.Name("assistantSettingsDidSyncFromServer")
  static let assistantMonitoringStateDidChange = Notification.Name("assistantMonitoringStateDidChange")
  static let assistantMonitoringToggleRequested = Notification.Name("assistantMonitoringToggleRequested")
  static let transcriptionSettingsDidChange = Notification.Name("transcriptionSettingsDidChange")
  static let audioRecordingModeDidChange = Notification.Name("audioRecordingModeDidChange")
  static let voiceLanguagesDidChange = Notification.Name("voiceLanguagesDidChange")
}

// MARK: - Defaults Observation

/// Calls `onChange` when one `UserDefaults.standard` key changes, including writes made by another
/// process, which `UserDefaults.didChangeNotification` does not report. `onChange` runs on whichever
/// thread delivered the change.
private final class UserDefaultsKeyObserver: NSObject {
  private let key: String
  private let onChange: @Sendable () -> Void

  init(key: String, onChange: @escaping @Sendable () -> Void) {
    self.key = key
    self.onChange = onChange
    super.init()
    UserDefaults.standard.addObserver(self, forKeyPath: key, options: [], context: nil)
  }

  deinit {
    UserDefaults.standard.removeObserver(self, forKeyPath: key)
  }

  override func observeValue(
    forKeyPath keyPath: String?, of object: Any?, change: [NSKeyValueChangeKey: Any]?,
    context: UnsafeMutableRawPointer?
  ) {
    onChange()
  }
}

// MARK: - Backward Compatibility

/// Alias for backward compatibility
typealias FocusSettings = AssistantSettings

extension Notification.Name {
  static let focusSettingsDidChange = Notification.Name.assistantSettingsDidChange
  static let focusMonitoringStateDidChange = Notification.Name.assistantMonitoringStateDidChange
}
