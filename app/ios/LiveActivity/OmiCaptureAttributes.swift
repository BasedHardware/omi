import ActivityKit
import Foundation

@available(iOS 16.1, *)
struct OmiCaptureAttributes: ActivityAttributes {
    let recordingId: String

    struct ContentState: Codable, Hashable {
        var conversationRevision: Int
        var status: String
        var source: String
        var startedAt: Double
        var elapsed: Int
        var paused: Bool
        var canPause: Bool
        var canFinish: Bool
        var busy: Bool
        var actionFailed: Bool = false
        // Set by LiveActivityManager, never by Flutter, so they are optional to decode.
        /// What needs the user's attention (CaptureNotice); nil is the recording card.
        var notice: String?
        /// When the current status began, in Unix seconds.
        var noticeSince: Double?
        /// The pendant's battery percentage, when one is known.
        var pendantBattery: Int?
    }
}

/// The notice taxonomy and when each wins live in OmiCapturePresentationPolicy.swift,
/// free of ActivityKit so the host-compiled policy tests run the real decision.

/// Lives in both targets, but the handler is installed only in Runner. The
/// extension renders attributes; it never accesses Flutter or opens a recorder.
@available(iOS 17.0, *)
@MainActor
enum OmiCaptureActionDispatcher {
    typealias Handler = (String, Int, String) async throws -> Void
    static var handler: Handler?

    static func perform(recordingId: String, revision: Int, action: String) async throws {
        // A cold intent launches Omi in the background, and Flutter registers its ready
        // handler only once the engine is up, which can take seconds on older iPhones.
        let deadline = Date().addingTimeInterval(10)
        while Date() < deadline {
            if let handler {
                try await handler(recordingId, revision, action)
                return
            }
            try await Task.sleep(nanoseconds: 150_000_000)
        }
        throw CaptureActionError.unavailable
    }
}

enum CaptureActionError: LocalizedError {
    case unavailable
    var errorDescription: String? { NSLocalizedString("Open Omi to control this recording", comment: "Live Activity action failure") }
}

/// Separate from capture controls. Content on a locked phone is limited to counters.
@available(iOS 16.1, *)
struct OmiFirstHourAttributes: ActivityAttributes {
    let deadline: Date
    struct ContentState: Codable, Hashable {
        let minutes: Int
        let ready: Bool

        var title: String {
            if ready { return "Your first recap is ready" }
            return "\(minutes) of 60 min with Omi"
        }
    }
}
