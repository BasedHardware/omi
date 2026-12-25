import Foundation

/// SCA-8950: voice-note cleanup must never deactivate the shared audio session while a
/// call (e.g. a minimized direct call) holds it, on the first attempt or on a retry, and
/// must still release its own session once the call ends.
final class FakeSession: OmiVoiceNoteSessionBackend {
    typealias Snapshot = String
    var category = "ambient"
    var active = false
    var deactivations = 0

    func snapshot() -> String { category }
    var isPlayAndRecord: Bool { category.hasPrefix("playAndRecord") }
    func configureForBluetooth() throws {
        category = "playAndRecord/bluetooth"
        active = true
    }
    func deactivate(restoring snapshot: String) throws {
        active = false
        category = snapshot
        deactivations += 1
    }

    /// What a call coordinator does to the session when the call starts and ends.
    func callStarts() {
        category = "playAndRecord/voiceChat"
        active = true
    }
    func callEnds() { active = false }
}

@main
struct OmiVoiceNoteAudioSessionTest {
    static func main() {
        testVoiceNoteStopReleasesItsSession()
        testActiveCallBlocksEveryReleaseUntilTheCallEnds()
        testVoiceNoteDuringCallLeavesCallSessionAlone()
        testGlassesCaptureKeepsTheSession()
        print("voice-note audio session: assertions passed")
    }

    static func make(_ session: FakeSession, call: @escaping () -> Bool = { false }, glasses: @escaping () -> Bool = { false })
        -> OmiVoiceNoteAudioSession<FakeSession>
    {
        OmiVoiceNoteAudioSession(backend: session, isCallActive: call, isGlassesCaptureRunning: glasses)
    }

    static func check(_ condition: Bool, _ message: String) {
        if !condition {
            FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
            exit(1)
        }
    }

    static func testVoiceNoteStopReleasesItsSession() {
        let session = FakeSession()
        let voiceNote = make(session)
        try? voiceNote.configure()
        check(session.active && session.isPlayAndRecord, "configure activates .playAndRecord")
        check((try? voiceNote.release()) == .released, "a plain voice-note stop releases")
        check(!session.active && session.category == "ambient", "release deactivates and restores the category")
        check((try? voiceNote.release()) == .skipped, "a second release is a no-op")
        check(session.deactivations == 1, "deactivated exactly once")
    }

    /// Panel F1: voice note configured, then a direct call starts and is minimized while
    /// the voice note's cleanup (and its delayed retries) run.
    static func testActiveCallBlocksEveryReleaseUntilTheCallEnds() {
        let session = FakeSession()
        var callActive = false
        let voiceNote = make(session, call: { callActive })
        try? voiceNote.configure()

        session.callStarts()
        callActive = true
        for attempt in 0..<6 {  // first release plus Dart's bounded retries
            check((try? voiceNote.release()) == .deferredForCall, "release attempt \(attempt) defers to the call")
        }
        check(session.active && session.category == "playAndRecord/voiceChat", "the call keeps its active session")
        check(session.deactivations == 0, "nothing deactivated while the call is live")

        session.callEnds()
        callActive = false
        check(voiceNote.callEnded() == .released, "the deferred release runs when the call ends")
        check(session.category == "ambient" && !session.active, "the pre-voice-note category is restored")
        check(voiceNote.callEnded() == .skipped, "a later call end does nothing")
    }

    static func testVoiceNoteDuringCallLeavesCallSessionAlone() {
        let session = FakeSession()
        session.callStarts()
        let voiceNote = make(session, call: { true })
        try? voiceNote.configure()
        check(session.category == "playAndRecord/voiceChat", "configure leaves the call's mode alone")
        check((try? voiceNote.release()) == .skipped, "nothing of ours to release")
        check(session.active && session.deactivations == 0, "the call's session stays active")
    }

    static func testGlassesCaptureKeepsTheSession() {
        let session = FakeSession()
        let voiceNote = make(session, glasses: { true })
        try? voiceNote.configure()
        check((try? voiceNote.release()) == .skipped, "glasses capture owns the session")
        check(session.active && session.deactivations == 0, "glasses capture's session stays active")
    }
}
