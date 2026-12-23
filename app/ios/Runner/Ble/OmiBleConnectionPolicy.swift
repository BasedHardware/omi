import CoreBluetooth
import Foundation

/// Pure decisions for connection recovery and GATT authentication failures.
enum OmiBleConnectionPolicy {
    static func savedRetryAllowed(saved: Bool, everConnected: Bool, manual: Bool, pairingLost: Bool) -> Bool {
        (saved || everConnected) && !manual && !pairingLost
    }

    static func savedRetryDelay(attempt: Int) -> TimeInterval {
        min(60, pow(2, Double(min(max(attempt - 1, 0), 6))))
    }

    static let savedScanWindow: TimeInterval = 5
    static let savedScanRest: TimeInterval = 55

    enum ReadyRecoveryAction: Equatable {
        case connect
        case replayReady
        case hydrateReady
        case awaitDiscovery
        case discoverServices
        case awaitCaptureReset
    }

    enum DiscoveryFailureAction: Equatable {
        case ignore
        case retry
        case fail
    }

    /// A later explicit request may retry discovery if CoreBluetooth never calls back.
    static let discoveryRetryAfter: TimeInterval = 15

    static func discoveryIsActive(startedAt: TimeInterval?, now: TimeInterval) -> Bool {
        guard let startedAt else { return false }
        return now - startedAt < discoveryRetryAfter
    }

    /// A Dart connection request can arrive after CoreBluetooth restored a link.
    /// Reuse completed GATT discovery when possible; otherwise do one discovery
    /// for this request instead of starting another physical connection.
    static func readyRecoveryAction(
        peripheralState: CBPeripheralState,
        nativeReady: Bool,
        hasCompleteServices: Bool,
        discoveryInFlight: Bool,
        captureResetInProgress: Bool = false
    ) -> ReadyRecoveryAction {
        if captureResetInProgress { return .awaitCaptureReset }
        guard peripheralState == .connected else { return .connect }
        if hasCompleteServices { return nativeReady ? .replayReady : .hydrateReady }
        return discoveryInFlight ? .awaitDiscovery : .discoverServices
    }

    static func captureResetCanConnect(disconnectObserved: Bool, alreadyReconnected: Bool,
                                       authorized: Bool, pairingLost: Bool) -> Bool {
        disconnectObserved && !alreadyReconnected && authorized && !pairingLost
    }

    static func captureResetReady(disconnectObserved: Bool, freshConnection: Bool, source: String) -> Bool {
        disconnectObserved && freshConnection && source == "discovery"
    }

    static func discoveryFailureAction(
        peripheralState: CBPeripheralState,
        nativeReady: Bool,
        requestPending: Bool,
        retries: Int
    ) -> DiscoveryFailureAction {
        guard peripheralState == .connected, !nativeReady, requestPending else { return .ignore }
        return retries == 0 ? .retry : .fail
    }

    static func requiresPairingRecovery(_ error: Error?) -> Bool {
        guard let error else { return false }
        let nsError = error as NSError
        guard nsError.domain == CBATTErrorDomain else { return false }
        return nsError.code == CBATTError.insufficientAuthentication.rawValue
            || nsError.code == CBATTError.insufficientAuthorization.rawValue
            || nsError.code == CBATTError.insufficientEncryptionKeySize.rawValue
            || nsError.code == CBATTError.insufficientEncryption.rawValue
    }
}

/// At most seven distinct intermediate states plus the connected outcome per outage.
struct OmiSavedReconnectTelemetry {
    private var reported: Set<String> = []
    mutating func admit(_ result: String) -> Bool {
        guard !reported.contains(result), reported.count < 7 || result == "connected" else { return false }
        reported.insert(result)
        return true
    }
}

/// CoreBluetooth relaunches the app in the background and iOS suspends it again
/// within seconds, before Dart has started and asked for the saved pendant.
/// Tracks which restored pendants still wait for Dart so the manager can hold
/// one background task across that gap.
///
/// A pendant Dart misses within the limit is owed a wake: iOS reports no Bluetooth
/// state to a background launch it did not start for Bluetooth, so a connect request
/// left with the OS is the only thing that brings the app back before the user does.
struct OmiHeadlessAdoptionHold {
    /// Shorter than the background-task allowance, so the hold ends itself.
    static let limit: TimeInterval = 25
    private(set) var waiting: Set<String> = []
    private var wakes: [String: (attempt: Int, at: TimeInterval)] = [:]

    /// Each wake costs one connection and up to `limit` of runtime: 1, 2, 4, 8, then 15 minutes.
    static func wakeDelay(attempt: Int) -> TimeInterval {
        min(900, 60 * pow(2, Double(min(max(attempt - 1, 0), 4))))
    }

    func owesWake(_ uuid: String) -> Bool { wakes[uuid] != nil }

    /// Seconds until the owed wake may connect; nil when none is owed or Dart still has time.
    func wakeRemaining(_ uuid: String, now: TimeInterval) -> TimeInterval? {
        guard !waiting.contains(uuid), let wake = wakes[uuid] else { return nil }
        return max(0, wake.at - now)
    }

    /// True when the first pendant starts waiting: take the task.
    mutating func wait(_ uuid: String) -> Bool {
        waiting.insert(uuid).inserted && waiting.count == 1
    }

    /// True when Dart manages the last waiting pendant: release the task.
    mutating func adopted(_ uuid: String) -> Bool {
        wakes.removeValue(forKey: uuid)
        return waiting.remove(uuid) != nil && waiting.isEmpty
    }

    /// The pendants Dart never managed within the limit; non-empty means release the task.
    mutating func expire(now: TimeInterval) -> Set<String> {
        defer { waiting.removeAll() }
        for uuid in waiting {
            let attempt = (wakes[uuid]?.attempt ?? 0) + 1
            wakes[uuid] = (attempt, now + Self.wakeDelay(attempt: attempt))
        }
        return waiting
    }
}

/// Native reconnect intent must be available before the Flutter engine starts.
/// Capture authorization and recovery budgets deliberately do not enter this policy.
struct OmiSavedReconnectIntent {
    private static let savedKey = "ble_saved_reconnect_targets"
    private static let blockedKey = "ble_manual_reconnect_blocks"
    private(set) var saved: Set<String>
    private(set) var blocked: Set<String>
    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        saved = Set(defaults.stringArray(forKey: Self.savedKey) ?? [])
        blocked = Set(defaults.stringArray(forKey: Self.blockedKey) ?? [])
    }

    mutating func configure(_ uuid: String, enabled: Bool) {
        if enabled { saved.insert(uuid) } else { saved.remove(uuid) }
        try? SafeDefaults.store(.array(saved.sorted().map { .string($0) }), forKey: Self.savedKey, in: defaults)
    }

    mutating func suppress(_ uuid: String) {
        blocked.insert(uuid)
        // Persist the block first: termination between writes cannot resurrect intent.
        try? SafeDefaults.store(.array(blocked.sorted().map { .string($0) }), forKey: Self.blockedKey, in: defaults)
        configure(uuid, enabled: false)
    }

    mutating func resume(_ uuid: String) {
        blocked.remove(uuid)
        try? SafeDefaults.store(.array(blocked.sorted().map { .string($0) }), forKey: Self.blockedKey, in: defaults)
    }

    /// Account deletion: no saved target or manual block outlives the account that set it. Saved
    /// targets go first, so a termination between writes cannot leave one armed and unblocked.
    /// Returns the targets that were saved.
    @discardableResult
    mutating func clearAll() -> Set<String> {
        let cleared = saved
        saved.removeAll()
        try? SafeDefaults.store(.array([]), forKey: Self.savedKey, in: defaults)
        blocked.removeAll()
        try? SafeDefaults.store(.array([]), forKey: Self.blockedKey, in: defaults)
        return cleared
    }

    /// A transport can be released by capture recovery. Only a prior explicit
    /// intent disarm turns that release into durable user suppression.
    mutating func releaseTransport(_ uuid: String) -> Bool {
        let keepReconnect = saved.contains(uuid) && !blocked.contains(uuid)
        if !keepReconnect { suppress(uuid) }
        return keepReconnect
    }

    /// Process teardown is not a user disconnect. Keep saved OS requests eligible
    /// for CoreBluetooth restoration; only unsaved/blocked owners are retired.
    func terminationTargets(_ known: Set<String>) -> Set<String> {
        known.subtracting(saved.subtracting(blocked))
    }

    enum Action { case waitForAdapter, suppressed, scan, connect, keepPending, connected }
    func action(_ uuid: String, poweredOn: Bool, state: CBPeripheralState?) -> Action {
        guard saved.contains(uuid), !blocked.contains(uuid) else { return .suppressed }
        guard poweredOn else { return .waitForAdapter }
        guard let state else { return .scan }
        switch state {
        case .connected: return .connected
        case .connecting, .disconnecting: return .keepPending
        case .disconnected: return .connect
        @unknown default: return .keepPending
        }
    }
}
