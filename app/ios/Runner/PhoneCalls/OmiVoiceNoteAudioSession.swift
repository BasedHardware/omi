import Foundation

/// The shared AVAudioSession, as the voice-note channel sees it. AppDelegate backs it
/// with `AVAudioSession.sharedInstance()`; tests back it with a fake.
protocol OmiVoiceNoteSessionBackend: AnyObject {
    associatedtype Snapshot
    /// Category, mode and options in force now.
    func snapshot() -> Snapshot
    /// True while the session is in `.playAndRecord` (ours, or a call's).
    var isPlayAndRecord: Bool { get }
    func configureForBluetooth() throws
    /// Deactivate the session and restore `snapshot`.
    func deactivate(restoring snapshot: Snapshot) throws
}

/// Whether a phone call (CallKit or direct) currently owns the shared audio session.
/// `OmiPhoneCallsPlugin` sets it; main thread only.
enum OmiCallAudioOwnership {
    static var isCallActive = false {
        didSet {
            guard oldValue, !isCallActive else { return }
            onCallEnded?()
        }
    }
    /// Runs once each time a call ends, so a voice-note release deferred during it can run.
    static var onCallEnded: (() -> Void)?
}

/// Voice-note ownership of the shared AVAudioSession (`com.omi.ios/audioSession`).
///
/// A voice note switches the session to `.playAndRecord` with Bluetooth and must put it
/// back when done: left active, `.playAndRecord` + HFP keeps the app unsuspended. Other
/// owners share the same session, so a release never tears down theirs:
/// - a phone call: configure leaves the call's session as is; a release during a call
///   is deferred and runs when the call ends (a minimized call can outlive the voice note).
/// - Ray-Ban glasses capture, or any owner that left `.playAndRecord`: the release is dropped.
/// Main thread only.
final class OmiVoiceNoteAudioSession<Backend: OmiVoiceNoteSessionBackend> {
    enum Release: Equatable {
        /// Deactivated and restored the pre-voice-note category.
        case released
        /// A call owns the session; the release runs when the call ends.
        case deferredForCall
        /// Nothing of ours to release, or another owner holds the session.
        case skipped
    }

    private let backend: Backend
    private let isCallActive: () -> Bool
    private let isGlassesCaptureRunning: () -> Bool
    /// Category/mode/options before the first configure, restored on release.
    private var beforeVoiceNote: Backend.Snapshot?
    private var releaseDeferredForCall = false

    init(backend: Backend, isCallActive: @escaping () -> Bool, isGlassesCaptureRunning: @escaping () -> Bool) {
        self.backend = backend
        self.isCallActive = isCallActive
        self.isGlassesCaptureRunning = isGlassesCaptureRunning
    }

    /// Set the session up for a voice note over Bluetooth. During a call the call's
    /// session already records with Bluetooth, and changing its mode would degrade the call.
    func configure() throws {
        guard !isCallActive() else { return }
        releaseDeferredForCall = false
        if beforeVoiceNote == nil { beforeVoiceNote = backend.snapshot() }
        try backend.configureForBluetooth()
    }

    /// Release what `configure` set up. Every attempt, including Dart's delayed retries,
    /// checks the other owners again.
    func release() throws -> Release {
        guard let previous = beforeVoiceNote else { return .skipped }
        if isCallActive() {
            releaseDeferredForCall = true
            return .deferredForCall
        }
        releaseDeferredForCall = false
        guard backend.isPlayAndRecord, !isGlassesCaptureRunning() else {
            beforeVoiceNote = nil
            return .skipped
        }
        try backend.deactivate(restoring: previous)
        beforeVoiceNote = nil
        return .released
    }

    /// A call ended: run a release that was deferred while it held the session.
    @discardableResult
    func callEnded() -> Release {
        guard releaseDeferredForCall else { return .skipped }
        return (try? release()) ?? .skipped
    }
}
