import Foundation

/// Engine order for the on-device live preview (display only; never the record):
/// SpeechAnalyzer/SpeechTranscriber (iOS 26+) → on-device SFSpeech → Omi's own
/// model (not built for streaming in this release) → none. There is never a
/// cloud fallback. Pure policy, so it is testable without Speech or Flutter.
enum LivePreviewTier: Equatable {
    case ready
    /// The tier cannot run; `reason` is one of the closed wire reasons.
    case unavailable(String)
}

struct LivePreviewChoice: Equatable {
    let engine: String
    let reason: String
    let bundledInstalled: Bool

    var wire: [String: Any] { ["engine": engine, "reason": reason, "bundledInstalled": bundledInstalled] }
}

enum LivePreviewSelection {
    static let reasons: Set<String> = [
        "ok", "not_admitted", "kill_switch", "os_too_old", "os_engine_unavailable", "locale_unsupported",
        "locale_asset_missing", "speech_permission_denied", "bundled_not_installed", "bundled_not_built", "engine_error",
    ]

    /// `analyzer` is `.unavailable("os_too_old")` below iOS 26. The reported
    /// reason for "none" is the preferred OS engine's refusal: the analyzer's
    /// when this OS has it, otherwise SFSpeech's. Omi's model is never selected
    /// in this release (`bundled_not_built`); its presence is reported separately.
    static func choose(analyzer: LivePreviewTier, sfSpeech: LivePreviewTier, bundledInstalled: Bool) -> LivePreviewChoice {
        if analyzer == .ready {
            return LivePreviewChoice(engine: "speech_transcriber", reason: "ok", bundledInstalled: bundledInstalled)
        }
        if sfSpeech == .ready {
            return LivePreviewChoice(engine: "sf_speech", reason: "ok", bundledInstalled: bundledInstalled)
        }
        let primary: LivePreviewTier = analyzer == .unavailable("os_too_old") ? sfSpeech : analyzer
        var reason = "engine_error"
        if case .unavailable(let refused) = primary, reasons.contains(refused), refused != "ok" { reason = refused }
        return LivePreviewChoice(engine: "none", reason: reason, bundledInstalled: bundledInstalled)
    }

    private static func normalized(_ identifier: String) -> String {
        identifier.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "_", with: "-").lowercased()
    }

    private static func isAutomatic(_ language: String) -> Bool {
        ["", "auto", "multi"].contains(normalized(language))
    }

    private struct Tag {
        let value: String
        let code: String
        let script: String?
        let region: String?

        init(_ identifier: String) {
            value = LivePreviewSelection.normalized(identifier)
            let parts = value.split(separator: "-").map(String.init)
            code = parts.first ?? ""
            let qualifiers = Array(parts.dropFirst().prefix { $0.count > 1 })
            let explicit = qualifiers.first { $0.count == 4 && $0.allSatisfy(\.isLetter) }
            region = qualifiers.first { $0.count == 2 || ($0.count == 3 && $0.allSatisfy(\.isNumber)) }
            if let explicit {
                script = explicit
            } else if code == "zh" || code == "yue" {
                // Apple's inventory often uses regions where the app uses a script.
                switch region {
                case "cn", "sg": script = "hans"
                case "tw", "hk", "mo": script = "hant"
                default: script = nil
                }
            } else {
                script = nil
            }
        }

        func matches(_ other: Tag) -> Bool {
            code == other.code && (script == nil || script == other.script)
        }
    }

    /// Deterministic candidates for the requested language. Exact region wins,
    /// then the device locale, then the remaining compatible locales.
    private static func preferredLocales(language: String, available: [String], device: String) -> [String] {
        let requested = Tag(isAutomatic(language) ? device : language)
        let deviceTag = Tag(device)
        func priority(_ locale: String) -> Int {
            let tag = Tag(locale)
            if tag.value == requested.value { return 0 }
            if let region = requested.region, tag.region == region { return 1 }
            if tag.value == deviceTag.value { return 2 }
            return 3
        }
        return available.filter { requested.matches(Tag($0)) }.sorted {
            let first = priority($0)
            let second = priority($1)
            return first == second ? $0 < $1 : first < second
        }
    }

    private static func automaticEnglish(language: String, available: [String]) -> String? {
        guard isAutomatic(language) else { return nil }
        return available.first { normalized($0) == "en-us" }
    }

    /// Used by the legacy engine to try each locale with existing on-device support.
    static func recognizerLocales(language: String, available: [String], device: String) -> [String] {
        var candidates = preferredLocales(language: language, available: available, device: device)
        if let english = automaticEnglish(language: language, available: available), !candidates.contains(english) {
            candidates.append(english)
        }
        return candidates
    }

    /// Installed assets decide what can start. Setup can still prepare the
    /// preferred model while an automatic session uses the installed English fallback.
    static func pickLocale(language: String, installed: [String], supported: [String], device: String)
        -> (locale: String?, assetLocale: String?, reason: String) {
        let installedPreference = preferredLocales(language: language, available: installed, device: device).first
        let assetLocale = installedPreference == nil
            ? preferredLocales(language: language, available: supported, device: device).first
            : nil
        let active = installedPreference ?? automaticEnglish(language: language, available: installed)
        if let active { return (active, assetLocale, "ok") }
        return (nil, assetLocale, assetLocale == nil ? "locale_unsupported" : "locale_asset_missing")
    }

}

/// Segment ids for one preview session: volatile hypotheses share the open
/// id; a final result settles it and the next hypothesis opens a new one.
struct LivePreviewSegmentIds {
    let prefix: String
    private(set) var counter = 0

    init(prefix: String) { self.prefix = prefix }

    var current: String { "\(prefix)\(counter)" }

    /// Returns the id for this result and advances after a final one.
    mutating func id(isFinal: Bool) -> String {
        let id = current
        if isFinal { counter += 1 }
        return id
    }
}
