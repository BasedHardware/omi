import Foundation

/// Durable evidence for a connection whose process may die without a callback.
final class OmiDeviceHealthStore {
    private let defaults: UserDefaults
    let diagnosticsQueue = DispatchQueue(label: "com.omi.ble.diagnostics", qos: .utility)
    private let queueKey = DispatchSpecificKey<Bool>()
    private let stateLock = NSRecursiveLock()
    private var live = Set<String>()
    private var previouslyConnected = Set<String>()
    /// Bumps when the audio-outage keys may have changed. Packet accounting
    /// reads those keys from UserDefaults only after a bump.
    private var _outageRevision: Int = 0
    var outageRevision: Int { stateLock.lock(); defer { stateLock.unlock() }; return _outageRevision }
    /// The policy keys are read on every audio packet on the main queue, so
    /// they are cached here. Only `setPolicy` writes them; it refreshes the
    /// cache from what UserDefaults actually stored.
    private var _enabled = false
    private var _epoch: Int64 = 0
    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        diagnosticsQueue.setSpecific(key: queueKey, value: true)
        let storedKeys = defaults.dictionaryRepresentation().keys
        var candidates = Set<String>()
        for key in storedKeys {
            for prefix in ["ble_ever_connected_", "ble_session_", "ble_audio_outage_", "ble_diagnostics_reconnect_count_"] {
                if key.hasPrefix(prefix) { candidates.insert(String(key.dropFirst(prefix.count))) }
            }
        }
        previouslyConnected = Set(candidates.filter {
            defaults.bool(forKey: "ble_ever_connected_\($0)") ||
                defaults.object(forKey: "ble_session_\($0)") != nil ||
                defaults.object(forKey: "ble_audio_outage_\($0)") != nil ||
                defaults.integer(forKey: "ble_diagnostics_reconnect_count_\($0)") > 0
        })
        reloadPolicy()
    }

    /// Synchronous reads are reserved for APIs whose existing contract returns
    /// persisted data directly. Queue reentrancy keeps transactions deadlock-free.
    func withSerializedDiagnostics<T>(_ operation: () throws -> T) rethrows -> T {
        if DispatchQueue.getSpecific(key: queueKey) != nil { return try operation() }
        return try diagnosticsQueue.sync(execute: operation)
    }

    private func bumpOutageRevision() { _outageRevision &+= 1 }
    private func reloadPolicy() {
        _enabled = defaults.bool(forKey: "ble_health_enabled")
        _epoch = Int64(defaults.integer(forKey: "ble_health_epoch"))
    }
    var enabled: Bool { stateLock.lock(); defer { stateLock.unlock() }; return _enabled }
    var epoch: Int64 { stateLock.lock(); defer { stateLock.unlock() }; return _epoch }
    static var build: String {
        let info = Bundle.main.infoDictionary ?? [:]
        return "\(info["CFBundleShortVersionString"] as? String ?? "unknown")+\(info["CFBundleVersion"] as? String ?? "unknown")"
    }
    func setPolicy(enabled: Bool, epoch: Int64, retire: Bool) {
        stateLock.lock(); defer { stateLock.unlock() }
        bumpOutageRevision()
        defaults.set(false, forKey: "ble_health_enabled")
        _enabled = false
        if retire || self.epoch != epoch {
            for key in defaults.dictionaryRepresentation().keys where key.hasPrefix("ble_") || key.hasPrefix("battery_history_") {
                defaults.removeObject(forKey: key)
            }
            live.removeAll()
            previouslyConnected.removeAll()
        }
        try? SafeDefaults.store(.int64(epoch), forKey: "ble_health_epoch", in: defaults)
        try? SafeDefaults.store(.bool(enabled), forKey: "ble_health_enabled", in: defaults)
        defaults.synchronize()
        reloadPolicy()
    }
    // The reconnect event key is separate from the audio outage: the latter can
    // predate this disconnect after a process restart and owns audio accounting.
    func recordDisconnect(_ device: String, at: Int64) {
        stateLock.lock(); defer { stateLock.unlock() }
        guard enabled else { return }
        try? SafeDefaults.store(.int64(at), forKey: "ble_reconnect_event_\(device)", in: defaults)
    }
    func reconnectEvent(_ device: String) -> Int64? {
        stateLock.lock(); defer { stateLock.unlock() }
        guard enabled else { return nil }
        return defaults.object(forKey: "ble_reconnect_event_\(device)") as? Int64
    }
    func connectedBefore(_ device: String) -> Bool {
        stateLock.lock(); defer { stateLock.unlock() }
        return enabled && previouslyConnected.contains(device)
    }
    func recordConnected(_ device: String) {
        stateLock.lock(); defer { stateLock.unlock() }
        guard enabled else { return }
        try? SafeDefaults.store(.bool(true), forKey: "ble_ever_connected_\(device)", in: defaults)
        defaults.removeObject(forKey: "ble_reconnect_event_\(device)")
        previouslyConnected.insert(device)
    }
    func openSince(_ device: String) -> Int64? {
        stateLock.lock(); defer { stateLock.unlock() }
        guard enabled else { return nil }
        if defaults.object(forKey: "ble_audio_outage_epoch_\(device)") as? Int64 == epoch,
           let start = defaults.object(forKey: "ble_audio_outage_\(device)") as? Int64 { return start }
        guard !live.contains(device), let session = defaults.dictionary(forKey: "ble_session_\(device)"),
              session["identity_epoch"] as? Int64 == epoch else { return nil }
        return session["started_at"] as? Int64
    }
    func start(_ device: String, at: Int64) {
        stateLock.lock(); defer { stateLock.unlock() }
        guard enabled, !live.contains(device) else { return }
        bumpOutageRevision()
        if let old = openSince(device) {
            try? SafeDefaults.store(.int64(epoch), forKey: "ble_audio_outage_epoch_\(device)", in: defaults)
            try? SafeDefaults.store(.int64(old), forKey: "ble_audio_outage_\(device)", in: defaults)
        }
        try? SafeDefaults.store(.dictionary(["device": .string(device), "started_at": .int64(at), "app_build": .string(Self.build), "identity_epoch": .int64(epoch)]), forKey: "ble_session_\(device)", in: defaults)
        defaults.synchronize()
        live.insert(device)
        previouslyConnected.insert(device)
    }
    func end(_ device: String, at: Int64) {
        stateLock.lock(); defer { stateLock.unlock() }
        guard enabled else { return }
        bumpOutageRevision()
        let start = openSince(device) ?? at
        try? SafeDefaults.store(.int64(epoch), forKey: "ble_audio_outage_epoch_\(device)", in: defaults)
        try? SafeDefaults.store(.int64(start), forKey: "ble_audio_outage_\(device)", in: defaults)
        defaults.removeObject(forKey: "ble_session_\(device)")
        defaults.synchronize()
        live.remove(device)
        previouslyConnected.insert(device)
    }
}
