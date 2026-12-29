import CoreBluetooth
import Foundation

/// Pure helpers for classifying CoreBluetooth pairing failures (testable without a live radio).
enum OmiBlePairingPolicy {
    private static let peerRemovedPairingInformationCode = CBError.Code.peerRemovedPairingInformation.rawValue

    static func isPairingLost(_ error: Error?) -> Bool {
        var current: Error? = error
        while let err = current {
            if isPeerRemovedPairingInformation(err) {
                return true
            }
            current = (err as NSError).userInfo[NSUnderlyingErrorKey] as? Error
        }
        return false
    }

    private static func isPeerRemovedPairingInformation(_ error: Error) -> Bool {
        if let cbError = error as? CBError, cbError.code == .peerRemovedPairingInformation {
            return true
        }
        let nsError = error as NSError
        if nsError.domain == CBError.errorDomain, nsError.code == peerRemovedPairingInformationCode {
            return true
        }
        // Some iOS builds surface CB errors only as the string domain + numeric code.
        if nsError.domain == "CBErrorDomain", nsError.code == peerRemovedPairingInformationCode {
            return true
        }
        return false
    }
}

/// When Apple's accessory picker can open next to a `CBCentralManager`, and why iOS refused a sheet
/// (pure; testable without a radio or AccessorySetupKit).
///
/// `showPicker` answers ASError 550 for two unrelated reasons (AccessorySetupKit, iOS 27.2, #27486):
/// - "CBManagers active with global permissions": the app-wide Bluetooth permission from before the
///   picker is answered (allowed or denied) and any `CBManager` object is alive in the process. iOS
///   resets that permission once the picker pairs a device, so one pick without a central ends it.
/// - "Application is not in foreground.": the app is not active when the request runs.
enum OmiAccessoryPickerPolicy {
    // The SDK's ASErrorDomain symbol forces a strong link even inside an iOS 18 availability check.
    static let errorDomain = "ASErrorDomain"

    /// What happened to the central for a pick.
    enum Central: String {
        /// Released for the sheet; it is recreated when the pick ends.
        case released
        /// iOS does not refuse the sheet over it: the app-wide permission was never answered.
        case kept
        /// iOS will refuse the sheet, but a connected pendant, a scan or a queued connect uses the central.
        case busy
        /// No central exists yet.
        case none
    }

    /// iOS refuses the sheet over a live central only while the app-wide permission is answered.
    static func centralBlocksPicker(authorization: CBManagerAuthorization) -> Bool {
        authorization != .notDetermined
    }

    /// Releasing the central drops every link and pending connect it holds, so it stays while a pendant
    /// is connected (or a link is being retired) or a user scan, presence probe or queued connect uses
    /// it. A saved pendant that is only waiting to reconnect does not keep it: that reconnect pauses for
    /// the sheet and resumes on the recreated central. Keeping it there refused the sheet (550) on every
    /// tap for every install that still had a pre-picker pendant saved (#27486).
    static func central(exists: Bool, alreadyReleased: Bool, authorization: CBManagerAuthorization,
                        connected: Int, inUse: Bool) -> Central {
        if alreadyReleased { return .released }
        guard exists else { return .none }
        guard centralBlocksPicker(authorization: authorization) else { return .kept }
        return connected == 0 && !inUse ? .released : .busy
    }

    /// Which of the two 550 refusals [error] is; nil for any other error.
    static func refusal(_ error: NSError) -> String? {
        guard error.domain == errorDomain, error.code == 550 else { return nil }
        let text = [NSDebugDescriptionErrorKey, NSLocalizedFailureReasonErrorKey]
            .compactMap { error.userInfo[$0] as? String }.joined(separator: " ")
        if text.contains("CBManagers active") { return "central_alive" }
        if text.contains("not in foreground") { return "not_active" }
        return "other"
    }

    static func name(_ authorization: CBManagerAuthorization) -> String {
        switch authorization {
        case .notDetermined: return "not_determined"
        case .restricted: return "restricted"
        case .denied: return "denied"
        case .allowedAlways: return "allowed"
        @unknown default: return "unknown"
        }
    }
}

/// How many times AccessorySetupKit migration of pre-picker pendants is offered (pure).
///
/// Only a sheet the person saw and closed with a pendant still unmigrated counts as a decline. A sheet
/// iOS refused (550) or a picker error says nothing about the person, and counting those locked
/// existing installs out of migration for good (SCA-6563). A sheet that never reported back counts: it
/// holds the central for `migration_timeout`, so it must not do that on every launch.
enum OmiAccessoryMigrationPolicy {
    static let maxDeclines = 3

    static func shouldAsk(declines: Int) -> Bool { declines < maxDeclines }

    /// The decline count after a migration ends.
    static func declines(after current: Int, presented: Bool, timedOut: Bool, remaining: Int) -> Int {
        if remaining == 0 { return 0 }
        return presented || timedOut ? current + 1 : current
    }
}

/// What one pick's discovery found, as bounded, id-free counts reported with the pick result
/// (`discovery`). Below iOS 26.1 the sheet lists its finds itself and the app sees none of them
/// (`filtered` false).
struct OmiAccessoryDiscoverySummary {
    static let cap = 50

    var filtered = false
    /// Discovery events the pick received.
    private(set) var found = 0
    /// Per catalog entry (`OmiAccessoryCatalog.Entry.key`) and per descriptor kind.
    private(set) var byEntry: [String: Int] = [:]
    private(set) var byKind: [String: Int] = [:]
    /// Limitless finds whose advertisement, as iOS hands it to the app, lists the Limitless service, and
    /// those whose advertisement does not.
    private(set) var limitlessAdService = 0
    private(set) var limitlessAdNoService = 0
    /// Rows on the sheet after the last update.
    var rows = 0

    init(filtered: Bool = false) { self.filtered = filtered }

    /// [limitlessService] is nil for a find that is not a Limitless Pendant.
    mutating func record(entryKey: String?, kind: String, limitlessService: Bool?) {
        found = min(found + 1, Self.cap)
        if let entryKey { byEntry[entryKey] = min((byEntry[entryKey] ?? 0) + 1, Self.cap) }
        byKind[kind] = min((byKind[kind] ?? 0) + 1, Self.cap)
        switch limitlessService {
        case true?: limitlessAdService = min(limitlessAdService + 1, Self.cap)
        case false?: limitlessAdNoService = min(limitlessAdNoService + 1, Self.cap)
        case nil: break
        }
    }

    var payload: [String: Any] {
        [
            "filtered": filtered,
            "found": found,
            "rows": min(max(rows, 0), Self.cap),
            "byEntry": byEntry,
            "byKind": byKind,
            "limitlessAdService": limitlessAdService,
            "limitlessAdNoService": limitlessAdNoService,
        ]
    }

    /// One line for the shared debug log: counts only.
    var trace: String {
        let kinds = byKind.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: ",")
        let entries = byEntry.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: ",")
        return "pick_discovery filtered=\(filtered) found=\(found) rows=\(rows) kinds=[\(kinds)] entries=[\(entries)] limitless_ad_service=\(limitlessAdService) limitless_ad_no_service=\(limitlessAdNoService)"
    }
}
