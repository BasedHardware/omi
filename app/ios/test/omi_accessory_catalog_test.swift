import CoreBluetooth
import Foundation

// Host harness for the accessory picker's catalog and how it classifies a find (omi#27313). The Ruby
// runner (omi_accessory_picker_policy_test.rb) compiles the production `OmiAccessoryCatalog` from
// OmiAccessorySetupPlugin.swift (without its AccessorySetupKit and Flutter parts) and
// OmiBlePairingPolicy.swift with this file, and passes both Info plists as arguments.

let limitlessService = CBUUID(string: "632DE001-604C-446B-A80F-7963E950F3FB")
let omiService = CBUUID(string: "19B10000-E8F2-537E-4F6C-D104768A1214")

func testNameDescriptorMapsToLimitless() {
    let service = OmiAccessoryCatalog.entry(service: limitlessService, company: 0, name: nil)
    precondition(service?.deviceType == "limitless" && service?.kind == "service" && service?.key == "limitless_service")
    let byName = OmiAccessoryCatalog.entry(service: nil, company: 0xFFFF, name: "Pendant")
    precondition(byName?.deviceType == "limitless" && byName?.kind == "name" && byName?.key == "limitless_name")
    precondition(byName?.bluetoothName == "Pendant" && byName?.serviceUuid == nil)
    // A picked accessory whose stored descriptor comes back without its name still maps.
    precondition(OmiAccessoryCatalog.entry(service: nil, company: 0xFFFF, name: nil)?.deviceType == "limitless")
    precondition(OmiAccessoryCatalog.entry(service: nil, company: 0xFFFF, name: "")?.deviceType == "limitless")
    // Another name under that company id is not a Limitless Pendant.
    precondition(OmiAccessoryCatalog.entry(service: nil, company: 0xFFFF, name: "Omi") == nil)
    precondition(OmiAccessoryCatalog.entry(service: nil, company: 0, name: "Pendant") == nil)
    // The other products keep their mapping.
    precondition(OmiAccessoryCatalog.entry(service: omiService, company: 0, name: nil)?.deviceType == "omi")
    precondition(OmiAccessoryCatalog.entry(service: nil, company: 0x005D, name: nil)?.key == "plaud_company")
    precondition(OmiAccessoryCatalog.entry(service: CBUUID(string: "180F"), company: 0, name: nil) == nil)
}

func testCatalogShape() {
    let entries = OmiAccessoryCatalog.entries
    for entry in entries {
        // Apple requires a service UUID or a company id on every descriptor, and one beside a name.
        precondition(entry.serviceUuid != nil || entry.companyId != nil, "\(entry.name) has no service or company")
    }
    precondition(Set(entries.map(\.key)).count == entries.count, "two entries share a telemetry key")
    let named = entries.filter { $0.bluetoothName != nil }
    precondition(named.map(\.deviceType) == ["limitless"], "only the Limitless Pendant is found by name")
    // Migration needs one descriptor per saved device type: the service one for Limitless.
    precondition(OmiAccessoryCatalog.entry(forDeviceType: "limitless")?.kind == "service")
    for entry in entries {
        precondition(OmiAccessoryCatalog.entry(forKey: entry.key)?.key == entry.key)
    }
    precondition(OmiAccessoryCatalog.entry(forKey: "unknown_key") == nil)
    // The sheet's "Pendant" label and its numbered form read back as the advertised name.
    precondition(OmiAccessoryCatalog.appName("Limitless Pendant #2") == "Limitless Pendant")
    precondition(OmiAccessoryCatalog.appName("Pendant") == "Pendant")
}

func ad(name: String? = nil, services: [CBUUID] = [], manufacturer: [UInt8]? = nil) -> [AnyHashable: Any] {
    var ad: [AnyHashable: Any] = [:]
    if let name { ad[CBAdvertisementDataLocalNameKey] = name }
    if !services.isEmpty { ad[CBAdvertisementDataServiceUUIDsKey] = services }
    if let manufacturer { ad[CBAdvertisementDataManufacturerDataKey] = Data(manufacturer) }
    return ad
}

/// On iOS 26.3 a discovered accessory's descriptor is empty, so a find is classified by the
/// advertisement iOS hands the app (device check 2026-12-13).
func testAdvertisementClassifiesAFind() {
    let classify = OmiAccessoryCatalog.entry(advertisedBy:)
    let deviceInfo = CBUUID(string: "180A")
    // What iOS 26.3 handed the app for Omi pendants: name, services, no manufacturer data.
    precondition(classify(ad(name: "Omi", services: [omiService, deviceInfo]))?.key == "omi_service")
    precondition(classify(ad(name: "Omi 2C69", services: [omiService, deviceInfo]))?.key == "omi_service")
    // A Limitless Pendant advertising its service is the service entry, name and company data or not.
    let limitlessData: [UInt8] = [0xFF, 0xFF, 0x01, 0x02]
    precondition(classify(ad(name: "Pendant", services: [limitlessService], manufacturer: limitlessData))?.key
        == "limitless_service")
    precondition(classify(ad(services: [limitlessService]))?.key == "limitless_service")
    // CoreBluetooth can expose a service outside the primary list. Solicited services are
    // requested from other devices, so they cannot identify the advertiser.
    let serviceData = [limitlessService: Data([0x01])]
    precondition(classify([CBAdvertisementDataServiceDataKey: serviceData])?.key == "limitless_service")
    precondition(classify([CBAdvertisementDataOverflowServiceUUIDsKey: [limitlessService]]) == nil)
    precondition(classify([CBAdvertisementDataSolicitedServiceUUIDsKey: [limitlessService]]) == nil)
    precondition(classify([CBAdvertisementDataServiceDataKey: [deviceInfo: Data()]]) == nil)
    precondition(classify([CBAdvertisementDataServiceUUIDsKey: [omiService],
                           CBAdvertisementDataServiceDataKey: serviceData])?.key == "omi_service")
    precondition(classify([CBAdvertisementDataServiceUUIDsKey: [limitlessService],
                           CBAdvertisementDataOverflowServiceUUIDsKey: [omiService]])?.key == "limitless_service")
    precondition(classify([CBAdvertisementDataServiceDataKey: [omiService: Data(), limitlessService: Data()]]) == nil)
    precondition(classify([CBAdvertisementDataServiceUUIDsKey: [deviceInfo],
                           CBAdvertisementDataServiceDataKey: serviceData])?.key == "limitless_service")
    // One without it (omi#27313) is found by a name containing "Pendant" and data starting with 0xFFFF.
    precondition(classify(ad(name: "Pendant", manufacturer: limitlessData))?.key == "limitless_name")
    precondition(classify(ad(name: "My Pendant", manufacturer: [0xFF, 0xFF]))?.key == "limitless_name")
    // The name needs that company id at the start of the data, and the company id needs the name.
    precondition(classify(ad(name: "Pendant")) == nil)
    precondition(classify(ad(name: "Pendant", manufacturer: [0x00, 0xFF, 0xFF])) == nil)
    precondition(classify(ad(name: "Pendant", manufacturer: [0xFF])) == nil)
    precondition(classify(ad(name: "Omi", manufacturer: limitlessData)) == nil)
    precondition(classify(ad(manufacturer: limitlessData)) == nil)
    // An advertised catalog service wins over a name, even for an entry listed after the name entry.
    precondition(classify(ad(name: "Omi Pendant", services: [omiService], manufacturer: limitlessData))?.key == "omi_service")
    let plaudService = CBUUID(string: "00001910-0000-1000-8000-00805F9B34FB")
    precondition(classify(ad(name: "Pendant", services: [plaudService], manufacturer: limitlessData))?.key == "plaud_service")
    // PLAUD NotePin S: company id 0x005D, little-endian, then its payload.
    precondition(classify(ad(manufacturer: [0x5D, 0x00, 0x04, 0x56, 0xCF, 0x00, 0x11]))?.key == "plaud_company")
    precondition(classify(ad(manufacturer: [0x5D, 0x00, 0x04])) == nil)
    precondition(classify(ad(manufacturer: [0x00, 0x5D, 0x04, 0x56, 0xCF, 0x00])) == nil)
    // Nothing the catalog offers.
    precondition(classify(ad(name: "Omi", services: [deviceInfo])) == nil)
    precondition(classify([:]) == nil && classify(nil) == nil)
    precondition(OmiAccessoryCatalog.advertisedServices(ad(services: [limitlessService])) == [limitlessService])
    precondition(OmiAccessoryCatalog.advertisedServices(nil).isEmpty)
}

/// Every service UUID, company id and name a descriptor uses is declared in both Info plists;
/// AccessorySetupKit crashes the app when the picker opens otherwise.
func testPlistDeclarations(_ paths: [String]) {
    precondition(paths.count == 2, "pass Info.plist and Info-Dev.plist")
    for path in paths {
        let data = FileManager.default.contents(atPath: path)!
        let plist = try! PropertyListSerialization.propertyList(from: data, format: nil) as! [String: Any]
        let services = Set((plist["NSAccessorySetupBluetoothServices"] as? [String] ?? []).map { $0.uppercased() })
        let companies = Set((plist["NSAccessorySetupBluetoothCompanyIdentifiers"] as? [String] ?? [])
            .compactMap { UInt16($0, radix: 16) })
        let names = Set(plist["NSAccessorySetupBluetoothNames"] as? [String] ?? [])
        for entry in OmiAccessoryCatalog.entries {
            if let service = entry.serviceUuid { precondition(services.contains(service.uppercased()), "\(path): \(service)") }
            if let company = entry.companyId { precondition(companies.contains(company), "\(path): \(company)") }
            if let name = entry.bluetoothName { precondition(names.contains(name), "\(path): \(name)") }
        }
        precondition(names == Set(OmiAccessoryCatalog.entries.compactMap(\.bluetoothName)), "\(path): stray names")
    }
}

func testDiscoverySummary() {
    var summary = OmiAccessoryDiscoverySummary(filtered: true)
    precondition(summary.payload["found"] as? Int == 0 && summary.payload["filtered"] as? Bool == true)
    summary.record(entryKey: "limitless_service", kind: "service", limitlessService: true)
    summary.record(entryKey: "limitless_name", kind: "name", limitlessService: false)
    summary.record(entryKey: nil, kind: "unmatched", limitlessService: nil)
    summary.rows = 3
    let payload = summary.payload
    precondition(payload["found"] as? Int == 3 && payload["rows"] as? Int == 3)
    precondition((payload["byKind"] as? [String: Int]) == ["service": 1, "name": 1, "unmatched": 1])
    precondition((payload["byEntry"] as? [String: Int]) == ["limitless_service": 1, "limitless_name": 1])
    precondition(payload["limitlessAdService"] as? Int == 1 && payload["limitlessAdNoService"] as? Int == 1)
    precondition(summary.trace == "pick_discovery filtered=true found=3 rows=3 kinds=[name=1,service=1,unmatched=1] entries=[limitless_name=1,limitless_service=1] limitless_ad_service=1 limitless_ad_no_service=1")
    for _ in 0..<80 { summary.record(entryKey: "omi_service", kind: "service", limitlessService: nil) }
    precondition(summary.found == OmiAccessoryDiscoverySummary.cap)
    precondition(summary.byEntry["omi_service"] == OmiAccessoryDiscoverySummary.cap)
    precondition(summary.byKind["service"] == OmiAccessoryDiscoverySummary.cap)
}

/// On iOS 26.3 a picked accessory's descriptor comes back empty: it maps by the entry its row was
/// classified as, and a descriptor that carries any filter is never overridden.
func testEmptyPickDescriptorMapsByItsFind() {
    let entries = OmiAccessoryCatalog.entries
    let omi = entries.first { $0.key == "omi_service" }!
    let limitless = entries.first { $0.key == "limitless_service" }!
    let pendantByName = entries.first { $0.key == "limitless_name" }!
    let pickedId = UUID()
    typealias Row = OmiAccessoryCatalog.PickedRow
    let rows = [
        Row(id: nil, name: "Omi", number: 1, entry: omi),
        Row(id: nil, name: "Omi", number: 2, entry: omi),
        Row(id: nil, name: "Pendant", number: 3, entry: limitless),
    ]
    let pick = OmiAccessoryCatalog.entry(picked:displayName:rows:)
    // By the label the sheet showed.
    precondition(pick(pickedId, "Pendant", rows)?.key == "limitless_service")
    precondition(pick(pickedId, "Omi #2", rows)?.key == "omi_service")
    // By the identifier when iOS gave one before setup, over the label.
    let withId = rows + [Row(id: pickedId, name: "Limitless Pendant · ABCD", number: nil, entry: pendantByName)]
    precondition(pick(pickedId, "Omi #1", withId)?.key == "limitless_name")
    // Nothing matches: only rows that agree on one device type decide it.
    precondition(pick(pickedId, "Renamed", [rows[2]])?.deviceType == "limitless")
    precondition(pick(pickedId, "Renamed", rows) == nil)
    precondition(pick(pickedId, "Pendant", []) == nil)
    precondition(pick(pickedId, "Pendant", [Row(id: nil, name: "Pendant", number: nil, entry: nil)]) == nil)
    // An unclassified row has a vote: an Omi beside it does not decide what was picked.
    let unclassified = Row(id: nil, name: "Gadget", number: nil, entry: nil)
    precondition(pick(pickedId, "Renamed", [rows[0], unclassified]) == nil)

    let empty: [String: Any] = ["bluetoothId": pickedId.uuidString, "name": "Pendant", "state": "authorized"]
    let filled = OmiAccessoryCatalog.describing(empty, fallback: limitless)
    precondition(filled["serviceUuid"] as? String == "632DE001-604C-446B-A80F-7963E950F3FB")
    precondition(filled["companyId"] == nil && filled["bluetoothName"] == nil)
    precondition(filled["bluetoothId"] as? String == pickedId.uuidString && filled["name"] as? String == "Pendant")
    let named = OmiAccessoryCatalog.describing(empty, fallback: pendantByName)
    precondition(named["companyId"] as? Int == 0xFFFF && named["bluetoothName"] as? String == "Pendant")
    precondition(named["serviceUuid"] == nil)
    // The filled description maps back through the catalog the way Dart maps it.
    precondition(OmiAccessoryCatalog.entry(service: nil, company: 0xFFFF, name: "Pendant")?.deviceType == "limitless")
    // No entry to fall back on: unchanged.
    precondition(OmiAccessoryCatalog.describing(empty, fallback: nil).count == empty.count)
    // A populated descriptor is never overridden.
    for populated: [String: Any] in [
        ["serviceUuid": "19B10000-E8F2-537E-4F6C-D104768A1214"], ["companyId": 0x005D], ["bluetoothName": "Pendant"],
    ] {
        let kept = OmiAccessoryCatalog.describing(populated, fallback: limitless)
        precondition(kept.count == populated.count && kept["serviceUuid"] as? String == populated["serviceUuid"] as? String)
    }
}

@main
struct OmiAccessoryCatalogTest {
    static func main() {
        testNameDescriptorMapsToLimitless()
        testCatalogShape()
        testAdvertisementClassifiesAFind()
        testPlistDeclarations(Array(CommandLine.arguments.dropFirst()))
        testDiscoverySummary()
        testEmptyPickDescriptorMapsByItsFind()
        print("omi accessory catalog: ok")
    }
}
