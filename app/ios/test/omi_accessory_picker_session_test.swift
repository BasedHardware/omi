import CoreBluetooth
import Foundation
import os

// Host harness for the accessory session's pick paths. The Ruby runner
// (omi_accessory_picker_policy_test.rb) inserts the production `pick`, `showPicker`,
// `finishOperation`, `diagnostics` and `errorCode` from OmiAccessorySetupPlugin.swift, and the
// production release/restore of the central from OmiBleManager.swift. Only AccessorySetupKit, the
// radio, the clock and the timers are stand-ins.

enum TestBluetooth {
    static var authorization = CBManagerAuthorization.allowedAlways
}

final class TestQueue {
    static let shared = TestQueue()
    var now: TimeInterval = 0
    private var work: [(at: TimeInterval, run: () -> Void)] = []

    func asyncAfter(deadline: TimeInterval, execute: @escaping () -> Void) {
        work.append((deadline, execute))
    }

    func advance(by seconds: TimeInterval) {
        now += seconds
        let due = work.filter { $0.at <= now }
        work.removeAll { $0.at <= now }
        due.forEach { $0.run() }
    }
}

final class TestCentral {
    weak var delegate: AnyObject?
    var scanning = true
    func stopScan() { scanning = false }
}

final class TestPeripheral {
    var state: CBPeripheralState
    weak var delegate: AnyObject?
    init(_ state: CBPeripheralState) { self.state = state }
}

/// The manager's state the release decision reads, with the production release and restore.
final class OmiBleManager {
    static let shared = OmiBleManager()
    var centralManager: TestCentral?
    var created = 0
    var peripherals: [String: TestPeripheral] = [:]
    var savedReconnect: Set<String> = []
    var headlessRetiringLinks: Set<String> = []
    var dartConnectionTargets: Set<String> = []
    var savedRetryTasks: [String: DispatchWorkItem] = [:]
    var endedScans: [String] = []
    var deferredConnects: [String] = []
    var isScanning = false
    var pendingScan: Int?
    var presenceProbe: Int?
    var savedScanTargets: Set<String> = []
    var diagnosticScanTargets: Set<String> = []
    var centralReleasedForPicker = false
    var pickerRestoreWaiters: [() -> Void] = []

    func appendLifecycleEvent(_ event: String) {}
    func endSavedScan(_ uuid: String, reason: String) {
        savedScanTargets.remove(uuid)
        diagnosticScanTargets.remove(uuid)
        endedScans.append(uuid)
    }

    func createCentralManager() {
        guard centralManager == nil else { return }
        centralManager = TestCentral()
        centralManager?.delegate = self
        created += 1
    }

    /// The recreated central's first state callback (`centralManagerDidUpdateState` ends with this).
    func centralReportedState() { finishPickerRestore() }

    // Production central release and restore are inserted here by the Ruby runner.
}

// AccessorySetupKit, which the host does not have.
// Leave the SDK domain symbol undefined to catch any new strong imports in the pick paths.
enum ASError {
    enum Code: Int { case userCancelled = 700 }
}

final class ASAccessory {
    enum State { case authorized, awaitingAuthorization }
    let bluetoothIdentifier: UUID?
    var state: State
    init(_ id: UUID, state: State = .authorized) {
        bluetoothIdentifier = id
        self.state = state
    }
}

final class ASDiscoveryDescriptor {
    enum Range { case `default`, immediate }
    var bluetoothRange = Range.default
}

struct ASPickerDisplayItem {
    let name: String

    init(name: String, productImage: Int, descriptor: ASDiscoveryDescriptor) {
        self.name = name
    }
}

final class ASPickerDisplaySettings {
    enum Options { case none, filterDiscoveryResults }
    enum Timeout { case short, long }
    var options = Options.none
    var discoveryTimeout = Timeout.short
}

final class TestAccessorySession {
    var accessories: [ASAccessory] = []
    var pickerDisplaySettings: ASPickerDisplaySettings?
    /// One entry per sheet the app asked for.
    var asks: [(Error?) -> Void] = []
    var offeredItems: [ASPickerDisplayItem] = []

    func showPicker(for items: [ASPickerDisplayItem], completionHandler: @escaping (Error?) -> Void) {
        offeredItems = items
        asks.append(completionHandler)
    }
}

enum OmiAccessoryCatalog {
    struct Entry {
        let name: String
        let asset: String
    }
    static let entries = [Entry(name: "Omi", asset: "omi"), Entry(name: "Limitless Pendant", asset: "limitless")]
    static func productImage(_ asset: String) -> Int { 0 }
}

enum OmiAccessorySession {
    static var traces: [String] = []
    static func trace(_ message: String) { traces.append(message) }
}

struct OmiSavedPeripheral {}

final class SessionHarness {
    static var now = Date(timeIntervalSince1970: 1_000_000)
    /// Blocks parked by `whenActive` (the 550 retry wait).
    static var waiting: [() -> Void] = []
    static let log = Logger(subsystem: "com.omi.accessorysetup.test", category: "picker")

    enum Operation {
        case migrating([OmiSavedPeripheral])
        case picking(([String: Any]) -> Void)
    }

    let session = TestAccessorySession()
    var supportsFiltering = true
    var active = true
    var invalidated = false
    var invalidationError: NSError?
    var sessionLaunch = "user_launch"
    var pickAppState = "unknown"
    var pickRetry: String?
    var pickGeneration = 0
    var pickCentral = OmiAccessoryPickerPolicy.Central.none
    var pickBluetooth = "unknown"
    var operation: Operation?
    var pickedAccessory: ASAccessory?
    var pickerError: Error?
    var pickerRequestedAt: Date?
    var discoveredForPick: [Int] = []
    var pickDiscovery = OmiAccessoryDiscoverySummary()

    static func appState() -> String { "active" }
    static func whenActive(timeout: TimeInterval, _ block: @escaping () -> Void) { waiting.append(block) }
    static func descriptor(for entry: OmiAccessoryCatalog.Entry) -> ASDiscoveryDescriptor { ASDiscoveryDescriptor() }
    static func describe(_ accessory: ASAccessory) -> [String: Any] {
        ["bluetoothId": accessory.bluetoothIdentifier?.uuidString ?? "", "name": "Omi"]
    }
    func describePick(_ accessory: ASAccessory, among finds: [Int]) -> [String: Any] { Self.describe(accessory) }
    func finishMigration(reason: String, error: Error? = nil) {}

    /// Apple's sheet went away (the session's dismiss event ends the pick this way).
    func sheetDismissed() { finishOperation(error: nil) }

    // Production session constants are inserted here by the Ruby runner.

    // Production pick paths are inserted here by the Ruby runner.
}

func refused(_ message: String) -> NSError {
    NSError(domain: "ASErrorDomain", code: 550, userInfo: [
        NSDebugDescriptionErrorKey: message, NSLocalizedFailureReasonErrorKey: message,
    ])
}

/// A fresh idle install whose old app-wide Bluetooth permission is answered: the central exists.
func freshState() -> (SessionHarness, OmiBleManager) {
    let manager = OmiBleManager.shared
    manager.centralManager = nil
    manager.centralReleasedForPicker = false
    manager.pickerRestoreWaiters = []
    manager.peripherals = [:]
    manager.savedReconnect = []
    manager.deferredConnects = []
    manager.dartConnectionTargets = []
    manager.savedScanTargets = []
    manager.endedScans = []
    manager.created = 0
    manager.createCentralManager()
    TestBluetooth.authorization = .allowedAlways
    SessionHarness.waiting = []
    return (SessionHarness(), manager)
}

/// omi#27486 review round 1: a pick that released the central is ended as stale by a second flow,
/// whose pick hands back a set-up device without a sheet. The central must be back before Dart
/// connects that device.
func testStalePickThenHandBackRestoresTheCentral() {
    let (core, manager) = freshState()
    let setUp = ASAccessory(UUID())
    core.session.accessories = [setUp]
    var first: [[String: Any]] = []
    var second: [[String: Any]] = []

    // The first flow already lists the set-up device, so it asks for the sheet; the idle central goes.
    core.pick(preferKnownExcluding: [setUp.bluetoothIdentifier!.uuidString]) { first.append($0) }
    precondition(core.session.asks.count == 1)
    precondition(manager.centralManager == nil, "the idle central is released for the sheet")
    // iOS refuses the first ask (app not active yet): the pick waits to ask once more.
    core.session.asks[0](refused("Application is not in foreground."))
    precondition(SessionHarness.waiting.count == 1 && first.isEmpty)

    // Past the takeover window a second flow asks. It does not skip the set-up device.
    SessionHarness.now += 1.6
    core.pick(preferKnownExcluding: []) { second.append($0) }
    precondition(first.count == 1 && first[0]["error"] as? String == "stale")
    precondition(core.session.asks.count == 1, "the set-up device is handed back without a sheet")
    precondition(manager.centralManager != nil, "the central is back after the hand-back")
    precondition(manager.created == 2)
    // Dart hears the device only once the new central reported its state.
    precondition(second.isEmpty)
    manager.centralReportedState()
    precondition(second.count == 1)
    precondition(second[0]["outcome"] as? String == "picked" && second[0]["known"] as? Bool == true)
    precondition(!manager.centralReleasedForPicker && manager.pickerRestoreWaiters.isEmpty)

    // The stale pick's parked retry and the restore's 2 s cap change nothing afterwards.
    SessionHarness.waiting.forEach { $0() }
    TestQueue.shared.advance(by: 3)
    precondition(core.session.asks.count == 1 && second.count == 1 && manager.created == 2)

    // The next pick starts clean: its own sheet, its own release, its own restore.
    var third: [[String: Any]] = []
    core.pick(preferKnownExcluding: [setUp.bluetoothIdentifier!.uuidString]) { third.append($0) }
    precondition(core.session.asks.count == 2 && manager.centralManager == nil)
    core.sheetDismissed()
    precondition(manager.centralManager != nil && third.isEmpty)
    manager.centralReportedState()
    precondition(third.count == 1 && third[0]["central"] as? String == "released")
}

/// A stale pick followed by a pick that shows its own sheet: the central stays released for that
/// sheet and comes back when it ends.
func testStalePickThenSheetKeepsTheCentralReleasedUntilItEnds() {
    let (core, manager) = freshState()
    var first: [[String: Any]] = []
    var second: [[String: Any]] = []
    core.pick(preferKnownExcluding: []) { first.append($0) }
    precondition(manager.centralManager == nil)
    SessionHarness.now += 1.6
    core.pick(preferKnownExcluding: []) { second.append($0) }
    precondition(first.count == 1 && first[0]["error"] as? String == "stale")
    precondition(core.session.asks.count == 2 && manager.centralManager == nil && manager.created == 1)
    core.sheetDismissed()
    precondition(manager.centralManager != nil && manager.created == 2 && second.isEmpty)
    manager.centralReportedState()
    precondition(second.count == 1 && second[0]["outcome"] as? String == "cancelled")
    precondition(second[0]["central"] as? String == "released")
    // The sheet closed without a find: its result says so, counts only (omi#27313).
    let empty = second[0]["discovery"] as? [String: Any]
    precondition(empty?["filtered"] as? Bool == true && empty?["found"] as? Int == 0 && empty?["rows"] as? Int == 0)
    precondition(first[0]["discovery"] == nil, "a pick another one ended reports no discovery")
}

func testSystemPickerOffersTheFullCatalog() {
    let (core, _) = freshState()
    core.supportsFiltering = false
    core.pick(preferKnownExcluding: []) { _ in }
    precondition(core.session.offeredItems.map(\.name) == OmiAccessoryCatalog.entries.map(\.name))
    precondition(core.session.pickerDisplaySettings == nil)
}

/// What the sheet's discovery found goes with the pick's result and does not leak into the next pick.
func testDiscoveryCountsGoWithTheResult() {
    let (core, manager) = freshState()
    var results: [[String: Any]] = []
    core.pick(preferKnownExcluding: []) { results.append($0) }
    core.pickDiscovery.record(entryKey: "limitless_name", kind: "name", limitlessService: false)
    core.pickDiscovery.rows = 1
    core.sheetDismissed()
    manager.centralReportedState()
    let discovery = results[0]["discovery"] as? [String: Any]
    precondition(discovery?["found"] as? Int == 1 && discovery?["rows"] as? Int == 1)
    precondition((discovery?["byKind"] as? [String: Int]) == ["name": 1])
    precondition((discovery?["byEntry"] as? [String: Int]) == ["limitless_name": 1])
    precondition(discovery?["limitlessAdNoService"] as? Int == 1 && discovery?["limitlessAdService"] as? Int == 0)
    precondition(OmiAccessorySession.traces.contains { $0.hasPrefix("pick_discovery filtered=true found=1 rows=1") })
    precondition(core.pickDiscovery.found == 0, "the next pick starts with no finds")
}

/// A second tap inside the takeover window shares the first tap's sheet and its released central.
func testSupersededPickSharesTheSheet() {
    let (core, manager) = freshState()
    var first: [[String: Any]] = []
    var second: [[String: Any]] = []
    core.pick(preferKnownExcluding: []) { first.append($0) }
    SessionHarness.now += 0.5
    core.pick(preferKnownExcluding: []) { second.append($0) }
    precondition(first.count == 1 && first[0]["error"] as? String == "superseded")
    precondition(core.session.asks.count == 1 && manager.centralManager == nil)
    core.sheetDismissed()
    manager.centralReportedState()
    precondition(second.count == 1 && manager.centralManager != nil && manager.created == 2)
    precondition(second[0]["central"] as? String == "released")
}

/// Refused twice: the result names the refusal and the central is back before Dart hears it.
func testRefusedTwiceRestoresTheCentral() {
    let (core, manager) = freshState()
    var results: [[String: Any]] = []
    core.pick(preferKnownExcluding: []) { results.append($0) }
    core.session.asks[0](refused("Application is not in foreground."))
    precondition(SessionHarness.waiting.count == 1 && manager.centralManager == nil)
    SessionHarness.waiting.removeFirst()()
    precondition(core.session.asks.count == 2)
    core.session.asks[1](refused("CBManagers active with global permissions"))
    precondition(manager.centralManager != nil && results.isEmpty)
    // No state callback: the 2 s cap delivers the result.
    TestQueue.shared.advance(by: 2)
    precondition(results.count == 1 && results[0]["outcome"] as? String == "unavailable")
    precondition(results[0]["refusal"] as? String == "central_alive" && results[0]["retry"] as? String == "failed")
    precondition(results[0]["discovery"] == nil, "a sheet iOS refused found nothing to report")
}

func testCancellationAfterRetryRestoresTheCentral() {
    let (core, manager) = freshState()
    var results: [[String: Any]] = []
    core.pick(preferKnownExcluding: []) { results.append($0) }
    core.session.asks[0](refused("Application is not in foreground."))
    SessionHarness.waiting.removeFirst()()
    core.session.asks[1](NSError(domain: "ASErrorDomain", code: 700))
    manager.centralReportedState()
    precondition(results.count == 1 && results[0]["outcome"] as? String == "cancelled")
    precondition(manager.centralManager != nil && SessionHarness.waiting.isEmpty)
}

/// A central a device uses is not released, and a hand-back then answers at once.
func testBusyCentralIsLeftAlone() {
    let (core, manager) = freshState()
    manager.peripherals = ["pendant": TestPeripheral(.connected)]
    let setUp = ASAccessory(UUID())
    core.session.accessories = [setUp]
    var results: [[String: Any]] = []
    core.pick(preferKnownExcluding: []) { results.append($0) }
    precondition(results.count == 1 && results[0]["known"] as? Bool == true)
    precondition(manager.centralManager != nil && manager.created == 1)
    core.pick(preferKnownExcluding: [setUp.bluetoothIdentifier!.uuidString]) { results.append($0) }
    precondition(core.session.asks.count == 1 && manager.centralManager != nil && manager.created == 1)
    core.sheetDismissed()
    precondition(results.count == 2 && results[1]["central"] as? String == "busy")
}

/// SCA-6563: an install that still has a pre-picker pendant saved, not connected (away, or forgotten in
/// this run), gets the sheet. Its reconnect pauses for the pick and resumes on the new central.
func testSavedPendantWaitingToReconnectReleasesTheCentral() {
    let (core, manager) = freshState()
    let old = manager.centralManager!
    let waiting = TestPeripheral(.connecting)
    let forgotten = TestPeripheral(.disconnected)
    manager.savedReconnect = ["saved"]
    manager.dartConnectionTargets = ["saved"]
    manager.savedScanTargets = ["saved"]
    manager.peripherals = ["saved": waiting, "forgotten": forgotten]
    waiting.delegate = manager
    var results: [[String: Any]] = []
    core.pick(preferKnownExcluding: nil) { results.append($0) }
    precondition(core.session.asks.count == 1, "the sheet was not asked for")
    precondition(manager.centralManager == nil && manager.centralReleasedForPicker, "the central was kept")
    precondition(!old.scanning && manager.endedScans == ["saved"], "the saved scan did not pause")
    precondition(manager.peripherals.isEmpty && waiting.delegate == nil, "the old central's peripherals stayed")
    precondition(manager.deferredConnects == ["saved"], "the pending Dart connect is not replayed")
    core.sheetDismissed()
    precondition(manager.centralManager != nil && manager.centralManager !== old && manager.created == 2)
    manager.centralReportedState()
    precondition(results.count == 1 && results[0]["central"] as? String == "released")
}

@main
struct OmiAccessoryPickerSessionTest {
    static func main() {
        testStalePickThenHandBackRestoresTheCentral()
        testStalePickThenSheetKeepsTheCentralReleasedUntilItEnds()
        testSupersededPickSharesTheSheet()
        testSystemPickerOffersTheFullCatalog()
        testDiscoveryCountsGoWithTheResult()
        testRefusedTwiceRestoresTheCentral()
        testCancellationAfterRetryRestoresTheCentral()
        testBusyCentralIsLeftAlone()
        testSavedPendantWaitingToReconnectReleasesTheCentral()
    }
}
