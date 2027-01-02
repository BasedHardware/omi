import Foundation

@main
struct DeviceHealthStoreTest {
    static func main() {
        let suite = "device-health-tests-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let first = OmiDeviceHealthStore(defaults: defaults)
        precondition(!first.enabled && first.epoch == 0)
        first.setPolicy(enabled: true, epoch: 7, retire: true)
        precondition(first.enabled && first.epoch == 7)
        let reloaded = OmiDeviceHealthStore(defaults: defaults)
        precondition(reloaded.enabled && reloaded.epoch == 7)
        precondition(!first.connectedBefore("device"))
        first.recordConnected("device")
        precondition(OmiDeviceHealthStore(defaults: defaults).connectedBefore("device"))
        first.start("device", at: 1000)
        precondition(first.openSince("device") == nil)
        let restarted = OmiDeviceHealthStore(defaults: defaults)
        precondition(restarted.openSince("device") == 1000)
        restarted.start("device", at: 12000)
        precondition(restarted.openSince("device") == 1000)
        let revisionBeforeEnd = restarted.outageRevision
        defaults.removeObject(forKey: "ble_audio_outage_device")
        precondition(restarted.openSince("device") == nil)
        restarted.end("device", at: 15000)
        precondition(restarted.outageRevision != revisionBeforeEnd)
        restarted.recordDisconnect("device", at: 15000)
        precondition(OmiDeviceHealthStore(defaults: defaults).reconnectEvent("device") == 15000)
        // Audio outage accounting may retain a different, older start.
        defaults.set(Int64(1000), forKey: "ble_audio_outage_device")
        precondition(restarted.reconnectEvent("device") == 15000)
        precondition(OmiBleReconnectDiagnostics.eventType(["timestamp": Int64(1000), "lostAudioResolvedAt": Int64(17000)]) == "audio_recovered")
        precondition(OmiBleReconnectDiagnostics.eventType(["reasonCode": 8, "lostAudioResolvedAt": Int64(17000)]) == "disconnect")
        var reconnect = OmiBleReconnectDiagnostics()
        reconnect.recordEvent(timestampMs: restarted.reconnectEvent("device")!, eventType: "disconnect", isManual: false)
        let rows: [[String: Any]] = [["timestamp": Int64(15000), "timeToReconnectMs": Int64(0)]]
        let backfilled = reconnect.backfilledHistory(rows, nowMs: 17000, hadConnection: restarted.connectedBefore("device"),
            timestampOf: OmiBleReconnectDiagnostics.eventTimestamp, resolvedAtOf: { _ in nil },
            onLookupMiss: { _ in preconditionFailure("event timestamp must match its row") },
            withDuration: { row, duration in var result = row; result["timeToReconnectMs"] = duration; return result })
        precondition(backfilled?.first?["timeToReconnectMs"] as? Int64 == 2000)
        restarted.recordConnected("device")
        precondition(restarted.reconnectEvent("device") == nil)
        precondition(defaults.object(forKey: "ble_session_device") == nil)
        precondition(restarted.openSince("device") == 1000)
        defaults.set([["ts": 1]], forKey: "battery_history_device")
        defaults.set([["timestamp": 1]], forKey: "ble_diagnostics_disconnect_history_device")
        restarted.setPolicy(enabled: false, epoch: 8, retire: true)
        precondition(!restarted.enabled && restarted.epoch == 8)
        precondition(defaults.object(forKey: "battery_history_device") == nil)
        precondition(defaults.object(forKey: "ble_diagnostics_disconnect_history_device") == nil)
        precondition(defaults.object(forKey: "ble_audio_outage_device") == nil)
        precondition(!restarted.connectedBefore("device"))
        precondition(restarted.reconnectEvent("device") == nil)
        restarted.start("device", at: 16000)
        restarted.end("device", at: 17000)
        precondition(defaults.object(forKey: "ble_session_device") == nil)
        precondition(defaults.object(forKey: "ble_audio_outage_device") == nil)
        checkConnectionOrdering(restarted, defaults)
        print("Device health store and reconnect ordering passed")
    }

    static func checkConnectionOrdering(_ store: OmiDeviceHealthStore, _ defaults: UserDefaults) {
        let queue = store.diagnosticsQueue
        let entered = DispatchSemaphore(value: 0)
        let release = DispatchSemaphore(value: 0)
        let retired = DispatchSemaphore(value: 0)
        let fresh = DispatchSemaphore(value: 0)
        queue.async {
            store.setPolicy(enabled: true, epoch: 9, retire: true)
            store.recordConnected("device")
            store.end("device", at: 1000)
            store.recordDisconnect("device", at: 15000)
        }
        store.enqueueConnection("device", at: 17000, knownInProcess: false) { previous, marker in
            dispatchPrecondition(condition: .onQueue(queue))
            precondition(!Thread.isMainThread && previous && marker == 15000)
            precondition(store.openSince("device") == 1000)
            entered.signal()
            precondition(release.wait(timeout: .now() + 5) == .success)
            // Retirement must not interleave between capture and consumption.
            precondition(store.epoch == 9 && store.reconnectEvent("device") == marker)
        }
        precondition(entered.wait(timeout: .now() + 5) == .success)
        queue.async {
            precondition(store.reconnectEvent("device") == nil)
            precondition(store.connectedBefore("device"))
            store.setPolicy(enabled: true, epoch: 10, retire: true)
            retired.signal()
        }
        // Submit while the prior connection is still paused. The old persisted
        // connected flag must not turn this identity's first link into a reconnect.
        store.enqueueConnection("device", at: 18000, knownInProcess: false) { previous, marker in
            precondition(store.epoch == 10 && !previous && marker == nil)
            precondition(store.openSince("device") == nil)
            fresh.signal()
        }
        precondition(retired.wait(timeout: .now()) == .timedOut)
        release.signal()
        precondition(fresh.wait(timeout: .now() + 5) == .success)
        queue.sync {
            precondition(defaults.integer(forKey: "ble_diagnostics_counters_since_device") == 18000)
            store.setPolicy(enabled: false, epoch: 11, retire: true)
        }
        store.enqueueConnection("device", at: 19000, knownInProcess: true) { _, _ in
            preconditionFailure("disabled callback must not backfill")
        }
        queue.sync {
            precondition(defaults.object(forKey: "ble_session_device") == nil)
            precondition(defaults.object(forKey: "ble_ever_connected_device") == nil)
        }
    }
}
