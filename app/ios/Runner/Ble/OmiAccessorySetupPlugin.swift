import CoreBluetooth
import Flutter
import UIKit

#if canImport(AccessorySetupKit)
import AccessorySetupKit
#endif

/// The BLE devices Apple's accessory picker offers, one entry per discovery descriptor.
///
/// Mirrored by `AccessoryCatalog` in `lib/services/devices/accessory_setup.dart` (Dart maps a picked
/// accessory's descriptor back to its `DeviceType`); `test/services/devices/accessory_setup_test.dart`
/// checks the two tables and both Info plists stay in step. Every service UUID and company id used
/// here must be declared in `NSAccessorySetupBluetoothServices` / `NSAccessorySetupBluetoothCompanyIdentifiers`
/// or AccessorySetupKit crashes the app when the picker opens.
enum OmiAccessoryCatalog {
    struct Entry {
        /// `DeviceType.name` on the Dart side.
        let deviceType: String
        let name: String
        let asset: String
        let serviceUuid: String?
        let companyId: UInt16?
        let manufacturerData: [UInt8]?
    }

    static let entries: [Entry] = [
        // Omi pendant (CV1, DevKit, Neo) and OmiGlass; Dart tells Glass apart after connecting.
        Entry(deviceType: "omi", name: "Omi", asset: "assets/images/omi-without-rope.webp",
              serviceUuid: "19B10000-E8F2-537E-4F6C-D104768A1214", companyId: nil, manufacturerData: nil),
        Entry(deviceType: "limitless", name: "Limitless Pendant", asset: "assets/images/limitless.png",
              serviceUuid: "632DE001-604C-446B-A80F-7963E950F3FB", companyId: nil, manufacturerData: nil),
        Entry(deviceType: "plaud", name: "PLAUD", asset: "assets/images/plaud_note_pin.webp",
              serviceUuid: "00001910-0000-1000-8000-00805F9B34FB", companyId: nil, manufacturerData: nil),
        // NotePin S advertises no name or service, only PLAUD's manufacturer data (`OmiBleDiscoveryNaming`).
        Entry(deviceType: "plaud", name: "PLAUD NotePin", asset: "assets/images/plaud_note_pin.webp",
              serviceUuid: nil, companyId: 0x005D, manufacturerData: [0x04, 0x56, 0xCF, 0x00]),
        Entry(deviceType: "bee", name: "Bee", asset: "assets/images/bee_device.webp",
              serviceUuid: "03D5D5C4-A86C-11EE-9D89-8F2089A49E7E", companyId: nil, manufacturerData: nil),
        Entry(deviceType: "fieldy", name: "Fieldy", asset: "assets/images/fieldy.webp",
              serviceUuid: "4FAFC201-1FB5-459E-8FCC-C5C9C331914B", companyId: nil, manufacturerData: nil),
        Entry(deviceType: "friendPendant", name: "Friend", asset: "assets/images/friend-pendant.webp",
              serviceUuid: "1A3FD0E7-B1F3-AC9E-2E49-B647B2C4F8DA", companyId: nil, manufacturerData: nil),
    ]

    #if canImport(AccessorySetupKit)
    /// The entry whose descriptor found [descriptor]: by service UUID, else by company.
    @available(iOS 18.0, *)
    static func entry(matching descriptor: ASDiscoveryDescriptor) -> Entry? {
        if let service = descriptor.bluetoothServiceUUID {
            return entries.first { $0.serviceUuid.map { CBUUID(string: $0) } == service }
        }
        let company = descriptor.bluetoothCompanyIdentifier.rawValue
        guard company != 0 else { return nil }
        return entries.first { $0.companyId == company }
    }
    #endif

    /// Migration needs one descriptor for a saved device type; OmiGlass is saved as `openglass`.
    static func entry(forDeviceType type: String) -> Entry? {
        let wanted = type == "openglass" ? "omi" : type
        return entries.first { $0.deviceType == wanted }
    }

    static func productImage(_ asset: String) -> UIImage {
        let key = FlutterDartProject.lookupKey(forAsset: asset)
        if let path = Bundle.main.path(forResource: key, ofType: nil), let image = UIImage(contentsOfFile: path) {
            return image
        }
        return UIImage(systemName: "circle.circle.fill") ?? UIImage()
    }
}

/// A saved BLE device read from the Flutter preferences (`flutter.btDevice` / `flutter.btDevices`)
/// and the native saved-reconnect targets, so migration can run before Dart starts.
struct OmiSavedPeripheral: Equatable {
    let id: String
    let deviceType: String
    let name: String
}

enum OmiAccessoryMigrationStore {
    private static let knownKey = "omi_ask_known_peripherals"
    private static let attemptsKey = "omi_ask_migration_attempts"
    static let maxAttempts = 3

    /// Peripherals AccessorySetupKit already holds for this app (picked or migrated). Persisted so
    /// later launches create the central at once instead of waiting for session activation.
    static var known: Set<String> {
        Set((UserDefaults.standard.stringArray(forKey: knownKey) ?? []).map { $0.uppercased() })
    }

    static func setKnown(_ ids: Set<String>) {
        try? SafeDefaults.store(.array(ids.sorted().map { .string($0) }), forKey: knownKey, in: UserDefaults.standard)
    }

    static var attempts: Int { UserDefaults.standard.integer(forKey: attemptsKey) }

    static func setAttempts(_ value: Int) {
        try? SafeDefaults.store(.int(value), forKey: attemptsKey, in: UserDefaults.standard)
    }

    /// Saved BLE devices with a catalog descriptor, deduplicated by identifier.
    static func savedPeripherals(defaults: UserDefaults = .standard) -> [OmiSavedPeripheral] {
        var encoded: [String] = []
        if let current = defaults.string(forKey: "flutter.btDevice") { encoded.append(current) }
        encoded.append(contentsOf: defaults.stringArray(forKey: "flutter.btDevices") ?? [])
        var result: [OmiSavedPeripheral] = []
        var seen: Set<String> = []
        for json in encoded {
            guard let data = json.data(using: .utf8),
                  let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let rawId = object["id"] as? String, UUID(uuidString: rawId) != nil
            else { continue }
            let type = (object["type"] as? String) ?? "omi"
            guard OmiAccessoryCatalog.entry(forDeviceType: type) != nil else { continue }
            if let locator = object["locator"] as? [String: Any], let kind = locator["kind"] as? String,
               kind != "bluetooth" { continue }
            let id = rawId.uppercased()
            guard seen.insert(id).inserted else { continue }
            result.append(OmiSavedPeripheral(id: id, deviceType: type, name: (object["name"] as? String) ?? ""))
        }
        // A native saved-reconnect target Dart has not re-saved yet is an Omi-family pendant at worst;
        // migration only needs a descriptor the picker can show.
        for rawId in OmiSavedReconnectIntent().saved {
            let id = rawId.uppercased()
            guard UUID(uuidString: id) != nil, seen.insert(id).inserted else { continue }
            result.append(OmiSavedPeripheral(id: id, deviceType: "omi", name: ""))
        }
        return result
    }
}

/// The app's one long-lived `ASAccessorySession` (iOS 18+ builds that declare AccessorySetupKit).
///
/// AccessorySetupKit and CoreBluetooth's own permission are mutually exclusive: on iOS 18+ the picker
/// is the only way to authorize a device, and Apple requires the session to be active, and any
/// migration of previously paired devices finished, before a `CBCentralManager` exists. So
/// `OmiBleManager` creates its central through [whenCentralAllowed]:
/// - no AccessorySetupKit (iOS < 18, or the plist keys missing): at once, as before;
/// - every saved device already known to the session: at once, right after `activate`;
/// - otherwise: after activation, and after the one-time migration sheet when there is something to
///   migrate (shown only while the app is active; a background launch waits for the foreground).
final class OmiAccessorySession: NSObject {
    static let shared = OmiAccessorySession()

    static var isSupported: Bool {
        #if canImport(AccessorySetupKit)
        if #available(iOS 18.0, *) {
            let supports = Bundle.main.object(forInfoDictionaryKey: "NSAccessorySetupKitSupports") as? [String] ?? []
            return supports.contains("Bluetooth")
        }
        #endif
        return false
    }

    /// Events for Dart (`com.omi/accessory_setup` `onEvent`).
    var eventSink: (([String: Any]) -> Void)?

    private var activated = false
    private var centralAllowed = false
    private var centralWaiters: [() -> Void] = []
    /// `OmiAccessorySessionCore` on iOS 18+; untyped so this class loads on older systems.
    private var core: AnyObject?

    private override init() { super.init() }

    /// Idempotent; called first thing in `didFinishLaunching` and again by `OmiBleManager`.
    func activate() {
        guard !activated else { return }
        activated = true
        #if canImport(AccessorySetupKit)
        if #available(iOS 18.0, *), Self.isSupported {
            let core = OmiAccessorySessionCore(owner: self)
            self.core = core
            core.activate()
            return
        }
        #endif
        allowCentral(reason: "ask_unsupported")
    }

    /// Runs [block] once the central may exist (synchronously when it already may).
    func whenCentralAllowed(_ block: @escaping () -> Void) {
        activate()
        if centralAllowed {
            block()
        } else {
            centralWaiters.append(block)
        }
    }

    var isCentralAllowed: Bool { centralAllowed }

    fileprivate func allowCentral(reason: String) {
        guard !centralAllowed else { return }
        centralAllowed = true
        NSLog("[OmiAccessorySetup] central allowed: \(reason)")
        let waiters = centralWaiters
        centralWaiters.removeAll()
        waiters.forEach { $0() }
    }

    fileprivate func emit(_ event: [String: Any]) {
        eventSink?(event)
    }

    // MARK: Dart operations

    func status() -> [String: Any] {
        #if canImport(AccessorySetupKit)
        if #available(iOS 18.0, *), let core = core as? OmiAccessorySessionCore {
            return core.status()
        }
        #endif
        return ["supported": false, "active": false, "accessories": [] as [Any]]
    }

    func pick(
        preferKnownExcluding exclude: [String]?,
        nearestTemplate: String?,
        completion: @escaping ([String: Any]) -> Void
    ) {
        #if canImport(AccessorySetupKit)
        if #available(iOS 18.0, *), let core = core as? OmiAccessorySessionCore {
            core.pick(preferKnownExcluding: exclude, nearestTemplate: nearestTemplate, completion: completion)
            return
        }
        #endif
        completion(["outcome": "unavailable"])
    }

    func remove(bluetoothId: String, completion: @escaping ([String: Any]) -> Void) {
        #if canImport(AccessorySetupKit)
        if #available(iOS 18.0, *), let core = core as? OmiAccessorySessionCore {
            core.remove(bluetoothId: bluetoothId, completion: completion)
            return
        }
        #endif
        completion(["removed": false, "found": false])
    }
}

#if canImport(AccessorySetupKit)
@available(iOS 18.0, *)
private final class OmiAccessorySessionCore {
    private weak var owner: OmiAccessorySession?
    private let session = ASAccessorySession()
    private var active = false
    private var invalidated = false

    private enum Operation {
        case migrating([OmiSavedPeripheral])
        case picking(([String: Any]) -> Void)
    }
    private var operation: Operation?
    private var pickedAccessory: ASAccessory?
    private var pickerError: Error?
    private var pendingMigration: [OmiSavedPeripheral] = []
    private var activationTimeout: DispatchWorkItem?
    private var migrationTimeout: DispatchWorkItem?
    private var foregroundObserver: NSObjectProtocol?

    // Picker naming (iOS 26.1+): several pendants all advertise "Omi", so the closest one of a kind
    // is labeled from [nearestTemplate] ("{name} · Nearest"). Finds wait [discoveryWindow] after the
    // first one so duplicates can be compared; later finds go straight in, unlabeled. Each accessory
    // is sent to the picker once. Typed as ASAccessory: stored properties cannot carry iOS 26.1.
    private var nearestTemplate: String?
    private var pendingDiscovered: [ASAccessory] = []
    private var shownDiscovered: Set<String> = []
    private var discoveryFlush: DispatchWorkItem?
    private static let discoveryWindow: TimeInterval = 1.5

    init(owner: OmiAccessorySession) {
        self.owner = owner
    }

    func activate() {
        let saved = OmiAccessoryMigrationStore.savedPeripherals()
        let known = OmiAccessoryMigrationStore.known
        let candidates = saved.filter { !known.contains($0.id) }
        pendingMigration = candidates
        let timeout = DispatchWorkItem { [weak self] in
            guard let self, !self.active else { return }
            NSLog("[OmiAccessorySetup] activation timed out; creating the central without migration")
            self.owner?.allowCentral(reason: "activation_timeout")
        }
        activationTimeout = timeout
        DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: timeout)
        session.activate(on: DispatchQueue.main) { [weak self] event in
            self?.handle(event)
        }
    }

    // MARK: Events

    private func handle(_ event: ASAccessoryEvent) {
        switch event.eventType {
        case .activated:
            active = true
            activationTimeout?.cancel()
            rememberKnown()
            startMigrationIfNeeded()
        case .invalidated:
            active = false
            invalidated = true
            NSLog("[OmiAccessorySetup] session invalidated: \(String(describing: event.error))")
            finishOperation(error: event.error)
            owner?.allowCentral(reason: "session_invalidated")
        case .migrationComplete:
            rememberKnown()
            if case .migrating = operation { finishMigration(reason: "migration_complete") }
        case .accessoryAdded:
            if let accessory = event.accessory {
                pickedAccessory = accessory
                rememberKnown()
                owner?.emit(["event": "accessoryAdded", "accessory": Self.describe(accessory)])
            }
        case .accessoryChanged:
            if let accessory = event.accessory {
                if case .picking = operation, accessory.bluetoothIdentifier == pickedAccessory?.bluetoothIdentifier {
                    pickedAccessory = accessory
                }
                rememberKnown()
                owner?.emit(["event": "accessoryChanged", "accessory": Self.describe(accessory)])
            }
        case .accessoryRemoved:
            // Also when the person removes the device in Settings → the app → Accessories.
            if let id = event.accessory?.bluetoothIdentifier?.uuidString.uppercased() {
                var known = OmiAccessoryMigrationStore.known
                known.remove(id)
                OmiAccessoryMigrationStore.setKnown(known)
            }
            owner?.emit(["event": "accessoryRemoved", "accessory": event.accessory.map(Self.describe) ?? [:]])
        case .accessoryDiscovered:
            // Only sent with `filterDiscoveryResults`, which `pick` sets on iOS 26.1+.
            if #available(iOS 26.1, *), case .picking = operation,
               let found = event.accessory as? ASDiscoveredAccessory {
                discovered(found)
            }
        case .pickerDidPresent:
            NSLog("[OmiAccessorySetup] picker presented")
        case .pickerDidDismiss:
            switch operation {
            case .migrating: finishMigration(reason: "picker_dismissed")
            case .picking: finishOperation(error: nil)
            case nil: break
            }
        case .pickerSetupBridging, .pickerSetupPairing, .pickerSetupRename:
            NSLog("[OmiAccessorySetup] picker setup step \(event.eventType.rawValue)")
        case .pickerSetupFailed:
            pickerError = event.error
            NSLog("[OmiAccessorySetup] picker setup failed: \(String(describing: event.error))")
        case .unknown:
            break
        @unknown default:
            NSLog("[OmiAccessorySetup] unhandled event \(event.eventType.rawValue)")
        }
    }

    private func rememberKnown() {
        var known = OmiAccessoryMigrationStore.known
        for accessory in session.accessories {
            if let id = accessory.bluetoothIdentifier?.uuidString.uppercased() { known.insert(id) }
        }
        OmiAccessoryMigrationStore.setKnown(known)
    }

    private var authorizedIds: Set<String> {
        Set(session.accessories.compactMap { $0.bluetoothIdentifier?.uuidString.uppercased() })
    }

    // MARK: Migration

    private func startMigrationIfNeeded() {
        let remaining = pendingMigration.filter { !authorizedIds.contains($0.id) }
        pendingMigration = remaining
        guard !remaining.isEmpty else {
            owner?.allowCentral(reason: "already_migrated")
            return
        }
        // Activation came back after its timeout: the central exists now, and Apple's picker refuses
        // migration items while one does. The next launch tries again.
        guard owner?.isCentralAllowed != true else {
            NSLog("[OmiAccessorySetup] central already created; migration deferred to the next launch")
            pendingMigration = []
            return
        }
        guard OmiAccessoryMigrationStore.attempts < OmiAccessoryMigrationStore.maxAttempts else {
            NSLog("[OmiAccessorySetup] migration declined \(OmiAccessoryMigrationStore.attempts) times; not asking again")
            owner?.allowCentral(reason: "migration_attempts_exhausted")
            return
        }
        // The sheet cannot show in the background (ASError 550); keep the central waiting for it.
        if UIApplication.shared.applicationState == .active {
            showMigration(remaining)
        } else if foregroundObserver == nil {
            foregroundObserver = NotificationCenter.default.addObserver(
                forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main
            ) { [weak self] _ in
                guard let self else { return }
                if let observer = self.foregroundObserver { NotificationCenter.default.removeObserver(observer) }
                self.foregroundObserver = nil
                self.startMigrationIfNeeded()
            }
        }
    }

    private func showMigration(_ devices: [OmiSavedPeripheral]) {
        guard operation == nil else { return }
        let items: [ASPickerDisplayItem] = devices.compactMap { device in
            guard let entry = OmiAccessoryCatalog.entry(forDeviceType: device.deviceType),
                  let uuid = UUID(uuidString: device.id) else { return nil }
            let item = ASMigrationDisplayItem(
                name: device.name.isEmpty ? entry.name : device.name,
                productImage: OmiAccessoryCatalog.productImage(entry.asset),
                descriptor: Self.descriptor(for: entry)
            )
            item.peripheralIdentifier = uuid
            return item
        }
        guard !items.isEmpty else {
            owner?.allowCentral(reason: "no_migration_items")
            return
        }
        operation = .migrating(devices)
        OmiAccessoryMigrationStore.setAttempts(OmiAccessoryMigrationStore.attempts + 1)
        NSLog("[OmiAccessorySetup] migrating \(items.count) saved device(s)")
        session.showPicker(for: items) { [weak self] error in
            guard let self else { return }
            if let error {
                NSLog("[OmiAccessorySetup] migration picker failed: \(error.localizedDescription)")
                self.finishMigration(reason: "migration_error")
                return
            }
            // iOS 26.4+ can migrate without UI; a sheet that never reports back must not hold the
            // central forever.
            let timeout = DispatchWorkItem { [weak self] in self?.finishMigration(reason: "migration_timeout") }
            self.migrationTimeout = timeout
            DispatchQueue.main.asyncAfter(deadline: .now() + 180, execute: timeout)
        }
    }

    private func finishMigration(reason: String) {
        guard case .migrating(let devices) = operation else { return }
        operation = nil
        migrationTimeout?.cancel()
        migrationTimeout = nil
        rememberKnown()
        let authorized = authorizedIds
        let migrated = devices.filter { authorized.contains($0.id) }.map(\.id)
        let remaining = devices.filter { !authorized.contains($0.id) }.map(\.id)
        if remaining.isEmpty { OmiAccessoryMigrationStore.setAttempts(0) }
        pendingMigration = []
        NSLog("[OmiAccessorySetup] migration finished (\(reason)): migrated=\(migrated.count) remaining=\(remaining.count)")
        owner?.allowCentral(reason: "migration_\(reason)")
        owner?.emit(["event": "migrationFinished", "reason": reason, "migrated": migrated, "remaining": remaining])
    }

    // MARK: Picker

    func status() -> [String: Any] {
        [
            "supported": true,
            "active": active,
            "centralAllowed": owner?.isCentralAllowed ?? false,
            "accessories": session.accessories.map(Self.describe),
        ]
    }

    func pick(
        preferKnownExcluding exclude: [String]?,
        nearestTemplate: String? = nil,
        completion: @escaping ([String: Any]) -> Void
    ) {
        guard active, !invalidated else {
            completion(["outcome": "unavailable", "error": "session_inactive"])
            return
        }
        guard operation == nil else {
            completion(["outcome": "unavailable", "error": "busy"])
            return
        }
        if let exclude {
            // Already set up for this app (onboarding again, a reinstall restored from a backup): the
            // picker hides it, so hand it back directly.
            let skip = Set(exclude.map { $0.uppercased() })
            if let known = session.accessories.last(where: { accessory in
                guard let id = accessory.bluetoothIdentifier?.uuidString.uppercased() else { return false }
                return accessory.state == .authorized && !skip.contains(id)
            }) {
                var result = Self.describe(known)
                result["outcome"] = "picked"
                result["known"] = true
                completion(result)
                return
            }
        }
        // A migration item would fail here: the central already exists once Dart can ask.
        let items = OmiAccessoryCatalog.entries.map { entry in
            ASPickerDisplayItem(
                name: entry.name,
                productImage: OmiAccessoryCatalog.productImage(entry.asset),
                descriptor: Self.descriptor(for: entry)
            )
        }
        operation = .picking(completion)
        pickedAccessory = nil
        pickerError = nil
        resetDiscovery()
        if #available(iOS 26.1, *), let template = nearestTemplate, template.contains("{name}") {
            self.nearestTemplate = template
            let settings = ASPickerDisplaySettings()
            settings.options = [.filterDiscoveryResults]
            session.pickerDisplaySettings = settings
        }
        session.showPicker(for: items) { [weak self] error in
            guard let self, let error else { return }
            NSLog("[OmiAccessorySetup] showPicker failed: \(error.localizedDescription)")
            self.finishOperation(error: error)
        }
    }

    // MARK: Picker naming

    private func resetDiscovery() {
        discoveryFlush?.cancel()
        discoveryFlush = nil
        pendingDiscovered = []
        shownDiscovered = []
        nearestTemplate = nil
        if #available(iOS 26.0, *) { session.pickerDisplaySettings = nil }
    }

    private static func discoveryKey(_ accessory: ASAccessory) -> String {
        accessory.bluetoothIdentifier?.uuidString.uppercased() ?? String(describing: ObjectIdentifier(accessory))
    }

    @available(iOS 26.1, *)
    private func discovered(_ accessory: ASDiscoveredAccessory) {
        let key = Self.discoveryKey(accessory)
        guard !shownDiscovered.contains(key), !pendingDiscovered.contains(where: { Self.discoveryKey($0) == key }) else {
            return
        }
        if discoveryFlush != nil {
            pendingDiscovered.append(accessory)
        } else if shownDiscovered.isEmpty {
            pendingDiscovered.append(accessory)
            let flush = DispatchWorkItem { [weak self] in self?.flushDiscovered() }
            discoveryFlush = flush
            DispatchQueue.main.asyncAfter(deadline: .now() + Self.discoveryWindow, execute: flush)
        } else {
            showDiscovered([accessory], labelNearest: false)
        }
    }

    @available(iOS 26.1, *)
    private func flushDiscovered() {
        discoveryFlush = nil
        let batch = pendingDiscovered.compactMap { $0 as? ASDiscoveredAccessory }
        pendingDiscovered = []
        showDiscovered(batch, labelNearest: true)
    }

    @available(iOS 26.1, *)
    private func showDiscovered(_ accessories: [ASDiscoveredAccessory], labelNearest: Bool) {
        guard case .picking = operation, !accessories.isEmpty else { return }
        let named = accessories.map { (accessory: $0, entry: OmiAccessoryCatalog.entry(matching: $0.descriptor)) }
        func name(_ item: (accessory: ASDiscoveredAccessory, entry: OmiAccessoryCatalog.Entry?)) -> String {
            item.entry?.name ?? item.accessory.displayName
        }
        // Only a kind that appears more than once gets a label, and only with a signal reading.
        var nearest: Set<String> = []
        if labelNearest {
            for (_, group) in Dictionary(grouping: named, by: name) where group.count > 1 {
                let ranked = group.compactMap { item in item.accessory.bluetoothRSSI.map { (item: item, rssi: $0) } }
                if let best = ranked.max(by: { $0.rssi < $1.rssi }) {
                    nearest.insert(Self.discoveryKey(best.item.accessory))
                }
            }
        }
        let template = nearestTemplate ?? "{name}"
        let items: [ASDiscoveredDisplayItem] = named.map { item in
            let key = Self.discoveryKey(item.accessory)
            shownDiscovered.insert(key)
            let base = name(item)
            let label = nearest.contains(key) ? template.replacingOccurrences(of: "{name}", with: base) : base
            let image = OmiAccessoryCatalog.productImage(item.entry?.asset ?? OmiAccessoryCatalog.entries[0].asset)
            return ASDiscoveredDisplayItem(name: label, productImage: image, accessory: item.accessory)
        }
        NSLog("[OmiAccessorySetup] picker showing \(items.count) discovered accessory(ies), nearest-labeled \(nearest.count)")
        session.updatePicker(showing: items) { error in
            if let error { NSLog("[OmiAccessorySetup] updatePicker failed: \(error.localizedDescription)") }
        }
    }

    /// Ends a pick. The picker reports the chosen accessory before it dismisses.
    private func finishOperation(error: Error?) {
        switch operation {
        case .picking(let completion):
            operation = nil
            resetDiscovery()
            let picked = pickedAccessory
            pickedAccessory = nil
            let setupError = pickerError
            pickerError = nil
            if let picked, picked.bluetoothIdentifier != nil {
                var result = Self.describe(picked)
                result["outcome"] = "picked"
                completion(result)
                return
            }
            let failure = error ?? setupError
            if let failure = failure as NSError? {
                if failure.domain == ASErrorDomain, failure.code == ASError.Code.userCancelled.rawValue {
                    completion(["outcome": "cancelled"])
                } else {
                    completion([
                        "outcome": setupError != nil ? "failed" : "unavailable",
                        "error": "\(failure.domain):\(failure.code)",
                    ])
                }
                return
            }
            completion(["outcome": "cancelled"])
        case .migrating:
            finishMigration(reason: error == nil ? "dismissed" : "error")
        case nil:
            break
        }
    }

    func remove(bluetoothId: String, completion: @escaping ([String: Any]) -> Void) {
        let wanted = bluetoothId.uppercased()
        guard let accessory = session.accessories.first(where: {
            $0.bluetoothIdentifier?.uuidString.uppercased() == wanted
        }) else {
            completion(["removed": false, "found": false])
            return
        }
        session.removeAccessory(accessory) { error in
            DispatchQueue.main.async {
                if let error {
                    NSLog("[OmiAccessorySetup] removeAccessory failed: \(error.localizedDescription)")
                    completion(["removed": false, "found": true, "error": "\((error as NSError).domain):\((error as NSError).code)"])
                } else {
                    var known = OmiAccessoryMigrationStore.known
                    known.remove(wanted)
                    OmiAccessoryMigrationStore.setKnown(known)
                    completion(["removed": true, "found": true])
                }
            }
        }
    }

    // MARK: Helpers

    private static func descriptor(for entry: OmiAccessoryCatalog.Entry) -> ASDiscoveryDescriptor {
        let descriptor = ASDiscoveryDescriptor()
        if let service = entry.serviceUuid { descriptor.bluetoothServiceUUID = CBUUID(string: service) }
        if let company = entry.companyId {
            descriptor.bluetoothCompanyIdentifier = ASBluetoothCompanyIdentifier(rawValue: company)
            if let blob = entry.manufacturerData {
                descriptor.bluetoothManufacturerDataBlob = Data(blob)
                descriptor.bluetoothManufacturerDataMask = Data(repeating: 0xFF, count: blob.count)
            }
        }
        return descriptor
    }

    /// What Dart needs to connect and to map the accessory back to a device type.
    static func describe(_ accessory: ASAccessory) -> [String: Any] {
        var result: [String: Any] = [
            "name": accessory.displayName,
            "state": accessory.state == .authorized ? "authorized"
                : accessory.state == .awaitingAuthorization ? "awaitingAuthorization" : "unauthorized",
        ]
        if let id = accessory.bluetoothIdentifier { result["bluetoothId"] = id.uuidString.uppercased() }
        if let service = accessory.descriptor.bluetoothServiceUUID { result["serviceUuid"] = service.uuidString }
        let company = accessory.descriptor.bluetoothCompanyIdentifier.rawValue
        if company != 0 { result["companyId"] = Int(company) }
        return result
    }
}
#endif

/// Channel `com.omi/accessory_setup` (Dart: `lib/services/devices/accessory_setup.dart`):
/// - `status` → `{supported, active, centralAllowed, accessories: [{bluetoothId, name, state, serviceUuid?, companyId?}]}`
/// - `pick {preferKnownExcluding?: [id], nearestName?: "{name} · Nearest"}` → `{outcome: picked|cancelled|failed|unavailable, bluetoothId?, name?, serviceUuid?, companyId?, known?, error?}`
/// - `remove {bluetoothId}` → `{removed, found, error?}`
/// - native → Dart `onEvent {event: accessoryAdded|accessoryChanged|accessoryRemoved|migrationFinished, …}`
final class OmiAccessorySetupPlugin: NSObject {
    static let channelName = "com.omi/accessory_setup"

    private let channel: FlutterMethodChannel

    init(messenger: FlutterBinaryMessenger) {
        channel = FlutterMethodChannel(name: Self.channelName, binaryMessenger: messenger)
        super.init()
        channel.setMethodCallHandler { [weak self] call, result in
            self?.handle(call, result: result)
        }
        OmiAccessorySession.shared.eventSink = { [weak self] event in
            self?.channel.invokeMethod("onEvent", arguments: event)
        }
    }

    private func handle(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
        let session = OmiAccessorySession.shared
        let args = call.arguments as? [String: Any] ?? [:]
        switch call.method {
        case "isSupported":
            result(OmiAccessorySession.isSupported)
        case "status":
            result(session.status())
        case "pick":
            session.pick(
                preferKnownExcluding: args["preferKnownExcluding"] as? [String],
                nearestTemplate: args["nearestName"] as? String
            ) { result($0) }
        case "remove":
            guard let id = args["bluetoothId"] as? String else {
                result(["removed": false, "found": false])
                return
            }
            session.remove(bluetoothId: id) { result($0) }
        default:
            result(FlutterMethodNotImplemented)
        }
    }
}
