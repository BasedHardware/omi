import CoreBluetooth
import Foundation

// Host harness for the accessory picker's catalog and its discovery filtering (omi#27313). The Ruby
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
    // Below iOS 26.1 the sheet lists its finds itself, so the name entry is not offered there.
    precondition(OmiAccessoryCatalog.offered(filtering: false).allSatisfy { $0.bluetoothName == nil })
    precondition(OmiAccessoryCatalog.offered(filtering: false).count == entries.count - named.count)
    precondition(OmiAccessoryCatalog.offered(filtering: true).count == entries.count)
    // The sheet's "Pendant" label and its numbered form read back as the advertised name.
    precondition(OmiAccessoryCatalog.appName("Limitless Pendant #2") == "Limitless Pendant")
    precondition(OmiAccessoryCatalog.appName("Pendant") == "Pendant")
}

func testAdvertisement() {
    let limitlessAd: [AnyHashable: Any] = [CBAdvertisementDataServiceUUIDsKey: [limitlessService]]
    precondition(OmiAccessoryCatalog.entry(advertisement: limitlessAd).deviceType == "limitless")
    precondition(OmiAccessoryCatalog.advertisedServices(limitlessAd) == [limitlessService])
    precondition(OmiAccessoryCatalog.advertisedServices(nil).isEmpty)
    precondition(!OmiAccessoryCatalog.advertisesOtherProduct([limitlessService], than: "limitless"))
    precondition(!OmiAccessoryCatalog.advertisesOtherProduct([], than: "limitless"))
    // An Omi pendant renamed to something with "Pendant" still advertises the Omi service.
    precondition(OmiAccessoryCatalog.advertisesOtherProduct([omiService], than: "limitless"))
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

typealias Find = OmiAccessoryDiscoveryPolicy.Find

func find(_ type: String, _ kind: String, id: String? = nil, other: Bool = false) -> Find {
    Find(deviceType: type, kind: kind, id: id, otherProductService: other)
}

func testOnePendantIsOneRow() {
    let visible = OmiAccessoryDiscoveryPolicy.visible
    // A pendant both Limitless descriptors find, in either order, with no identifier before setup.
    precondition(visible([find("limitless", "service"), find("limitless", "name")]) == [true, false])
    precondition(visible([find("limitless", "name"), find("limitless", "service")]) == [false, true])
    // A pendant only the name descriptor finds (omi#27313) is listed.
    precondition(visible([find("limitless", "name")]) == [true])
    // With identifiers: the same one is one row, different ones are two pendants.
    precondition(visible([find("limitless", "service", id: "A"), find("limitless", "name", id: "A")]) == [true, false])
    precondition(visible([find("limitless", "service", id: "A"), find("limitless", "name", id: "B")]) == [true, true])
    // Another product's find never hides a Limitless name find, nor does a find no descriptor matched.
    precondition(visible([find("omi", "service"), find("limitless", "name")]) == [true, true])
    precondition(visible([find("omi", "unmatched"), find("limitless", "name")]) == [true, true])
    // A name find that advertises another product's service is that product, not a Limitless Pendant.
    precondition(visible([find("limitless", "name", other: true)]) == [false])
    // Service and company finds are never hidden.
    precondition(visible([find("plaud", "company"), find("plaud", "service"), find("omi", "service")]) == [true, true, true])
}

func testDiscoverySummary() {
    var summary = OmiAccessoryDiscoverySummary(filtered: true)
    precondition(summary.payload["found"] as? Int == 0 && summary.payload["filtered"] as? Bool == true)
    summary.record(entryKey: "limitless_service", kind: "service", limitlessService: true)
    summary.record(entryKey: "limitless_name", kind: "name", limitlessService: false)
    summary.record(entryKey: nil, kind: "unmatched", limitlessService: nil)
    summary.rows = 1
    summary.hidden = 1
    let payload = summary.payload
    precondition(payload["found"] as? Int == 3 && payload["rows"] as? Int == 1 && payload["hidden"] as? Int == 1)
    precondition((payload["byKind"] as? [String: Int]) == ["service": 1, "name": 1, "unmatched": 1])
    precondition((payload["byEntry"] as? [String: Int]) == ["limitless_service": 1, "limitless_name": 1])
    precondition(payload["limitlessAdService"] as? Int == 1 && payload["limitlessAdNoService"] as? Int == 1)
    precondition(summary.trace == "pick_discovery filtered=true found=3 rows=1 hidden=1 kinds=[name=1,service=1,unmatched=1] entries=[limitless_name=1,limitless_service=1] limitless_ad_service=1 limitless_ad_no_service=1")
    for _ in 0..<80 { summary.record(entryKey: "omi_service", kind: "service", limitlessService: nil) }
    precondition(summary.found == OmiAccessoryDiscoverySummary.cap)
    precondition(summary.byEntry["omi_service"] == OmiAccessoryDiscoverySummary.cap)
    precondition(summary.byKind["service"] == OmiAccessoryDiscoverySummary.cap)
}

@main
struct OmiAccessoryCatalogTest {
    static func main() {
        testNameDescriptorMapsToLimitless()
        testCatalogShape()
        testAdvertisement()
        testPlistDeclarations(Array(CommandLine.arguments.dropFirst()))
        testOnePendantIsOneRow()
        testDiscoverySummary()
        print("omi accessory catalog: ok")
    }
}
