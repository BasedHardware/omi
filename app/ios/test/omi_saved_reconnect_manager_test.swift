// Compiled by omi_ble_connection_policy_test.rb with production manager methods.
// Fake radio and scheduler make suspension, scan coalescing and cooldown deterministic.
import CoreBluetooth
import Foundation

final class TestPeripheral {
    let identifier = UUID()
    var name: String? = "Omi"
    var state: CBPeripheralState = .disconnected
    weak var delegate: ManagerHarness?
}
final class TestCentral {
    weak var delegate: ManagerHarness?
    var state: CBManagerState = .poweredOn
    var connects = 0
    var disconnects = 0
    var scanning = false
    /// The services of the running or last scan; nil asked for every advertisement.
    var scanServices: [CBUUID]? = []
    var startDelays: [Double] = []
    func connect(_ peripheral: TestPeripheral, options: [String: Any]?) {
        connects += 1
        startDelays.append((options?[CBConnectPeripheralOptionStartDelayKey] as? NSNumber)?.doubleValue ?? 0)
    }
    func cancelPeripheralConnection(_ peripheral: TestPeripheral) {
        disconnects += 1
    }
    func retrievePeripherals(withIdentifiers: [UUID]) -> [TestPeripheral] { [] }
    func stopScan() { scanning = false }
    func scanForPeripherals(withServices: [CBUUID]?, options: [String: Any]) {
        scanning = true
        scanServices = withServices
    }
    func retrieveConnectedPeripherals(withServices: [CBUUID]) -> [TestPeripheral] { [] }
}
final class TestWorkItem {
    let body: () -> Void
    var cancelled = false
    init(block: @escaping () -> Void) { body = block }
    func cancel() { cancelled = true }
    func perform() { if !cancelled { body() } }
}
final class TestQueue {
    var now: TimeInterval = 100
    var tasks: [(TimeInterval, TestWorkItem)] = []
    func asyncAfter(deadline: TimeInterval, execute: TestWorkItem) { tasks.append((deadline, execute)) }
    func asyncAfter(deadline: TimeInterval, execute: @escaping () -> Void) {
        asyncAfter(deadline: deadline, execute: TestWorkItem(block: execute))
    }
    func advance(_ seconds: TimeInterval) {
        let end = now + seconds
        while let next = tasks.enumerated().filter({ $0.element.0 <= end }).min(by: { $0.element.0 < $1.element.0 }) {
            tasks.remove(at: next.offset)
            now = next.element.0
            next.element.1.perform()
        }
        now = end
    }
}
struct BlePeripheral {
    let uuid: String
    let name: String
    let rssi: Int64
    let serviceUuids: [String]
}
enum OmiBleDiscoveryNaming {
    static func discoveredName(advertisedLocalName: String?, cachedName: String?, advertisementData: [String: Any]) -> String {
        cachedName ?? ""
    }
}
struct TestDeliveryError: Error { let code = "test" }
final class TestFlutterApi {
    var disconnectReasons: [String?] = []
    var deliveries: [String] = []
    func onBluetoothStateChanged(state: String, completion: (Bool) -> Void) { completion(true) }
    func onStateRestored(peripheralUuids: [String], completion: (Bool) -> Void) { completion(true) }
    var discovered: [String] = []
    func onPeripheralDiscovered(peripheral: BlePeripheral, completion: (Bool) -> Void) {
        discovered.append(peripheral.uuid)
        completion(true)
    }
    func onPeripheralDisconnected(peripheralUuid: String, error: String?, completion: (Result<Void, TestDeliveryError>) -> Void) {
        disconnectReasons.append(error)
        deliveries.append("disconnect")
        completion(.success(()))
    }
}
final class OmiCaptureReconnect {
    enum Stage { case reconnecting, finished }
    var stage: Stage = .reconnecting
    var disconnected = false
    static func acceptsDownCallback(currentOwner: Bool, connected: Bool) -> Bool { currentOwner && !connected }
    func finish(_ success: Bool) { stage = .finished }
    func settleResume(_ settled: Bool) {}
    func didDisconnect(pairingLost: Bool) { disconnected = true; stage = .finished }
}
final class TestCaptureSession {
    func disconnected(recovering: Bool) {}
    func reconnectTransaction(connected: () -> Bool, connect: @escaping () -> Void,
                              reportLink: @escaping (Bool) -> Void, completion: @escaping (Bool) -> Void) -> OmiCaptureReconnect {
        OmiCaptureReconnect()
    }
}
final class TestStorageProgress { func isActive(_ uuid: String, now: TimeInterval) -> Bool { false } }
struct CaptureAdmissionPolicy {
    var muted = false
    static func load(from: UserDefaults) -> Self { Self() }
}
enum OmiBatchAudioWriter {
    static let shared = TestWriter()
    final class TestWriter { func stop(_ reason: String) {} }
}
final class LimitlessFlashDrainEngine {
    static let shared = LimitlessFlashDrainEngine()
    func onDeviceDisconnected(_ uuid: String) {}
    // Production flash admission is inserted here by the Ruby runner.
}
/// What the accessory picker stored about each pendant.
enum OmiAccessoryMigrationStore {
    struct Entry { let deviceType: String }
    static var types: [String: String] = [:]
    static func classification(for id: String) -> Entry? { types[id].map { Entry(deviceType: $0) } }
}
enum OmiBluetoothLaunchDiagnostics { static func record(_ event: String) {} }
struct TestApplication {
    enum State { case active, background }
    enum Task { case invalid, held }
    static let shared = TestApplication()
    static var began = 0
    static var ended = 0
    static var expirationHandler: (() -> Void)?
    static var state = State.background
    var applicationState: State { Self.state }
    func beginBackgroundTask(withName: String, expirationHandler: @escaping () -> Void) -> Task {
        Self.began += 1
        Self.expirationHandler = expirationHandler
        return .held
    }
    func endBackgroundTask(_ task: Task) { Self.ended += 1 }
}
final class ManagerHarness {
    let queue = TestQueue()
    let testCentral = TestCentral()
    // Production holds an optional central (created after the accessory session activates, released
    // and recreated around Apple's accessory picker).
    lazy var centralManager: TestCentral? = testCentral
    var bluetoothAuthorization = CBManagerAuthorization.notDetermined
    var centralReleasedForPicker = false
    var pickerRestoreWaiters: [() -> Void] = []
    func createCentralManager() {
        guard centralManager == nil else { return }
        let central = TestCentral()
        central.state = .unknown
        centralManager = central
    }
    var flutterApi: TestFlutterApi? = TestFlutterApi()
    lazy var audioBatches = OmiBleAudioBatches<TestPeripheral>(
        schedule: { [queue] delay, flush in
            let task = TestWorkItem(block: flush)
            queue.asyncAfter(deadline: queue.now + delay, execute: task)
            return { task.cancel() }
        }, send: { [weak self] _, _, _ in self?.flutterApi?.deliveries.append("audio") }
    )
    var dartConnectionTargets: Set<String> = []
    var deferredConnects: [String] = []
    var deferredConnectCalls: [String] = []
    // Stand-in for the manager's connect: the policy under test only queues and replays deferred connects.
    func connectPeripheral(uuid: String) { deferredConnectCalls.append(uuid) }
    var headlessRetiringLinks: Set<String> = []
    var adoptionHold = OmiHeadlessAdoptionHold()
    var adoptionHoldTask = TestApplication.Task.invalid
    var adoptionHoldTimeout: TestWorkItem?
    var reconnectDefaults: UserDefaults { UserDefaults(suiteName: defaultsSuite)! }
    var pendingScan: (timeout: Int, serviceUuids: [String])?
    var reconnectIntent: OmiSavedReconnectIntent
    var savedReconnect: Set<String> { reconnectIntent.saved }
    var peripherals: [String: TestPeripheral] = [:]
    var manuallyDisconnected: Set<String> = []
    var everConnected: Set<String> = []
    lazy var healthStore = OmiDeviceHealthStore(defaults: UserDefaults(suiteName: defaultsSuite)!)
    var pairingRecoveryInFlight: Set<String> = []
    var pairingLostBlocked: Set<String> = []
    var captureReconnects: [String: OmiCaptureReconnect] = [:]
    var captureSessions: [String: TestCaptureSession] = [:]
    let captureStorageProgress = TestStorageProgress()
    var connectionStartTimes: [String: Int64] = [:]
    var connectPendingSince: [String: Int64] = [:]
    var savedScanTargets: Set<String> = []
    var savedScanTasks: [String: TestWorkItem] = [:]
    var pausedSavedScanTargets: Set<String> = []
    var scanObservations: [String: Int] = [:]
    var diagnosticScanTargets: Set<String> = []
    var diagnosticScanTasks: [String: TestWorkItem] = [:]
    var diagnosticScanStarted: Set<String> = []
    static let reconnectServices = ["19B10000-E8F2-537E-4F6C-D104768A1214"]
    var knownPendantScanIsUnfiltered = false
    var savedRetryAttempts: [String: Int] = [:]
    var unsettledDrops: [String: Int] = [:]
    var savedRetryTasks: [String: TestWorkItem] = [:]
    var savedSetupRetryAfter: [String: TimeInterval] = [:]
    var savedConnectRetryAfter: [String: TimeInterval] = [:]
    var savedOutageStarted: [String: Date] = [:]
    var failedReadyRequests: Set<String> = []
    var readyRequests: Set<String> = []
    var discoveryRetries: [String: Int] = [:]
    var discoveryStartedAt: [String: TimeInterval] = [:]
    var isScanning = false
    // A Connect-page presence probe (OmiBleManager.probePresence) holds the scan; none runs here.
    var presenceProbe: (ids: Set<String>, seen: [String: Int])?
    var presenceProbeWaiters: [([String: Int]) -> Void] = []
    let defaultsSuite = "manager-reconnect-" + UUID().uuidString
    init() {
        reconnectIntent = OmiSavedReconnectIntent(defaults: UserDefaults(suiteName: defaultsSuite)!)
    }
    deinit { UserDefaults.standard.removePersistentDomain(forName: defaultsSuite) }
    func setCaptureAuthorized(uuid: String, authorized: Bool) {}
    func shouldAutoReconnect(uuid: String, pairingLost: Bool) -> Bool { !manuallyDisconnected.contains(uuid) && !pairingLost }
    func logBle(uuid: String, event: String, detail: String) {}
    func reportSavedReconnect(_ uuid: String, result: String) {}
    func finishReadyRequest(uuid: String) { readyRequests.remove(uuid) }
    func peripheralUuidString(_ peripheral: TestPeripheral) -> String { peripheral.identifier.uuidString }
    func fullUuidString(_ uuid: CBUUID) -> String { uuid.uuidString }
    func cleanupPeripheral(_ uuid: String) {
        audioBatches.end(uuid)
        headlessRetiringLinks.remove(uuid)
        failedReadyRequests.remove(uuid)
    }
    func markPairingLost(uuid: String) { manuallyDisconnected.insert(uuid) }
    func persistDisconnectEvent(uuid: String, reason: String, reasonCode: Int, isManual: Bool, eventType: String) {}
    func incrementFailToConnectCount(uuid: String) {}
    static func bleReasonString(from: Error?) -> String { "test" }
    func getBluetoothState() -> String { "on" }
    func appendLifecycleEvent(_ event: String) {}
    func markBackgroundTelemetryStart() {}
    func beginPowerPolicies(for peripheral: TestPeripheral, uuid: String) {
        audioBatches.begin(uuid, link: peripheral)
    }
    func startScan(timeout: Int, serviceUuids: [String]) {}
    func completedBleServices(for peripheral: TestPeripheral) -> [Int]? { nil }
    func completeDeviceReady(_ peripheral: TestPeripheral, uuid: String, bleServices: [Int], source: String) {}
    func discoverServices(for peripheral: TestPeripheral, uuid: String) {}
    func captureSession(_ uuid: String) -> TestCaptureSession { TestCaptureSession() }
    var beeLinks: Set<String> = []
    func isBeeLink(_ uuid: String) -> Bool { beeLinks.contains(uuid) }
    func markBeeLink(_ uuid: String, services: [CBUUID]) {
        if OmiBeeLinkPolicy.isBee(services: services) { beeLinks.insert(uuid) }
    }
    // Production methods are inserted here by the Ruby runner.
}

@main struct SavedReconnectManagerTests {
    static func fixture() -> (ManagerHarness, TestPeripheral, String) {
        let manager = ManagerHarness()
        let peripheral = TestPeripheral()
        let uuid = peripheral.identifier.uuidString
        manager.peripherals[uuid] = peripheral
        manager.dartConnectionTargets.insert(uuid)
        manager.reconnectIntent.configure(uuid, enabled: true)
        return (manager, peripheral, uuid)
    }
    /// A Bee (Bee service advertised, never a name) reconnects 2 s after a drop and never backs off
    /// exponentially; any other saved pendant keeps the shared policy.
    static func testBeeLinks() {
        let beeAdvert: [String: Any] = [CBAdvertisementDataServiceUUIDsKey: [CBUUID(string: "D5C4")]]
        do {
            let (manager, peripheral, uuid) = fixture()
            peripheral.name = "Bee"
            manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: beeAdvert, rssi: -50)
            precondition(manager.isBeeLink(uuid), "16-bit Bee advertisement not recognized")
            precondition(manager.testCentral.startDelays.last == 0, "a Bee scan result must connect at once")
            peripheral.state = .disconnected
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
            precondition(manager.testCentral.startDelays.last == OmiBeeLinkPolicy.reconnectDelay, "Bee drop must wait 2 s")
            for _ in 1...5 {
                manager.centralManager(manager.testCentral, didFailToConnect: peripheral, error: nil)
                precondition(manager.testCentral.startDelays.last == OmiBeeLinkPolicy.reconnectDelay, "Bee must not back off")
            }
        }
        do {
            // A failed setup's longer cooldown still holds for a Bee; the 2 s pause never shortens it.
            let (manager, peripheral, uuid) = fixture()
            manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: beeAdvert, rssi: -50)
            precondition(manager.isBeeLink(uuid), "16-bit Bee advertisement not recognized")
            manager.savedSetupRetryAfter[uuid] = manager.queue.now + 30
            peripheral.state = .disconnected
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
            precondition(manager.testCentral.startDelays.last == 30, "Bee reconnect skipped the setup cooldown")
            manager.centralManager(manager.testCentral, didFailToConnect: peripheral, error: nil)
            precondition(manager.testCentral.startDelays.last == 30, "Bee retry skipped the setup cooldown")
        }
        do {
            // Name alone never makes a Bee; an Omi service always wins.
            let (manager, peripheral, uuid) = fixture()
            peripheral.name = "Omi BEEF"
            let omiAdvert: [String: Any] = [CBAdvertisementDataServiceUUIDsKey: [
                CBUUID(string: "19B10000-E8F2-537E-4F6C-D104768A1214"), CBUUID(string: "D5C4")]]
            manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: omiAdvert, rssi: -50)
            manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: [:], rssi: -50)
            precondition(!manager.isBeeLink(uuid), "an Omi device was taken for a Bee")
            peripheral.state = .disconnected
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
            precondition(manager.testCentral.startDelays.last == 0, "non-Bee drop delay changed")
            for failure in 1...3 {
                manager.centralManager(manager.testCentral, didFailToConnect: peripheral, error: nil)
                precondition(manager.testCentral.startDelays.last == OmiBleConnectionPolicy.savedRetryDelay(attempt: failure),
                             "non-Bee backoff changed")
            }
        }
    }
    /// A pendant at the edge of range becomes ready and drops again. The first drop reconnects at
    /// once; the next ones wait longer each time, and finding it in a scan does not skip the wait.
    static func testDroppingLinkBacksOff() {
        func drop(_ manager: ManagerHarness, _ peripheral: TestPeripheral, after seconds: Int64) -> Double {
            manager.connectionStartTimes[peripheral.identifier.uuidString] =
                CheckedIntegerConversion.epochMs() - seconds * 1000
            // What becoming ready clears (notifyFlutterDeviceReady).
            manager.savedRetryAttempts[peripheral.identifier.uuidString] = 0
            manager.savedSetupRetryAfter.removeValue(forKey: peripheral.identifier.uuidString)
            manager.savedConnectRetryAfter.removeValue(forKey: peripheral.identifier.uuidString)
            peripheral.state = .disconnected
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
            return manager.testCentral.startDelays.last ?? -1
        }
        let (manager, peripheral, _) = fixture()
        precondition([2, 2, 2, 2, 2, 2, 2].map { drop(manager, peripheral, after: $0) } == [0, 1, 2, 4, 8, 16, 30])
        manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: [:], rssi: -90)
        precondition(manager.testCentral.startDelays.last == 30, "a scan result skipped the pause")
        precondition(drop(manager, peripheral, after: 11) == 0, "a link that settled must reconnect at once")
        precondition(drop(manager, peripheral, after: 2) == 0 && drop(manager, peripheral, after: 2) == 1)

        let (beeManager, bee, beeUuid) = fixture()
        beeManager.beeLinks.insert(beeUuid)
        for _ in 1...4 {
            precondition(drop(beeManager, bee, after: 2) == OmiBeeLinkPolicy.reconnectDelay, "Bee keeps its flat pause")
        }
    }
    /// Some Limitless Pendants advertise the name "Pendant" and company 0xFFFF without a service, so a
    /// service filter never returns them.
    static func testLimitlessWithoutServiceIsFound() {
        let filter = ManagerHarness.reconnectServices.map { CBUUID(string: $0) }
        defer {
            TestApplication.state = .background
            OmiAccessoryMigrationStore.types = [:]
        }
        func cacheMiss(type: String, state: TestApplication.State) -> (ManagerHarness, TestPeripheral, String) {
            let (manager, pendant, uuid) = fixture()
            manager.peripherals = [:]
            OmiAccessoryMigrationStore.types = [uuid: type]
            TestApplication.state = state
            manager.reconcileSavedReconnect(uuid, source: "cache_miss")
            precondition(manager.testCentral.scanning && manager.testCentral.connects == 0)
            return (manager, pendant, uuid)
        }
        do {
            let (manager, pendant, uuid) = cacheMiss(type: "limitless", state: .active)
            precondition(manager.testCentral.scanServices == nil, "the scan still asked for a service")
            // A stranger's device is not kept, connected or shown.
            let stranger = TestPeripheral()
            manager.centralManager(manager.testCentral, didDiscover: stranger, advertisementData: [:], rssi: -40)
            precondition(manager.peripherals.isEmpty && stranger.delegate == nil)
            precondition(manager.flutterApi?.discovered == [])
            manager.centralManager(manager.testCentral, didDiscover: pendant, advertisementData: [:], rssi: -60)
            precondition(manager.testCentral.connects == 1 && manager.peripherals[uuid] === pendant)
            precondition(manager.testCentral.scanServices == filter, "the wide scan outlived its target")
        }
        do {
            // Five seconds a minute, as before.
            let (manager, _, _) = cacheMiss(type: "limitless", state: .active)
            manager.queue.advance(OmiBleConnectionPolicy.savedScanWindow)
            precondition(!manager.testCentral.scanning)
            // The next window starts in the background, where iOS answers only a filtered scan.
            TestApplication.state = .background
            manager.queue.advance(OmiBleConnectionPolicy.savedScanRest)
            precondition(manager.testCentral.scanning && manager.testCentral.scanServices == filter)
        }
        for (type, state) in [("limitless", TestApplication.State.background), ("omi", .active)] {
            let (manager, _, _) = cacheMiss(type: type, state: state)
            precondition(manager.testCentral.scanServices == filter, "\(type) lost its service filter")
        }
        do {
            // The Connect page asks which pendants are near.
            let manager = ManagerHarness()
            let pendant = TestPeripheral(), omi = TestPeripheral()
            OmiAccessoryMigrationStore.types = [pendant.identifier.uuidString: "limitless", omi.identifier.uuidString: "omi"]
            TestApplication.state = .active
            var omiNear: [String: Int]?, limitlessNear: [String: Int]?
            manager.probePresence(ids: [omi.identifier.uuidString], duration: 4) { omiNear = $0 }
            precondition(manager.testCentral.scanServices == filter)
            manager.probePresence(ids: [pendant.identifier.uuidString], duration: 4) { limitlessNear = $0 }
            precondition(manager.testCentral.scanServices == nil)
            manager.centralManager(manager.testCentral, didDiscover: pendant, advertisementData: [:], rssi: -55)
            manager.queue.advance(4)
            precondition(limitlessNear == [pendant.identifier.uuidString: -55] && omiNear == [:])
            precondition(!manager.testCentral.scanning)
        }
    }
    /// Apple's accessory picker refuses to open over a live central while the app-wide Bluetooth
    /// permission from before the picker is answered (omi#27486). The central steps aside for the
    /// sheet only when nothing uses it, and is back before the pick result is delivered.
    static func testAccessoryPickerCentral() {
        // A saved pendant waiting to reconnect (away, or a pre-picker pendant) no longer keeps the
        // central (SCA-6563): its scan and pending connect pause for the sheet, and the new central's
        // first powered-on state reconnects it, so a cancelled sheet resumes the reconnect.
        do {
            let (manager, peripheral, uuid) = fixture()
            manager.bluetoothAuthorization = .allowedAlways
            let central = manager.testCentral
            central.delegate = manager
            manager.centralManagerDidUpdateState(central)
            precondition(central.connects > 0, "the saved pendant was not asked to reconnect")
            peripheral.state = .connecting
            peripheral.delegate = manager
            manager.savedScanTargets.insert(uuid)
            central.scanning = true
            precondition(manager.releaseCentralForPicker() == .released)
            precondition(manager.centralManager == nil && central.delegate == nil && manager.centralReleasedForPicker)
            precondition(!central.scanning && manager.savedScanTargets.isEmpty, "the saved scan did not pause")
            precondition(manager.peripherals.isEmpty && peripheral.delegate == nil, "old peripherals kept")
            precondition(manager.savedReconnect.contains(uuid), "the saved intent must survive the pick")
            var delivered = 0
            manager.restoreCentralAfterPicker { delivered += 1 }
            guard let restored = manager.centralManager else { preconditionFailure("the central was not recreated") }
            precondition(restored !== central && delivered == 0)
            restored.state = .poweredOn
            manager.centralManagerDidUpdateState(restored)
            precondition(delivered == 1)
            // The test radio retrieves nothing, so the saved pendant goes back to its cache-miss scan.
            precondition(manager.savedScanTargets.contains(uuid) && restored.scanning,
                         "the saved reconnect did not resume on the new central")
        }
        // A connected pendant keeps it too, saved or not.
        do {
            let (manager, peripheral, uuid) = fixture()
            manager.bluetoothAuthorization = .allowedAlways
            manager.reconnectIntent.configure(uuid, enabled: false)
            peripheral.state = .connected
            precondition(manager.releaseCentralForPicker() == .busy)
            precondition(manager.centralManager === manager.testCentral && manager.testCentral.disconnects == 0)
        }
        // So does a scan, a queued scan, a Connect-page presence probe or a connect waiting for the central.
        for use in 0..<4 {
            let manager = ManagerHarness()
            manager.bluetoothAuthorization = .allowedAlways
            switch use {
            case 0: manager.isScanning = true
            case 1: manager.pendingScan = (timeout: 5, serviceUuids: [])
            case 2: manager.presenceProbe = (ids: ["A"], seen: [:])
            default: manager.deferredConnects = [UUID().uuidString]
            }
            precondition(manager.releaseCentralForPicker() == .busy, "use \(use) did not keep the central")
            precondition(manager.centralManager === manager.testCentral)
        }
        // The permission was never answered (every install since the picker): nothing changes.
        do {
            let manager = ManagerHarness()
            precondition(manager.releaseCentralForPicker() == .kept)
            precondition(manager.centralManager === manager.testCentral && !manager.centralReleasedForPicker)
        }
        // Answered, and nothing uses the central: it is released for the sheet, a second ask in the
        // same pick finds it released, and the result waits for the new central's first state.
        for authorization in [CBManagerAuthorization.allowedAlways, .denied] {
            let manager = ManagerHarness()
            manager.bluetoothAuthorization = authorization
            let old = manager.testCentral
            old.delegate = manager
            precondition(manager.releaseCentralForPicker() == .released)
            precondition(manager.centralManager == nil && old.delegate == nil && manager.centralReleasedForPicker)
            precondition(manager.releaseCentralForPicker() == .released)
            // A connect Dart asks for meanwhile waits for the central, as before a migration.
            let picked = UUID().uuidString
            manager.dartConnectionTargets.insert(picked)
            manager.deferredConnects.append(picked)
            var delivered = 0
            manager.restoreCentralAfterPicker { delivered += 1 }
            guard let restored = manager.centralManager else { preconditionFailure("the central was not recreated") }
            precondition(restored !== old && !manager.centralReleasedForPicker)
            precondition(delivered == 0, "the pick result must wait for the new central")
            restored.state = .poweredOn
            manager.centralManagerDidUpdateState(restored)
            precondition(delivered == 1)
            precondition(manager.deferredConnectCalls == [picked], "the deferred connect was not replayed")
            manager.queue.advance(3)
            manager.centralManagerDidUpdateState(restored)
            precondition(delivered == 1, "the pick result was delivered twice")
        }
        // A central that never reports still lets the result through, after two seconds.
        do {
            let manager = ManagerHarness()
            manager.bluetoothAuthorization = .allowedAlways
            precondition(manager.releaseCentralForPicker() == .released)
            var delivered = 0
            manager.restoreCentralAfterPicker { delivered += 1 }
            manager.queue.advance(1.9)
            precondition(delivered == 0)
            manager.queue.advance(0.2)
            precondition(delivered == 1)
        }
        // No central yet (the accessory session is still migrating): nothing to release or restore.
        do {
            let manager = ManagerHarness()
            manager.bluetoothAuthorization = .allowedAlways
            manager.centralManager = nil
            precondition(manager.releaseCentralForPicker() == .none)
            var delivered = 0
            manager.restoreCentralAfterPicker { delivered += 1 }
            precondition(delivered == 1 && manager.centralManager == nil)
        }
    }
    static func testColdRelaunchCustody() {
        let (manager, peripheral, uuid) = fixture()
        let defaults = manager.reconnectDefaults
        let batchKey = "flutter.batchModeEnabled"
        let configKey = "flutter.nativeBleStreamConfig"
        manager.dartConnectionTargets.removeAll()
        manager.flutterApi = nil
        let central = manager.testCentral
        manager.centralManagerDidUpdateState(central)
        precondition(central.connects == 0 && !central.scanning, "legacy target connected on headless adapter-on")

        let restoration = [CBCentralManagerRestoredStatePeripheralsKey: [peripheral]]
        for state: CBPeripheralState in [.connecting, .connected] {
            peripheral.state = state
            central.state = .unknown
            let cancelled = central.disconnects
            manager.centralManager(central, willRestoreState: restoration)
            precondition(central.disconnects == cancelled, "cancellation must wait for the adapter")
            central.state = .poweredOn
            manager.centralManagerDidUpdateState(central)
            precondition(central.disconnects == cancelled + 1, "legacy connection survived headless restoration")
            peripheral.state = .disconnected
            manager.centralManager(central, didDisconnectPeripheral: peripheral, error: nil)
            precondition(central.connects == 0, "headless restoration reissued a legacy connection")
        }

        defaults.set(true, forKey: batchKey)
        func configureFlash(target: String, characteristic: String) {
            let route = [
                "deviceType": "limitless", "deviceId": target,
                "serviceUuid": "632de001-604c-446b-a80f-7963e950f3fb",
                "characteristicUuid": characteristic,
            ]
            defaults.set(String(decoding: try! JSONSerialization.data(withJSONObject: route), as: UTF8.self), forKey: configKey)
        }
        let rx = "632de003-604c-446b-a80f-7963e950f3fb"
        configureFlash(target: UUID().uuidString, characteristic: rx)
        manager.centralManagerDidUpdateState(central)
        configureFlash(target: uuid, characteristic: "wrong")
        manager.centralManagerDidUpdateState(central)
        precondition(central.connects == 0, "unverified batch route authorized a headless connect")

        peripheral.name = "Limitless"
        configureFlash(target: uuid.lowercased(), characteristic: rx)
        peripheral.state = .connected
        manager.centralManager(central, willRestoreState: restoration)
        precondition(central.disconnects == 3 && central.connects == 0, "an inherited link could still be in live mode")
        peripheral.state = .disconnected
        manager.centralManager(central, didDisconnectPeripheral: peripheral, error: nil)
        precondition(central.connects == 1, "native flash drain could not reconnect headlessly")

        defaults.removeObject(forKey: batchKey)
        manager.dartConnectionTargets.insert(uuid)
        manager.centralManagerDidUpdateState(central)
        precondition(central.connects == 2, "Dart ownership did not release the cold launch fence")
    }

    /// iOS suspends a background relaunch within seconds. The pendant's link is
    /// already retired for SD custody, so only Dart can resume recording: the
    /// process must stay awake until Dart manages the pendant, or the limit.
    static func testHeadlessRelaunchHoldsRuntimeUntilDartAdopts() {
        func relaunch(managedByDart: Bool) -> (ManagerHarness, String) {
            let (manager, peripheral, uuid) = fixture()
            if !managedByDart { manager.dartConnectionTargets.removeAll() }
            peripheral.state = .connected
            TestApplication.began = 0
            TestApplication.ended = 0
            manager.centralManager(manager.testCentral, willRestoreState: [CBCentralManagerRestoredStatePeripheralsKey: [peripheral]])
            return (manager, uuid)
        }

        let (manager, uuid) = relaunch(managedByDart: false)
        precondition(manager.testCentral.disconnects == 1, "a headless relaunch kept a link nobody records from")
        precondition(TestApplication.began == 1 && TestApplication.ended == 0,
                     "a headless relaunch can be suspended before Dart takes the pendant")
        manager.endAdoptionHold(adopted: UUID().uuidString)
        precondition(TestApplication.ended == 0, "another device released the pendant's hold")
        manager.endAdoptionHold(adopted: uuid)
        precondition(TestApplication.ended == 1, "the hold outlived Dart managing the pendant")
        manager.queue.advance(OmiHeadlessAdoptionHold.limit)
        precondition(TestApplication.ended == 1, "the limit released a finished hold again")

        let (idle, _) = relaunch(managedByDart: false)
        idle.queue.advance(OmiHeadlessAdoptionHold.limit - 1)
        precondition(TestApplication.ended == 0, "the hold ended before its limit")
        idle.queue.advance(1)
        precondition(TestApplication.began == 1 && TestApplication.ended == 1, "the hold has no limit when Dart never starts")

        // iOS can call time first; its handler must release the task, once.
        let (expiring, _) = relaunch(managedByDart: false)
        TestApplication.expirationHandler?()
        precondition(TestApplication.ended == 1, "the iOS expiration handler left the task held")
        expiring.queue.advance(OmiHeadlessAdoptionHold.limit)
        precondition(TestApplication.ended == 1, "the limit released an expired hold again")

        let (managed, _) = relaunch(managedByDart: true)
        precondition(managed.testCentral.disconnects == 0 && TestApplication.began == 0,
                     "a pendant Dart already manages needs no hold")
    }

    /// On 2026-12-21 a hold expired with nothing pending. iOS reports no Bluetooth state to later
    /// background launches it did not start for Bluetooth, so nothing reconnected for nine hours.
    static func testMissedAdoptionLeavesAWakeWithTheOS() {
        func missedRelaunch(saved: Bool = true) -> (ManagerHarness, TestPeripheral, String) {
            let (manager, peripheral, uuid) = fixture()
            manager.dartConnectionTargets.removeAll()
            if !saved { manager.reconnectIntent.configure(uuid, enabled: false) }
            TestApplication.began = 0
            TestApplication.ended = 0
            peripheral.state = .connected
            manager.centralManager(manager.testCentral, willRestoreState: [CBCentralManagerRestoredStatePeripheralsKey: [peripheral]])
            peripheral.state = .disconnected
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
            precondition(manager.testCentral.connects == 0, "a wake was armed while Dart still had time")
            return (manager, peripheral, uuid)
        }
        // What didConnect does for a link nobody may read (its wiring is checked by the Ruby runner).
        func wakeConnects(_ manager: ManagerHarness, _ peripheral: TestPeripheral, _ uuid: String) {
            peripheral.state = .connected
            manager.cancelConnectionWithoutCapture(peripheral, uuid: uuid)
            precondition(manager.adoptionHold.owesWake(uuid))
            manager.holdUntilDartAdopts(uuid)
            peripheral.state = .disconnected
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
        }

        // Every miss leaves one delayed request, further apart each time, for as long as Dart is missing.
        let (manager, peripheral, uuid) = missedRelaunch()
        let central = manager.testCentral
        for (index, delay) in [60.0, 120, 240, 480, 900, 900].enumerated() {
            if index > 0 { wakeConnects(manager, peripheral, uuid) }
            precondition(TestApplication.began == index + 1, "a wake gave Dart no runtime")
            precondition(central.connects == index, "a wake was armed while Dart still had time")
            manager.queue.advance(OmiHeadlessAdoptionHold.limit)
            precondition(TestApplication.ended == index + 1)
            precondition(central.connects == index + 1 && central.startDelays.last == delay, "no wake was left with the OS")
        }
        // Dart takes over: the delayed request is retired and Dart's own is not delayed.
        peripheral.state = .connecting
        let cancelled = central.disconnects
        manager.dartConnectionTargets.insert(uuid)
        manager.endAdoptionHold(adopted: uuid)
        precondition(central.disconnects == cancelled + 1 && !manager.adoptionHold.owesWake(uuid))
        manager.issueConnect(peripheral, uuid: uuid, source: "manage_device")
        precondition(central.startDelays.last == 0, "Dart inherited the wake's delay")

        // The adapter was off when the hold ended, or a wake's connect failed: the wake is still owed.
        do {
            let (manager, peripheral, _) = missedRelaunch()
            let central = manager.testCentral
            central.state = .poweredOff
            manager.queue.advance(OmiHeadlessAdoptionHold.limit)
            precondition(central.connects == 0)
            central.state = .poweredOn
            manager.queue.now += 20
            manager.centralManagerDidUpdateState(central)
            precondition(central.connects == 1 && central.startDelays.last == 40, "adapter-on dropped the wake")
            let armed = central.connects
            manager.centralManager(central, didFailToConnect: peripheral, error: nil)
            precondition(central.connects > armed, "a failed wake left nothing with the OS")
        }

        // A timer frozen with its adopted hold must not cut the next hold short.
        do {
            let (manager, _, uuid) = missedRelaunch()
            manager.queue.advance(OmiHeadlessAdoptionHold.limit - 1)
            manager.endAdoptionHold(adopted: uuid)
            manager.holdUntilDartAdopts(uuid)
            manager.queue.advance(2)
            precondition(TestApplication.ended == 1, "a stale timer ended a new hold")
        }

        // Nothing is armed for a pendant that is no longer saved, or that the user disconnected.
        for manual in [false, true] {
            let (manager, _, uuid) = missedRelaunch(saved: manual)
            if manual { manager.manuallyDisconnected.insert(uuid) }
            manager.queue.advance(OmiHeadlessAdoptionHold.limit)
            manager.centralManagerDidUpdateState(manager.testCentral)
            precondition(manager.testCentral.connects == 0, "a wake was armed against the user's choice")
        }
    }

    static func main() {
        testColdRelaunchCustody()
        testHeadlessRelaunchHoldsRuntimeUntilDartAdopts()
        testMissedAdoptionLeavesAWakeWithTheOS()
        let restored = ManagerHarness()
        restored.healthStore.setPolicy(enabled: true, epoch: 1, retire: true)
        restored.healthStore.recordConnected("restored")
        precondition(restored.everConnected.isEmpty)
        precondition(restored.hasEverConnected("restored"))

        // A terminal service-discovery failure must retire an OS-connected but
        // unusable saved link, then leave the reconnect delay with CoreBluetooth.
        do {
            let (manager, peripheral, uuid) = fixture()
            peripheral.state = .connected
            manager.readyRequests.insert(uuid)
            manager.beginPowerPolicies(for: peripheral, uuid: uuid)
            manager.audioBatches.append(uuid, link: peripheral,
                                        stream: .init(service: "service", characteristic: "audio"), value: Data([1]))
            manager.reportDiscoveryFailure(peripheral: peripheral, uuid: uuid, reason: "timeout")
            precondition(manager.flutterApi?.deliveries == ["audio", "disconnect"], "discovery failure overtook trailing audio")
            precondition(manager.testCentral.disconnects == 1, "unusable connected link was left in place")
            precondition(peripheral.state == .connected, "CoreBluetooth state should change on its callback")
            let retryAt = manager.savedSetupRetryAfter[uuid]!
            precondition(retryAt - manager.queue.now == OmiBleConnectionPolicy.savedRetryDelay(attempt: 1), "setup retry cooldown missing")

            // The platform disconnect callback owns the delayed reconnect. This
            // works after suspension because issueConnect sets the OS delay.
            peripheral.state = .disconnected
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
            precondition(manager.testCentral.connects == 1, "saved link was not reissued")
            precondition(manager.testCentral.startDelays[0] == OmiBleConnectionPolicy.savedRetryDelay(attempt: 1), "OS retry delay missing")
        }
        // Real manager callback forwards stable capture policy, with manual
        // intent taking precedence over a concurrent platform error.
        for manual in [false, true] {
            let (manager, peripheral, uuid) = fixture()
            if manual { manager.manuallyDisconnected.insert(uuid) }
            manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral,
                error: NSError(domain: "synthetic", code: 8,
                               userInfo: [NSLocalizedDescriptionKey: "localized timeout prose"]))
            precondition(manager.flutterApi!.disconnectReasons.last! == (manual ? "manual" : "test"))
        }
        // Each capture down path must submit an OS request before ANY timer runs.
        for failToConnect in [false, true] {
            let (manager, peripheral, uuid) = fixture()
            manager.captureReconnects[uuid] = OmiCaptureReconnect()
            if failToConnect {
                manager.centralManager(manager.testCentral, didFailToConnect: peripheral, error: nil)
            } else {
                manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
            }
            precondition(manager.testCentral.connects == 1, "capture down callback stranded on timer")
            precondition(manager.savedRetryAttempts[uuid, default: 0] == (failToConnect ? 1 : 0), "capture retry attempt counter changed")
        }
        // Repeated real failures before the watchdog fires still leave a request.
        do {
            let (manager, peripheral, uuid) = fixture()
            for failure in 1...3 {
                manager.captureReconnects[uuid] = OmiCaptureReconnect()
                manager.centralManager(manager.testCentral, didFailToConnect: peripheral, error: nil)
                precondition(manager.testCentral.connects == failure, "connect request count mismatch at failure \(failure)")
                precondition(manager.savedRetryAttempts[uuid] == failure, "retry attempt mismatch at failure \(failure)")
                precondition(manager.testCentral.startDelays.last == OmiBleConnectionPolicy.savedRetryDelay(attempt: failure), "retry delay mismatch at failure \(failure)")
            }
            manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: [:], rssi: -50)
            precondition(manager.testCentral.startDelays.last == 0, "discovery must skip radio backoff")
        }
        // Capture timeout after the down callback hands ownership back immediately.
        do {
            let (manager, peripheral, uuid) = fixture()
            peripheral.state = .connected
            manager.recoverCaptureConnection(uuid: uuid) { _ in }
            let recovery = manager.captureReconnects[uuid]!
            recovery.disconnected = true
            peripheral.state = .disconnected
            manager.queue.advance(OmiCaptureHealth.Policy.reconnectTimeout)
            precondition(manager.testCentral.connects == 1, "capture timeout owes pending OS request")
            precondition(manager.savedRetryAttempts[uuid, default: 0] == 0)
        }
        // Discovery while backoff exists is the one notification with duplicates off.
        do {
            let (manager, peripheral, uuid) = fixture()
            manager.scheduleSavedRetry(peripheral, uuid: uuid)
            let retry = manager.savedRetryTasks[uuid]!
            manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: [:], rssi: -50)
            precondition(retry.cancelled)
            precondition(manager.savedRetryTasks[uuid] == nil)
            precondition(manager.testCentral.connects == 2)
            manager.queue.advance(120)
            precondition(manager.testCentral.connects == 2, "cancelled retry fired")
            precondition(manager.savedRetryAttempts[uuid, default: 0] == 0, "connects are not failures")
        }
        // Actual GATT failures escalate 1, 2, 4 ... 60 seconds. The OS owns
        // the delay even with all app timers held; release/scan cannot bypass it.
        do {
            let (manager, peripheral, uuid) = fixture()
            for failure in 1...10 {
                peripheral.state = .connected
                manager.reportDiscoveryFailure(peripheral: peripheral, uuid: uuid, reason: "timeout")
                let delay = OmiBleConnectionPolicy.savedRetryDelay(attempt: failure)
                let count = manager.testCentral.connects
                manager.disconnectPeripheral(uuid: uuid) // Non-user Dart release after terminal GATT failure.
                precondition(manager.savedReconnect.contains(uuid))
                precondition(manager.testCentral.connects == count)
                peripheral.state = .disconnected
                manager.centralManager(manager.testCentral, didDisconnectPeripheral: peripheral, error: nil)
                precondition(manager.testCentral.connects == count + 1, "OS must own delayed setup retry")
                precondition(manager.testCentral.startDelays.last == delay, "OS did not own setup cooldown")
                manager.queue.now += delay / 2 // Timers deliberately remain suspended.
                manager.issueConnect(peripheral, uuid: uuid, source: "transport_release")
                precondition(manager.testCentral.startDelays.last == delay / 2)
                manager.scheduleSavedRetry(peripheral, uuid: uuid)
                let retry = manager.savedRetryTasks[uuid]!
                manager.centralManager(manager.testCentral, didDiscover: peripheral, advertisementData: [:], rssi: -50)
                precondition(retry.cancelled)
                precondition(manager.savedRetryTasks[uuid] == nil)
                precondition(manager.testCentral.startDelays.last == delay / 2)
                precondition(manager.savedRetryAttempts[uuid] == failure)
                precondition(delay <= 60)
                manager.queue.now += delay / 2
                manager.issueConnect(peripheral, uuid: uuid, source: "foreground")
                precondition(manager.testCentral.startDelays.last == 0)
                manager.failedReadyRequests.remove(uuid)
            }
        }
        // No cached record: filtered windows stop after 5s and resume after 55s.
        do {
            let (manager, _, uuid) = fixture()
            manager.peripherals.removeAll()
            manager.reconcileSavedReconnect(uuid, source: "cold_start")
            precondition(manager.testCentral.scanning)
            manager.queue.advance(5)
            precondition(!manager.testCentral.scanning)
            manager.reconcileSavedReconnect(uuid, source: "foreground")
            precondition(!manager.testCentral.scanning, "reconciliation bypassed rest")
            manager.queue.advance(54)
            precondition(!manager.testCentral.scanning)
            manager.queue.advance(1)
            precondition(manager.testCentral.scanning)
            manager.endSavedScan(uuid, reason: "disabled")
            manager.queue.advance(120)
            precondition(!manager.testCentral.scanning, "retired scan resurrected")
        }
        testBeeLinks()
        testDroppingLinkBacksOff()
        testLimitlessWithoutServiceIsFound()
        testAccessoryPickerCentral()
        print("saved reconnect manager paths passed")
    }
}
