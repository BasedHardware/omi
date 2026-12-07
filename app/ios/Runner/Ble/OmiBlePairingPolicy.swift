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
    /// What happened to the central for a pick.
    enum Central: String {
        /// Released for the sheet; it is recreated when the pick ends.
        case released
        /// iOS does not refuse the sheet over it: the app-wide permission was never answered.
        case kept
        /// iOS will refuse the sheet, but a link, a saved device or a scan uses the central.
        case busy
        /// No central exists yet.
        case none
    }

    /// iOS refuses the sheet over a live central only while the app-wide permission is answered.
    static func centralBlocksPicker(authorization: CBManagerAuthorization) -> Bool {
        authorization != .notDetermined
    }

    /// Releasing the central drops every link and pending connect it holds, so it goes only when it
    /// holds none: no connected or connecting device, no saved device to reconnect, no scan.
    static func central(exists: Bool, alreadyReleased: Bool, authorization: CBManagerAuthorization,
                        links: Int, savedDevices: Int, scanning: Bool) -> Central {
        if alreadyReleased { return .released }
        guard exists else { return .none }
        guard centralBlocksPicker(authorization: authorization) else { return .kept }
        return links == 0 && savedDevices == 0 && !scanning ? .released : .busy
    }

    /// Which of the two 550 refusals [error] is; nil for any other error.
    static func refusal(_ error: NSError) -> String? {
        guard error.domain == "ASErrorDomain", error.code == 550 else { return nil }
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
