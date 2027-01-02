import Combine
import Foundation

@MainActor
protocol WatchRecorderControlling: ObservableObject {
    var isRecording: Bool { get }
    var recordingStartedAt: Date? { get }
    var pendingRecoverySegments: Int { get }
    var recoveryError: String? { get }

    func startRecording()
    func stopRecording()
    func retryRecoveryTransfers()
}

extension WatchRecorderControlling {
    func retryRecoveryTransfers() {}
    var pendingRecoverySegments: Int { 0 }
    var recoveryError: String? { nil }
}

/// A live recording signal must survive an unreachable iPhone, so it is queued instead of dropped.
enum WatchLiveSignal {
    static func send(
        _ message: [String: Any],
        isReachable: Bool,
        live: ([String: Any], @escaping (Error) -> Void) -> Void,
        queued: @escaping ([String: Any]) -> Void
    ) {
        if isReachable {
            live(message) { _ in queued(message) }
        } else {
            queued(message)
        }
    }
}
