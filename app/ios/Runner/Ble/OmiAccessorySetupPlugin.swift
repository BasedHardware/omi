import CoreBluetooth
import Flutter
import UIKit
import os

#if canImport(AccessorySetupKit)
import AccessorySetupKit
#endif

/// The BLE devices Apple's accessory picker offers, one entry per discovery descriptor.
///
/// Mirrored by `AccessoryCatalog` in `lib/services/devices/accessory_setup.dart` (Dart maps a picked
/// accessory's descriptor back to its `DeviceType`); `test/services/devices/accessory_setup_test.dart`
/// checks the two tables and both Info plists stay in step. Every service UUID, company id and name used
/// here must be declared in `NSAccessorySetupBluetoothServices` / `NSAccessorySetupBluetoothCompanyIdentifiers`
/// / `NSAccessorySetupBluetoothNames` or AccessorySetupKit crashes the app when the picker opens.
enum OmiAccessoryCatalog {
    struct Entry {
        /// `DeviceType.name` on the Dart side.
        let deviceType: String
        let name: String
        let asset: String
        let serviceUuid: String?
        let companyId: UInt16?
        let manufacturerData: [UInt8]?
        /// An over-the-air name substring. Apple requires a company id or service UUID beside it and
        /// matches them together.
        var bluetoothName: String? = nil

        /// Disambiguates two descriptors of one device type and kind so each keeps a unique telemetry key.
        /// The Bee has two `service` descriptors (its 16-bit advertised service and its full 128-bit GATT
        /// service), so the short one carries `keySuffix: "short"`.
        var keySuffix: String? = nil

        /// How the descriptor finds the device: `service`, `name` (with a company id) or `company`.
        var kind: String { bluetoothName != nil ? "name" : serviceUuid != nil ? "service" : "company" }
        /// The entry in pick telemetry, e.g. `limitless_name` (Dart `AccessoryCatalogEntry.key`).
        var key: String { "\(deviceType)_\(kind)" + (keySuffix.map { "_\($0)" } ?? "") }
    }

    /// The name the app shows for an accessory: the picker's "Omi #2" or "Omi · 7A3F" (and an early
    /// test build's "Omi 3 · Nearby") read back as plain "Omi". The app adds the identifier itself. Any
    /// other name, such as one the firmware advertises or the person typed in Settings, is kept.
    static func appName(_ displayName: String) -> String {
        for entry in entries {
            let base = NSRegularExpression.escapedPattern(for: entry.name)
            let pattern = "^\(base)( #\\d+| · [0-9A-F]{4}| \\d+ · (Very close|Nearby|Farther))$"
            if displayName.range(of: pattern, options: .regularExpression) != nil { return entry.name }
        }
        return displayName
    }

    static let entries: [Entry] = [
        // Omi pendant (CV1, DevKit, Neo) and OmiGlass; Dart tells Glass apart after connecting.
        Entry(deviceType: "omi", name: "Omi", asset: "assets/images/omi-without-rope.webp",
              serviceUuid: "19B10000-E8F2-537E-4F6C-D104768A1214", companyId: nil, manufacturerData: nil),
        Entry(deviceType: "limitless", name: "Limitless Pendant", asset: "assets/images/limitless.png",
              serviceUuid: "632DE001-604C-446B-A80F-7963E950F3FB", companyId: nil, manufacturerData: nil),
        // The same pendant by its over-the-air name "Pendant" and the 0xFFFF company id its manufacturer
        // data starts with, for pendants the service descriptor never finds (omi#27313). On iOS
        // versions below 26.1, the system picker may show a row for each matching descriptor.
        Entry(deviceType: "limitless", name: "Limitless Pendant", asset: "assets/images/limitless.png",
              serviceUuid: nil, companyId: 0xFFFF, manufacturerData: nil, bluetoothName: "Pendant"),
        Entry(deviceType: "plaud", name: "PLAUD", asset: "assets/images/plaud_note_pin.webp",
              serviceUuid: "00001910-0000-1000-8000-00805F9B34FB", companyId: nil, manufacturerData: nil),
        // NotePin S advertises no name or service, only PLAUD's manufacturer data (`OmiBleDiscoveryNaming`).
        Entry(deviceType: "plaud", name: "PLAUD NotePin", asset: "assets/images/plaud_note_pin.webp",
              serviceUuid: nil, companyId: 0x005D, manufacturerData: [0x04, 0x56, 0xCF, 0x00]),
        Entry(deviceType: "bee", name: "Bee", asset: "assets/images/bee_device.webp",
              serviceUuid: "03D5D5C4-A86C-11EE-9D89-8F2089A49E7E", companyId: nil, manufacturerData: nil),
        // A factory-reset Bee advertises its 16-bit short service, not the full one above. On iOS 18+ the
        // picker sheet is the only way to find a new device (no scan behind it), so the sheet needs a
        // descriptor for each. keySuffix keeps its telemetry key distinct. Mirrors AccessoryCatalog (Dart).
        Entry(deviceType: "bee", name: "Bee", asset: "assets/images/bee_device.webp",
              serviceUuid: "D5C4", companyId: nil, manufacturerData: nil, keySuffix: "short"),
        Entry(deviceType: "fieldy", name: "Fieldy", asset: "assets/images/fieldy.webp",
              serviceUuid: "4FAFC201-1FB5-459E-8FCC-C5C9C331914B", companyId: nil, manufacturerData: nil),
        Entry(deviceType: "friendPendant", name: "Friend", asset: "assets/images/friend-pendant.webp",
              serviceUuid: "1A3FD0E7-B1F3-AC9E-2E49-B647B2C4F8DA", companyId: nil, manufacturerData: nil),
    ]

    #if canImport(AccessorySetupKit)
    /// The entry whose descriptor found [descriptor].
    @available(iOS 18.0, *)
    static func entry(matching descriptor: ASDiscoveryDescriptor) -> Entry? {
        entry(service: descriptor.bluetoothServiceUUID, company: descriptor.bluetoothCompanyIdentifier.rawValue,
              name: descriptor.bluetoothNameSubstring)
    }
    #endif

    /// The entry for a descriptor's filters: by service UUID, else by company id and the name beside it.
    /// A descriptor that comes back without its name still maps by company id alone.
    static func entry(service: CBUUID?, company: UInt16, name: String?) -> Entry? {
        if let service {
            return entries.first { $0.serviceUuid.map { CBUUID(string: $0) } == service }
        }
        guard company != 0 else { return nil }
        return entries.first { entry in
            guard entry.companyId == company else { return false }
            guard let wanted = entry.bluetoothName, let name, !name.isEmpty else { return true }
            return wanted == name
        }
    }

    /// The services a discovered device advertises, as iOS hands its advertisement to the app.
    static func advertisedServices(_ advertisement: [AnyHashable: Any]?) -> [CBUUID] {
        let services = (advertisement?[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID]) ?? []
        // A service-data UUID can be the only evidence of a catalog service. Never override a
        // primary match or guess between products. Overflow UUIDs are best-effort, and solicited
        // UUIDs describe services the accessory wants from its peers.
        guard let data = advertisement?[CBAdvertisementDataServiceDataKey] as? [CBUUID: Data] else { return services }
        let catalog = entries.compactMap { $0.serviceUuid.map { CBUUID(string: $0) } }
        guard !catalog.contains(where: services.contains) else { return services }
        let matches = catalog.filter { data[$0] != nil }
        return matches.count == 1 ? services + matches : services
    }

    /// The entry whose descriptor matches a discovered device's advertisement, as iOS hands it to the app:
    /// a catalog service it advertises first, else a name it contains together with manufacturer data
    /// that starts with the entry's company id (little-endian) and data. On iOS 26.3 a discovered
    /// accessory's descriptor carries none of the filters the app offered (device check 2026-12-13), so
    /// a find is classified this way.
    static func entry(advertisedBy advertisement: [AnyHashable: Any]?) -> Entry? {
        let services = advertisedServices(advertisement)
        let localName = advertisement?[CBAdvertisementDataLocalNameKey] as? String
        let manufacturer = (advertisement?[CBAdvertisementDataManufacturerDataKey] as? Data).map { [UInt8]($0) } ?? []
        func matches(_ entry: Entry) -> Bool {
            if let uuid = entry.serviceUuid, !services.contains(CBUUID(string: uuid)) { return false }
            if let company = entry.companyId,
               !manufacturer.starts(with: [UInt8(company & 0xFF), UInt8(company >> 8)] + (entry.manufacturerData ?? [])) {
                return false
            }
            if let name = entry.bluetoothName, !(localName?.contains(name) ?? false) { return false }
            return true
        }
        return entries.first { $0.serviceUuid != nil && matches($0) } ?? entries.first(where: matches)
    }

    /// A row the pick's sheet listed: the identifier iOS gave before setup (usually none), the row's name
    /// and number ("Omi #2"), and the entry its find was classified as.
    struct PickedRow {
        let id: UUID?
        let name: String
        let number: Int?
        let entry: Entry?
    }

    /// The entry the picked accessory's row was classified as: the row with its identifier, else the
    /// row with its name, else any row the sheet listed, when every one of those rows was classified as
    /// one device type.
    static func entry(picked id: UUID?, displayName: String, rows: [PickedRow]) -> Entry? {
        let byId = id.map { id in rows.filter { $0.id == id } } ?? []
        let byName = rows.filter { row in
            row.name == displayName || row.number.map { "\(row.name) #\($0)" } == displayName
        }
        let candidates = !byId.isEmpty ? byId : !byName.isEmpty ? byName : rows
        let entries = candidates.compactMap(\.entry)
        guard let first = entries.first, entries.count == candidates.count,
              entries.allSatisfy({ $0.deviceType == first.deviceType })
        else { return nil }
        return first
    }

    /// A picked accessory's description with the filters of [entry] when iOS returned its descriptor
    /// empty (iOS 26.3: no service, company id or name), so Dart can map it to a device type. A
    /// description that carries any filter is returned as it is.
    static func describing(_ description: [String: Any], fallback entry: Entry?) -> [String: Any] {
        guard let entry, description["serviceUuid"] == nil, description["companyId"] == nil,
              description["bluetoothName"] == nil
        else { return description }
        var result = description
        if let service = entry.serviceUuid { result["serviceUuid"] = CBUUID(string: service).uuidString }
        if let company = entry.companyId { result["companyId"] = Int(company) }
        if let name = entry.bluetoothName { result["bluetoothName"] = name }
        return result
    }

    /// The catalog entry with telemetry key [key] (e.g. `limitless_name`).
    static func entry(forKey key: String) -> Entry? {
        entries.first { $0.key == key }
    }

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
    /// Counts migration sheets the person saw and closed without migrating. 1.0.603 to 1.0.605 counted
    /// every attempt under `omi_ask_migration_attempts`, sheets iOS refused (550) included, and stopped
    /// asking after three; a new key gives those installs a fresh count (SCA-6563).
    private static let declinesKey = "omi_ask_migration_declines"
    /// Persisted catalog entry key per authorized peripheral id (uppercased UUID), so `status()`,
    /// known-accessory hand-back and session events still know an accessory's device type when iOS
    /// 26.3 returns its stored descriptor empty.
    private static let classificationsKey = "omi_ask_accessory_classifications"

    /// Peripherals AccessorySetupKit already holds for this app (picked or migrated). Persisted so
    /// later launches create the central at once instead of waiting for session activation.
    static var known: Set<String> {
        Set((UserDefaults.standard.stringArray(forKey: knownKey) ?? []).map { $0.uppercased() })
    }

    static func setKnown(_ ids: Set<String>) {
        try? SafeDefaults.store(.array(ids.sorted().map { .string($0) }), forKey: knownKey, in: UserDefaults.standard)
    }

    static var declines: Int { UserDefaults.standard.integer(forKey: declinesKey) }

    static func setDeclines(_ value: Int) {
        try? SafeDefaults.store(.int(value), forKey: declinesKey, in: UserDefaults.standard)
    }

    static func classifications(defaults: UserDefaults = .standard) -> [String: String] {
        let stored = defaults.dictionary(forKey: classificationsKey) as? [String: String] ?? [:]
        var result: [String: String] = [:]
        for (id, key) in stored where OmiAccessoryCatalog.entry(forKey: key) != nil {
            result[id.uppercased()] = key
        }
        return result
    }

    static func classification(for id: String, defaults: UserDefaults = .standard) -> OmiAccessoryCatalog.Entry? {
        guard let key = classifications(defaults: defaults)[id.uppercased()] else { return nil }
        return OmiAccessoryCatalog.entry(forKey: key)
    }

    private static func persistClassifications(_ value: PlistValue?, in defaults: UserDefaults) {
        // omi-perf-allow: swift-userdefaults-write-on-main -- rare pairing/remove/account-deletion write; must stay synchronous before status()/removeAll()
        try? SafeDefaults.store(value, forKey: classificationsKey, in: defaults)
    }

    static func setClassification(_ entryKey: String, for id: String, defaults: UserDefaults = .standard) {
        guard OmiAccessoryCatalog.entry(forKey: entryKey) != nil else { return }
        let normalized = id.uppercased()
        var map = classifications(defaults: defaults)
        guard map[normalized] != entryKey else { return }
        map[normalized] = entryKey
        persistClassifications(.dictionary(map.mapValues { .string($0) }), in: defaults)
    }

    static func removeClassification(for id: String, defaults: UserDefaults = .standard) {
        var map = classifications(defaults: defaults)
        guard map.removeValue(forKey: id.uppercased()) != nil else { return }
        persistClassifications(.dictionary(map.mapValues { .string($0) }), in: defaults)
    }

    static func retainClassifications(in ids: Set<String>, defaults: UserDefaults = .standard) {
        let normalized = Set(ids.map { $0.uppercased() })
        let current = classifications(defaults: defaults)
        let retained = current.filter { normalized.contains($0.key) }
        guard retained.count != current.count else { return }
        if retained.isEmpty {
            persistClassifications(nil, in: defaults)
        } else {
            persistClassifications(.dictionary(retained.mapValues { .string($0) }), in: defaults)
        }
    }

    static func clearClassifications(defaults: UserDefaults = .standard) {
        persistClassifications(nil, in: defaults)
    }

    /// Account deletion: the next account on this phone starts with no known peripherals, no stored
    /// accessory classifications and a fresh migration-decline count.
    static func reset() {
        setKnown([])
        setDeclines(0)
        clearClassifications()
    }

    /// Saved BLE devices with a catalog descriptor, deduplicated by identifier.
    /// Pass `includeNativeReconnectFallback: false` when backfilling accessory classifications so a
    /// native-only reconnect id (which has no stored device type) is never assumed to be an Omi.
    static func savedPeripherals(
        defaults: UserDefaults = .standard,
        includeNativeReconnectFallback: Bool = true
    ) -> [OmiSavedPeripheral] {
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
            guard let type = (object["type"] as? String) ?? (includeNativeReconnectFallback ? "omi" : nil),
                  OmiAccessoryCatalog.entry(forDeviceType: type) != nil
            else { continue }
            if let locator = object["locator"] as? [String: Any], let kind = locator["kind"] as? String,
               kind != "bluetooth" { continue }
            let id = rawId.uppercased()
            guard seen.insert(id).inserted else { continue }
            result.append(OmiSavedPeripheral(id: id, deviceType: type, name: (object["name"] as? String) ?? ""))
        }
        guard includeNativeReconnectFallback else { return result }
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

    // Activation can finish before Flutter registers its handler. Keep one ID-free launch
    // summary until Dart is ready, independently of the reconnect event.
    private var migrationTelemetryReady = false
    private var migrationTelemetryReported = false
    private var pendingMigrationTelemetry: [String: Any]?

    fileprivate func listenForMigrationTelemetry() {
        migrationTelemetryReady = true
        if let summary = pendingMigrationTelemetry {
            pendingMigrationTelemetry = nil
            emit(summary)
        }
    }

    fileprivate func reportMigrationTelemetry(_ summary: [String: Any]) {
        guard !migrationTelemetryReported else { return }
        migrationTelemetryReported = true
        if migrationTelemetryReady {
            emit(summary)
        } else {
            pendingMigrationTelemetry = summary
        }
    }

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
        Self.trace("central_allowed reason=\(reason)")
        NSLog("[OmiAccessorySetup] central allowed: \(reason)")
        let waiters = centralWaiters
        centralWaiters.removeAll()
        waiters.forEach { $0() }
    }

    fileprivate static func trace(_ message: String) {
        OmiBluetoothLaunchDiagnostics.appendToSharedLog(type: "accessory_setup", message: message)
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

    func pick(preferKnownExcluding exclude: [String]?, completion: @escaping ([String: Any]) -> Void) {
        #if canImport(AccessorySetupKit)
        if #available(iOS 18.0, *), let core = core as? OmiAccessorySessionCore {
            core.pick(preferKnownExcluding: exclude) { result in
                // Only native-owned outcome/reason codes. The result can also contain a peripheral ID and name.
                let outcome = result["outcome"] as? String ?? "unknown"
                let reason = result["error"] as? String ?? "none"
                let stage = result["stage"] as? String ?? "none"
                let appState = result["appState"] as? String ?? "none"
                let retry = result["retry"] as? String ?? "none"
                let launch = result["sessionLaunch"] as? String ?? "none"
                let central = result["central"] as? String ?? "none"
                let refusal = result["refusal"] as? String ?? "none"
                Self.trace(
                    "pick_result outcome=\(outcome) error=\(reason) stage=\(stage) app_state=\(appState) launch=\(launch) retry=\(retry) central=\(central) refusal=\(refusal)"
                )
                completion(result)
            }
            return
        }
        #endif
        Self.trace("pick_result outcome=unavailable error=unsupported")
        completion(["outcome": "unavailable", "error": "unsupported"])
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

    /// Account deletion: clears the migration store and the native saved-reconnect targets
    /// synchronously (so a slow accessory-removal callback cannot wipe state created by a subsequent
    /// sign-in), then removes every accessory the session holds for this app (iOS 18+).
    func removeAll(completion: @escaping ([String: Any]) -> Void) {
        OmiAccessoryMigrationStore.reset()
        let reconnectTargets = OmiBleManager.shared.clearAllSavedReconnects()
        let finish: ([String: Any]) -> Void = { removal in
            var result = removal
            result["reconnectTargets"] = reconnectTargets
            Self.trace("remove_all found=\(result["found"] ?? 0) removed=\(result["removed"] ?? 0) failed=\(result["failed"] ?? 0) reconnect_targets=\(reconnectTargets)")
            completion(result)
        }
        #if canImport(AccessorySetupKit)
        if #available(iOS 18.0, *), let core = core as? OmiAccessorySessionCore {
            core.removeAll(completion: finish)
            return
        }
        #endif
        finish(["found": 0, "removed": 0, "failed": 0])
    }
}

#if canImport(AccessorySetupKit)
@available(iOS 18.0, *)
private final class OmiAccessorySessionCore {
    private weak var owner: OmiAccessorySession?
    private let session = ASAccessorySession()
    private var active = false
    private var invalidated = false
    /// The error the invalidation carried; its domain and code are reported with a refused pick.
    private var invalidationError: NSError?
    /// How this process started, reported with every pick: `user_launch` when the app became active
    /// within `launchWindow` of activation, `background_launch` when it did so later or not yet (iOS
    /// started it without anyone opening it), `unknown` before either. `UIApplication` state at
    /// activation cannot tell them apart: no scene is connected yet, so it reads `background` on
    /// every launch.
    private var sessionLaunch = "unknown"
    private var launchObserver: NSObjectProtocol?
    private static let launchWindow: TimeInterval = 10
    /// `UIApplication` state when the current pick asked for the sheet.
    private var pickAppState = "unknown"
    /// The current pick's second `showPicker` after iOS refused the first with 550: `asked`, then
    /// `shown` once the sheet presents, or `failed`.
    private var pickRetry: String?
    /// Bumped by every pick that asks for a sheet, so a delayed retry never runs for a later pick.
    private var pickGeneration = 0
    /// `ASErrorCodePickerRestricted`: "Picker restricted due to application in background".
    private static let pickerRestricted = 550
    /// How long a refused pick waits for the app to become active before it asks once more.
    private static let restrictedWait: TimeInterval = 2
    /// What the current pick did with the central, and the app-wide Bluetooth permission it met.
    private var pickCentral = OmiAccessoryPickerPolicy.Central.none
    private var pickBluetooth = "unknown"
    /// Whether the current migration's sheet was on screen; only then can the person have declined it.
    private var migrationPresented = false

    private enum Operation {
        case migrating([OmiSavedPeripheral])
        case picking(([String: Any]) -> Void)
    }
    private var operation: Operation?
    private var pickedAccessory: ASAccessory?
    private var pickerError: Error?
    private var pendingMigration: [OmiSavedPeripheral] = []
    private var hadSavedPeripherals = false
    private var migrationPickerStarted = false
    private var activationTimeout: DispatchWorkItem?
    private var migrationTimeout: DispatchWorkItem?
    private var foregroundObserver: NSObjectProtocol?
    /// When the current pick asked for the sheet; a second pick this soon is the same tap arriving twice.
    private var pickerRequestedAt: Date?
    /// Public so pairing can be read from the device log (NSLog lines did not reach it).
    private static let log = Logger(subsystem: "com.omi.accessorysetup", category: "picker")
    /// Accessories the current pick's discovery found (`filterDiscoveryResults`), by key, in the order
    /// the sheet lists them after sorting by signal; untyped so this class loads before iOS 26.1.
    private struct PickFind {
        let key: String
        let accessory: AnyObject
        let name: String
        let rssi: Int
        let number: Int?
        let asset: String
        /// The entry the find was classified as; a pick whose descriptor iOS returns empty maps by it.
        let matchedEntry: OmiAccessoryCatalog.Entry?
    }
    private var discoveredForPick: [PickFind] = []
    /// What the current pick's discovery found, reported with its result.
    private var pickDiscovery = OmiAccessoryDiscoverySummary()
    /// A pick that asks while another sheet request is this fresh takes over that request instead of
    /// opening a second sheet.
    private static let supersedeWindow: TimeInterval = 1.5

    init(owner: OmiAccessorySession) {
        self.owner = owner
    }

    func activate() {
        watchLaunch()
        let saved = OmiAccessoryMigrationStore.savedPeripherals()
        let known = OmiAccessoryMigrationStore.known
        let candidates = saved.filter { !known.contains($0.id) }
        hadSavedPeripherals = !saved.isEmpty
        pendingMigration = candidates
        OmiAccessorySession.trace("activation_requested saved=\(saved.count) migration_candidates=\(candidates.count)")
        let timeout = DispatchWorkItem { [weak self] in
            guard let self, !self.active else { return }
            NSLog("[OmiAccessorySetup] activation timed out; creating the central without migration")
            self.reportMigration(reason: "activation_timeout", remaining: self.pendingMigration.count)
            self.owner?.allowCentral(reason: "activation_timeout")
        }
        activationTimeout = timeout
        DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: timeout)
        session.activate(on: DispatchQueue.main) { [weak self] event in
            self?.handle(event)
        }
    }

    /// Settles `sessionLaunch` on the first activation of the app, or after `launchWindow` without one.
    private func watchLaunch() {
        guard launchObserver == nil, sessionLaunch == "unknown" else { return }
        let requested = Date()
        let settle: (Bool) -> Void = { [weak self] becameActive in
            guard let self, self.sessionLaunch == "unknown" else { return }
            if let observer = self.launchObserver { NotificationCenter.default.removeObserver(observer) }
            self.launchObserver = nil
            let after = Date().timeIntervalSince(requested)
            // Wall-clock time: a process suspended after a background launch can be resumed much later.
            self.sessionLaunch = becameActive && after <= Self.launchWindow ? "user_launch" : "background_launch"
            OmiAccessorySession.trace("session_launch kind=\(self.sessionLaunch) became_active=\(becameActive) after_s=\(Int(after))")
        }
        launchObserver = NotificationCenter.default.addObserver(
            forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main
        ) { _ in settle(true) }
        DispatchQueue.main.asyncAfter(wallDeadline: .now() + Self.launchWindow) { settle(false) }
    }

    // MARK: Events

    private func handle(_ event: ASAccessoryEvent) {
        let state: String
        switch operation {
        case .picking: state = "picking"
        case .migrating: state = "migrating"
        case nil: state = "idle"
        }
        let accessoryType = event.accessory.map { String(describing: type(of: $0)) } ?? "none"
        Self.log.notice("event \(event.eventType.rawValue, privacy: .public) operation=\(state, privacy: .public) accessory=\(accessoryType, privacy: .public)")
        switch event.eventType {
        case .activated:
            OmiAccessorySession.trace("session_activated")
            active = true
            activationTimeout?.cancel()
            rememberKnown()
            reconcileClassifications()
            startMigrationIfNeeded()
        case .invalidated:
            OmiAccessorySession.trace("session_invalidated")
            active = false
            invalidated = true
            invalidationError = event.error as NSError?
            NSLog("[OmiAccessorySetup] session invalidated: \(String(describing: event.error))")
            finishOperation(error: event.error)
            reportMigration(reason: "session_invalidated", remaining: pendingMigration.count, error: event.error)
            owner?.allowCentral(reason: "session_invalidated")
        case .migrationComplete:
            rememberKnown()
            if case .migrating = operation { finishMigration(reason: "migration_complete") }
        case .accessoryAdded:
            NSLog("[OmiAccessorySetup] accessory added: \(event.accessory?.bluetoothIdentifier?.uuidString ?? "<no id>")")
            if let accessory = event.accessory {
                pickedAccessory = accessory
                rememberKnown()
                let described: [String: Any]
                switch operation {
                case .picking:
                    described = describePick(accessory, among: discoveredForPick)
                case .migrating(let devices):
                    rememberMigrationClassification(accessory, among: devices)
                    described = Self.describe(accessory)
                case nil:
                    rememberDescriptorClassification(accessory)
                    described = Self.describe(accessory)
                }
                owner?.emit(["event": "accessoryAdded", "accessory": described])
            }
        case .accessoryChanged:
            if let accessory = event.accessory {
                if case .picking = operation, accessory.bluetoothIdentifier == pickedAccessory?.bluetoothIdentifier {
                    pickedAccessory = accessory
                }
                rememberKnown()
                if case .picking = operation {
                    _ = describePick(accessory, among: discoveredForPick)
                } else {
                    rememberDescriptorClassification(accessory)
                }
                owner?.emit(["event": "accessoryChanged", "accessory": Self.describe(accessory)])
            }
        case .accessoryRemoved:
            // Also when the person removes the device in Settings → the app → Accessories.
            let described = event.accessory.map(Self.describe) ?? [:]
            if let id = event.accessory?.bluetoothIdentifier?.uuidString.uppercased() {
                var known = OmiAccessoryMigrationStore.known
                known.remove(id)
                OmiAccessoryMigrationStore.setKnown(known)
                OmiAccessoryMigrationStore.removeClassification(for: id)
            }
            owner?.emit(["event": "accessoryRemoved", "accessory": described])
        case .accessoryDiscovered:
            // Sent while a pick runs with `filterDiscoveryResults` (iOS 26.1+, see `pick`).
            if #available(iOS 26.1, *), case .picking = operation,
               let found = event.accessory as? ASDiscoveredAccessory {
                discovered(found)
            }
        case .pickerDidPresent:
            OmiAccessorySession.trace("picker_presented operation=\(state)")
            if pickRetry == "asked" { pickRetry = "shown" }
            if case .migrating = operation { migrationPresented = true }
            NSLog("[OmiAccessorySetup] picker presented")
        case .pickerDidDismiss:
            OmiAccessorySession.trace("picker_dismissed operation=\(state)")
            NSLog("[OmiAccessorySetup] picker dismissed: picked=\(pickedAccessory?.bluetoothIdentifier != nil) setupError=\(pickerError != nil)")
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

    /// Reconciles persisted accessory classifications against `session.accessories` on activation:
    /// prunes entries removed outside the app while it was not running, and backfills already-paired
    /// iOS 26.3 accessories upgraded from before classification persistence existed.
    private func reconcileClassifications() {
        let sessionIds = Set(session.accessories.compactMap { $0.bluetoothIdentifier?.uuidString.uppercased() })
        OmiAccessoryMigrationStore.retainClassifications(in: sessionIds)
        let savedById = Dictionary(
            OmiAccessoryMigrationStore.savedPeripherals(includeNativeReconnectFallback: false)
                .map { ($0.id, $0.deviceType) },
            uniquingKeysWith: { first, _ in first }
        )
        for accessory in session.accessories {
            guard let id = accessory.bluetoothIdentifier?.uuidString.uppercased() else { continue }
            if let entry = OmiAccessoryCatalog.entry(matching: accessory.descriptor) {
                OmiAccessoryMigrationStore.setClassification(entry.key, for: id)
            } else if OmiAccessoryMigrationStore.classification(for: id) == nil,
                      let deviceType = savedById[id],
                      let entry = OmiAccessoryCatalog.entry(forDeviceType: deviceType) {
                OmiAccessoryMigrationStore.setClassification(entry.key, for: id)
            }
        }
    }

    private var authorizedIds: Set<String> {
        Set(session.accessories.compactMap { $0.bluetoothIdentifier?.uuidString.uppercased() })
    }

    // MARK: Migration

    private func startMigrationIfNeeded() {
        let remaining = pendingMigration.filter { !authorizedIds.contains($0.id) }
        pendingMigration = remaining
        guard !remaining.isEmpty else {
            reportMigration(reason: "no_pending_candidates", remaining: remaining.count)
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
        guard OmiAccessoryMigrationPolicy.shouldAsk(declines: OmiAccessoryMigrationStore.declines) else {
            NSLog("[OmiAccessorySetup] migration declined \(OmiAccessoryMigrationStore.declines) times; not asking again")
            reportMigration(reason: "migration_attempts_exhausted", remaining: remaining.count)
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
        guard operation == nil else {
            // A pick holds the session. Returning here used to leave the central uncreated until the
            // app was killed, so nothing could connect; migrate on a later launch instead.
            NSLog("[OmiAccessorySetup] migration deferred: a pick is in progress")
            pendingMigration = []
            reportMigration(reason: "migration_deferred_busy", remaining: devices.count)
            owner?.allowCentral(reason: "migration_deferred_busy")
            return
        }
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
            reportMigration(reason: "no_migration_items", remaining: devices.count)
            owner?.allowCentral(reason: "no_migration_items")
            return
        }
        OmiAccessorySession.trace("migration_started count=\(items.count) declines=\(OmiAccessoryMigrationStore.declines)")
        migrationPickerStarted = true
        operation = .migrating(devices)
        migrationPresented = false
        if #available(iOS 26.0, *) { session.pickerDisplaySettings = nil }
        NSLog("[OmiAccessorySetup] migrating \(items.count) saved device(s)")
        session.showPicker(for: items) { [weak self] error in
            guard let self else { return }
            if let error {
                NSLog("[OmiAccessorySetup] migration picker failed: \(error.localizedDescription)")
                OmiAccessorySession.trace("migration_picker_error reason=\(Self.errorCode(error as NSError))")
                self.finishMigration(reason: "migration_error", error: error)
                return
            }
            // iOS 26.4+ can migrate without UI; a sheet that never reports back must not hold the
            // central forever.
            let timeout = DispatchWorkItem { [weak self] in self?.finishMigration(reason: "migration_timeout") }
            self.migrationTimeout = timeout
            DispatchQueue.main.asyncAfter(deadline: .now() + 180, execute: timeout)
        }
    }

    private func finishMigration(reason: String, error: Error? = nil) {
        guard case .migrating(let devices) = operation else { return }
        operation = nil
        migrationTimeout?.cancel()
        migrationTimeout = nil
        rememberKnown()
        let authorized = authorizedIds
        let migrated = devices.filter { authorized.contains($0.id) }.map(\.id)
        let remaining = devices.filter { !authorized.contains($0.id) }.map(\.id)
        // A dismissal is a sheet the person saw, even on an iOS that sent no `pickerDidPresent`.
        let presented = migrationPresented || reason == "picker_dismissed"
        migrationPresented = false
        let declines = OmiAccessoryMigrationPolicy.declines(
            after: OmiAccessoryMigrationStore.declines, presented: presented,
            timedOut: reason == "migration_timeout", remaining: remaining.count
        )
        OmiAccessoryMigrationStore.setDeclines(declines)
        reportMigration(
            reason: invalidated ? "session_invalidated" : reason,
            migrated: migrated.count, remaining: remaining.count, error: error
        )
        pendingMigration = []
        NSLog("[OmiAccessorySetup] migration finished (\(reason)): migrated=\(migrated.count) remaining=\(remaining.count)")
        OmiAccessorySession.trace(
            "migration_finished reason=\(reason) migrated=\(migrated.count) remaining=\(remaining.count) presented=\(presented) declines=\(declines)"
        )
        owner?.allowCentral(reason: "migration_\(reason)")
        owner?.emit(["event": "migrationFinished", "reason": reason, "migrated": migrated, "remaining": remaining])
    }

    private func reportMigration(reason: String, migrated: Int = 0, remaining: Int, error: Error? = nil) {
        guard hadSavedPeripherals else { return }
        let permission: String
        switch CBManager.authorization {
        case .allowedAlways: permission = "allowed"
        case .denied: permission = "denied"
        case .restricted: permission = "restricted"
        case .notDetermined: permission = "not_determined"
        @unknown default: permission = "unknown"
        }
        var summary: [String: Any] = [
            "event": "migrationTelemetry",
            "reason": reason,
            "migrated_count": min(migrated, 100),
            "remaining_count": min(remaining, 100),
            "attempts": min(max(OmiAccessoryMigrationStore.declines, 0), OmiAccessoryMigrationPolicy.maxDeclines),
            "picker_started": migrationPickerStarted,
            "bluetooth_permission": permission,
        ]
        if active { summary["authorized_count"] = min(session.accessories.filter { $0.state == .authorized }.count, 100) }
        if let failure = error as NSError?, failure.domain == OmiAccessoryPickerPolicy.errorDomain,
           (-9999...9999).contains(failure.code) {
            summary["error"] = failure.code
        }
        owner?.reportMigrationTelemetry(summary)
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

    func pick(preferKnownExcluding exclude: [String]?, completion: @escaping ([String: Any]) -> Void) {
        OmiAccessorySession.trace("pick_requested active=\(active) invalidated=\(invalidated)")
        guard active, !invalidated else {
            var failure = diagnostics(stage: "pick_inactive", appState: Self.appState())
            failure["outcome"] = "unavailable"
            failure["error"] = "session_inactive"
            if let error = invalidationError {
                failure["nativeDomain"] = error.domain
                failure["nativeCode"] = error.code
            }
            completion(failure)
            return
        }
        switch operation {
        case .migrating:
            NSLog("[OmiAccessorySetup] pick refused: migration in progress")
            completion(["outcome": "unavailable", "error": "busy_migrating", "stage": "migrating"])
            return
        case .picking(let previous):
            if let requested = pickerRequestedAt, Date().timeIntervalSince(requested) < Self.supersedeWindow {
                // The sheet for the previous request is coming up (a double tap, a second screen):
                // this request takes over its result; one sheet, not two.
                NSLog("[OmiAccessorySetup] pick superseded the request from \(Date().timeIntervalSince(requested))s ago")
                operation = .picking(completion)
                previous(["outcome": "cancelled", "error": "superseded"])
                return
            }
            // Someone can only ask again once the sheet is gone, so the previous pick never reported
            // back. Ending it here is what used to take killing the app ("couldn't open", "busy").
            NSLog("[OmiAccessorySetup] stale pick ended (requested \(pickerRequestedAt.map { Date().timeIntervalSince($0) } ?? -1)s ago)")
            operation = nil
            pickedAccessory = nil
            pickerError = nil
            // A central that pick released stays released: this pick takes it over, for its own sheet
            // or to bring it back below.
            pickCentral = .none
            previous(["outcome": "cancelled", "error": "stale"])
        case nil:
            break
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
                result["sessionLaunch"] = sessionLaunch
                NSLog("[OmiAccessorySetup] handing back set-up accessory \(result["bluetoothId"] ?? "?") without the picker")
                // No sheet and no `finishOperation` here: a central a stale pick released comes back
                // before Dart connects (a no-op when none was released).
                OmiBleManager.shared.restoreCentralAfterPicker { completion(result) }
                return
            }
        }
        // A migration item would fail here: the central already exists once Dart can ask.
        // Every device in normal range is offered. An `.immediate`-only first pick hid every pendant
        // but the one touching the phone, so several switched-on pendants looked like one (product
        // decision, 2026-12-01). On iOS 26.1+ the app also filters the finds itself (below), so
        // several bare-named pendants show as separate rows. iOS asks once for the app's permission
        // to discover nearby accessories first; that consent was accepted on device (2026-12-01).
        let filtering: Bool
        if #available(iOS 26.1, *) { filtering = true } else { filtering = false }
        let items = OmiAccessoryCatalog.entries.map { entry in
            let descriptor = Self.descriptor(for: entry)
            descriptor.bluetoothRange = .default
            return ASPickerDisplayItem(
                name: entry.name,
                productImage: OmiAccessoryCatalog.productImage(entry.asset),
                descriptor: descriptor
            )
        }
        Self.log.notice("showPicker items=\(items.count, privacy: .public) filter=\(filtering, privacy: .public)")
        operation = .picking(completion)
        pickedAccessory = nil
        pickerError = nil
        pickerRequestedAt = Date()
        discoveredForPick = []
        pickDiscovery = OmiAccessoryDiscoverySummary(filtered: filtering)
        pickAppState = Self.appState()
        pickRetry = nil
        pickGeneration += 1
        if #available(iOS 26.1, *) {
            // The app names each pendant it is shown ("Omi #1", "Omi #2", or the name it advertises),
            // strongest signal first, instead of the sheet listing several identical "Omi" rows
            // (`discovered`).
            let settings = ASPickerDisplaySettings()
            settings.options = .filterDiscoveryResults
            settings.discoveryTimeout = .long
            session.pickerDisplaySettings = settings
        }
        // iOS refuses the sheet (550) while the app-wide Bluetooth permission from before the picker is
        // answered and a central is alive, on every tap (#27486). An idle central steps aside for the
        // sheet and is back when the pick ends; one a device uses stays.
        pickBluetooth = OmiAccessoryPickerPolicy.name(CBManager.authorization)
        pickCentral = OmiBleManager.shared.releaseCentralForPicker()
        OmiAccessorySession.trace(
            "show_picker app_state=\(pickAppState) bluetooth=\(pickBluetooth) central=\(pickCentral.rawValue)"
        )
        showPicker(items, generation: pickGeneration, retried: false)
    }

    /// Asks for the sheet. iOS refuses it with 550 when the app is not active as the request runs (a
    /// sheet still closing, a system prompt up); the other 550, a live central, is dealt with before
    /// this (`pick`, #27486). The first 550 of a pick waits up to [restrictedWait] for the app to
    /// become active, then asks once more.
    private func showPicker(_ items: [ASPickerDisplayItem], generation: Int, retried: Bool) {
        session.showPicker(for: items) { [weak self] error in
            guard let self, let error else { return }
            NSLog("[OmiAccessorySetup] showPicker failed: \(error.localizedDescription)")
            let failure = error as NSError
            guard case .picking = self.operation, generation == self.pickGeneration else { return }
            guard !retried, failure.domain == OmiAccessoryPickerPolicy.errorDomain, failure.code == Self.pickerRestricted else {
                if retried { self.pickRetry = "failed" }
                self.finishOperation(error: error)
                return
            }
            OmiAccessorySession.trace("picker_restricted app_state=\(Self.appState()) retrying")
            Self.whenActive(timeout: Self.restrictedWait) { [weak self] in
                guard let self, case .picking = self.operation, generation == self.pickGeneration else { return }
                OmiAccessorySession.trace("show_picker_retry app_state=\(Self.appState())")
                self.pickRetry = "asked"
                self.showPicker(items, generation: generation, retried: true)
            }
        }
    }

    /// Runs [block] once the app is active (shortly after, when it already is, so a transition that
    /// refused the sheet can finish), or after [timeout].
    private static func whenActive(timeout: TimeInterval, _ block: @escaping () -> Void) {
        if UIApplication.shared.applicationState == .active {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3, execute: block)
            return
        }
        var observer: NSObjectProtocol?
        var ran = false
        let once = {
            guard !ran else { return }
            ran = true
            if let observer { NotificationCenter.default.removeObserver(observer) }
            block()
        }
        observer = NotificationCenter.default.addObserver(
            forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main
        ) { _ in once() }
        DispatchQueue.main.asyncAfter(deadline: .now() + timeout, execute: once)
    }

    static func appState() -> String {
        switch UIApplication.shared.applicationState {
        case .active: return "active"
        case .inactive: return "inactive"
        case .background: return "background"
        @unknown default: return "unknown"
        }
    }

    /// Bounded context for a pick result: where it stopped, the session's invalidation, the app's state
    /// at the pick, how the process launched, and the 550 retry.
    private func diagnostics(stage: String, appState: String, retry: String? = nil) -> [String: Any] {
        var result: [String: Any] = [
            "stage": stage,
            "invalidated": invalidated,
            "appState": appState,
            "sessionLaunch": sessionLaunch,
        ]
        if let retry { result["retry"] = retry }
        return result
    }

    private static func errorCode(_ error: NSError) -> String {
        error.domain == OmiAccessoryPickerPolicy.errorDomain ? "ASErrorDomain:\(error.code)" : "native_error"
    }

    /// Ends a pick. The picker reports the chosen accessory before it dismisses.
    private func finishOperation(error: Error?) {
        switch operation {
        case .picking(let report):
            operation = nil
            pickerRequestedAt = nil
            let central = pickCentral.rawValue
            let bluetooth = pickBluetooth
            pickCentral = .none
            // The central released for the sheet is back, and has reported its state, before Dart hears
            // the result and asks to connect.
            let completion: ([String: Any]) -> Void = { result in
                var result = result
                result["central"] = central
                result["bluetooth"] = bluetooth
                OmiBleManager.shared.restoreCentralAfterPicker { report(result) }
            }
            let finds = discoveredForPick
            discoveredForPick = []
            // What the sheet's discovery found goes with every outcome of a sheet, and with a failure
            // only when something was found (a refused sheet found nothing to report).
            let discovery = pickDiscovery
            pickDiscovery = OmiAccessoryDiscoverySummary()
            OmiAccessorySession.trace(discovery.trace)
            let picked = pickedAccessory
            pickedAccessory = nil
            let setupError = pickerError
            pickerError = nil
            let retry = pickRetry
            pickRetry = nil
            if let picked, picked.bluetoothIdentifier != nil {
                var result = describePick(picked, among: finds)
                result["outcome"] = "picked"
                result["sessionLaunch"] = sessionLaunch
                result["discovery"] = discovery.payload
                if let retry { result["retry"] = retry }
                completion(result)
                return
            }
            let failure = error ?? setupError
            if let failure = failure as NSError? {
                if failure.domain == OmiAccessoryPickerPolicy.errorDomain, failure.code == ASError.Code.userCancelled.rawValue {
                    var result: [String: Any] = [
                        "outcome": "cancelled", "error": Self.errorCode(failure), "sessionLaunch": sessionLaunch,
                        "discovery": discovery.payload,
                    ]
                    if let retry { result["retry"] = retry }
                    completion(result)
                } else {
                    let stage = setupError != nil ? "setup" : invalidated ? "picker_invalidated" : "show_picker"
                    var result = diagnostics(stage: stage, appState: pickAppState, retry: retry)
                    result["outcome"] = setupError != nil ? "failed" : "unavailable"
                    result["error"] = Self.errorCode(failure)
                    result["nativeDomain"] = failure.domain
                    result["nativeCode"] = failure.code
                    if let refusal = OmiAccessoryPickerPolicy.refusal(failure) { result["refusal"] = refusal }
                    if discovery.found > 0 { result["discovery"] = discovery.payload }
                    completion(result)
                }
                return
            }
            var result: [String: Any] = [
                "outcome": "cancelled", "sessionLaunch": sessionLaunch, "discovery": discovery.payload,
            ]
            if let retry { result["retry"] = retry }
            completion(result)
        case .migrating:
            finishMigration(reason: error == nil ? "dismissed" : "error", error: error)
        case nil:
            break
        }
    }

    func remove(bluetoothId: String, completion: @escaping ([String: Any]) -> Void) {
        let wanted = bluetoothId.uppercased()
        guard let accessory = session.accessories.first(where: {
            $0.bluetoothIdentifier?.uuidString.uppercased() == wanted
        }) else {
            OmiAccessoryMigrationStore.removeClassification(for: wanted)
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
                    OmiAccessoryMigrationStore.removeClassification(for: wanted)
                    completion(["removed": true, "found": true])
                }
            }
        }
    }

    /// Removes every accessory the session holds; completes on the main queue once each removal ends.
    func removeAll(completion: @escaping ([String: Any]) -> Void) {
        let accessories = session.accessories
        guard !accessories.isEmpty else {
            completion(["found": 0, "removed": 0, "failed": 0])
            return
        }
        var removed = 0
        var failed = 0
        let group = DispatchGroup()
        for accessory in accessories {
            group.enter()
            session.removeAccessory(accessory) { error in
                DispatchQueue.main.async {
                    if let error {
                        NSLog("[OmiAccessorySetup] removeAccessory (all) failed: \((error as NSError).domain):\((error as NSError).code)")
                        failed += 1
                    } else {
                        removed += 1
                    }
                    group.leave()
                }
            }
        }
        group.notify(queue: .main) {
            completion(["found": accessories.count, "removed": removed, "failed": failed])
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
        if let name = entry.bluetoothName { descriptor.bluetoothNameSubstring = name }
        return descriptor
    }

    /// What Dart needs to connect and to map the accessory back to a device type.
    /// Enough of an identifier to tell several devices of one name apart; the Dart device list
    /// (`AccessoryDeviceList`) shows the same four characters for the same device.
    static func shortId(_ id: UUID) -> String {
        String(id.uuidString.replacingOccurrences(of: "-", with: "").suffix(4)).uppercased()
    }

    /// Adds a pendant the pick's discovery found to the sheet, named so it can be told apart: the name
    /// it advertises when someone renamed it, else the product name and the end of its identifier
    /// (when iOS provides one before setup), closest first.
    ///
    /// A find is classified by the descriptor iOS hands back, else by its advertisement
    /// (`OmiAccessoryCatalog.entry(advertisedBy:)`), which sets its row's product image and its counts.
    @available(iOS 26.1, *)
    private func discovered(_ accessory: ASDiscoveredAccessory) {
        if pickDiscovery.found == 0 { OmiAccessorySession.trace("first_discovery") }
        let descriptorMatch = OmiAccessoryCatalog.entry(matching: accessory.descriptor)
        let matched = descriptorMatch ?? OmiAccessoryCatalog.entry(advertisedBy: accessory.bluetoothAdvertisementData)
        // A find nothing classifies is listed as the Omi pendant, as before.
        let entry = matched ?? OmiAccessoryCatalog.entries[0]
        let kind = matched?.kind ?? "unmatched"
        let services = OmiAccessoryCatalog.advertisedServices(accessory.bluetoothAdvertisementData)
        let limitlessService = OmiAccessoryCatalog.entries.first { $0.deviceType == "limitless" }?.serviceUuid
            .map { CBUUID(string: $0) }
        pickDiscovery.record(
            entryKey: matched?.key, kind: kind,
            limitlessService: entry.deviceType == "limitless" ? limitlessService.map { services.contains($0) } ?? false : nil
        )
        let rssi = (accessory.value(forKey: "bluetoothRSSI") as? NSNumber)?.intValue ?? -127
        let advertised = (accessory.bluetoothAdvertisementData?[CBAdvertisementDataLocalNameKey] as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let id = accessory.bluetoothIdentifier
        var name = entry.name
        if let advertised, !advertised.isEmpty, advertised.caseInsensitiveCompare(entry.name) != .orderedSame {
            name = advertised
        }
        // Before it is picked iOS gives no identifier, and current firmware advertises a bare "Omi", so
        // several pendants would be identical rows. Those are told apart as "Omi #1", "Omi #2" in the
        // order found (stable while the sheet is open), strongest signal first. iOS keeps the picked
        // row's label as the accessory's name, so the label stays short, carries no signal words, and
        // the app reads it back as the plain name (`OmiAccessoryCatalog.appName`).
        // iOS reports each accessory once however many descriptors match it (iOS 26.3: three Omi pendants
        // that two descriptors matched gave three events, device check 2026-12-13), so every find is its
        // own row; a later event for the same accessory updates its row.
        let key = id?.uuidString ?? "obj-\(ObjectIdentifier(accessory).hashValue)"
        let known = discoveredForPick.first(where: { $0.key == key })
        if let id { name += " · \(Self.shortId(id))" }
        Self.log.notice("discovered \(entry.name, privacy: .public): kind=\(kind, privacy: .public) id=\(id.map { Self.shortId($0) } ?? "none", privacy: .public) advertised=\(advertised ?? "<none>", privacy: .public) rssi=\(rssi, privacy: .public) descriptorMatched=\(descriptorMatch != nil, privacy: .public) adKeys=\(accessory.bluetoothAdvertisementData?.keys.map { "\($0)" }.sorted().joined(separator: ",") ?? "", privacy: .public)")
        let number: Int? = id == nil
            ? (known?.number ?? ((discoveredForPick.compactMap { $0.number }.max() ?? 0) + 1)) : nil
        if let index = discoveredForPick.firstIndex(where: { $0.key == key }) {
            discoveredForPick[index] = PickFind(
                key: key, accessory: accessory, name: name, rssi: max(rssi, discoveredForPick[index].rssi),
                number: number, asset: entry.asset, matchedEntry: matched
            )
        } else {
            discoveredForPick.append(PickFind(
                key: key, accessory: accessory, name: name, rssi: rssi, number: number, asset: entry.asset,
                matchedEntry: matched
            ))
        }
        discoveredForPick.sort { $0.rssi > $1.rssi }
        let labels = discoveredForPick.map { found -> String in
            guard let number = found.number,
                  discoveredForPick.filter({ $0.number != nil && $0.name == found.name }).count > 1
            else { return found.name }
            return "\(found.name) #\(number)"
        }
        let items: [ASDiscoveredDisplayItem] = zip(discoveredForPick, labels).compactMap { found, label in
            guard let discovered = found.accessory as? ASDiscoveredAccessory else { return nil }
            return ASDiscoveredDisplayItem(
                name: label,
                productImage: OmiAccessoryCatalog.productImage(found.asset),
                accessory: discovered
            )
        }
        pickDiscovery.rows = items.count
        Self.log.notice("updatePicker items=\(items.count, privacy: .public) names=\(labels.joined(separator: " | "), privacy: .public)")
        session.updatePicker(showing: items) { error in
            if let error {
                Self.log.error("updatePicker failed: \(String(describing: error), privacy: .public)")
            }
        }
    }

    /// A picked accessory as Dart reads it. On iOS 26.3 its descriptor comes back empty, so it maps by
    /// the entry its row was classified as when the sheet listed it, and persists that classification
    /// for later `status()`, known-accessory hand-back and session events.
    private func describePick(_ picked: ASAccessory, among finds: [PickFind]) -> [String: Any] {
        let rows = finds.map {
            OmiAccessoryCatalog.PickedRow(
                id: UUID(uuidString: $0.key), name: $0.name, number: $0.number, entry: $0.matchedEntry
            )
        }
        let descriptorEntry = OmiAccessoryCatalog.entry(matching: picked.descriptor)
        let fallback = OmiAccessoryCatalog.entry(
            picked: picked.bluetoothIdentifier, displayName: picked.displayName, rows: rows
        )
        let id = picked.bluetoothIdentifier?.uuidString.uppercased()
        if let id, let entry = descriptorEntry ?? fallback {
            OmiAccessoryMigrationStore.setClassification(entry.key, for: id)
        }
        let raw = Self.rawDescription(picked)
        let effectiveFallback = fallback ?? id.flatMap { OmiAccessoryMigrationStore.classification(for: $0) }
        let result = OmiAccessoryCatalog.describing(raw, fallback: effectiveFallback)
        if result.count != raw.count {
            Self.log.notice("pick descriptor empty: mapped by find kind=\(effectiveFallback?.key ?? "none", privacy: .public)")
        }
        return result
    }

    private func rememberDescriptorClassification(_ accessory: ASAccessory) {
        guard let id = accessory.bluetoothIdentifier?.uuidString.uppercased(),
              let entry = OmiAccessoryCatalog.entry(matching: accessory.descriptor)
        else { return }
        OmiAccessoryMigrationStore.setClassification(entry.key, for: id)
    }

    private func rememberMigrationClassification(_ accessory: ASAccessory, among devices: [OmiSavedPeripheral]) {
        guard let id = accessory.bluetoothIdentifier?.uuidString.uppercased() else { return }
        if let entry = OmiAccessoryCatalog.entry(matching: accessory.descriptor) {
            OmiAccessoryMigrationStore.setClassification(entry.key, for: id)
            return
        }
        guard let device = devices.first(where: { $0.id == id }),
              let entry = OmiAccessoryCatalog.entry(forDeviceType: device.deviceType)
        else { return }
        OmiAccessoryMigrationStore.setClassification(entry.key, for: id)
    }

    static func describe(_ accessory: ASAccessory) -> [String: Any] {
        let raw = rawDescription(accessory)
        guard let id = accessory.bluetoothIdentifier?.uuidString.uppercased(),
              let entry = OmiAccessoryMigrationStore.classification(for: id)
        else { return raw }
        return OmiAccessoryCatalog.describing(raw, fallback: entry)
    }

    private static func rawDescription(_ accessory: ASAccessory) -> [String: Any] {
        var result: [String: Any] = [
            "name": OmiAccessoryCatalog.appName(accessory.displayName),
            "state": accessory.state == .authorized ? "authorized"
                : accessory.state == .awaitingAuthorization ? "awaitingAuthorization" : "unauthorized",
        ]
        if let id = accessory.bluetoothIdentifier { result["bluetoothId"] = id.uuidString.uppercased() }
        if let service = accessory.descriptor.bluetoothServiceUUID { result["serviceUuid"] = service.uuidString }
        let company = accessory.descriptor.bluetoothCompanyIdentifier.rawValue
        if company != 0 { result["companyId"] = Int(company) }
        if let name = accessory.descriptor.bluetoothNameSubstring, !name.isEmpty { result["bluetoothName"] = name }
        return result
    }
}
#endif

/// Channel `com.omi/accessory_setup` (Dart: `lib/services/devices/accessory_setup.dart`):
/// - `status` → `{supported, active, centralAllowed, accessories: [{bluetoothId, name, state, serviceUuid?, companyId?, bluetoothName?}]}`
/// - `pick {preferKnownExcluding?: [id]}` → `{outcome: picked|cancelled|failed|unavailable, bluetoothId?, name?, serviceUuid?, companyId?, bluetoothName?, known?, error?, stage?, invalidated?, appState?, sessionLaunch?, retry?, nativeDomain?, nativeCode?, central?, bluetooth?, refusal?, discovery?}`
///   (`discovery`: `OmiAccessoryDiscoverySummary.payload`, counts only)
/// - `remove {bluetoothId}` → `{removed, found, error?}`
/// - `removeAll` (account deletion) → `{found, removed, failed, reconnectTargets}`; also clears the
///   migration store and the native saved-reconnect targets
/// - `nearby {ids: [id], seconds}` → `{id: rssi}` for those near the phone (0 = already linked to it)
/// - native → Dart `onEvent {event: accessoryAdded|accessoryChanged|accessoryRemoved|migrationFinished|migrationTelemetry, …}`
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
        case "listenForMigrationTelemetry":
            session.listenForMigrationTelemetry()
            result(nil)
        case "isSupported":
            result(OmiAccessorySession.isSupported)
        case "status":
            result(session.status())
        case "pick":
            session.pick(preferKnownExcluding: args["preferKnownExcluding"] as? [String]) { result($0) }
        case "nearby":
            let ids = (args["ids"] as? [String]) ?? []
            let seconds = (args["seconds"] as? Double) ?? 3
            OmiBleManager.shared.probePresence(ids: Set(ids), duration: max(0.5, min(seconds, 10))) { seen in
                result(seen)
            }
        case "remove":
            guard let id = args["bluetoothId"] as? String else {
                result(["removed": false, "found": false])
                return
            }
            session.remove(bluetoothId: id) { result($0) }
        case "removeAll":
            session.removeAll { result($0) }
        default:
            result(FlutterMethodNotImplemented)
        }
    }
}
